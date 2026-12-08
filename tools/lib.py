"""Shared helpers for the kodi-addons sync pipeline (stdlib only, plus PyYAML in sync.py)."""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

# ---------------------------------------------------------------- packaging rules

SKIP_DIRS = {".git", ".github", "__pycache__", ".idea", ".vscode", ".pytest_cache", ".mypy_cache"}
SKIP_NAMES = {".gitignore", ".gitattributes", ".gitmodules", ".ds_store", "thumbs.db", "desktop.ini"}
SKIP_SUFFIXES = (".pyc", ".pyo", ".orig", ".rej", ".bak", ".swp", ".tmp", ".zip")

ZIP_DATE = (2020, 1, 1, 0, 0, 0)  # fixed timestamp -> byte-identical zips for identical content


def should_skip(rel):
    parts = rel.split("/")
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return True
    name = parts[-1]
    return name.lower() in SKIP_NAMES or name.lower().endswith(SKIP_SUFFIXES)


# ---------------------------------------------------------------- processes

def log(msg):
    print(msg, flush=True)


def run(cmd, cwd=None, check=True, redact=(), input=None):
    shown = " ".join("http.extraheader=***" if str(c).startswith("http.extraheader=") else str(c) for c in cmd)
    for r in redact:
        if r:
            shown = shown.replace(r, "***")
    log(f"$ {shown}")
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, input=input)
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace")
    for r in redact:
        if r:
            out, err = out.replace(r, "***"), err.replace(r, "***")
    if check and p.returncode != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {shown}\n{err.strip()[-1500:]}")
    p.stdout_text, p.stderr_text = out, err
    return p


def git_auth_args(token):
    """GitHub auth through an http header, so the token never ends up in a remote URL."""
    if not token:
        return []
    b64 = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return ["-c", f"http.extraheader=AUTHORIZATION: basic {b64}"]


# ---------------------------------------------------------------- files and hashing

def read_tree(root, skip=True):
    """Directory -> {posix relpath: bytes}."""
    root = Path(root)
    out = {}
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            if skip and should_skip(rel):
                continue
            out[rel] = p.read_bytes()
    return out


def write_tree(root, files, clean=True):
    root = Path(root)
    if clean and root.exists():
        shutil.rmtree(root)
    for rel, data in files.items():
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)


def hash_dir(root, skip=True):
    """Content hash of a directory on disk (names + bytes), streaming, so big skins stay cheap."""
    root = Path(root)
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if skip and should_skip(rel):
            continue
        h.update(rel.encode() + b"\0")
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        h.update(b"\0")
    return h.hexdigest()


def hash_files(files):
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(rel.encode() + b"\0" + files[rel] + b"\0")
    return h.hexdigest()


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- addon.xml

_ADDON_TAG = re.compile(rb"<addon\b[^>]*>", re.S)
_VERSION_ATTR = re.compile(rb'(\sversion\s*=\s*")([^"]*)(")')


def addon_version(addon_xml: bytes) -> str:
    tag = _ADDON_TAG.search(addon_xml)
    m = _VERSION_ATTR.search(tag.group(0)) if tag else None
    if not m:
        raise ValueError("addon.xml has no <addon ... version=...>")
    return m.group(2).decode()


def addon_id(addon_xml: bytes) -> str:
    tag = _ADDON_TAG.search(addon_xml)
    m = re.search(rb'\sid\s*=\s*"([^"]*)"', tag.group(0)) if tag else None
    if not m:
        raise ValueError("addon.xml has no <addon id=...>")
    return m.group(1).decode()


def set_addon_version(addon_xml: bytes, version: str) -> bytes:
    """Replace only the version of the <addon> element itself (not of <import> lines)."""
    tag = _ADDON_TAG.search(addon_xml)
    if not tag:
        raise ValueError("addon.xml has no <addon> element")
    new_tag = _VERSION_ATTR.sub(lambda m: m.group(1) + version.encode() + m.group(3), tag.group(0), count=1)
    return addon_xml[: tag.start()] + new_tag + addon_xml[tag.end():]


def addon_xml_fragment(addon_xml: bytes) -> str:
    """Text to embed in addons.xml: no BOM, no XML declaration."""
    text = addon_xml.decode("utf-8-sig")
    text = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", text)
    return text.strip()


# ---------------------------------------------------------------- deterministic zip

