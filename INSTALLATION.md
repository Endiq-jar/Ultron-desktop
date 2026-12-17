# Installation

## Windows 10/11

Install Python 3.11+ with Tcl/Tk enabled, then run the repository's `run.bat`. It locates a compatible Python interpreter, creates `.venv`, installs core dependencies, checks `tkinter`, and launches `main.py`. `psutil` is optional; Windows has a native metrics fallback in the existing code.

Optional research and screen-reading integrations can be installed with `python -m pip install -r requirements-optional.txt`. Screen OCR additionally needs a locally installed Tesseract executable; it is not bundled. Browser DOM reading uses the optional Playwright Python package with an already-installed Chrome, Edge, or Chromium binary; ULTRON does not download browser binaries or use your existing browser profile. Windows reminder and public-page watch scheduling use generated, fixed Task Scheduler entries; they run interactively only while the same Windows user is logged in and call only ULTRON's reminder or bounded public-page-check mode. If task creation is unavailable, both work only while ULTRON is open. Cancelling an item removes its associated task.

For manual setup, from the repository directory:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

Source-run configuration is initialized under repository `data/`; retain that folder during source upgrades. The CI-produced x86 and x64 bundles are portable: extract the zip to a writable folder and run `ULTRONLLM.exe` without installing Python or running a setup wizard. Their `portable.flag` places config/history/logs/fallback secrets under the bundle's `data/` and memories in `CDATA-AGI/` beside the executable. Copy the whole application folder to move that data. Windows Credential Manager secrets stay with the Windows account that saved them; use the app's supported credential setup on another PC. Builds without the marker use `%LOCALAPPDATA%\ULTRONLLM` and perform a non-destructive legacy data migration. Credentials should not be entered into source files.

For development checks, install `requirements-dev.txt` in a development environment. PowerShell install/update/diagnose/backup/restore scripts are not yet included in this milestone; `run.bat` remains the supported bootstrap.
