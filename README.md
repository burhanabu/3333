# MY DESK – offline Windows 11 Spreadsheet + Smart PC Cleaner

Python 3.11 · PySide6 · SQLite · openpyxl · cryptography · send2trash. No internet, no cloud, no USB.
Light on resources (scans run in a background thread, no animations) – fine for an i3 4th gen / 16 GB / SSD.

## GitHub se EXE banane ka tareeqa (Roman Urdu)
1. github.com par naya **repository** banayein (Private bhi theek hai).
2. Is zip ko **extract** karein. Folder ke **andar ki cheezein** (`main.py`, `mydesk`, `.github`, ... ) repository mein upload karein.
   Zaroori: `.github` folder bhi upload ho (hidden folder hai). GitHub Desktop ya `git push` use karna sab se aasan hai:
   ```
   git init
   git add .
   git commit -m "MY DESK"
   git branch -M main
   git remote add origin https://github.com/AAPKA-NAAM/mydesk.git
   git push -u origin main
   ```
3. GitHub par repository kholein -> **Actions** tab -> "Build MY DESK" khud chal jayega (ya **Run workflow** dabayein).
4. 5-10 minute baad run khatam hone par neeche **Artifacts** mein:
   * **MYDESK-Setup** -> `MYDESK-Setup.exe` (normal installer + uninstaller)  <- ye install karein
   * **MYDESK-portable** -> `MYDESK-portable.zip` (install ke baghair, folder se `MYDESK.exe` chalayein)
5. Release banana ho to tag push karein: `git tag v1.0.0` then `git push --tags` – files Releases mein aa jati hain.
6. Agar Actions fail ho to run kholein, laal step ka error mujhe bhejein.
Windows SmartScreen / antivirus "unknown publisher" keh sakta hai (EXE signed nahi hai). Ye PyInstaller ke saath aam hai.

## Folder structure
```
MyDesk/
├─ main.py                      entry point (PIN -> app)
├─ requirements.txt             runtime packages
├─ requirements-build.txt       pyinstaller, Pillow
├─ build_exe.bat  run_dev.bat   local build / run
├─ .github/workflows/build.yml  GitHub Actions: tests -> EXE -> installer -> artifacts
├─ installer/mydesk.iss         Inno Setup installer + normal uninstaller
├─ assets/mydesk.ico            app icon (tools/make_icon.py can make another)
├─ sample/                      "Rashan Data.xlsx", "Customer Data.xlsx" (3 sheets each)
├─ tools/                       make_icon.py, make_sample.py
├─ tests/                       19 tests: storage, encryption, sorting, cleaner safety rules
└─ mydesk/
   ├─ app.py            main window (Spreadsheet | Manage Files | PC Cleaner | Settings)
   ├─ ui_spreadsheet.py sidebar of workbooks + sheets, grid, menus
   ├─ ui_manage.py      Manage Files page
   ├─ ui_cleaner.py     PC Cleaner screens
   ├─ ui_settings.py    Settings (PIN, options, uninstall)
   ├─ ui_pin.py         PIN dialog
   ├─ sheetmodel.py  cells.py   grid model, CSV, search, sort
   ├─ store.py          encrypted SQLite storage
   ├─ security.py       DPAPI key, Fernet encryption, PIN hash
   ├─ cleaner.py        scanning + cleaning engine + SafetyGuard (no Qt)
   ├─ winutils.py       Recycle Bin, browser close, Windows Settings links
   └─ settings.py  paths.py
```

