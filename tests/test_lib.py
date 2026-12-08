import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import checks  # noqa: E402
import genrepo  # noqa: E402
import lib  # noqa: E402
import sync  # noqa: E402

ADDON = b'''\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<addon id="x.y" name="X" version="1.2.3" provider-name="p">
  <requires><import addon="xbmc.python" version="3.0.0"/></requires>
</addon>
'''


class AddonXml(unittest.TestCase):
    def test_version_roundtrip_touches_only_the_addon_tag(self):
        self.assertEqual(lib.addon_version(ADDON), "1.2.3")
        out = lib.set_addon_version(ADDON, "1.2.3.7")
        self.assertEqual(lib.addon_version(out), "1.2.3.7")
        self.assertIn(b'<import addon="xbmc.python" version="3.0.0"/>', out)   # untouched
        self.assertTrue(out.startswith(b"\xef\xbb\xbf"))                        # BOM kept in the zip

    def test_fragment_has_no_bom_or_declaration(self):
        frag = lib.addon_xml_fragment(ADDON)
        self.assertTrue(frag.startswith("<addon "))


class Merge(unittest.TestCase):
    def test_cases(self):
        base = {"a": b"1\n2\n3\n", "b": b"x\n", "c": b"keep\n", "gone": b"g\n"}
        mine = {"a": b"1\n2\n3\nmine\n", "b": b"x\n", "c": b"keep\n", "gone": b"g\n", "new": b"n\n"}
        theirs = {"a": b"top\n1\n2\n3\n", "b": b"y\n", "c": b"keep\n"}      # upstream deleted 'gone'
        r = lib.merge_trees(base, mine, theirs)
        self.assertEqual(r.merged["a"], b"top\n1\n2\n3\nmine\n")             # both changed, no overlap
        self.assertEqual(r.merged["b"], b"y\n")                              # only upstream
        self.assertNotIn("gone", r.merged)                                   # upstream deletion applied
        self.assertEqual(r.merged["new"], b"n\n")                            # only mine
        self.assertFalse(r.conflicts)

    def test_conflict_is_reported_not_guessed(self):
        base, mine, theirs = {"f": b"a\n"}, {"f": b"mine\n"}, {"f": b"theirs\n"}
        r = lib.merge_trees(base, mine, theirs)
        self.assertIn("f", r.conflicts)
        self.assertIn(b"<<<<<<<", r.conflicts["f"])
        self.assertNotIn("f", r.merged)

    def test_modify_delete_conflicts(self):
        r = lib.merge_trees({"f": b"a\n"}, {"f": b"b\n"}, {})
        self.assertIn("f", r.conflicts)

    def test_addon_xml_version_alone_never_conflicts(self):
        def xml(v, extra=b""):
            return b'<addon id="x" version="%s">\n<a/>\n%s</addon>\n' % (v, extra)
        base, mine, theirs = {"addon.xml": xml(b"1.0")}, {"addon.xml": xml(b"1.0.5")}, {"addon.xml": xml(b"2.0")}
        r = lib.merge_trees(base, mine, theirs)
        self.assertFalse(r.conflicts)
        self.assertEqual(lib.addon_version(r.merged["addon.xml"]), "2.0")


class Zip(unittest.TestCase):
    def test_zip_is_deterministic_and_rooted_at_addon_id(self):
        with tempfile.TemporaryDirectory() as td:
            files = {"addon.xml": ADDON, "main.py": b"print(1)\n"}
            a = lib.build_zip(files, "x.y", Path(td) / "a.zip")
            b = lib.build_zip(files, "x.y", Path(td) / "b.zip")
            self.assertEqual(a.read_bytes(), b.read_bytes())
            self.assertEqual(sorted(zipfile.ZipFile(a).namelist()), ["x.y/addon.xml", "x.y/main.py"])

    def test_dir_zip_rewrites_version_and_skips_vcs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "src"
            lib.write_tree(root, {"addon.xml": ADDON, ".git/config": b"x", "a/b.py": b"1", ".github/w.yml": b"y"})
            z = lib.build_zip_from_dir(root, "x.y", Path(td) / "o.zip", "1.2.3.9")
            names = zipfile.ZipFile(z).namelist()
            self.assertEqual(sorted(names), ["x.y/a/b.py", "x.y/addon.xml"])
            self.assertEqual(lib.addon_version(zipfile.ZipFile(z).read("x.y/addon.xml")), "1.2.3.9")


class Versions(unittest.TestCase):
    def test_rev_counter(self):
        st = {"upstream_version": "2.4.3", "rev": 2, "content_hash": "h"}
        self.assertEqual(sync.next_rev(st, "2.4.3", "h"), 2)      # same content -> same version
        self.assertEqual(sync.next_rev(st, "2.4.3", "other"), 3)  # your change on the same upstream version
        self.assertEqual(sync.next_rev(st, "2.4.4", "other"), 1)  # new upstream version restarts
        self.assertEqual(sync.next_rev({}, "1.0", "h"), 1)
        self.assertEqual(sync.next_rev({"upstream_version": "1.1.8", "rev": 11}, "1.1.8", "h"), 12)


