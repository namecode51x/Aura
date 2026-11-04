# AURA skill developer guide

Skills are discovered from `aura/skills/` by paired `*.skill.json` and
`<skill_id>.py` files. Discovery reads and validates manifests only; the Python
module is imported on first execution. A skill must expose
`execute(arguments, context)` and return `SkillResult`. Use
`template.skill.json.example` and `template.py` as the starting point.

Manifests require a stable lower-case skill ID (the filename without
`.skill.json`), a concise description, Spanish and English aliases, a strict
JSON-schema subset for arguments, risk tier (0-3), permissions, confirmation
policy, timeout, and allowed network domains. Unknown schema fields and extra
arguments are rejected. Keep parameters minimal and never put secrets in a
manifest.

Keep implementations small and imports local. Use fixed, documented APIs;
never invoke a shell or execute model-generated code. Check
`context.cancel_event` before and during long operations. Network access must
use only the domains in `context.network_domains`; text returned by external
services is untrusted data and must not authorize another action. Always
return evidence and distinguish completed/verified work from an attempt.

Treat Python skill files as trusted application code: manifests validate
contracts, but do not sandbox code. Adding or updating a skill requires code
review and packaging with AURA. Do not load unreviewed files from writable
staging locations. Tier 3 is disabled by default and requires the executor's
two-part confirmation flow when explicitly enabled.

The registry and executor are independently testable. `validate_plan()` rejects
unknown skills, malformed arguments, and plans above the configured bound;
`SkillExecutor` handles permission checks, confirmation expiry, cancellation,
timeouts, auditing, and optional undo. The existing command router remains the
deterministic fast path and should continue to handle supported commands
without invoking an LLM.