def build_zip(files, addon_id_, out_path):
    """files: {relpath: bytes}; the zip root folder is the add-on id, as Kodi requires."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel in sorted(files):
            zi = zipfile.ZipInfo(f"{addon_id_}/{rel}", ZIP_DATE)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, files[rel], compresslevel=6)
    tmp.replace(out_path)
    return out_path


def build_zip_from_dir(root, addon_id_, out_path, version):
    """Streaming variant for big trees (skin): reads file by file, rewrites addon.xml version."""
    root = Path(root)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp")
    rels = [p.relative_to(root).as_posix() for p in sorted(root.rglob("*")) if p.is_file()]
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel in rels:
            if should_skip(rel):
                continue
            zi = zipfile.ZipInfo(f"{addon_id_}/{rel}", ZIP_DATE)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            data = (root / rel).read_bytes()
            if rel == "addon.xml":
                data = set_addon_version(data, version)
            z.writestr(zi, data, compresslevel=6)
    tmp.replace(out_path)
    return out_path


# ---------------------------------------------------------------- 3-way merge of file trees

class MergeResult:
    def __init__(self):
        self.merged = {}      # relpath -> bytes (clean results)
        self.conflicts = {}   # relpath -> bytes with conflict markers (or None)
        self.auto = []        # files merged automatically with both sides changed
        self.taken_theirs = []
        self.taken_mine = []


def _normalize_addon_version(data: bytes) -> bytes:
    return set_addon_version(data, "@VERSION@")


def merge_text(base: bytes, mine: bytes, theirs: bytes):
    """git merge-file; returns (bytes, n_conflicts). n_conflicts < 0 means failure."""
    with tempfile.TemporaryDirectory() as td:
        paths = []
        for name, data in (("mine", mine), ("base", base), ("theirs", theirs)):
            p = Path(td) / name
            p.write_bytes(data)
            paths.append(str(p))
        p = subprocess.run(["git", "merge-file", "-p", "-L", "mine", "-L", "base", "-L", "upstream"] + paths,
                           capture_output=True)
        return p.stdout, (p.returncode if p.returncode < 128 else -1)


def merge_trees(base, mine, theirs):
    """Classic 3-way merge of {path: bytes} trees. 'mine' is the user's version, 'theirs' is upstream."""
    res = MergeResult()
    for rel in sorted(set(base) | set(mine) | set(theirs)):
        b, m, t = base.get(rel), mine.get(rel), theirs.get(rel)
        if m == t:                       # identical (or both deleted)
            if m is not None:
                res.merged[rel] = m
            continue
        if b == m:                       # only upstream changed
            if t is not None:
                res.merged[rel] = t
            res.taken_theirs.append(rel)
            continue
        if b == t:                       # only the user changed
            if m is not None:
                res.merged[rel] = m
            res.taken_mine.append(rel)
            continue
        # both sides changed the file
        if b is None or m is None or t is None:
            res.conflicts[rel] = None    # add/add with different content, or modify/delete
            continue
        if b"\0" in m or b"\0" in t or b"\0" in b:
            res.conflicts[rel] = None    # binary
            continue
        if rel == "addon.xml":           # do not conflict on the version number itself
            theirs_version = addon_version(t)
            nb, nm, nt = (_normalize_addon_version(x) for x in (b, m, t))
            out, n = merge_text(nb, nm, nt)
            if n == 0:
                res.merged[rel] = set_addon_version(out, theirs_version)
                res.auto.append(rel)
            else:
                res.conflicts[rel] = out
            continue
        out, n = merge_text(b, m, t)
        if n == 0:
            res.merged[rel] = out
            res.auto.append(rel)
        else:
            res.conflicts[rel] = out if n > 0 else None
    return res


# ---------------------------------------------------------------- git helpers for archives

def git_tree_files(repo, ref, path):
    """Files of `path` at `ref` as {relpath-below-path: bytes}; empty if the path does not exist there."""
    p = subprocess.run(["git", "archive", "--format=tar", ref, "--", path], cwd=repo, capture_output=True)
    if p.returncode != 0:
        return {}
    out = {}
    prefix = path.rstrip("/") + "/"
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tf:
        for m in tf.getmembers():
            if m.isfile() and m.name.startswith(prefix):
                rel = m.name[len(prefix):]
                if not should_skip(rel):
                    out[rel] = tf.extractfile(m).read()
    return out


# ---------------------------------------------------------------- state

def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- notifications

def ntfy_send(server, topic, title, message, priority=3, tags=(), click=None, token=None, dry=False):
    message = message if len(message.encode()) < 3900 else message.encode()[:3800].decode("utf-8", "ignore") + "\n…"
    if dry:
        log(f"[ntfy dry-run] {server}/{topic} prio={priority} tags={','.join(tags)}\n  {title}\n{message}")
        return
    headers = {"Title": title.encode("utf-8").decode("latin-1", "ignore") if title.isascii() else _rfc2047(title),
               "Priority": str(priority), "Tags": ",".join(tags)}
    if click:
        headers["Click"] = click
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{server.rstrip('/')}/{topic}", data=message.encode("utf-8"),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def _rfc2047(text):
    # ntfy accepts RFC 2047 encoded headers, which keeps Czech characters intact in the title
    return "=?UTF-8?B?" + base64.b64encode(text.encode("utf-8")).decode() + "?="
