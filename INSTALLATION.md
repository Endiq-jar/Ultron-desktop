# Installation

## Windows 10/11

Install Python 3.11+ with Tcl/Tk enabled, then run the repository's `run.bat`. It locates a compatible Python interpreter, creates `.venv`, installs core dependencies, checks `tkinter`, and launches `main.py`. `psutil` is optional; Windows has a native metrics fallback in the existing code.

For manual setup, from the repository directory:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

Configuration is initialized under `data/`. Existing installations should retain that directory during upgrades. Credentials are configured in application Settings and should not be entered into source files. Local setup has not been verified on every supported Python bitness/version in this environment.

For development checks, install `requirements-dev.txt` in a development environment. PowerShell install/update/diagnose/backup/restore scripts are not yet included in this milestone; `run.bat` remains the supported bootstrap.
