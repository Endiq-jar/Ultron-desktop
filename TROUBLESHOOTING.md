# Troubleshooting

- **Tkinter import error:** Install/repair Python with Tcl/Tk enabled. On Windows, rerun the Python installer and select the Tcl/Tk option. The Tk UI test suite cannot be collected without Tkinter.
- **Provider unavailable:** Check Settings, local network access, provider credentials, and the provider's actual model/API status. Do not infer connectivity from a configured model name.
- **Ollama unavailable:** Verify the local Ollama service and configured endpoint, then refresh its model list in the existing provider view.
- **Existing settings/history missing after an upgrade:** Restore the original local `data/` directory from backup; the source repository intentionally excludes runtime data.
- **Memory not appearing in search:** Only approved records are searchable. Call `approve` after user review; confirm the query uses terms present in the note.
- **Package cannot activate:** Ensure trusted application code registered a handler for its ID and that every requested permission was explicitly granted. Activation is intentionally reset on restart.
- **Agent cancellation:** Cancellation is cooperative. A handler blocked inside a non-cancellable external call cannot be forcibly interrupted by the orchestrator; keep tool calls bounded and implement provider/native timeouts.