class PushMerge(unittest.TestCase):
    def test_applies_changes_commits_and_pushes(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            def git(*a, cwd=td):
                return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True,
                                      capture_output=True, text=True).stdout
            git("init", "-q", "--bare", "-b", "main", "origin.git")
            git("clone", "-q", str(td / "origin.git"), "w")
            w = td / "w"
            (w / "keep.py").write_text("1\n"); (w / "old.py").write_text("x\n"); (w / "README.md").write_text("mine only\n")
            git("add", "-A", cwd=w); git("commit", "-qm", "init", cwd=w); git("push", "-q", "origin", "HEAD:main", cwd=w)
            before = {"keep.py": b"1\n", "old.py": b"x\n"}
            after = {"keep.py": b"2\n", "new.py": b"n\n"}
            self.assertEqual(sync.push_merge_to_repo(w, before, after, "r", "main", [], "", "merge"), "")
            git("clone", "-q", str(td / "origin.git"), "check")
            self.assertEqual(sorted(p.name for p in (td / "check").iterdir() if p.name != ".git"),
                             ["README.md", "keep.py", "new.py"])            # old.py removed, README kept
            self.assertEqual((td / "check" / "keep.py").read_text(), "2\n")
            # nothing to change -> no commit, no error
            self.assertEqual(sync.push_merge_to_repo(w, after, after, "r", "main", [], "", "again"), "")


class Repo(unittest.TestCase):
    def test_addons_xml_md5_and_repo_zip(self):
        repo = {"id": "repository.t", "name": "T", "version": "1.0.0", "base_url": "https://h.example/kodi"}
        entries = [{"id": "x.y", "version": "1.2.3.1", "fragment": lib.addon_xml_fragment(ADDON)}]
        with tempfile.TemporaryDirectory() as td:
            data = genrepo.generate(td, repo, entries)
            self.assertEqual((Path(td) / "addons.xml.md5").read_text(), __import__("hashlib").md5(data).hexdigest())
            import xml.etree.ElementTree as ET
            root = ET.fromstring(data)
            self.assertEqual([a.get("id") for a in root.findall("addon")], ["repository.t", "x.y"])
            self.assertIn(b"https://h.example/kodi/zips/", (Path(td) / "zips/repository.t/repository.t-1.0.0.zip").read_bytes()
                          if False else zipfile.ZipFile(Path(td) / "zips/repository.t/repository.t-1.0.0.zip").read("repository.t/addon.xml"))


class SkinOverlayCheck(unittest.TestCase):
    def _skin(self, td, overlay_xml):
        root = Path(td)
        lib.write_tree(root, {
            "1080i/Includes_Colors.xml": b'<includes><variable name="Color_Ok"><value>FFFFFFFF</value></variable></includes>',
            "1080i/Includes_Defs.xml": b'<includes><include name="Def_Ok"><definition/></include></includes>',
            "1080i/Font.xml": b"<fonts><fontset><font><name>Small</name></font></fontset></fonts>",
            "1080i/overlay.xml": overlay_xml,
        })
        return root

    def test_missing_symbols_are_errors(self):
        xml = (b'<window id="3301"><controls><control type="button" id="1"><font>Nope</font>'
               b'<textcolor>$VAR[Color_Missing]</textcolor><include content="Def_Gone"/></control></controls></window>')
        with tempfile.TemporaryDirectory() as td:
            root = self._skin(td, xml)
            cfg = {"id": "s", "checks": ["skin"], "overlay_contracts": {}}
            out = checks.check_skin_overlay(root, cfg, ["1080i/overlay.xml"])
            text = " ".join(t for _, t in out)
            self.assertIn("Color_Missing", text)
            self.assertIn("font 'Nope'", text)
            self.assertIn("Def_Gone", text)

    def test_contract_window_and_control_ids(self):
        xml = b'<window id="9999"><controls><control type="button" id="2"/></controls></window>'
        with tempfile.TemporaryDirectory() as td:
            root = self._skin(td, xml)
            cfg = {"id": "s", "overlay_contracts": {"overlay.xml": {"window": 3301, "controls": [1]}}}
            out = checks.check_skin_overlay(root, cfg, ["1080i/overlay.xml"])
            text = " ".join(t for _, t in out)
            self.assertIn("window id is 9999", text)
            self.assertIn("control id 1 is missing", text)

    def test_listed_file_missing_in_skin_is_an_error_not_a_crash(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._skin(td, b'<window id="3301"/>')
            out = checks.check_skin_overlay(root, {"id": "s"}, ["1080i/not-committed.xml"])
            self.assertEqual(out[0][0], checks.ERROR)
            self.assertIn("does not exist", out[0][1])

    def test_valid_overlay_passes(self):
        xml = (b'<window id="3301"><controls><control type="button" id="1"><font>Small</font>'
               b'<textcolor>$VAR[Color_Ok]</textcolor><include content="Def_Ok"/></control></controls></window>')
        with tempfile.TemporaryDirectory() as td:
            root = self._skin(td, xml)
            cfg = {"id": "s", "overlay_contracts": {"overlay.xml": {"window": 3301, "controls": [1]}}}
            self.assertEqual(checks.check_skin_overlay(root, cfg, ["1080i/overlay.xml"]), [])


if __name__ == "__main__":
    unittest.main()
