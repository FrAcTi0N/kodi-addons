"""Generates the Kodi repository index: addons.xml, addons.xml.md5, the repository add-on zip, index.html."""
import hashlib
from html import escape
from pathlib import Path

from lib import addon_xml_fragment, build_zip


def repository_addon_xml(repo):
    base = repo["base_url"].rstrip("/")
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<addon id="{repo['id']}" name="{escape(repo['name'])}" version="{repo['version']}" provider-name="{escape(repo.get('provider', 'FrAcTi0N'))}">
  <extension point="xbmc.addon.repository" name="{escape(repo['name'])}">
    <dir>
      <info compressed="false">{base}/addons.xml</info>
      <checksum>{base}/addons.xml.md5</checksum>
      <datadir zip="true">{base}/zips/</datadir>
    </dir>
  </extension>
  <extension point="xbmc.addon.metadata">
    <summary>{escape(repo['name'])}</summary>
    <description>Personal add-on repository. Builds are generated automatically from upstream sources plus local changes.</description>
    <platform>all</platform>
  </extension>
</addon>
""".encode("utf-8")


def generate(site, repo, entries):
    """entries: [{'id', 'version', 'fragment'}] for every add-on that should appear in the index."""
    site = Path(site)
    site.mkdir(parents=True, exist_ok=True)

    repo_xml = repository_addon_xml(repo)
    repo_zip = site / "zips" / repo["id"] / f"{repo['id']}-{repo['version']}.zip"
    build_zip({"addon.xml": repo_xml}, repo["id"], repo_zip)
    # same file at a stable-looking top-level URL, for "Install from zip file"
    (site / f"{repo['id']}-{repo['version']}.zip").write_bytes(repo_zip.read_bytes())

    fragments = [addon_xml_fragment(repo_xml)] + [e["fragment"] for e in sorted(entries, key=lambda e: e["id"])]
    body = "\n".join(fragments)
    addons_xml = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<addons>\n{body}\n</addons>\n'.encode("utf-8")
    (site / "addons.xml").write_bytes(addons_xml)
    (site / "addons.xml.md5").write_text(hashlib.md5(addons_xml).hexdigest(), encoding="ascii")

    base = repo["base_url"].rstrip("/")
    rows = "".join(f"<li><code>{escape(e['id'])}</code> {escape(e['version'])}</li>" for e in sorted(entries, key=lambda e: e["id"]))
    (site / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><title>" + escape(repo["name"]) + "</title>"
        f"<h1>{escape(repo['name'])}</h1>"
        f"<p>Install: Kodi → Add-ons → Install from zip file → <a href=\"{base}/{repo['id']}-{repo['version']}.zip\">"
        f"{repo['id']}-{repo['version']}.zip</a></p><ul>{rows}</ul>\n",
        encoding="utf-8")
    return addons_xml
