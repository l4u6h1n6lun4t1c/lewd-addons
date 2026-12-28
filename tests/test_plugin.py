"""Tests for the Addon Manager without Mod Organizer: core functions, plus the windows against a stand-in for MO2.

    QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests     (needs PyQt6)
"""
import hashlib
import http.server
import importlib
import io
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

mobase = types.ModuleType("mobase")
mobase.IPluginTool = type("IPluginTool", (), {"__init__": lambda self: None})
mobase.PluginSetting = lambda key, desc, default: (key, desc, default)
mobase.VersionInfo = lambda *a: a
mobase.ReleaseType = types.SimpleNamespace(FINAL=0)
mobase.ModState = types.SimpleNamespace(ACTIVE=2)
sys.modules["mobase"] = mobase

from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton  # noqa: E402

app = QApplication.instance() or QApplication([])
lam = importlib.import_module("lewd_addon_manager")
YES, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No


class FakeModList:
    def __init__(self, mods_dir):
        self.dir, self.on, self.prio = mods_dir, set(), {}

    def allMods(self):
        return sorted(d.name for d in self.dir.iterdir())

    def state(self, m):
        return 2 if m in self.on else 0

    def setActive(self, m, on):
        (self.on.add if on else self.on.discard)(m)

    def priority(self, m):
        return self.prio.get(m, 5)

    def setPriority(self, m, p):
        self.prio[m] = p


class FakeMO2:
    """The parts of IOrganizer the plugin uses."""

    def __init__(self, root):
        self.root = root
        for d in ("mods", "downloads", "game/bin"):
            (root / d).mkdir(parents=True)
        self.ml, self.cfg, self.store, self.started = FakeModList(root / "mods"), {}, {}, []

    def modList(self): return self.ml
    def modsPath(self): return str(self.root / "mods")
    def downloadsPath(self): return str(self.root / "downloads")
    def refresh(self, *_): pass
    def onUserInterfaceInitialized(self, cb): self.ui_cb = cb
    def onAboutToRun(self, cb): self.run_cb = cb
    def pluginSetting(self, _n, k): return self.cfg[k]
    def setPluginSetting(self, _n, k, v): self.cfg[k] = v
    def persistent(self, _n, k, d): return self.store.get(k, d)
    def setPersistent(self, _n, k, v): self.store[k] = v
    def startApplication(self, *a): self.started.append(a)

    def managedGame(self):
        p = str(self.root / "game")
        return types.SimpleNamespace(gameDirectory=lambda: types.SimpleNamespace(absolutePath=lambda: p))


def wait(cond, timeout=15):
    end = time.time() + timeout
    while not cond():
        app.processEvents()
        time.sleep(0.01)
        if time.time() > end:
            raise AssertionError("timed out")


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mo2 = FakeMO2(self.root)
        self.plugin = lam.LewdAddonManager()
        self.plugin.init(self.mo2)
        self.mo2.cfg = {k: d for k, _, d in self.plugin.settings()}
        self.asked, self.told, self.answer = [], [], YES
        lam._token.clear()
        lam._counts[:] = [time.time(), {}]  # no network
        lam._tester[0] = False
        for name, fn in (("question", lambda _p, _t, text, *a: (self.asked.append(text), self.answer)[1]),
                         ("information", lambda _p, _t, text, *a: self.told.append(text)),
                         ("warning", lambda _p, _t, text, *a: self.told.append(text))):
            p = mock.patch.object(QMessageBox, name, staticmethod(fn))
            p.start()
            self.addCleanup(p.stop)

    def manifest(self, **kw):
        m = {"schema": 1, "addons": []}
        m.update(kw)
        f = self.root / "index.json"
        f.write_text(json.dumps(m), "utf-8")
        self.mo2.cfg["manifest_url"] = f.as_uri()
        return m

    def mod(self, name, aid, version, active=True):
        d = self.root / "mods" / name
        d.mkdir()
        (d / "lewd_addon.json").write_text(json.dumps({"id": aid, "version": version}))
        self.mo2.ml.setActive(name, active)

    def release(self, version):
        """A fake exe release on disk -> url of its lewd-exes.json"""
        files = {"License.txt": b"licence", "bin/AnomalyDX11AVX.exe": b"exe " + version.encode(),
                 "db/mods/00_modded_exes_gamedata.db0": b"db " + version.encode()}
        d = self.root / ("rel-" + version)
        d.mkdir()
        with zipfile.ZipFile(d / "exes.zip", "w") as z:
            for n, b in files.items():
                z.writestr(n, b)
        (d / "lewd-exes.json").write_text(json.dumps(
            {"version": version, "zip": "exes.zip", "files": {n: sha(b) for n, b in files.items()}}))
        return (d / "lewd-exes.json").as_uri()


