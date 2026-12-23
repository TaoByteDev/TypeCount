# Uninstalling TypeCount

[中文](UNINSTALL.md) · **English**

---

## 1. Standard uninstall (recommended)

1. Quit the program first: right-click the tray icon → **Quit**
   (You can uninstall without quitting — the installer tries to stop the background process — but quitting first is safer)
2. Open **Settings → Apps → Installed apps**
3. Find **TypeCount**, click the three dots on the right → **Uninstall**
4. The uninstaller asks one question:

   > Also delete TypeCount's stats?
   > Stats folder: `C:\Users\<your name>\AppData\Local\TypeCount`
   > Yes deletes the stats; No keeps them (the default, so a later reinstall can pick up where you left off).

5. **Click No to keep your history**, or Yes to wipe everything
6. Wait for the progress bar, then click **Finish**

You can also run `unins000.exe` directly from the install folder:

```
%LOCALAPPDATA%\Programs\TypeCount\unins000.exe
```

(Paste that line into the File Explorer address bar to open the folder.)

## 2. What gets deleted and what stays

### Choosing No (default, keep data)

Deleted:

- Program folder `%LOCALAPPDATA%\Programs\TypeCount\` (including `TypeCount.exe`, runtime files, the uninstaller)
- The TypeCount folder in the Start menu (both "TypeCount" and "Uninstall TypeCount" shortcuts)
- The desktop shortcut (if you created one)
- The auto-start entry (if you enabled it)
- The entry in Windows "Installed apps"

Kept:

- **Stats** `%LOCALAPPDATA%\TypeCount\stats.json` — daily keypresses, backspaces, hourly spread, active time, app spread
- **Settings** `%LOCALAPPDATA%\TypeCount\settings.json` and its `.bak`
- **Logs** `%LOCALAPPDATA%\TypeCount\error.log` (and the rolled `error.log.1`)
- **Process record** `%LOCALAPPDATA%\TypeCount\daemon.pid`
- **Single-instance lock** `%LOCALAPPDATA%\TypeCount\instance.lock`

Result: reinstall later and history continues — the curve is unbroken.

### Choosing Yes (delete data too)

Both lists above are removed, including the whole `%LOCALAPPDATA%\TypeCount\` folder.

**This cannot be undone.** There is no cloud backup and no Recycle Bin copy (the program deletes the files themselves).

### What the uninstaller **never** touches

- Your other files and other software
- System settings, system registry keys, power plans
- A data folder you redirected with the `TYPECOUNT_DIR` environment variable (see below)

## 3. Special cases

### 3.1 You redirected the data folder (`TYPECOUNT_DIR`)

If you pointed the data folder elsewhere with that environment variable, the uninstaller only checks the default `%LOCALAPPDATA%\TypeCount` and will **not** delete your custom folder.

Clean it up yourself: find that folder and delete it.

### 3.2 Silent uninstall (for mass deployment)

```bat
unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

Silent mode **keeps data by default**. To delete it as well you must pass the switch explicitly:

```bat
unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DELETEDATA=1
```

### 3.3 Starting over after a broken install

If the program will not open or the install folder is incomplete:

1. Go to `%LOCALAPPDATA%\Programs\TypeCount\` and run `unins000.exe` if it exists
2. If even `unins000.exe` is gone, delete that whole folder
3. **Do not** touch `%LOCALAPPDATA%\TypeCount\` (that is your data) unless you want it gone too
4. Download and install again

### 3.4 Wiping everything after uninstalling

Check these three places in order and delete whatever exists:

1. `%LOCALAPPDATA%\Programs\TypeCount\` (program folder, usually already removed)
2. `%LOCALAPPDATA%\TypeCount\` (data folder, removed if you chose Yes)
3. Start menu → Programs → any leftover TypeCount folder

## 4. Where your data went

| Your choice | Fate of the data |
| --- | --- |
| No | Stays in `%LOCALAPPDATA%\TypeCount\`, keeps accumulating after reinstall |
| Yes | Deleted with the uninstall, unrecoverable |
| Silent, without `/DELETEDATA=1` | Same as No — data kept |

## 5. FAQ

**The uninstaller says files are in use.**
Quit from the tray, or end `TypeCount.exe` in Task Manager, then uninstall again.

**TypeCount still shows in "Installed apps".**
Refresh the list; if it is still there after a reboot, the uninstall did not finish — run `unins000.exe` again.

**I wanted to delete the data but already clicked No.**
Delete the whole `%LOCALAPPDATA%\TypeCount` folder by hand.

**Does uninstalling affect my own screenshots or notes about the stats?**
No. The program only removes things in its own folders.
