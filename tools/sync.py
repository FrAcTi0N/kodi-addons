#!/usr/bin/env python3
"""Sync upstream changes into the personal Kodi repository.

For every add-on in addons.yml:
  mode "fork"    : merge upstream into your GitHub fork (pushed only if checks pass), overlay extra files, build
  mode "subdir"  : upstream is a folder inside someone's Kodi repository; your changes live in src/<id>/ and are
                   merged with a 3-way merge (base = the upstream commit your changes are based on)
A collision or a failed check never publishes anything: the last published version stays in the repo.

  sync.py                       normal run (CI)
  sync.py --dry-run             clone, merge locally, check and build, but do not push / modify src / notify
  sync.py --only ID --force     rebuild one add-on even if nothing changed
  sync.py --accept-merge ID     after you resolved a subdir conflict by hand in src/<id>: move the base to upstream HEAD
"""
import argparse
import os
import shutil
import sys
import traceback
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
import checks  # noqa: E402
import genrepo  # noqa: E402
from lib import (addon_version, addon_xml_fragment, build_zip, build_zip_from_dir, git_auth_args,  # noqa: E402
                 git_tree_files, hash_dir, hash_files, load_json, log, merge_trees, read_tree, run,
                 save_json, set_addon_version, sha256_bytes, write_tree)

ROOT = Path(__file__).resolve().parent.parent
BOT = ["-c", "user.name=kodi-addons bot", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]


class Result:
    def __init__(self, addon_id, status, version=None, prev=None):
        self.id, self.status, self.version, self.prev = addon_id, status, version, prev
        self.notes, self.warnings, self.changes = [], [], []
        self.silent = False


class Ctx:
    pass


# ------------------------------------------------------------------ git plumbing

def rev(d, ref):
    return run(["git", "rev-parse", ref], cwd=d).stdout_text.strip()


def fetch(d, remote, branch, depth, auth, token):
    cmd = ["git", *auth, "fetch", "--no-tags"]
    cmd += ["--depth", str(depth)] if depth else ["--unshallow"]
    cmd += [remote, f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}"]
    return run(cmd, cwd=d, check=False, redact=[token])


def ensure_merge_base(d, branch, auth, token):
    """Deepen both histories step by step until the merge base is visible."""
    for depth in (50, 300, 1500, 0):
        for remote in ("origin", "upstream"):
            fetch(d, remote, branch, depth, auth, token)
        if run(["git", "merge-base", f"refs/remotes/origin/{branch}", f"refs/remotes/upstream/{branch}"],
               cwd=d, check=False).returncode == 0:
            return True
    return False


def ensure_commit(d, sha, branch, auth, token):
    for depth in (1, 50, 300, 1500, 0):
        if run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=d, check=False).returncode == 0:
            return True
        fetch(d, "origin", branch, depth, auth, token)
    return run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=d, check=False).returncode == 0


def next_rev(st, up_version, content_hash):
    if st.get("content_hash") == content_hash and st.get("upstream_version") == up_version and st.get("rev"):
        return st["rev"]
    if st.get("upstream_version") == up_version:
        return st.get("rev", 0) + 1
    return 1


def subjects(d, rng, path=None, limit=8):
    cmd = ["git", "log", "--no-merges", f"-{limit}", "--format=%s", rng]
    if path:
        cmd += ["--", path]
    p = run(cmd, cwd=d, check=False)
    return [s.strip()[:110] for s in p.stdout_text.splitlines() if s.strip()] if p.returncode == 0 else []


def finish(a, st, ctx, d_xml, version, up_version, content_hash, files_or_dir, r, extra_state):
    """Build the zip, record state and return the result (shared by both modes)."""
    id_ = a["id"]
    zip_path = ctx.site / "zips" / id_ / f"{id_}-{version}.zip"
    if isinstance(files_or_dir, dict):
        files = dict(files_or_dir)
        files["addon.xml"] = set_addon_version(files["addon.xml"], version)
        build_zip(files, id_, zip_path)
    else:
        build_zip_from_dir(files_or_dir, id_, zip_path, version)
    r.version = version
    r.status = "published" if version != st.get("published") else "unchanged"
    st.update(extra_state)
    st.update({"published": version, "upstream_version": up_version, "rev": int(version.rsplit(".", 1)[1]),
               "content_hash": content_hash, "addon_xml": addon_xml_fragment(set_addon_version(d_xml, version)),
               "zip": zip_path.relative_to(ctx.site).as_posix()})
    st.pop("failed_fingerprint", None)
    if r.status == "published":
        ctx.built.append(id_)
    return r