## Run from source (Windows 11)
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python main.py
```
Local EXE: `pip install -r requirements-build.txt` then `build_exe.bat` -> `dist\MYDESK\MYDESK.exe`.
(Folder build, not `--onefile`: faster start, fewer antivirus false alarms.)

## What you get
**Spreadsheet** – multiple workbooks ("workspaces"), each with many sheets; sidebar tree; add/rename/duplicate/delete
workbooks and sheets; edit cells; add/delete rows and columns; copy/paste with Excel; bold/italic/underline, colours,
alignment; **search, filter and sort**; open .xlsx (copied into encrypted storage; the original is untouched), export .xlsx;
import CSV into a new sheet, export a sheet to CSV; Save As. No recent files, no auto-reopen.
**Manage Files** – every workbook and sheet stored by MY DESK; tick, select all, see counts, delete selected or everything
with confirmations. (This is the ONLY place workbooks can be deleted.)
**PC Cleaner** – Quick Clean, Full Clean, Complete PC Wipe (see below). **Settings** – change PIN, Recycle-Bin option,
minimum age for temp files, uninstall.

## PC Cleaner: you decide
1. Choose **Quick Clean** or **Full Clean**, press **Scan**. The report groups everything into: Safe to delete · Usually safe,
   review first · Personal files – ask me · Important system files – do not delete · MY DESK workbooks – protected ·
   Videos – protected. For each category: size, file count, what it is used for, what happens if deleted, recommended action.
2. **Nothing is ticked by default.** Use the checkbox, **Select / Deselect**, **Select all safe items**,
   **Keep all personal files**, **Protect videos**, **Protect MY DESK data**.
3. Personal files (Downloads, Documents, Pictures, Desktop, folders you add, and videos once you switch protection off)
   are never removed as a whole folder: you open **Review files** and tick individual files. They go to the **Recycle Bin**
   (can be restored) unless you turn that off in Settings.
4. **Review & Clean** shows exactly which categories are affected -> you tick "I have read this list" -> if a browser is open
   it asks permission to close it (normal close, never forced) -> **final confirmation** (default button = Cancel) ->
   progress with a Stop button -> summary.
5. **Complete PC Wipe** only explains and opens Windows' own *Reset this PC* page after a checklist. MY DESK contains no
   wipe code.

### Hard safety rules (enforced in code, covered by tests)
* Never deletes inside the Windows folder (except `Windows\Temp` junk), Program Files, MY DESK's own data folder,
  System Volume Information, Recovery or Boot. The check is repeated right before every deletion.
* Never deletes browser passwords/logins/cookies/history/bookmarks (`Login Data`, `Cookies`, `Web Data`, `logins.json`,
  `key4.db`, `places.sqlite` ...). Browser *cache* folders only. Browser profiles are view-only.
* Temp-type categories skip documents, photos, videos, audio and password-database files, and anything newer than the
  minimum age (default 24 h). Skipped items are counted in the report.
* Shortcuts/junctions/symlinks and OneDrive cloud placeholders are never followed or deleted.
* Personal files: only files found by the scan, unchanged since the scan, inside the scanned folders.
* MY DESK workbooks, system files and browser profiles: shown, but the cleaner cannot delete them.
* Does not uninstall itself silently. Settings -> Uninstall asks, then starts the normal Windows uninstaller,
  which asks again whether to keep or delete your data (default: keep).

## Data, encryption, limits
* Data folder: `%LOCALAPPDATA%\MyDesk` – `mydesk.db` (SQLite; names and workbooks encrypted), `key.bin`, `pin.json`, `settings.json`.
* Encryption: Fernet (AES + HMAC). The key is random and wrapped with Windows DPAPI, so it only opens for your Windows user
  on this PC. **If the Windows profile is lost, workbooks cannot be recovered – export backups to .xlsx.**
* PIN: created on first run (min 4 characters), stored only as a salted PBKDF2 hash. It is a door to the app, not the key;
  someone running code as your Windows user could bypass it. No PIN recovery exists.
* Deleted workbooks: SQLite `secure_delete` zero-fills the rows (and Delete Everything runs VACUUM). SSD wear-levelling and
  backups can still keep old copies – they are encrypted.
* Exported .xlsx/.csv files are normal, unencrypted files.
* Formulas are saved but not calculated (shown as text). Charts/images in opened .xlsx files are not kept.
* Scanning the Windows folder is approximate (time-limited, shown as "≥").
* Cleaning without Administrator rights skips `Windows\Temp` and system error-report items.
* No undo for spreadsheet edits; deletes ask first.
* Everything works offline. The app has no network code at all.

## Testing without internet
Turn on Airplane mode and run `MYDESK.exe`; or block it in Windows Firewall. Run `python -m unittest discover -s tests -v`.
Try it: Spreadsheet -> File -> Open Excel File(s) -> `sample\Rashan Data.xlsx`. To test the cleaner safely, use Quick Clean,
press Scan, read the report, tick one small category, Review & Clean.
