# MAG Scheduling Planner

Django scheduling application for VMFA-242 and VMFA-121, including monthly and weekly planning, maintenance, rosters, currency tools, and Word/Excel exports.

The shared source contains application code and migrations. Each installation creates its own database, users, passwords, and scheduling data.

## Quick start on Windows

Install **Python 3.12** (Python 3.11 also works), then open PowerShell in this folder:

```powershell
.\Setup-Local.ps1 -CreateAdmin
.\Start-Local.ps1
```

If PowerShell blocks scripts, run them individually with a process-specific execution policy:

```powershell
powershell -ExecutionPolicy Bypass -File .\Setup-Local.ps1 -CreateAdmin
powershell -ExecutionPolicy Bypass -File .\Start-Local.ps1
```

To choose an installed Python explicitly:

```powershell
.\Setup-Local.ps1 -PythonPath 'C:\Path\To\Python312\python.exe' -CreateAdmin
```

Setup creates `.venv`, installs `requirements.txt`, creates a private `.env` with a unique secret key, applies migrations, and prompts for an administrator account. Re-running setup keeps your existing `.env`. Omit `-CreateAdmin` when you do not need another administrator.

Open **http://127.0.0.1:8000/**. Sign in using the administrator account you created. Configure the shared site password under **Settings** before enabling registration. Review registration/access requests at `/settings/access/`. See [account access details](accounts/README.md).

## Manual setup (Windows, macOS, or Linux)

Create and activate a virtual environment using Python 3.11 or 3.12:

```text
python -m venv .venv
```

On Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

On macOS/Linux:

```sh
source .venv/bin/activate
```

Then:

```text
python -m pip install -r requirements.txt
python scripts/setup_local.py
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8000
```

On systems where the command is `python3`, use that command to create the environment.

## Configuration

Copying `.env.example` alone does not generate a usable key; `scripts/setup_local.py` generates one automatically for a new installation. Settings read `.env` locally and prefer explicitly set environment variables. Keep the same local key between restarts.

| Variable | Purpose |
| --- | --- |
| `PLANNER_SECRET_KEY` | Required private Django signing key; unique per installation |
| `PLANNER_DEBUG` | `true` for local development; defaults to `false` |
| `PLANNER_ALLOWED_HOSTS` | Comma-separated hostnames, without URL schemes |
| `PLANNER_CSRF_TRUSTED_ORIGINS` | Optional comma-separated origins including `https://` |
| `PLANNER_DATABASE_PATH` | Optional SQLite path; defaults to `db.sqlite3` in this folder |
| `PLANNER_EMAIL_*` | Optional SMTP configuration for account recovery |

The shared site password is separate from the Django signing key and each user's password. It is configured in the application's Settings and stored in the local database. No shared site password or account is distributed with this project.

Weather/airport integrations and externally hosted page assets need network access. Currency code groups and pilot completion history are configured separately for each squadron.

## Checks

```text
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test events.test_currency_engine events.test_currency_rules events.test_roster_excel events.test_word_schedule
```

Tests use an isolated database. The targeted checks above cover the recent currency, roster-export, and document-export work; they are not a claim that the entire historical test suite passes.

## Sharing and collaboration

See [GITHUB_UPLOAD.md](GITHUB_UPLOAD.md) for the upload steps. Generate a clean sharing folder and ZIP with:

```text
python scripts/package_source.py
```

The script writes a new timestamped folder and ZIP under `dist/`. It includes source code, assets, migrations, documentation, tests, and `.env.example`; it excludes live databases, private `.env` settings, backups, logs, caches, and installed environments. `.gitignore` also excludes these local files when you work directly in this folder.

The built-in Django server is for local development. Hosting for other users needs a separately configured application server, HTTPS, hostname settings, and deployment review; the sharing ZIP does not deploy a website.