def blocked(a, st, r, reason, fingerprint):
    r.status = "blocked"
    r.notes.append(reason)
    if st.get("failed_fingerprint") == fingerprint:
        r.silent = True              # same input failed before, do not nag every 6 hours
    st["failed_fingerprint"] = fingerprint
    return r


# ------------------------------------------------------------------ mode: fork

def process_fork(a, st, ctx):
    id_, branch = a["id"], a.get("branch", "master")
    r = Result(id_, "unchanged", prev=st.get("published"))
    d = ctx.work / id_
    if d.exists():
        shutil.rmtree(d)
    token = os.environ.get("FORKS_TOKEN", "")
    auth = git_auth_args(token)
    run(["git", *auth, "clone", "--depth", "1", "--branch", branch, f"https://github.com/{a['fork']}", str(d)], redact=[token])
    run(["git", "remote", "add", "upstream", f"https://github.com/{a['upstream']}"], cwd=d)
    fetch(d, "upstream", branch, 1, auth, token)
    fork_sha, up_sha = rev(d, "HEAD"), rev(d, f"refs/remotes/upstream/{branch}")

    overlay = read_tree(ROOT / a["overlay"]) if a.get("overlay") else {}
    overlay_hash = hash_files(overlay)
    fingerprint = f"{fork_sha}:{up_sha}:{overlay_hash}"
    if not ctx.force and st.get("fingerprint") == fingerprint and st.get("published"):
        return r
    if not ctx.force and st.get("failed_fingerprint") == fingerprint:
        r.status, r.silent = "blocked", True
        return r

    # 1. merge upstream into the fork (local only until the checks pass)
    head_before = fork_sha
    if not ensure_merge_base(d, branch, auth, token):
        return blocked(a, st, r, "could not find a common history between the fork and upstream", fingerprint)
    p = run(["git", *BOT, "merge", "--no-edit", "-m", f"Merge {a['upstream']}@{up_sha[:7]}",
             f"refs/remotes/upstream/{branch}"], cwd=d, check=False)
    if p.returncode != 0:
        files = run(["git", "diff", "--name-only", "--diff-filter=U"], cwd=d, check=False).stdout_text.split()
        run(["git", "merge", "--abort"], cwd=d, check=False)
        return blocked(a, st, r, "merge conflict with upstream in: " + ", ".join(files[:8]), fingerprint)
    head_after = rev(d, "HEAD")
    merged = head_after != head_before
    if st.get("upstream_sha") and st["upstream_sha"] != up_sha:
        r.changes = subjects(d, f"{st['upstream_sha']}..refs/remotes/upstream/{branch}") or \
            subjects(d, f"refs/remotes/upstream/{branch}", limit=5)
    elif not st.get("upstream_sha"):
        r.changes = subjects(d, f"refs/remotes/upstream/{branch}", limit=5)

    # 2. overlay (files that exist only in your repo); warn when you override a file upstream has just changed
    targets_now = {}
    for rel, data in overlay.items():
        dst = d / rel
        targets_now[rel] = sha256_bytes(dst.read_bytes()) if dst.exists() else None
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
    for rel, was in (st.get("overlay_targets") or {}).items():
        if was is not None and targets_now.get(rel) not in (None, was):
            r.warnings.append(f"upstream changed {rel}, which your overlay overrides - review it")

    # 3. checks
    findings = checks.run_checks(d, a, [*overlay.keys(), *a.get("checked_files", [])])
    errors = [t for lvl, t in findings if lvl == checks.ERROR]
    r.warnings += [t for lvl, t in findings if lvl == checks.WARN]
    if errors:
        return blocked(a, st, r, "checks failed: " + " | ".join(errors[:4]), fingerprint)

    # 4. push the merge to the fork
    pushed = False
    if merged:
        if ctx.dry_run or ctx.no_push:
            log(f"[dry-run] would push merge {head_after[:7]} to {a['fork']}:{branch}")
        elif a.get("push_fork", True) and token:
            p = run(["git", *auth, "push", "origin", f"HEAD:refs/heads/{branch}"], cwd=d, check=False, redact=[token])
            if p.returncode != 0:
                return blocked(a, st, r, "push to the fork failed (new commit there?): " + p.stderr_text.strip()[-200:], fingerprint)
            pushed = True
        else:
            r.warnings.append("merge was not pushed to the fork (no FORKS_TOKEN or push_fork: false)")

    # 5. build
    xml = (d / "addon.xml").read_bytes()
    up_version = addon_version(xml)
    content_hash = hash_dir(d)
    version = f"{up_version}.{next_rev(st, up_version, content_hash)}"
    final_fp = f"{head_after}:{up_sha}:{overlay_hash}" if pushed else fingerprint
    return finish(a, st, ctx, xml, version, up_version, content_hash, d, r,
                  {"fingerprint": final_fp, "upstream_sha": up_sha, "overlay_targets": targets_now})


