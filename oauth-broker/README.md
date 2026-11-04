# TickTick OAuth bridge for Aura

This Cloudflare Worker keeps the TickTick OAuth client secret off the desktop.
After this bridge and the TickTick app are configured, Aura can start TickTick
authorization with a button and save the returned user tokens in Windows
Credential Manager.

## One-time setup

1. Install Wrangler and authenticate to the Cloudflare account that will host
   the Worker.
2. From this directory, deploy once with `npx wrangler deploy` to obtain the
   Worker hostname. The authorization endpoint remains disabled until its
   secrets are configured.
3. Create/register a TickTick OAuth app. Set its redirect URI to
   `https://<worker-hostname>/callback` and enable the `tasks:read` and
   `tasks:write` scopes. TickTick must approve this app before other users can
   authorize it.
4. Generate a random state-signing secret with the PowerShell command below.
   Keep it private; Aura does not need this secret.
5. Add the TickTick client ID and the three private values as Worker secrets:

   ```powershell
   npx wrangler secret put TICKTICK_CLIENT_ID
   npx wrangler secret put TICKTICK_CLIENT_SECRET
   npx wrangler secret put AURA_BROKER_API_KEY
   npx wrangler secret put AURA_STATE_SECRET
   ```

6. Confirm `https://<worker-hostname>/health` returns `{"ok":true}`. In Aura's
   TickTick connection settings, generate a broker API key, copy it into
   Cloudflare as `AURA_BROKER_API_KEY`, then enter the HTTPS Worker URL and
   save in Aura. Aura stores the key only in Windows Credential Manager.
7. Press **Conectar con TickTick** and approve access in the browser.

Generate the state-signing value on Windows PowerShell without sending it to a
service:

```powershell
$bytes = New-Object byte[] 32
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
[Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
```

Use this once for `AURA_STATE_SECRET`. The Aura settings panel generates the
separate broker API key; copy it to Cloudflare before saving it in Aura. Do not
commit secrets or send them in chat.

The Worker signs and expires OAuth state, validates the local callback as an
HTTP loopback URL, exchanges authorization codes server-side, and returns
tokens to the matching pending Aura flow in a URL fragment. The fragment is
not sent in HTTP requests; Aura's local page immediately removes it from the
address bar and posts it only to its same-origin loopback endpoint. The local
server accepts that handoff only for a live, one-use state created by Aura.
The callback page has a restrictive Content Security Policy and no referrer.

No client secret, API key, access token, or refresh token belongs in source
control, settings JSON, logs, or chat. TickTick app approval and Cloudflare
deployment are external prerequisites; unit tests do not represent a live
authorization.

Run the Worker tests with `node --test oauth-broker/worker.test.mjs`.
