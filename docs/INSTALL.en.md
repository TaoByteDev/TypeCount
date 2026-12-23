# Installing TypeCount (step by step)

[中文](INSTALL.md) · **English**

This page is for people who would rather not touch a command line at all. It is all mouse work and takes about two minutes.

---

## 1. Check your PC

- Windows 10 or Windows 11, 64-bit
- No Python needed
- No administrator rights needed (no UAC prompt)

## 2. Download the installer

1. Open this project's GitHub page
2. Click **Releases** on the right
3. Find the latest release and download `TypeCount_Setup.exe`
4. If the release also ships `SHA256SUMS.txt` or `TypeCount_Setup.exe.sha256` and you want to verify it, see section 6; otherwise just install

> Download only from this project's Releases page. Never use installers forwarded by others, file-hosting links, or files dropped in chat groups.

## 3. Double-click to install

### 3.1 If Windows shows "Windows protected your PC"

Do not worry about the blue box:

1. Click **More info** inside it
2. Click **Run anyway**, which appears at the bottom right

**Why does it appear?** Because the installer has no code-signing certificate yet (a certificate costs hundreds to thousands of yuan a year). Windows blocks every unsigned EXE once. It is not a virus warning — it says "I do not recognise this publisher".

### 3.2 If your antivirus flags it

See section 5 below, "Antivirus false positives".

### 3.3 The setup wizard

1. Click **Next** through the pages
2. The install folder defaults to `%LOCALAPPDATA%\Programs\TypeCount`; **leave it alone** (changing it makes the uninstall and data-location docs wrong)
3. The "Additional tasks" page has two optional items, both unticked by default:
   - **Create a desktop shortcut** — tick it if you want an icon on the desktop
   - **Start automatically at sign-in** — tick it if you want it counting in the tray right after you log in
4. Click **Install**
5. Leave **Launch TypeCount now** ticked and click **Finish**

## 4. After installation

### The first launch shows a privacy notice

The program explains what it records and what it does not. Click "Got it" to continue. This happens **once**.

If you would rather not record foreground app names (so it cannot tell which app you typed in):

- Untick the switch in the main window
- Collection stops immediately; app names already in history are not deleted

### What you will see

- A small blue icon near the clock (Windows 11 may hide it under "`^`")
- Double-click the tray icon → main window
- Right-click the tray icon → pause / resume / open the main window / quit

### Tonight at 22:00

A stats card appears. On the first day it only has that day's data.

## 5. Antivirus false positives

A small standalone tool without a code signature is a common false-positive target.

**If your antivirus blocks or deletes the file:**

1. Restore it from quarantine first — do not just delete it
2. Add the file to your antivirus **trust list / exclusions** (Windows Security calls it "Exclusions")
3. Add only `TypeCount.exe` and the installer itself; never whitelist a whole drive

**Why it happens:** TypeCount uses the Windows global keyboard hook to count presses. The technique itself trips heuristic rules (many keyloggers use the same API). The difference: the callback only compares a key against one "is this backspace" constant — it never reads characters, never writes them to disk, never touches the network. The source is public, and `tests/privacy_test.py` checks on every build that no key content ever reaches the log.

**If you are still unsure:** just uninstall. Uninstalling leaves no stats behind, or simply do not use it — nothing was ever uploaded.

## 6. Verify the installer was not tampered with (optional)

To confirm the downloaded file is intact, compare its SHA-256. Two ways:

**Option A (no command line):** if you have 7-Zip, right-click the installer → CRC SHA → SHA-256, then compare the result character by character with the value on the Releases page.

**Option B (PowerShell, copy and paste):**

1. In the folder that holds the installer, hold `Shift`, right-click an empty area → **Open PowerShell window here**
2. Paste the line below and press Enter (replace the file name with yours):

```powershell
Get-FileHash .\TypeCount_Setup.exe -Algorithm SHA256
```

3. Compare the `Hash` value with the SHA-256 in the release notes. **It must match exactly** — if one character differs, do not install.

## 7. If installation fails

| Symptom | What to do |
| --- | --- |
| Double-click does nothing | Right-click → Properties → look for **Unblock** at the bottom, tick it, try again |
| "This app can't run on your PC" | You may have a 32-bit or incomplete download; confirm 64-bit Windows 10/11 |
| Error midway, folder in use | Quit TypeCount from the tray, run the installer again; if it still fails, reboot once |
| Installed but will not open | See "Starting over after a broken install" in [docs/UNINSTALL.en.md](UNINSTALL.en.md) |
| Want to remove everything | See [docs/UNINSTALL.en.md](UNINSTALL.en.md) |

## 8. Changing your mind later

- No auto-start: right-click the tray icon and turn it off, or delete the TypeCount shortcut from the Startup folder
- Stop counting: tray → Pause; to stop entirely: tray → Quit
- Switch versions: see [docs/UPGRADE.en.md](UPGRADE.en.md)
- Uninstall: see [docs/UNINSTALL.en.md](UNINSTALL.en.md)

## 9. Language

The installer follows your Windows display language (Chinese system → Chinese wizard, anything else → English). The program does the same, and the main window has a one-click switch in the top-right corner. To force a language, set `TYPECOUNT_LANG` to `zh` or `en`.