# ------------------------------------------------------------------ mode: subdir

def push_merge_to_repo(d, before, after, repo, branch, auth, token, message):
    """Apply the merged tree to a checkout of your add-on repo and push it. Returns an error text or ''."""
    for rel in set(before) - set(after):
        (d / rel).unlink(missing_ok=True)
    for rel, data in after.items():
        dst = d / rel
        if before.get(rel) != data:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
    run(["git", "add", "-A"], cwd=d)
    if run(["git", "diff", "--cached", "--quiet"], cwd=d, check=False).returncode == 0:
        return ""
    run(["git", *BOT, "commit", "-q", "-m", message], cwd=d)
    p = run(["git", *auth, "push", "origin", f"HEAD:refs/heads/{branch}"], cwd=d, check=False, redact=[token])
    return "" if p.returncode == 0 else p.stderr_text.strip()[-200:]


def process_subdir(a, st, ctx):
    id_, branch, path = a["id"], a.get("branch", "main"), a["path"].rstrip("/")
    r = Result(id_, "unchanged", prev=st.get("published"))
    d = ctx.work / id_ / "upstream"
    if d.parent.exists():
        shutil.rmtree(d.parent)
    d.parent.mkdir(parents=True)
    run(["git", "clone", "--depth", "1", "--branch", branch, f"https://github.com/{a['upstream']}", str(d)])
    up_sha, tree_sha = rev(d, "HEAD"), rev(d, f"HEAD:{path}")

    # your version lives either in a repo of its own (mine_repo) or in a folder of this repo (mine)
    mine_repo, mine_branch = a.get("mine_repo"), a.get("mine_branch", "main")
    token = os.environ.get("FORKS_TOKEN", "")
    auth = git_auth_args(token)
    mine_dir = ROOT / a["mine"] if not mine_repo else ctx.work / id_ / "mine"
    if mine_repo:
        if mine_dir.exists():
            shutil.rmtree(mine_dir)
        run(["git", *auth, "clone", "--depth", "1", "--branch", mine_branch, f"https://github.com/{mine_repo}",
             str(mine_dir)], redact=[token])
    mine = read_tree(mine_dir)
    fingerprint = f"{tree_sha}:{hash_files(mine)}"
    if not ctx.force and st.get("fingerprint") == fingerprint and st.get("published"):
        return r
    if not ctx.force and st.get("failed_fingerprint") == fingerprint:
        r.status, r.silent = "blocked", True
        return r

    base_sha = st.get("base_sha")
    if not base_sha or not ensure_commit(d, base_sha, branch, [], ""):
        return blocked(a, st, r, f"the base commit {str(base_sha)[:7]} is not in upstream history", fingerprint)
    base = git_tree_files(d, base_sha, path)
    theirs = git_tree_files(d, "HEAD", path)

    new_base, up_version = base_sha, st["upstream_version"]
    if base == theirs:
        merged = mine
    else:
        res = merge_trees(base, mine, theirs)
        if res.conflicts:
            out = ctx.conflicts / id_
            if out.exists():
                shutil.rmtree(out)
            for rel, data in res.conflicts.items():
                dst = out / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data if data is not None else theirs.get(rel, b""))
            write_tree(out / "_clean_merged_files", {k: v for k, v in res.merged.items()
                                                    if k in res.auto or k in res.taken_theirs}, clean=False)
            reason = (f"upstream {up_sha[:7]} collides with your changes in: {', '.join(sorted(res.conflicts))} "
                      f"(conflict markers in the 'conflicts' artifact)")
            if st.get("published"):
                return blocked(a, st, r, reason, fingerprint)
            # nothing published yet: offer your own version unchanged rather than nothing
            blocked(a, st, r, reason, fingerprint)
            r.warnings += [reason, "published WITHOUT the upstream changes (your version as it is) until you resolve this"]
            merged = mine
        else:
            merged = res.merged
            new_base, up_version = up_sha, addon_version(merged["addon.xml"])
            r.changes = subjects(d, f"{base_sha}..HEAD", path=path)

    build_dir = ctx.work / id_ / "build"
    write_tree(build_dir, merged)
    findings = checks.run_checks(build_dir, a)
    errors = [t for lvl, t in findings if lvl == checks.ERROR]
    r.warnings += [t for lvl, t in findings if lvl == checks.WARN]
    if errors:
        return blocked(a, st, r, "checks failed: " + " | ".join(errors[:4]), fingerprint)

    # a clean merge is stored back (into your repo, or into src/ which CI commits) and the base moves forward
    pushed_repo = False
    if new_base != base_sha and not ctx.dry_run:
        if not mine_repo:
            write_tree(mine_dir, merged)
        elif ctx.no_push or not token:
            r.warnings.append(f"merge was not pushed to {mine_repo} (no FORKS_TOKEN or --no-push)")
            return blocked(a, st, r, f"cannot store the merge in {mine_repo} without a token", fingerprint)
        else:
            err = push_merge_to_repo(mine_dir, mine, merged, mine_repo, mine_branch, auth, token,
                                     f"Merge upstream {up_version} ({up_sha[:7]})")
            if err:
                return blocked(a, st, r, f"push to {mine_repo} failed (new commit there?): {err}", fingerprint)
            pushed_repo = True
    elif new_base != base_sha and ctx.dry_run and mine_repo:
        log(f"[dry-run] would push the merge to {mine_repo}:{mine_branch}")
    fp_after = f"{tree_sha}:{hash_files(merged)}" if new_base != base_sha else fingerprint
    if pushed_repo:
        r.warnings.append(f"merge pushed to {mine_repo}")
    content_hash = hash_files(merged)
    version = f"{up_version}.{next_rev(st, up_version, content_hash)}"
    was_blocked = r.status == "blocked"
    res_ = finish(a, st, ctx, merged["addon.xml"], version, up_version, content_hash, merged, r,
                  {"fingerprint": fp_after, "base_sha": new_base})
    if was_blocked:
        res_.status = "published" if version != r.prev else "blocked"
        st["failed_fingerprint"] = fingerprint
    return res_


