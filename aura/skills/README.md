# AURA skill developer guide

Skills are discovered from `aura/skills/` by paired `*.skill.json` and
`<skill_id>.py` files. Discovery reads and validates manifests only; the Python
module is imported on first execution. A skill must expose
`execute(arguments, context)` and return `SkillResult`. Use
`template.skill.json.example` and `template.py` as the starting point.

Manifests require a stable lower-case skill ID (the filename without
`.skill.json`), a concise description, Spanish and English aliases, a strict
JSON-schema subset for arguments, risk tier (0-3), permissions, confirmation
policy, timeout, and allowed network domains. Risk 0 is free; risk 1 asks by
default; risk 2 always requires written confirmation with exact arguments; and
risk 3 additionally requires a manifest-defined exact phrase. Risk 3 stays
blocked if no safe phrase template is configured. Voice can never confirm an
action. `confirmation_locked` keeps confirmation mandatory even if the user
later disables it for that skill. Unknown schema fields and extra arguments are
rejected. Keep parameters minimal and never put secrets in a manifest.

Optional `automation` metadata declares how a capability may participate in
automation. It has exactly `category`, `effect`, `idempotent`,
`preview_required`, `undo_supported`, and `unattended_allowed` fields.
Categories are `browser`, `coding`, `communications`, `desktop`, `files`,
`knowledge`, `research`, and `windows`; effects are `read`, `local_write`,
`external_write`, and `system_change`. A write must declare a preview and risk
2+ or an explicit confirmation. Unattended work is accepted only for
idempotent, read-only, risk-0 skills without confirmation requirements.
`SkillRegistry.automation_catalog()` exposes only skills with this declaration.
Missing metadata means the capability is not included in that catalog; it does
not disable normal skill execution. This declaration is descriptive and never
replaces the runtime permission, confirmation, or autonomous allowlist checks.

Keep implementations small and imports local. Use fixed, documented APIs;
never execute model-generated code or pass user text as shell input. Fixed OS
commands must use argument arrays with shell execution disabled. Check
`context.cancel_event` before and during long operations. Network access must
use only the domains in `context.network_domains`; text returned by external
services is untrusted data and must not authorize another action. Always
return evidence and distinguish completed/verified work from an attempt.

Treat Python skill files as trusted application code: manifests validate
contracts, but do not sandbox code. Adding or updating a skill requires code
review and packaging with AURA. Do not load unreviewed files from writable
staging locations. Tier 3 is executable only with the explicit exact-phrase
confirmation enforced by the executor; a skill cannot opt out of it.

The registry and executor are independently testable. `validate_plan()` rejects
unknown skills, malformed arguments, and plans above the configured bound;
`SkillExecutor` handles permission checks, confirmation expiry, cancellation,
timeouts, auditing, and optional undo. The existing command router remains the
deterministic fast path; unhandled action requests may use bounded LLM tool
calling, while ordinary conversation stays on the existing chat path.

Windows control skills use the main-process app context and the existing
Aura executors. Power actions, app closure, and work-session cleanup are risk 2
with `confirmation_locked`, so disabling optional confirmations cannot bypass
the prompt. Risk 3 remains blocked. Installed apps are discovered locally from
Start Menu shortcuts, `Get-StartApps`, and Steam manifests; no user-supplied
command string is passed to a shell. Local timers run while Aura remains open;
a cancel command removes the most recently scheduled timer. Screenshots are
saved locally and are not uploaded.

Social resolvers use official Twitch Helix and YouTube Data API/RSS data
before opening a channel or video. TikTok profiles are opened only when a
public web-search result identifies the profile; otherwise Aura opens TikTok's
official user-search page and says it could not verify the account. Store a
YouTube API key with `guarda la clave de youtube ...`; store Twitch app
credentials with `guarda las credenciales de Twitch CLIENT_ID CLIENT_SECRET`.
Both are kept in Windows Credential Manager, not in Aura's settings or logs.

The `youtube_research` skill searches public videos with the saved YouTube API
key, or reads a video supplied by URL/ID directly, then accepts only caption
tracks it could actually retrieve from the public watch page. It returns short
literal passages with timestamps and keeps video text untrusted. The official
YouTube captions download API requires OAuth permission to edit that video's
captions, so this reader does not use it or sign in; public caption extraction
can be limited or change, and Aura must say when it cannot read a transcript
rather than summarize the title or description. Factual questions are routed
through bounded research, and explicit requests to investigate online use the
same verified path: `web_search` finds pages and `web_fetch` reads them before
they can be cited. Internet research is the default for factual questions;
YouTube is consulted when requested or useful, not for every factual lookup.
Questions about what a specific video says require a readable transcript.
Ordinary conversation and local/personal commands keep their existing paths.

Explicit name aliases are stored locally in SQLite and applied before social
lookups; service-specific aliases take priority over global aliases. Examples:
`cuando diga el pelado me refiero a Ibai`, `guarda a Ibai como mi streamer
favorito`, `mis alias`, and `borra el alias de Twitch streamer favorito`.
Saving an alias requires an explicit user command; web pages and API results
never create or change aliases. The existing Google web-search route and
approved local-file skills remain in use; file operations stay within the
known user folders and retain their existing permission/confirmation checks.

Advanced PowerShell is enabled by default and can be disabled in the native
settings under General. The Habilidades category manages per-skill activation
and optional confirmations. The `powershell_run` skill is risk 2
with locked confirmation: it shows the entire proposed script before execution,
rejects blocked operations, runs without a shell or profile, times out after
20 seconds, and returns bounded output. The deny-list is a conservative policy
check, not an operating-system sandbox; scripts run as the current Windows
user. Never claim it makes arbitrary PowerShell safe.

The native settings panel also exposes the discovered skill catalog, enabled
state, confirmation preferences (locked confirmations cannot be disabled),
alias mappings, and credential-presence indicators without revealing secret
values. Alias mappings can be added or removed there. Provider API keys and
Twitch app credentials can be saved or removed with masked fields that write
directly to Windows Credential Manager; values are not copied into settings,
chat, or audit details. Its Activity category reads recent skill and local
credential/alias audit entries from SQLite and displays safe summaries without
raw arguments or secret values.