class Privacy(Base):
    def test_sign_in_is_never_read_unless_tester(self):
        self.manifest()
        with mock.patch.object(lam.subprocess, "run") as run, \
                mock.patch.dict(os.environ, {"GH_TOKEN": "secret"}):
            self.plugin._load_manifest()
            self.assertEqual(lam.github_token(), "")
            run.assert_not_called()

    def test_token_only_goes_to_the_staging_repo(self):
        lam._tester[0] = True
        seen = []

        def urlopen(req, timeout=None, context=None):
            seen.append(req.headers)
            raise OSError
        with mock.patch.dict(os.environ, {"GH_TOKEN": "secret"}), \
                mock.patch.object(lam.urllib.request, "urlopen", urlopen):
            with self.assertRaises(OSError):
                lam.open_url("https://github.com/l4u6h1n6lun4t1c/lewd-addons/releases/download/x/y.zip")
        self.assertNotIn("Authorization", seen[0])


class Updates(Base):
    def test_old_list_address_is_moved(self):
        self.mo2.cfg["manifest_url"] = lam.OLD_MANIFESTS[0]
        with mock.patch.object(lam, "fetch_manifest", return_value={"schema": 1, "addons": []}) as f:
            self.plugin._load_manifest()
        f.assert_called_once_with(lam.DEFAULT_MANIFEST, fresh=False)

    def plugin_update(self, data=b"new plugin", digest=None):
        new = self.root / "new.py"
        new.write_bytes(data)
        me = self.root / "lewd_addon_manager.py"
        me.write_text("old")
        p = mock.patch.object(lam, "__file__", str(me))
        p.start()
        self.addCleanup(p.stop)
        self.manifest(plugin={"version": "99.0", "url": new.as_uri(), "sha256": digest or sha(data), "news": "Shiny"})
        return me

    def test_plugin_update_is_offered_at_start(self):
        me = self.plugin_update()
        self.plugin._check_markers(True)
        wait(lambda: self.told)
        self.assertIn("Shiny", self.asked[0])
        self.assertEqual(me.read_bytes(), b"new plugin")

    def test_no_is_remembered_at_start_only(self):
        me = self.plugin_update()
        self.answer = NO
        m = self.plugin._load_manifest()
        self.plugin._offer_plugin_update(m, once=True)
        self.plugin._offer_plugin_update(m, once=True)
        self.assertEqual(len(self.asked), 1)
        self.plugin._offer_plugin_update(m)
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(me.read_text(), "old")

    def test_damaged_plugin_download_is_refused(self):
        me = self.plugin_update(digest="0" * 64)
        self.assertFalse(self.plugin._offer_plugin_update(self.plugin._load_manifest()))
        self.assertEqual(me.read_text(), "old")

    def test_mod_on_a_web_page(self):
        self.mod("Grabber", "grabber", "1.0")
        self.mod("Off", "off", "1.0", active=False)
        page = "https://www.moddb.com/x"
        m = self.manifest(addons=[{"id": i, "name": i, "version": v, "page": page}
                                  for i, v in (("grabber", "1.1"), ("off", "2.0"), ("missing", "1.0"))])
        inst = lam.scan_mods(self.root / "mods", m, self.plugin._active())
        self.assertEqual([a["id"] for a in lam.page_updates(m, inst)], ["grabber"])
        dlg = lam.AddonDialog(None, m, inst)
        self.assertEqual(dlg.tree.topLevelItem(0).childCount(), 1)
        self.assertEqual(dlg.picked(), [])
        with mock.patch.object(lam.QDesktopServices, "openUrl") as o:
            dlg._open_page(dlg.tree.topLevelItem(0).child(0), 0)
        self.assertEqual(o.call_args[0][0].toString(), page)

    def test_install_a_whole_mod(self):
        z = self.root / "mod.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("gamedata/configs/a.ltx", "x")
        a = {"id": "new.mod", "name": "New", "mod_name": "LEWD New", "version": "1.0", "url": z.as_uri(),
             "sha256": sha(z.read_bytes()), "size": 1}
        m = self.manifest(addons=[a])
        self.plugin._load_manifest()
        self.plugin._install(["new.mod"], m, {})
        wait(lambda: self.told)
        self.assertTrue((self.root / "mods/LEWD New/gamedata/configs/a.ltx").is_file())
        self.assertIn("LEWD New", self.mo2.ml.on)

    def test_banner(self):
        pic = (ROOT / "art/banner.jpg").read_bytes()
        f = self.root / "b.jpg"
        f.write_bytes(pic)
        pics = lambda: [w for w in shown[-1].findChildren(lam.QLabel) if not w.pixmap().isNull()]  # noqa: E731
        shown = []
        with mock.patch.object(lam.AddonDialog, "exec", lambda dlg: shown.append(dlg)):
            for digest, n in ((sha(pic), 1), ("0" * 64, 0)):  # a wrong or missing picture never stops the window
                self.manifest(banner={"url": f.as_uri(), "sha256": digest})
                self.plugin.display()
                self.assertEqual(len(pics()), n)
            self.manifest()
            self.plugin.display()
            self.assertEqual(len(pics()), 0)
        self.assertEqual(self.told, [])

    def test_refresh(self):
        other = dict(self.addon("1.0", "x"), id="other", name="Other", detect={"file": "gamedata/b.ltx"})
        self.manifest(addons=[self.addon("1.0", "a")])
        self.by_hand("LEWD Gun", "my own edit")  # "different version": never ticked in advance
        rows = []

        def fake_exec(dlg):
            it = dlg.tree.topLevelItem(0).child(0)
            rows.append(([k for k, _ in dlg._rows()], dlg.picked()))
            if len(rows) == 1:  # tick it, a new mod comes out, press Refresh
                it.setCheckState(0, lam.Qt.CheckState.Checked)
                self.manifest(addons=[self.addon("1.0", "a"), other])
            elif len(rows) == 2:  # the list can't be loaded: the old one stays
                (self.root / "index.json").write_text("nonsense")
            else:
                return 0
            next(b for b in dlg.findChildren(QPushButton) if b.text() == "Refresh").click()
            return dlg.result()

        with mock.patch.object(lam.AddonDialog, "exec", fake_exec):
            self.plugin.display()
        gun, new = ("gun", "1.0"), ("other", "1.0")
        self.assertEqual(rows, [([gun], []), ([gun, new], ["gun"]), ([gun, new], ["gun"])])
        self.assertIn("Could not load", str(self.told))
        self.assertEqual(self.asked, [])

    def test_refresh_address(self):
        good, asked = {"schema": 1, "addons": []}, []

        def urlopen(req, timeout=0, context=None):
            asked.append(req.full_url)
            if "api.github.com" in req.full_url and len(asked) > 1:
                raise OSError("rate limit")
            return io.BytesIO(json.dumps(good).encode())

        with mock.patch.object(lam.urllib.request, "urlopen", urlopen):
            self.assertEqual(lam.fetch_manifest(lam.DEFAULT_MANIFEST, fresh=True), good)
            self.assertEqual(lam.fetch_manifest(lam.DEFAULT_MANIFEST, fresh=True), good)
            self.assertEqual(lam.fetch_manifest(lam.DEFAULT_MANIFEST), good)
        self.assertEqual(asked, [lam.FRESH_MANIFEST, lam.FRESH_MANIFEST, lam.DEFAULT_MANIFEST, lam.DEFAULT_MANIFEST])

    def test_known_older_copy_by_hand(self):
        new = self.addon("2.0", "new")
        new["detect"]["known"] = {sha(b"old"): "1.0"}
        self.manifest(addons=[new])
        self.by_hand("LEWD Gun from ModDB", "old")
        shown = []
        with mock.patch.object(lam.AddonDialog, "exec", lambda dlg: shown.append(dlg)):
            self.mo2.ui_cb(None)  # MO2 starts: the player is told about it, ticked in advance
            wait(lambda: shown)
        self.assertEqual(shown[0].picked(), ["gun"])
        self.assertEqual(shown[0].tree.topLevelItem(0).child(0).text(2), "1.0")

    def test_new_mods_are_marked(self):
        day = lam.datetime.date
        for days, new in ((-1, True), (0, True), (13, True), (14, False)):  # -1: the player's clock is behind
            self.assertEqual(lam.is_new({"added": "2026-12-23"}, None,
                                        day(2026, 12, 23) + lam.datetime.timedelta(days)), new)
        self.assertFalse(lam.is_new({}, None))
        self.assertFalse(lam.is_new({"added": "soon"}, None))
        today = day.today().isoformat()
        entry = {"version": "1", "url": "x", "pack": "P"}
        m = {"addons": [dict(entry, id="old", name="Old"), dict(entry, id="new", name="A & B", added=today),
                        dict(entry, id="have", name="Have", added=today)]}
        dlg = lam.AddonDialog(None, m, {"have": {"mod": "H", "version": "1", "active": True}})
        rows = {aid: it for (aid, _), it in dlg._rows()}
        self.assertEqual({k: not it.icon(0).isNull() for k, it in rows.items()},
                         {"old": False, "new": True, "have": False})
        self.assertEqual(rows["new"].checkState(0), lam.Qt.CheckState.Unchecked)
        self.assertIn("A &amp; B", dlg.news.text())
        self.assertNotIn("Have", dlg.news.text())
        dlg.news.linkActivated.emit("new")
        self.assertIs(dlg.tree.currentItem(), rows["new"])
        self.assertTrue(lam.AddonDialog(None, {"addons": m["addons"][:1]}, {}).news.isHidden())

    def test_downloads(self):
        gun = dict(self.addon("1.0", "a"), moddb_downloads=12000)
        self.manifest(addons=[gun, dict(gun, id="gun.icons", moddb_downloads=0), dict(gun, id="new", moddb_downloads=0)])
        rels = [{"assets": [{"name": "gun-1.0.zip", "download_count": 300}, {"name": "index.json", "download_count": 9}]},
                {"assets": [{"name": "gun-0.9.zip", "download_count": 45}, {"name": "gun.icons-1.0.zip",
                                                                         "download_count": 7}]}]
        answers, shown = [io.BytesIO(json.dumps(rels).encode()), OSError("rate limit")], []
        real = lam.urllib.request.urlopen

        def urlopen(req, timeout=0, context=None):
            if req.full_url != lam.RELEASES:
                return real(req, timeout=timeout)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a

        with mock.patch.object(lam.urllib.request, "urlopen", urlopen), \
                mock.patch.object(lam.AddonDialog, "exec", lambda dlg: shown.append([
                    it.text(4) for _, it in dlg._rows()])):
            for _ in range(3):  # read, remembered, then too old but GitHub refuses
                if len(shown) != 1:
                    lam._counts[0] = 0
                self.plugin.display()
        self.assertEqual(shown, [["12,345", "7", ""]] * 3)
        self.assertEqual(answers, [])

    def test_links(self):
        shown = []
        with mock.patch.object(lam.AddonDialog, "exec", lambda dlg: shown.append(dlg)):
            for links, want in (([{"name": "A & B", "url": "https://x.y/1"}, {"name": "bad", "url": "file:///c:/x.exe"}],
                                 '<a href="https://x.y/1">A &amp; B</a>'), ([], None), ([{"name": "no url"}], None)):
                self.manifest(links=links)
                self.plugin.display()
                line = shown[-1].findChild(lam.QLabel, "links")
                self.assertEqual(line and line.text().split("&nbsp;", 1)[1], want)
                self.assertEqual(shown[-1].findChild(lam.QLabel, "version").text(), "Version " + lam.__version__)
                self.assertIn(lam.__version__, shown[-1].windowTitle())
        self.assertEqual(self.told, [])

    def addon(self, version, text):
        z = self.root / ("m-%s.zip" % version)
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("gamedata/a.ltx", text)
        return {"id": "gun", "name": "Gun", "mod_name": "LEWD Gun", "version": version, "url": z.as_uri(), "size": 1,
                "sha256": sha(z.read_bytes()), "detect": {"file": "gamedata/a.ltx", "sha256": sha(text.encode())}}

    def by_hand(self, name, text):
        d = self.root / "mods" / name / "gamedata"
        d.mkdir(parents=True)
        (d / "a.ltx").write_text(text)
        (d.parent / "meta.ini").write_text("[General]\nversion=83.0.7\n")
        self.mo2.ml.setActive(name, True)

    def test_mod_installed_by_hand(self):
        m = self.manifest(addons=[self.addon("2.0", "new")])
        scan = lambda: lam.scan_mods(self.root / "mods", m, self.plugin._active())["gun"]["version"]  # noqa: E731
        self.by_hand("LEWD Gun", "new")
        self.assertEqual(scan(), "2.0")
        (self.root / "mods/LEWD Gun/gamedata/a.ltx").write_text("old")
        self.assertEqual(scan(), "0")
        inst = lam.scan_mods(self.root / "mods", m, self.plugin._active())
        dlg = lam.AddonDialog(None, m, inst, preselect=["gun"])
        self.assertEqual(dlg.tree.topLevelItem(0).child(0).text(2), "different version")
        self.assertEqual(dlg.picked(), [])  # it can be the player's own edit

    def install_over(self, name, extra=()):
        self.by_hand(name, "old")
        self.mo2.ml.prio[name] = 42
        m = self.manifest(addons=[self.addon("2.0", "new"), *extra])
        self.plugin._load_manifest()
        self.plugin._install(["gun"], m, lam.scan_mods(self.root / "mods", m, self.plugin._active()))
        wait(lambda: self.told)
        self.assertEqual((self.root / "mods/LEWD Gun/gamedata/a.ltx").read_text(), "new")
        self.assertIn("LEWD Gun", self.mo2.ml.on)

    def test_copy_by_hand_is_kept(self):
        self.install_over("LEWD Gun")
        self.assertEqual((self.root / "mods/LEWD Gun (old copy)/gamedata/a.ltx").read_text(), "old")
        self.assertNotIn("LEWD Gun (old copy)", self.mo2.ml.on)

    def test_copy_under_another_name_is_unticked(self):
        self.install_over("My gun v1")
        self.assertNotIn("My gun v1", self.mo2.ml.on)
        self.assertEqual(self.mo2.ml.prio["LEWD Gun"], 42)

    def test_new_mod_unticks_the_one_it_replaces(self):
        self.by_hand("Old vector", "old")
        (self.root / "mods/Old vector/gamedata/a.ltx").rename(self.root / "mods/Old vector/gamedata/v.ltx")
        self.mo2.ml.prio["Old vector"] = 42
        m = self.manifest(addons=[dict(self.addon("2.0", "new"), replaces=["old.vector"]),
                                  {"id": "old.vector", "version": "1", "detect": {"file": "gamedata/v.ltx"}}])
        self.plugin._load_manifest()
        self.plugin._install(["gun"], m, lam.scan_mods(self.root / "mods", m, self.plugin._active()))
        wait(lambda: self.told)
        self.assertIn("will be unticked:\nOld vector", self.asked[-1])
        self.assertEqual(self.mo2.ml.on, {"LEWD Gun"})
        self.assertEqual(self.mo2.ml.prio["LEWD Gun"], 42)
        self.assertTrue((self.root / "mods/Old vector/gamedata/v.ltx").is_file())

    def test_two_copies_are_both_unticked(self):
        self.by_hand("Gun TEST", "older")
        self.mo2.ml.prio["Gun TEST"] = 50
        self.install_over("LEWD Gun")
        self.assertEqual(self.mo2.ml.on, {"LEWD Gun"})
        self.assertEqual(self.mo2.ml.prio["LEWD Gun"], 50)

    def test_mod_that_bundles_an_addon(self):
        self.by_hand("Gun pack", "old")
        for i in range(5):
            (self.root / ("mods/Gun pack/gamedata/%d.ltx" % i)).write_text("x")
        self.mo2.ml.prio["Gun pack"] = 50
        a = self.addon("2.0", "new")
        a["detect"] = dict(a["detect"], max_files=3)
        m = self.manifest(addons=[a])
        self.plugin._load_manifest()
        inst = lam.scan_mods(self.root / "mods", m, self.plugin._active())
        self.assertEqual(inst, {})
        self.plugin._install(["gun"], m, inst)
        wait(lambda: self.told)
        self.assertEqual(self.mo2.ml.on, {"LEWD Gun", "Gun pack"})
        self.assertGreaterEqual(self.mo2.ml.prio["LEWD Gun"], 50)

    def test_merged_folder_stays_ticked(self):
        self.install_over("All my guns", [{"id": "other", "version": "1", "detect": {"file": "gamedata/a.ltx"}}])
        self.assertIn("All my guns", self.mo2.ml.on)


