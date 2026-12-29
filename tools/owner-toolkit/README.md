# Owner Toolkit — Admrail ERP v3

A single Windows utility (Arabic UI) that runs ERP-v3 and manages its
PostgreSQL database without the command line and without Docker. Built for the
software owner / administrator, not for ordinary company users.

Location: `tools/owner-toolkit/`. It does not modify any application code
(`backend/`, `frontend/`); it reads and writes the root `.env` and launches the
app itself.

## Launch

| File | Purpose |
| --- | --- |
| `Start-Owner-Toolkit.cmd` | Full toolkit window (start here). |
| `Start-Admrail.cmd` | One click: start backend + frontend, open the browser. |
| `Stop-Admrail.cmd` | One click: stop both processes. Data is kept. |
| `Owner-Toolkit-Console.cmd` | Same capabilities as an Arabic numbered menu in a console window (fallback if the graphical window fails). |

## Requirements

Windows 10/11 only. The toolkit now installs what it can itself:

| Requirement | Who handles it |
| --- | --- |
| Python 3.12+ | **Automatic.** Downloads the official python.org installer, checks its Authenticode signature, installs it silently per user (`InstallAllUsers=0 PrependPath=1 Include_pip=1`), verifies `pip`, repairs it with `ensurepip` when needed. |
| Node.js LTS | **Automatic.** Downloads the official Windows archive, verifies the published SHA256, unpacks it into the toolkit's own `runtime` folder and adds it to the user PATH. No admin rights, no Windows Installer, no reboot. |
| PostgreSQL 19 | **Detected, never installed.** The toolkit finds the local service, version, port and `bin` folder and uses them as-is. A remote server can be configured instead, after a real connection test. |

If an older Python is present, 3.12 is installed beside it and the old one is
left untouched. If PostgreSQL is older than 19, the toolkit says so, gives a
direct installer link and leaves the decision to the owner. It never runs
`initdb` and never installs a second copy.

## Automatic install

**Requirements and install** tab (or console menu 13–17) offers:

- *Install Python*, *Install Node.js*, *Install all requirements*, *Check/repair Python*.
- A PostgreSQL panel: detected local service, version, port and `bin` folder.
- Remote database fields (host, port, user, database, password) with
  **Test connection** before anything is saved, then **Save and use this server**
  which writes `DATABASE_URL` and `POSTGRES_*` into `.env` and restricts the file
  permissions. **Use local PostgreSQL** switches back to `127.0.0.1` on the
  detected port.

Failure handling is explicit and Arabic, one message per case: no internet,
interrupted download (three attempts, resumes when the server allows it),
truncated or corrupt file, bad signature (never executed), installer exit codes
1602/1603/1618/1625/5, reboot required (3010/1641), and an existing older
version.

Everything above also works from the console fallback (`Owner-Toolkit-Console.cmd`).

## First run

1. `Start-Owner-Toolkit.cmd` → **الإعداد الأول** tab → **فحص المتطلبات**.
2. Enter the database name, the application role name, and the PostgreSQL
   `postgres` password.
3. Press **ابدأ الإعداد الأول**. The toolkit creates the role (with `CREATEDB`)
   and an empty database, generates `SECRET_KEY`, `FIELD_ENCRYPTION_KEY` and
   `BACKUP_ENCRYPTION_KEY`, writes `.env` with restricted permissions, runs
   `migrate`, optionally creates a superuser, builds the frontend, and verifies
   the connection.
4. Store the displayed backup key somewhere safe off the machine.
5. **الحالة والتشغيل** → start and open the browser. The app's own first screen
   creates the company and its admin.

## Tabs

Status/run (health, start, stop, ports, PostgreSQL service), first-time setup,
database manager (the database actually in use, read from `.env` with its company
and user counts, plus list, create, rename, delete-after-encrypted-backup, switch
active database, migrate, role password, restore to a new database), roles and
permissions, encrypted backups (create, restore, verify key), and diagnostics.

The active database is shown by name, port and user at the top of the database
tab and in the status line, with a live count of companies and users. An empty
database is called out in red: an empty program screen usually means the wrong
database, not lost data.

