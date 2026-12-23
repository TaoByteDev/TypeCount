# Upgrading TypeCount

[中文](UPGRADE.md) · **English**

---

## 1. How to upgrade (the normal way)

1. Download the new `TypeCount_Setup.exe`
2. Run it and **install to the same location** (the default — do not change it)
3. Finish the wizard
4. Launch it

**You do not need to uninstall the old version first.** The installer detects the existing install and upgrades in place: it replaces program files, updates shortcuts, and updates the version shown in "Installed apps".

Before upgrading, right-click the tray icon → **Quit**. You can upgrade without quitting — the installer tries to close the running program — but quitting first is safer.

## 2. What happens to your data during an upgrade

**Stats are never overwritten or cleared.**

| Content | After the upgrade |
| --- | --- |
| `stats.json` (daily keys/backspaces/hourly/active time/apps) | Kept as is, keeps accumulating |
| `settings.json` (switches, whether the privacy notice was seen) | Kept as is |
| `settings.json.bak` (last parseable backup of settings) | Kept as is |
| `error.log` / `error.log.1` | Kept as is |
| Auto-start setting | Kept (the installer does not touch the Startup shortcut unless you tick it again) |
| Desktop shortcut | Stays as you last chose |

Program files and user data live in two separate folders:

- Program: `%LOCALAPPDATA%\Programs\TypeCount\`
- Data: `%LOCALAPPDATA%\TypeCount\`

An upgrade only touches the former. The latter is never packaged and never deleted by the installer.

## 3. Coming from older versions

### 3.1 The data format is backward compatible

The `stats.json` fields have not changed since v1.3; new versions read old files and old versions read new files without crashing. Reading applies schema cleanup: unknown fields are dropped, bad date keys are dropped, NaN / infinite seconds are rejected. **Your history is never deleted because of old data.**

### 3.2 `settings.json` only exists since v1.4.4

Upgrading from v1.4.3 or earlier, there is no `settings.json`, so one is created with defaults:

- "Record foreground app names" defaults to **on** (same as older versions, so your counting scope does not change)
- The privacy notice is shown again (it is the first run of a new version)

### 3.3 Upgrading from before v1.4.4 adds a one-time privacy notice

Since v1.4.4 the main window has a "record foreground app names" switch and a first-run privacy notice. Users upgrading from older versions see that notice once on the first launch.

### 3.4 Rolling back

You can install an older installer over the new one (from your `dist-installer.prev-*` folder or a copy you kept). On rollback:

- Program files are replaced with the older version
- **Data files are kept**; the older version reads the newer `stats.json` fine (fields unchanged)
- The older version ignores `settings.json`, which does not affect counting

Rollback does not corrupt data, but newer-only features (such as the pause/resume switch in the window) will not exist in the older version.

### 3.5 New in v1.5.0: Chinese / English interface

v1.5.0 adds a multilingual interface. Nothing to migrate:

- The interface follows the Windows display language by default
- The main window has a one-click switch in the top-right corner; the choice is stored as `language` in `settings.json`
- `settings.json` from older versions simply has no `language` key, which is read as `auto`
- To force a language, set `TYPECOUNT_LANG` to `zh` or `en`

## 4. If an upgrade fails

| Symptom | What to do |
| --- | --- |
| "Program is running, cannot replace files" | Quit from the tray, or end `TypeCount.exe` in Task Manager, then run the installer |
| Version number did not change | Check "Installed apps", or the About box from the tray; if unsure, reboot and check again |
| Installed but will not open | Uninstall and reinstall, see [docs/UNINSTALL.en.md](UNINSTALL.en.md) 3.3 |
| Data looks "gone" | Do not delete anything yet. Open `%LOCALAPPDATA%\TypeCount\` and check that `stats.json` exists with a sane size; if it does, the data is there — restart the program and look again |

## 5. Where to see the version

- Installer properties → Details → Product version
- The TypeCount entry in "Settings → Apps → Installed apps"
- The program's About dialog
- `SHA256SUMS.txt` next to the artifact

All three version strings are validated by the build script; a mismatch stops the build, so you never get "installed 1.4.5 but shows 1.4.6".

## 6. Jumping several versions

If several versions were skipped (for example v1.3.x straight to v1.5.0), the procedure is identical: install over the top.

There is no per-version migration script, because the `stats.json` format has never changed and a missing `settings.json` is created with defaults. Every release has been verified this way.

## 7. What an upgrade never does

- It does not check for updates online (there is no update service)
- It does not download installers by itself
- It does not upgrade silently in the background
- It does not upload your stats

You download and install new versions yourself.
