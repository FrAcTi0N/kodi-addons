"""Release gates. Each check returns findings as (level, text); level 'error' blocks the release."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from lib import addon_id, addon_version, should_skip

ERROR, WARN = "error", "warn"


def _rels(root, suffix):
    root = Path(root)
    return [p for p in sorted(root.rglob(f"*{suffix}"))
            if p.is_file() and not should_skip(p.relative_to(root).as_posix())]


def check_addon_xml(root, cfg):
    f = []
    p = Path(root) / "addon.xml"
    if not p.exists():
        return [(ERROR, "addon.xml is missing")]
    data = p.read_bytes()
    try:
        ET.fromstring(data)
        if addon_id(data) != cfg["id"]:
            f.append((ERROR, f"addon.xml id is '{addon_id(data)}', expected '{cfg['id']}'"))
        addon_version(data)
    except Exception as e:
        f.append((ERROR, f"addon.xml is not valid: {e}"))
    return f


def check_xml(root, cfg):
    bad = []
    for p in _rels(root, ".xml"):
        try:
            ET.parse(p)
        except ET.ParseError as e:
            bad.append(f"{p.relative_to(root).as_posix()}: {e}")
    return [(ERROR, f"XML does not parse: {b}") for b in bad[:10]]


def check_python(root, cfg):
    bad = []
    for p in _rels(root, ".py"):
        try:
            compile(p.read_bytes(), str(p), "exec")
        except SyntaxError as e:
            bad.append(f"{p.relative_to(root).as_posix()}:{e.lineno}: {e.msg}")
    return [(ERROR, f"Python syntax error: {b}") for b in bad[:10]]


# ---- skin overlay: every symbol the overlay XML uses must exist in the (new) upstream skin -----------

_DEF = {
    "include": re.compile(r'<include\s+name="([^"]+)"'),
    "variable": re.compile(r'<variable\s+name="([^"]+)"'),
    "constant": re.compile(r'<constant\s+name="([^"]+)"'),
    "expression": re.compile(r'<expression\s+name="([^"]+)"'),
}


def _skin_symbols(root):
    sym = {k: set() for k in _DEF}
    fonts = set()
    xml_dir = Path(root) / "1080i"
    for p in xml_dir.glob("*.xml"):
        text = p.read_text("utf-8", "replace")
        for k, rx in _DEF.items():
            sym[k].update(rx.findall(text))
        if p.name.lower() == "font.xml":
            fonts.update(re.findall(r"<name>([^<]+)</name>", text))
    return sym, fonts


def check_skin_overlay(root, cfg, overlay_rels):
    f = []
    root = Path(root)
    xmls = [r for r in overlay_rels if r.startswith("1080i/") and r.endswith(".xml")]
    if not xmls:
        return f
    sym, fonts = _skin_symbols(root)
    xbt = root / "media" / "Textures.xbt"
    xbt_bytes = xbt.read_bytes() if xbt.exists() else b""
    contracts = cfg.get("overlay_contracts", {})
    for rel in xmls:
        if not (root / rel).is_file():
            f.append((ERROR, f"{rel}: file listed for checking does not exist in the skin (not committed to the fork yet?)"))
            continue
        text = (root / rel).read_text("utf-8")
        for name in sorted(set(re.findall(r"\$VAR\[([^\]\[,$]+)", text))):
            if name not in sym["variable"]:
                f.append((ERROR, f"{rel}: variable $VAR[{name}] does not exist in the skin"))
        for name in sorted(set(re.findall(r"\$EXP\[([^\]\[,$]+)", text))):
            if name not in sym["expression"]:
                f.append((ERROR, f"{rel}: expression $EXP[{name}] does not exist in the skin"))
        used = set(re.findall(r"<include>([^<$]+)</include>", text)) | set(re.findall(r'<include\s+content="([^"$]+)"', text))
        for name in sorted(used):
            if name not in sym["include"]:
                f.append((ERROR, f"{rel}: <include> '{name}' does not exist in the skin"))
        for name in sorted(set(re.findall(r"<font>([^<$]+)</font>", text))):
            if fonts and name not in fonts:
                f.append((ERROR, f"{rel}: font '{name}' does not exist in the skin's Font.xml"))
        for path in sorted(set(re.findall(r"<texture[a-z]*[^>]*>([^<$]+)</texture", text))):
            if "." in path and "/" in path and path.encode() not in xbt_bytes and not (root / "media" / path).exists():
                f.append((WARN, f"{rel}: texture '{path}' not found in media/Textures.xbt"))
        # contract with the add-on that opens the dialog: window id and control ids must survive restyling
        c = contracts.get(Path(rel).name)
        if c:
            try:
                tree = ET.fromstring(text.encode())
                if str(tree.get("id")) != str(c.get("window")):
                    f.append((ERROR, f"{rel}: window id is {tree.get('id')}, the add-on expects {c.get('window')}"))
                ids = {el.get("id") for el in tree.iter("control") if el.get("id")}
                for need in c.get("controls", []):
                    if str(need) not in ids:
                        f.append((ERROR, f"{rel}: control id {need} is missing (the add-on code needs it)"))
            except ET.ParseError as e:
                f.append((ERROR, f"{rel}: {e}"))
    return f


CHECKS = {"addon_xml": check_addon_xml, "xml": check_xml, "python": check_python}


def run_checks(root, cfg, overlay_rels=()):
    findings = []
    names = ["addon_xml"] + [n for n in cfg.get("checks", []) if n != "addon_xml"]
    for n in names:
        if n == "skin":
            findings += check_skin_overlay(root, cfg, list(overlay_rels))
        elif n in CHECKS:
            findings += CHECKS[n](root, cfg)
        else:
            findings.append((ERROR, f"unknown check '{n}' in addons.yml"))
    return findings