class Exes(Base):
    EXE = "AnomalyDX11AVX.exe"

    def setUp(self):
        super().setUp()
        self.bin = self.root / "game/bin"
        (self.bin / self.EXE).write_bytes(b"stock")
        (self.bin / "OpenAL32.dll").write_bytes(b"dll")

    def install(self, version):
        self.manifest(exes={"url": self.release(version)})
        self.plugin._load_manifest()
        self.told.clear()
        self.plugin._check_exes(True)
        wait(lambda: self.told)

    def db(self):
        return (self.root / "mods" / lam.EXES_MOD / "db/mods/00_modded_exes_gamedata.db0").read_text()

    def run_game(self):
        return self.mo2.run_cb(str(self.bin / self.EXE), None, "-dbg")

    def test_help_explains_the_exes_only_when_offered(self):
        for cb, shown in ((None, False), (lambda: None, True)):
            self.told.clear()
            dlg = lam.AddonDialog(None, {"addons": []}, {}, exes_cb=cb)
            next(b for b in dlg.findChildren(lam.QDialogButtonBox)[0].buttons() if b.text() == "What is this?").click()
            self.assertEqual("bin_lewd" in self.told[0], shown)

    def test_nothing_is_offered_before_release(self):
        self.manifest()
        self.plugin._load_manifest()
        self.assertFalse(self.plugin._exes_available())
        with self.assertRaises(ValueError):
            self.plugin._fetch_best_exes()

    def test_install_start_rollback_and_switch(self):
        self.install("2026.11.27-lewd.1")
        lewd = self.root / "game/bin_lewd"
        self.assertEqual((lewd / self.EXE).read_text(), "exe 2026.11.27-lewd.1")
        self.assertTrue((lewd / "OpenAL32.dll").is_file() and (lewd / "License.txt").is_file())
        self.assertEqual((self.bin / self.EXE).read_text(), "stock")
        self.assertEqual(self.mo2.ml.prio[lam.EXES_MOD], 0)
        self.assertFalse(self.run_game())
        self.assertEqual(self.mo2.started, [(str(lewd / self.EXE), ["-dbg"], str(lewd))])

        self.install("2026.12.21-lewd.1")
        self.assertEqual(self.db(), "db 2026.12.21-lewd.1")
        self.assertEqual(lam.exes_rollback(self.root / "game", self.root / "mods"), "2026.11.27-lewd.1")
        self.assertEqual(self.db(), "db 2026.11.27-lewd.1")  # gamedata went back together with the exe

        self.mo2.ml.setActive(lam.EXES_MOD, False)  # gamedata off: the stock exe has to start
        self.assertTrue(self.run_game())

    def test_starts_that_cannot_use_the_lewd_exe(self):
        self.install("2026.12.21-lewd.1")
        self.told.clear()
        start = lambda p: self.mo2.run_cb(str(self.root / "game" / p), "", "")  # noqa: E731
        self.assertTrue(start("AnomalyLauncher.exe") and start("AnomalyLauncher.exe"))
        self.assertEqual(len(self.told), 1)  # explained once
        self.answer, asked = NO, len(self.asked)
        self.assertFalse(start("bin/AnomalyDX9.exe"))
        self.assertTrue(start("bin/AnomalyDX11AVX_mytest.exe"))  # other exes are never held up
        self.assertEqual(len(self.asked), asked + 1)
        self.mo2.ml.setActive(lam.EXES_MOD, False)
        self.assertTrue(start("bin/AnomalyDX9.exe"))

    def test_foreign_bin_lewd_is_not_started(self):
        (self.root / "game/bin_lewd").mkdir()
        (self.root / "game/bin_lewd" / self.EXE).write_bytes(b"own build")
        self.assertTrue(self.run_game())


