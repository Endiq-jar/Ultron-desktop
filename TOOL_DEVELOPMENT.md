# Tool development

The agent foundation has a typed `Tool` record (`name`, callable handler, `PermissionLevel`, description) registered in `AgentRegistry`. Register the tool before its agent, then grant the agent only the needed tool names. Handlers should validate their own arguments and return bounded, serializable output. For side effects, use `CONFIRMATION_REQUIRED` and a user-driven authorization callback; never set a sensitive action to SAFE to simplify development. DENIED tools are blocked.

This registry is not yet the application's central action registry. Existing Windows/file actions must continue to use their existing security and consent implementation. Avoid direct subprocess, filesystem, or network side effects from agent handlers unless they pass through the appropriate existing policy layer.
