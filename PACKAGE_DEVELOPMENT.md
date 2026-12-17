# Package development (current catalog boundary)

A manifest contains `package_id`, `name`, `version` (`x.y.z`), `description`, `category`, `capabilities`, `permissions`, `dependencies`, `provenance`, and an optional descriptive `entrypoint`. Catalog installation validates metadata and declared dependencies; it does not install dependencies, download package code, or execute `entrypoint`.

Register a trusted handler in application code with `PackageManager.register_handler(package_id, callable)`. A package must be installed and explicitly activated before invocation. Activation requires explicit grants for every requested permission; confirmation-required calls also need per-call authorization. Runtime activation and grants are cleared on restart. Deactivation is required before uninstall/update; uninstall is blocked while dependents remain.

AI-generated package source must remain inert until a separately designed isolation, review, permission, and test workflow exists. Do not register generated code as a trusted handler. The current package catalog is not yet integrated into the UI or chat workflow.