class Certificates(unittest.TestCase):
    """A PC whose Windows has GitHub's intermediate certificate but not its root (reported by a player, 0.8.1)."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("openssl"):
            raise unittest.SkipTest("needs openssl")
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)

        def run(*a):
            subprocess.run(["openssl", *a], cwd=d, check=True, capture_output=True)
        (d / "ca.ext").write_text("basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign\n"
                                  "subjectKeyIdentifier=hash\n")
        (d / "leaf.ext").write_text("subjectAltName=DNS:localhost\nauthorityKeyIdentifier=keyid\n")
        for name, ext, signer in (("root", "ca", None), ("mid", "ca", "root"), ("leaf", "leaf", "mid")):
            run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", name + ".key", "-out", name + ".csr", "-subj",
                "/CN=" + ("localhost" if name == "leaf" else name))
            sign = ["-CA", signer + ".pem", "-CAkey", signer + ".key", "-CAcreateserial"] if signer else \
                ["-signkey", "root.key"]
            run("x509", "-req", "-in", name + ".csr", "-out", name + ".pem", "-days", "2", "-extfile", ext + ".ext", *sign)
        (d / "chain.pem").write_text((d / "leaf.pem").read_text() + (d / "mid.pem").read_text())
        cls.mid, cls.root = (d / "mid.pem").read_text(), (d / "root.pem").read_text()

        class Page(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *a):
                pass
        cls.server = http.server.ThreadingHTTPServer(("localhost", 0), Page)
        cls.server.handle_error = lambda *a: None
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(d / "chain.pem", d / "leaf.key")
        cls.server.socket = ctx.wrap_socket(cls.server.socket, server_side=True)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = "https://localhost:%d/" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def windows(self, *trusted):
        """ssl.create_default_context of MO2's Python 3.12 on a PC that trusts only these certificates."""
        def make():
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.load_verify_locations(cadata="".join(trusted))
            return ctx
        return mock.patch.object(ssl, "create_default_context", make)

    def test_the_reported_error(self):
        with self.windows(self.mid), mock.patch.object(lam, "GITHUB_ROOTS", self.mid), \
                mock.patch.object(lam, "_windows_fetch_roots") as fetch:
            with self.assertRaises(ConnectionError) as e:
                lam.open_url(self.url, 5)
        self.assertIn("unable to get issuer certificate", str(e.exception))
        self.assertIn("Microsoft Edge", str(e.exception))
        fetch.assert_called_once()

    def test_own_roots_fix_it(self):
        with self.windows(self.mid), mock.patch.object(lam, "GITHUB_ROOTS", self.root):
            self.assertEqual(lam.open_url(self.url, 5).read(), b"ok")

    def test_root_fetched_by_windows_fixes_it(self):
        trusted = [self.mid]

        def make():
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.load_verify_locations(cadata="".join(trusted))
            return ctx
        with mock.patch.object(ssl, "create_default_context", make), mock.patch.object(lam, "GITHUB_ROOTS", self.mid), \
                mock.patch.object(lam, "_windows_fetch_roots", lambda: trusted.append(self.root)):
            self.assertEqual(lam.open_url(self.url, 5).read(), b"ok")

    def test_check_is_not_switched_off(self):
        with self.windows(self.mid), mock.patch.object(lam, "_windows_fetch_roots"):
            self.assertRaises(ConnectionError, lam.open_url, self.url, 5)  # GitHub's real roots don't sign this server

    def test_roots_are_valid(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cadata=lam.GITHUB_ROOTS)
        self.assertEqual(ctx.cert_store_stats()["x509_ca"], 8)


class List(unittest.TestCase):
    def test_public_list(self):
        m = json.loads((ROOT / "index.json").read_text("utf-8"))
        self.assertEqual(m["schema"], 1)
        ids = [a["id"] for a in m["addons"]]
        self.assertEqual(len(ids), len(set(ids)))
        for a in m["addons"]:
            if a.get("url"):
                self.assertRegex(a.get("sha256", ""), "^[0-9a-f]{64}$", a["id"])
                self.assertTrue(a.get("mod_name"), a["id"])
            for i in [r["id"] for r in a.get("requires", [])] + a.get("replaces", []):
                self.assertIn(i, ids)
        self.assertEqual(m["banner"]["sha256"], sha((ROOT / "art/banner.jpg").read_bytes()), "run tools/build_plugin.py")
        data = (ROOT / "lewd_addon_manager.py").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(m["plugin"]["version"], lam.__version__)
        self.assertEqual(m["plugin"]["sha256"], sha(data), "run tools/build_plugin.py")


if __name__ == "__main__":
    unittest.main()
