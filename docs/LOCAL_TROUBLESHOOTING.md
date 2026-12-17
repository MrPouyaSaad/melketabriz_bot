# Local Development Troubleshooting

Run all commands in the repository root with PowerShell.

## `run-local.ps1` cannot start: script execution is disabled

Windows blocks unsigned scripts by default. Use one of these:

```powershell
powershell -ExecutionPolicy Bypass -File .\run-local.ps1
```

or allow local scripts once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Python not found or wrong version

- Install Python 3.11 or newer (3.13 is used on the current machine).
- `run-local.ps1` accepts `python` or the `py` launcher.
- Delete the broken `.venv` folder and run the script again to recreate it.
- On this machine `.venv` may be a link to another worktree. That is fine as
  long as `.venv\Scripts\python.exe` works and dependencies import.

## Dependency install fails

The runner installs `requirements.txt` and `requirements-ai-chat.txt` only when
an import check fails. To force it:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-ai-chat.txt
```

Common missing package on an older venv: `argon2-cffi` (needed for CRM panel
logins). `pip install argon2-cffi` fixes it.

## Port already in use

Message: `[FAIL] ... port 808x is already in use`.

Another local run or another app owns that port. Close the old `run-local.ps1`
window with `Ctrl+C` first. Check which process owns a port:

```powershell
Get-NetTCPConnection -LocalPort 8080 -State Listen | Select-Object OwningProcess
Get-Process -Id <PID>
```

Do not kill processes you do not recognize. You can also change the port in
`.env.local` (`WEB_PORT`, `AI_CHAT_LOCAL_PORT`, `CRM_MANAGER_PORT`,
`CRM_ADVISOR_PORT`, `CRM_SUPERADMIN_PORT`).

## A service fails its health check

The runner prints `[FAIL] <service> ...` and shows the last 20 lines of its log.
Full logs are in `runtime_data\local_dev\logs\<service>.out.log` and `.err.log`.

Typical causes:

- `web`: local database is locked by another `worker.py` for the same database.
  Stop the previous run.
- `ai_chat`: AI Chat schema was not migrated. Run the seed again:

  ```powershell
  .\.venv\Scripts\python.exe -m scripts.local_seed
  ```

- CRM panels: missing `AI_CHAT_CRM_PANEL_PORT` or account seed missing. Delete
  `runtime_data\local_dev` and rerun `run-local.ps1`.

## `DATABASE_URL` is wrong / production database risk

`run-local.ps1` always overwrites `DATABASE_URL` and `AI_CHAT_DB_PATH` with
local SQLite paths under `runtime_data/local_dev`. It never reads production
values. If you run Python commands manually outside the runner, set local
values yourself and never copy production `DATABASE_URL`.

Safety checks in the smoke test fail if:

- `DATABASE_URL` is not `sqlite:///...`
- the database path is outside `runtime_data/local_dev`
- any real token variable is non-empty

## Reporter mock refuses to start

Message: `refusing to start: real token present in ...`

Some real token leaked into the current shell environment. Open a new
PowerShell window and run `.\run-local.ps1` again. The runner clears
`BALE_TOKEN`, `TELEGRAM_BOT_TOKEN`, `AI_CHAT_CRM_BALE_BOT_TOKEN` and
`AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN` before starting services.

## Ctrl+C did not stop services / leftover processes

The script stops only processes it started. After a forced window close, find
leftover local processes:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.Name -match 'python' -and $_.CommandLine -match 'melketabriz_bot-integrated' } |
  Select-Object ProcessId, CommandLine
```

Stop only those PIDs:

```powershell
Stop-Process -Id <PID>
```

## Resetting the local database

`local_seed.py` is idempotent, so a second run changes nothing. For a full
clean start:

```powershell
Remove-Item -Recurse -Force .\runtime_data\local_dev
.\run-local.ps1
```

The local test accounts are recreated automatically.

## Tests fail with `No module named 'apps'`

Run tests as modules from the repository root:

```powershell
.\.venv\Scripts\python.exe -m scripts.test_visit_confirm_fix
```

not as `python scripts\test_visit_confirm_fix.py`.
