"""Build the player download and point the addon list at it.

    python tools/build_plugin.py ["What is new, one or two lines"]

Writes dist/LEWD_Addon_Manager.zip (plugin + one-click installer + readme) and updates the "plugin" entry of index.json
(version, url, sha256, news). Then, in this order: publish the GitHub release addon-manager-<version> with the files in
dist/, and only after that push index.json to main. Players are offered the update as soon as index.json is on main.
"""
import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/l4u6h1n6lun4t1c/lewd-addons"
RAW = "https://raw.githubusercontent.com/l4u6h1n6lun4t1c/lewd-addons/main"
README = """LEWD Addon Manager %s - plugin for Mod Organizer 2

1. Unpack this whole zip, ideally into your Mod Organizer folder (the one with ModOrganizer.exe, e.g. your GAMMA folder).
2. Close Mod Organizer.
3. Double-click "Install LEWD Addon Manager.bat".
4. Start Mod Organizer: Tools > LEWD Addons.

By hand instead: copy lewd_addon_manager.py into the "plugins" folder next to ModOrganizer.exe and restart MO2.
To remove it: delete plugins\\lewd_addon_manager.py. The mods you installed with it stay.

Source, help and all downloads: %s
Questions and bugs, on Discord:
  GAMMA server:   https://discord.com/channels/912320241713958912/1166966226367545414
  Anomaly server: https://discord.com/channels/456765861953536020/1167491027192516670
"""


def main():
    plugin = ROOT / "lewd_addon_manager.py"
    data = plugin.read_bytes().replace(b"\r\n", b"\n")
    version = re.search(rb'^__version__ = "([^"]+)"', data, re.M).group(1).decode()
    dist = ROOT / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    dist.mkdir()
    (dist / plugin.name).write_bytes(data)

    def crlf(b):  # cmd.exe and Notepad want Windows line ends
        return b.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")

    with zipfile.ZipFile(dist / "LEWD_Addon_Manager.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(plugin.name, data)
        for f in sorted((ROOT / "installer").iterdir()):
            z.writestr(f.name, crlf(f.read_bytes()))
        z.writestr("README.txt", crlf((README % (version, REPO)).encode()))

    index = ROOT / "index.json"
    m = json.loads(index.read_text("utf-8"))
    m["plugin"] = {"version": version, "sha256": hashlib.sha256(data).hexdigest(),
                   "url": "%s/releases/download/addon-manager-%s/%s" % (REPO, version, plugin.name)}
    if len(sys.argv) > 1:
        m["plugin"]["news"] = sys.argv[1]
    m["banner"] = {"url": RAW + "/art/banner.jpg",
                   "sha256": hashlib.sha256((ROOT / "art" / "banner.jpg").read_bytes()).hexdigest()}
    index.write_text(json.dumps(m, indent=1, ensure_ascii=False) + "\n", "utf-8")
    shutil.copy2(index, dist / "index.json")  # plugins up to 0.4.0 read the list from the latest release
    print("dist/ ready for release addon-manager-%s" % version)


if __name__ == "__main__":
    main()
