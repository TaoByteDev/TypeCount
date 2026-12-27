# TypeCount · daily typing count

[中文](README.md) · **English**

A tiny Windows tool that quietly counts how many keys you press today, then pops a small card at 22:00 telling you how the day went.

**It counts presses, never what you typed. No network, no upload, no account.**

---

## What it does

- Counts today's keypresses, backspaces, busiest hour, and which app you typed in most
- Every night at 22:00 it shows a card: today's total, comparison with yesterday, busiest window, 24-hour chart
- Lives in the notification area; right-click to pause / resume, check status, open the main window, or quit
- Closing the main window only hides it to the tray; counting continues
- Data stays on your machine, keeping the most recent 400 days

## What it does not do

- It does not record the characters you type, your passwords, the clipboard, or window titles
- No network access, no uploads, no telemetry, no auto-update, no ads
- No administrator rights, no services, no drivers, no system changes

## Install (three steps, no programming needed)

1. Open this repository's **Releases** page and download `TypeCount_Setup.exe`
2. Double-click it. Windows may show "Windows protected your PC" — that is because the installer **has no code-signing certificate**; click **More info** → **Run anyway** (details in [docs/INSTALL.en.md](docs/INSTALL.en.md))
3. Click **Next** through the wizard, and leave **Launch TypeCount now** ticked at the end

That is all — **no Python, no runtime, nothing else to install**.

Step-by-step guide: [docs/INSTALL.en.md](docs/INSTALL.en.md)

## Uninstall

**Settings → Apps → Installed apps → TypeCount → Uninstall**.

The uninstaller asks whether to delete your stats too. The default is **No** — keep them and a later reinstall continues from where you left off.

Full details: [docs/UNINSTALL.en.md](docs/UNINSTALL.en.md)

## Upgrade

Download the new installer and run it over the old one. **Your stats are not overwritten**, and you keep counting right away.

Compatibility notes: [docs/UPGRADE.en.md](docs/UPGRADE.en.md)

## Where your data lives

| Content | Location |
| --- | --- |
| Stats, settings, logs | `%LOCALAPPDATA%\TypeCount\` |
| Program files | `%LOCALAPPDATA%\Programs\TypeCount\` |

The two folders are separate: uninstalling never touches the data folder unless you explicitly ask for it.

To find `%LOCALAPPDATA%`: press `Win + R`, type `%LOCALAPPDATA%`, press Enter.

## Language

The interface ships in **Chinese and English**.

- By default it follows the Windows display language (Chinese Windows → Chinese, anything else → English)
- The small button in the top-right of the main window switches instantly and remembers your choice
- To force a language, set the environment variable `TYPECOUNT_LANG` to `zh` or `en`
- The installer picks its language the same way, following the system language

## FAQ

**Why is the number higher than my word count?**
This counts **keypresses**, not words. Typing one Chinese character usually takes 3–6 presses (pinyin plus candidate selection).

**If I hold a key down, does it count hundreds of times?**
No. Holding a key makes Windows repeat "key down" dozens of times a second, but since v1.5.1 only a real release-and-press counts, so one long hold is 1 press.

**Why is the Start menu or the IME missing from the app breakdown?**
Those are Windows shell windows, not "where you were typing", so their keys still count toward the total but no app name is recorded.

**Typing feels laggy. Is it this app?**
Usually not — it only waits for Windows to hand it each key. To check, open `%LOCALAPPDATA%\TypeCount\error.log`. Lines saying "钩子回调变慢" (hook callback slowed) or "钩子长时间收不到按键" (no keys received for a long time) mean another program's keyboard hook is dragging; TypeCount is simply queued behind it. Those lines exist so you have evidence to chase the real culprit.

**I cannot find the tray icon.**
Windows 11 may have tucked it into the "`^`" overflow on the taskbar. Drag it onto the taskbar to keep it visible.

**Does it keep counting while paused?**
No. Keys pressed while paused are not counted, and history is not cleared. Resume and it continues.

**Does it phone home?**
No. The packaged build contains no networking libraries, and every build checks this automatically.

**My antivirus flags it.**
Small unsigned tools get false positives. See the "Antivirus false positives" section of [docs/INSTALL.en.md](docs/INSTALL.en.md).

## Requirements

- Windows 10 / 11 (64-bit) — the installer refuses Windows 7 / 8.1
- About 40 MB of disk space
- No network, no Python, no administrator rights

## License

TypeCount is released under the **MIT License**; the full text is in [LICENSE](LICENSE).

> License history: MIT applies from v1.4.8. Released versions v1.4.7 and earlier remain GPL-3.0, and copies of those versions may still be used under GPL-3.0.

Third-party components (Python, Tcl/Tk, PyInstaller, Inno Setup, Pillow) keep their own licenses and trademarks — see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Third-party copyright notices are kept verbatim.

## For developers

Source, build and test docs:

- [docs/INSTALL.en.md](docs/INSTALL.en.md) · [docs/UNINSTALL.en.md](docs/UNINSTALL.en.md) · [docs/UPGRADE.en.md](docs/UPGRADE.en.md)
- [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) — acceptance checklist before a release
- [docs/RELEASE_NOTES_DRAFT.md](docs/RELEASE_NOTES_DRAFT.md) — release notes draft
- [docs/开发历程.md](docs/开发历程.md) — requirements, architecture and hard-won lessons (Chinese)

Build (needs Python 3.13 + Inno Setup 6 + PyInstaller):

```bat
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

Artifacts land in `dist-installer\` with a `.sha256` and `SHA256SUMS.txt`. By default 25 test suites run first and the build stops if any fails.

Tests relevant to i18n:

```bat
py -3.13 tests\i18n_test.py
```
