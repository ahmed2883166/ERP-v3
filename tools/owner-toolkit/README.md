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

Windows 10/11, Python 3.12+ (with "Add python.exe to PATH"), PostgreSQL 19 with
its command line tools, and Node.js LTS only if the React frontend still has to
be built. The setup tab reports each requirement in Arabic with a download link,
installs the Python packages, and builds the frontend on request.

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
database manager (list, create, rename, delete-after-encrypted-backup, switch
active database, migrate, role password, restore to a new database), roles and
permissions, encrypted backups (create, restore, verify key), and diagnostics.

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

## Portable package

The toolkit already prefers a bundled `runtime\python.exe` when present. What is
still missing for a real portable build: the embeddable Python 3.14 runtime with
the pinned wheels installed, a prebuilt `frontend/dist`, a Windows build machine,
code signing to avoid SmartScreen warnings, and (optionally) an Inno Setup
installer. PostgreSQL stays an external prerequisite either way.

## Tests

```
powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitCore.ps1
powershell -ExecutionPolicy Bypass -File tests\Test-ToolkitPostgres.ps1 -HostName 127.0.0.1 -Port 5432 -AdminPassword "****"
```

`Test-ToolkitCore.ps1` covers `.env` parsing/writing, key generation,
`DATABASE_URL` handling, process execution and streaming, ports and settings on
any OS. `Test-ToolkitPostgres.ps1` runs a full database lifecycle against a real
PostgreSQL server (role, database, connection, permissions, password, encrypted
backup, restore to a new database, rename, delete) and cleans up after itself.
