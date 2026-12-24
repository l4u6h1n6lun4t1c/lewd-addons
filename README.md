# LEWD Addon Manager

A small plugin for **Mod Organizer 2** that downloads the optional parts of LEWD mods for S.T.A.L.K.E.R. Anomaly and
G.A.M.M.A.

## What it is

LEWD mods stay small. The extras that not everybody wants are separate downloads:

- camos and weapon skins
- baked 3D scopes
- HD inventory icons
- LEWD ASS modules: scopes, bipods, lights, muzzle devices and more

The Addon Manager fetches the ones you pick from this page. Each one is installed as its own mod in MO2, right below
the mod it belongs to, and already ticked. You install the plugin **once**; every LEWD mod after that uses it, and it
updates itself.

## Questions, bugs, news

- Discord thread on the [GAMMA server](https://discord.com/channels/912320241713958912/1166966226367545414)
- Discord thread on the [Anomaly server](https://discord.com/channels/456765861953536020/1167491027192516670)

## Install (one time)

1. Download **LEWD_Addon_Manager.zip** from the [latest release](../../releases/latest).
2. Unpack it, ideally inside your Mod Organizer folder (the one with `ModOrganizer.exe`, e.g. your GAMMA folder).
3. Close Mod Organizer and double-click **Install LEWD Addon Manager.bat**.
   If the zip is somewhere else, it asks you to pick the Mod Organizer folder.
4. Start Mod Organizer. Done.

By hand instead: put `lewd_addon_manager.py` into the `plugins` folder next to `ModOrganizer.exe` and restart MO2.

## How you use it

- **In a LEWD mod's installer**, options marked DOWNLOAD are fetched right after the installer finishes.
- **Tools > LEWD Addons** shows everything: what you have, what is new, what you can add.
  **Refresh** looks online again.
- **When MO2 starts**, it tells you when something you have got a newer version, or when the plugin itself did. Say no
  and it stays quiet about that version.
- **Mods published on ModDB**: it tells you about a new version and a double-click opens the page.

Every download is checked (SHA-256) before it is installed. Each addon zip in the releases is also a normal mod
archive, so you can install it by hand like any mod, below the mod it belongs to.

Settings: MO2 > Settings > Plugins > LEWD Addon Manager (update notices, HD icons, offer installer picks).

## LEWD Modded Exes

The LEWD Modded Exes are an optional replacement for the game's exe: the Modded Exes by themrdemonized plus engine changes
that some LEWD mods use ([lewd-modded-exe](https://github.com/l4u6h1n6lun4t1c/lewd-modded-exe)). You only need them if a
mod says so. The Addon Manager can install and update them; its button appears once a build is released to everybody.

- Open **Tools > LEWD Addons > LEWD Modded Exes...** to install, update, switch back to the stock exes or roll back.
  MO2 also asks once on start, and again whenever a new build is out.
- The exes go into a separate `bin_lewd` folder next to `bin`. Your `bin` folder is never changed, so GAMMA updates
  can't break it and the stock exes stay as a fallback.
- Their gamedata is the mod **Modded Exes - LEWD**, at the lowest priority. Exe and gamedata must be from the same build,
  so updating, rolling back and switching to the stock exes always moves both. If you untick the mod, the stock exe starts.
- Start the game from MO2 with the usual "Anomaly (DX11-AVX)" or "Anomaly (DX11)" entry: the plugin starts the same exe from
  `bin_lewd`. The Anomaly launcher and DirectX 8, 9 and 10 still start your own exe.
- In MO2 profiles where the mod **Modded Exes - LEWD** is not ticked, your own exe starts.
- After the first install, clear the shader cache once in the Anomaly launcher.
- A LEWD mod that needs the LEWD exes can ask for them like an addon: its installer drops the marker
  `lewd_addons/want/lewd.exes`.

## Test builds (staging)

Test versions go to the **private** repo [lewd-staging](https://github.com/l4u6h1n6lun4t1c/lewd-staging) first, so
only testers see them:

- Exes: release `exes-<version>`, made by the LEWD build workflow. Publish with **LEWD promote** in lewd-modded-exe.
- Addons and mods: a release whose tag starts with `addons-`, holding a test `index.json` (its `url`s point at the
  zips in that same staging release). Publish by uploading the tested files to a lewd-addons release.

A tester's PC needs a GitHub sign-in (`gh auth login`, or a `GH_TOKEN`) for an account the author added to
lewd-staging, and the plugin setting `test_builds` switched on. The plugin then also offers test builds that are newer
than the public ones, marked TEST BUILD. With the setting off (the default) the plugin never looks at your GitHub sign-in.

## Remove it

Delete `plugins\lewd_addon_manager.py` in your Mod Organizer folder. Addons you installed stay as normal mods.

## For mod authors

The addon list is [`index.json`](index.json) on the `main` branch: a change there reaches players at their next MO2
start. Each LEWD mod carries `lewd_addon.json` (`id`, `version`) at its
root; installer options that need a download drop an empty marker `lewd_addons/want/<addon id>`.

An entry with a `url` and `sha256` is installed by the plugin (addon or whole mod, with or without a FOMOD). An entry with
only a `page` tells players who have the mod about a newer `version` and opens that page. `"exes": {"url": ...}` at the
top level releases the LEWD Modded Exes to everybody.

`"replaces": ["old.mod"]` in an entry unticks older mods when the new one is installed and gives the new one their place
in the load order. The old mod needs its own entry with a `detect` file. Nothing is deleted. Give `detect` the `sha256` of
that file in the newest version, so copies installed by hand from ModDB are recognised as current or as a
different version. A different version is offered but never ticked in advance, because it can be the player's own edit.
`"max_files"` in `detect` keeps a bigger mod that only bundles the addon's files from being taken for the addon.

`"added": "YYYY-MM-DD"` marks an entry as NEW in the window for two weeks, for players who do not have it yet. Set it once,
when the mod joins the list.

The picture at the top of the window is `art/banner.jpg` (1640x320). To change it, replace the file, run
`python tools/build_plugin.py` and push both files to `main`. Players see it at their next look, without a plugin update.

### Release a new plugin version

1. Raise `__version__` in `lewd_addon_manager.py`, run `python tools/build_plugin.py "What is new"` and the tests
   (`python -m unittest discover -s tests`, needs PyQt6).
2. Publish the files in `dist/` as release `addon-manager-<version>`, marked as latest. Releases that hold mods or addons
   must not be marked as latest, or the download link above breaks.
   Name mod files `<id>-<version>.zip`: the download counter adds up every version of an id. ModDB downloads are typed in
   by hand as `"moddb_downloads"` in the addon's entry.
3. Then push `index.json` to `main`. Everybody with the plugin is offered the update.