## Notes and limits

- The backend runs Django's `runserver` on `127.0.0.1:8000`: fine for one office
  and a few users, not for an internet-exposed server. Use the repository's
  `docker-compose.cloud.yml` for that.
- The frontend is served by a small local server (`py/serve_frontend.py`) that
  serves `frontend/dist` and proxies `/api`, `/admin`, `/static` to Django, so
  no Caddy and no Docker are needed.
- Default frontend port is 80; change it in the status tab if it is taken.
- Logs: `%LOCALAPPDATA%\Admrail ERP v3\OwnerToolkit\logs`.
- Backups are always encrypted with the application's own key format
  (`py/erp_backup.py` loads `backend/backup/crypto.py`), so a backup taken here
  can be restored from inside the ERP as well.

## Owner password

The Owner Toolkit can take backups, restore them, manage databases and issue
licences, so it is locked with the owner's password. The lock covers the Owner
Toolkit only: the client tool (`Client-Toolkit.cmd`) and the ERP web program are
not affected.

- **First launch:** you set a password (8 characters minimum, typed twice). A
  **recovery code** is shown once on screen and is never written anywhere by
  itself. The toolkit then asks whether to save it to a file: you pick the
  folder, and it refuses the Desktop and any folder inside OneDrive (it syncs to
  the cloud and other machines, and this code opens backups, restore and licence
  issuing), suggesting a folder outside OneDrive instead. A saved file is locked
  to the current Windows account with `icacls`. If you decline, it warns once
  that a lost code leaves the backup encryption key as the only way back.
- **Every later launch:** the password comes before any menu or window. Five
  wrong attempts close the toolkit without touching anything.
- **Forgot it?** Type `نسيت` in the password box, then pick one: the recovery
  code from the saved file, the backup encryption key recorded on this machine
  (`.env`, no typing), or the backup encryption key typed from your own copy.
- **Change it:** console option 22 (asks for the current password first).
- **Storage:** PBKDF2-HMAC-SHA256, 260,000 iterations, a random salt per
  password, in `%LOCALAPPDATA%\Admrail ERP v3\OwnerToolkit\owner-gate.json` plus
  a matching seal file (`owner-gate.seal.json`). Neither the password, the
  recovery code nor the backup key is ever stored or logged in plain text.
- **Honest limit:** this is a barrier against casual access (whoever sits at the
  machine, or opened the toolkit by mistake). It is **not** a security boundary
  against someone who can write to the toolkit state folder
  (`%LOCALAPPDATA%\Admrail ERP v3\OwnerToolkit`): deleting the gate and seal files
  puts the toolkit back at first run, where a new password can be set. That is
  expected, because whoever holds the files holds the code. Real protection is
  that `tools\owner-toolkit` is not shipped in the client package and that the
  repository is private.

## Portable package

The toolkit already prefers a bundled `runtime\python.exe` when present. What is
still missing for a real portable build: the embeddable Python 3.14 runtime with
the pinned wheels installed, a prebuilt `frontend/dist`, a Windows build machine,
code signing to avoid SmartScreen warnings, and (optionally) an Inno Setup
installer. PostgreSQL stays an external prerequisite either way.

## Tests

```
powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitInstallers.ps1
powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitCore.ps1
powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitPostgres.ps1 -HostName 127.0.0.1 -Port 5432 -AdminPassword "****"
powershell -ExecutionPolicy Bypass -File tests\Test-OwnerGate.ps1
```

`Test-ToolkitInstallers.ps1` covers the install decisions, exit-code messages,
download URLs, the `-WhatIf` preview (which touches nothing), a real download
from a local HTTP server including the resume path, and saving a remote database
into `.env`. It needs no internet and installs nothing.

`Test-ToolkitCore.ps1` covers `.env` parsing/writing, key generation,
`DATABASE_URL` handling, process execution and streaming, ports and settings on
any OS. `Test-ToolkitPostgres.ps1` runs a full database lifecycle against a real
PostgreSQL server (role, database, connection, permissions, password, encrypted
backup, restore to a new database, rename, delete) and cleans up after itself.