MODES = {"fork": process_fork, "subdir": process_subdir}


def accept_merge(cfg, state_path, addon_id):
    """After a manual conflict resolution in src/<id>: base moves to the current upstream HEAD."""
    a = next(x for x in cfg["addons"] if x["id"] == addon_id)
    d = ROOT / "work" / addon_id / "accept"
    if d.exists():
        shutil.rmtree(d)
    run(["git", "clone", "--depth", "1", "--branch", a.get("branch", "main"), f"https://github.com/{a['upstream']}", str(d)])
    theirs = git_tree_files(d, "HEAD", a["path"].rstrip("/"))
    state = load_json(state_path, {"addons": {}})
    st = state["addons"].setdefault(addon_id, {})
    st["base_sha"] = rev(d, "HEAD")
    new_version = addon_version(theirs["addon.xml"])
    if st.get("upstream_version") != new_version:
        st["rev"] = 0                    # a new upstream version restarts the counter: 1.2.3 -> 1.2.3.1
    st["upstream_version"] = new_version
    st.pop("failed_fingerprint", None)
    st.pop("fingerprint", None)
    save_json(state_path, state)
    log(f"{addon_id}: base is now {st['base_sha'][:7]} (upstream {st['upstream_version']}). Commit src/ and state.json.")


# ------------------------------------------------------------------ report

