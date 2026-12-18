# Security (current implementation)

## Existing Windows controls

Use the existing Python policy in `ultron.security` and the consent-aware execution paths. The three permission levels are `SAFE`, `CONFIRMATION_REQUIRED`, and `DENIED`. Denied operations remain unavailable; confirmation-required operations must show the user the action and await approval. A model response or package manifest is not authorization.

## Agent boundaries

Agents receive only explicitly listed tool names. `AgentContext.call_tool` checks tool registration, agent allowlisting, permission tier, confirmation callback, cancellation, and call budget on each call. The orchestrator never interprets arbitrary model text as code. Cancellation is cooperative and cannot preempt a blocking native handler; handlers should be short-running or implement their own timeout.

## Package boundaries

Package manifests are data. The package manager does not import a manifest entrypoint, execute generated source, or resolve arbitrary external dependencies. It dispatches only a handler explicitly registered by trusted application code. Activation resets on process restart. Permission requests cannot include `DENIED`; confirmation-required calls need a separate authorization callback.

This is not an operating-system sandbox. Do not register untrusted code as a trusted handler. An actual isolated runtime for user-generated packages is future work.

## Cloud provider routing and data

Hybrid mode tries Gemini's verified free-tier models, then OpenRouter models verified as free (or its `openrouter/free` router), followed by active Groq and Arena.ai models available under those accounts' free-tier access; optional Ollama is last. Gemini/OpenRouter paid model IDs are excluded from ordinary chat routing. Groq/Arena.ai account quotas and billing terms can vary, so review provider limits. A prompt may be sent to multiple cloud providers when earlier providers/models fail; enable only providers you trust. Selecting hybrid mode does not make cloud requests local or private.

## Memory, screen access, and local data

Memory is local SQLite data and is searchable only after explicit approval. Users may delete a record or clear the store. Conversation history stores a local path reference for explicitly attached images (not a duplicate of their bytes) so an image preview can return after restart while the source file still exists; references containing detected secret patterns are omitted and preview rechecks the path and caps decoded images at 24 million pixels. Animated previews are limited to 500 frames with per-frame delays capped at 10 seconds. AVIF attachments are decoded under the same pixel/frame budgets and normalized to PNG before multimodal upload. Screenshot capture and OCR require a separate approval each time; OCR uses the screen image in memory and does not save it. The chat composer also has a session-only screen-share toggle, off by default: when enabled, one bounded in-memory screen image is attached each time the user presses Send and may be sent to the selected cloud provider; after a successful GUI action, the user can click Continue from Updated Screen to send a fresh frame. Sharing stops when toggled off or the app closes, and frames are not continuously recorded or persisted. Clipboard reads are Windows-only, confirmation-gated, bounded, and redact token-like secrets. Mouse clicks and literal keyboard typing are Windows-only, fresh-approval-required actions with exact coordinates or a unique visible target-window title; typing into shell/terminal windows is blocked. Enter and Tab are available only as separate one-key actions to a visible non-shell window and require their own fresh approval; `type_text` itself never submits with Enter or advances with Tab. They do not elevate privileges or bypass secure-desktop boundaries.

Reminders and public-page watches are stored in a local SQLite database with restrictive POSIX permissions where supported. Reminder creation, watch creation, and cancellation each require explicit approval. Watches only fetch public HTTP(S) text, reject credential-bearing URLs and local/private destinations, have a 15-minute minimum interval and active-watch cap, and do not execute page content. One-time reminders and approved public-page watches may create fixed-name Windows Task Scheduler entries with random local IDs. They invoke only ULTRON's reminder-display or bounded page-check mode, run interactively for the logged-in user, never execute user-authored shell text, and cancellation removes the associated task. Page checks revalidate public HTTP(S) destinations, read bounded text only, and show a local notice on detected content change. If task creation is unavailable, reminders and watches work only in-app.

Optional Playwright rendering uses a fresh browser context without the user's profile, cookies, saved passwords, or permissions. It validates public HTTP(S) destinations for navigation and routed requests, blocks downloads and image/media/font resources, and supports inspection or following a visible link only. It does not fill forms or submit transactions. Rendered page text is untrusted. Existing configuration, conversations, logs, credentials, and new database files belong to the local runtime data area and are excluded from Git. Back up the local `data/` directory before upgrades.

## Rendered code and image attachments

AI-generated code blocks are displayed and can be copied, saved, folded, and statically validated, but the renderer does not execute them. Python execution, JavaScript preview, and arbitrary terminal commands are not implicitly run from Markdown; user-requested commands must continue through the existing explicit action/consent policy. This avoids treating model output as trusted code when the app has no OS-level disposable sandbox. Image previews open only user-selected local attachments; the viewer does not fetch Markdown image URLs or load a browser profile. Pillow is optional and preview features degrade gracefully when unavailable.

## Archive safeguards

ZIP creation and extraction are exposed as confirmation-required ULTRON action cards. The helpers independently require confirmation, reject sensitive paths and symbolic links, refuse existing destinations, and bound archives to 2,000 entries and 512 MiB uncompressed. Extraction rejects traversal paths, duplicate/case-colliding entries, symlinks, special files, Windows-unsafe names, encrypted entries, and excessive compression ratios; a failed extraction rolls back its newly-created destination directory. OOXML attachment text extraction uses `defusedxml`, rejects DTD/entity declarations, and caps each expanded XML part at 4 MiB. These checks reduce common archive hazards but do not constitute malware scanning or an operating-system sandbox.

## Download and command safeguards

URL downloads require an explicit approval card, are limited to 100 MB, use HTTP(S), reject embedded URL credentials and local/private/reserved destinations (including redirects), and save under `CDATA-AGI/Downloads` for source checkouts. Frozen installs use ULTRON's persistent application-data `Downloads` directory. Downloaded files are never launched by the download action; users should not run files they do not trust. Downloaded content can still be malicious, and DNS/network protections are defense-in-depth rather than an OS sandbox.

Consent-mode commands continue to require approval; hard-denied rules block credential theft, disabling endpoint protections, silent installation, remote-script execution, reverse shells, persistence/account tampering, and destructive disk operations. Bulk Startup Apps disabling is also confirmation-gated; it changes known Windows `StartupApproved` entries, leaves Windows security/antivirus entries enabled, and does not auto-elevate for machine-wide items. Review the reported results in Task Manager. Normal software installation is still a high-risk approved action, not a malware detector. The app cannot guarantee prevention of all malicious commands or protect against actions the user runs independently.

VirusTotal scanning is off by default. It runs only when explicitly requested in the download action; the action card warns that a file copy is uploaded to VirusTotal. Set `VIRUSTOTAL_API_KEY` in the environment to enable the API. The standard upload endpoint is limited to 32 MB here; missing credentials, rate limits, or API errors leave the downloaded file saved but clearly marked unscanned. A clean VirusTotal result is not proof of safety, and submitted files may be shared with VirusTotal's security community.

## Reporting and known limitations

Do not place keys, tokens, conversation histories, database files, or personal logs in source control. Provider/model identifiers and service availability require live verification; no connectivity or compatibility is implied by configuration values. This milestone has not completed a full third-party dependency/security audit or Windows sandbox review.
