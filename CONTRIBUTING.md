# Contributing

Keep changes within the existing repository and preserve the `ultron.*` compatibility surface unless a migration is supplied. Follow the existing code style, add tests for behavior and safety edges, and run `python -m pytest -q` with a working Tk/Tcl installation. For headless environments, report UI tests as not run rather than marking them passed.

Security-sensitive changes must retain independent Python-side authorization and should test denial as well as approval paths. Do not add credentials, local runtime data, generated caches, or model downloads. New packages/tools must be inert by default and use bounded execution. Keep documentation limited to behavior that is actually implemented.