def build_report(results):
    lines, bad = [], False
    for r in results:
        if r.silent or r.status == "unchanged":
            continue
        if r.status == "published":
            head = f"✅ {r.id}  {r.prev + ' → ' if r.prev else ''}{r.version}"
        elif r.status == "blocked":
            head, bad = f"⚠️ {r.id}  NOT released: {r.notes[0] if r.notes else ''}", True
        else:
            head, bad = f"❌ {r.id}  error: {r.notes[0] if r.notes else ''}", True
        lines.append(head)
        if r.status == "published":
            lines += [f"   • {c}" for c in r.changes[:6]]
        lines += [f"   ! {w}" for w in r.warnings[:4]]
    if not lines:
        return None
    n_pub = sum(1 for r in results if r.status == "published" and not r.silent)
    title = "Kodi repo: " + (f"{n_pub} update" + ("s" if n_pub != 1 else "") if n_pub else "needs attention")
    if bad and n_pub:
        title += " + problem"
    return {"title": title, "message": "\n".join(lines), "priority": 4 if bad else 3,
            "tags": ["warning"] if bad else ["white_check_mark"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "addons.yml"))
    ap.add_argument("--state", default=str(ROOT / "state.json"))
    ap.add_argument("--site", default=str(ROOT / "site"))
    ap.add_argument("--work", default=str(ROOT / "work"))
    ap.add_argument("--conflicts", default=str(ROOT / "conflicts"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only")
    ap.add_argument("--accept-merge")
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    if args.accept_merge:
        return accept_merge(cfg, args.state, args.accept_merge)

    ctx = Ctx()
    ctx.work, ctx.site, ctx.conflicts = Path(args.work), Path(args.site), Path(args.conflicts)
    ctx.dry_run, ctx.no_push, ctx.force, ctx.built = args.dry_run, args.no_push, args.force, []
    if ctx.site.exists():
        shutil.rmtree(ctx.site)
    ctx.work.mkdir(parents=True, exist_ok=True)

    state = load_json(args.state, {"addons": {}})
    results = []
    for a in cfg["addons"]:
        if args.only and a["id"] != args.only:
            continue
        st = state["addons"].setdefault(a["id"], {})
        log(f"\n===== {a['id']} ({a['mode']}) =====")
        try:
            r = MODES[a["mode"]](a, st, ctx)
        except Exception as e:  # one broken add-on must not stop the others
            traceback.print_exc()
            r = Result(a["id"], "error", prev=st.get("published"))
            r.notes.append(str(e).splitlines()[0][:300] if str(e) else type(e).__name__)
        log(f"-> {r.status} {r.version or ''} {' | '.join(r.notes + r.warnings)}")
        results.append(r)

    repo_changed = state.get("repo_version") != cfg["repo"]["version"]
    if ctx.built or repo_changed:
        entries = [{"id": i, "version": s["published"], "fragment": s["addon_xml"]}
                   for i, s in state["addons"].items() if s.get("published") and s.get("addon_xml")
                   and any(x["id"] == i for x in cfg["addons"])]
        genrepo.generate(ctx.site, cfg["repo"], entries)
        (ctx.site / ".built").write_text("\n".join(ctx.built + ([cfg["repo"]["id"]] if repo_changed else [])) + "\n")
        state["repo_version"] = cfg["repo"]["version"]
    report = build_report(results)
    notify_file = ctx.work / "notify.json"
    if notify_file.exists():
        notify_file.unlink()
    if report:
        import json
        notify_file.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        log("\n" + report["title"] + "\n" + report["message"])
    save_json(args.state, state)
    return 1 if any(r.status == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
