const TICKTICK_AUTHORIZE_URL = "https://ticktick.com/oauth/authorize";
const TICKTICK_TOKEN_URL = "https://ticktick.com/oauth/token";
const FLOW_TTL_SECONDS = 600;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/health" && request.method === "GET") {
      return Response.json({ ok: true });
    }
    if (url.pathname === "/v1/start" && request.method === "POST") {
      return startFlow(request, env);
    }
    if (url.pathname === "/callback" && request.method === "GET") {
      return finishFlow(url, env);
    }
    return Response.json({ error: "not_found" }, { status: 404 });
  },
};

async function startFlow(request, env) {
  if (!env.TICKTICK_CLIENT_ID || !env.AURA_STATE_SECRET ||
      env.AURA_STATE_SECRET.length < 32 ||
      !env.TICKTICK_CLIENT_SECRET || !env.AURA_BROKER_API_KEY ||
      env.AURA_BROKER_API_KEY.length < 32) {
    return Response.json({ error: "not_configured" }, { status: 503 });
  }
  if (!await authorizedBrokerRequest(request, env.AURA_BROKER_API_KEY)) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }
  const body = await readJson(request);
  if (!body) return Response.json({ error: "invalid_request" }, { status: 400 });
  const { flow_id: flowId, local_state: localState,
    redirect_uri: redirectUri } = body;
  if (!/^[a-f0-9]{64}$/.test(flowId || "") ||
      !/^[A-Za-z0-9_-]{32,128}$/.test(localState || "") ||
      !isLocalCallback(redirectUri)) {
    return Response.json({ error: "invalid_request" }, { status: 400 });
  }
  const callbackUrl = publicCallbackUrl(request, env);
  if (!callbackUrl) {
    return Response.json({ error: "invalid_callback_config" }, { status: 503 });
  }
  const statePayload = {
    flow_id: flowId,
    local_state: localState,
    redirect_uri: redirectUri,
    provider_redirect_uri: callbackUrl,
    expires_at: Math.floor(Date.now() / 1000) + FLOW_TTL_SECONDS,
  };
  const signedState = await signState(statePayload, env.AURA_STATE_SECRET);
  const authorize = new URL(TICKTICK_AUTHORIZE_URL);
  authorize.search = new URLSearchParams({
    client_id: env.TICKTICK_CLIENT_ID,
    scope: "tasks:read tasks:write",
    state: signedState,
    redirect_uri: callbackUrl,
    response_type: "code",
  }).toString();
  return Response.json({ authorize_url: authorize.toString() }, {
    headers: { "Cache-Control": "no-store" },
  });
}

async function authorizedBrokerRequest(request, apiKey) {
  const provided = request.headers.get("authorization") || "";
  const match = /^Bearer ([A-Za-z0-9_-]{32,256})$/.exec(provided);
  if (!match) return false;
  return constantTimeEqual(match[1], apiKey);
}

function constantTimeEqual(left, right) {
  if (left.length !== right.length) return false;
  let difference = 0;
  for (let index = 0; index < left.length; index += 1) {
    difference |= left.charCodeAt(index) ^ right.charCodeAt(index);
  }
  return difference === 0;
}

async function finishFlow(url, env) {
  const state = url.searchParams.get("state") || "";
  const code = url.searchParams.get("code") || "";
  const payload = await verifyState(state, env.AURA_STATE_SECRET || "");
  if (!payload || !isLocalCallback(payload.redirect_uri) ||
      payload.expires_at <= Math.floor(Date.now() / 1000) ||
      payload.provider_redirect_uri !== `${url.origin}/callback`) {
    return new Response("La solicitud de Aura venció. Vuelve a intentarlo.",
      { status: 400 });
  }
  let tokenError = "";
  let tokens;
  if (url.searchParams.has("error") || !code || code.length > 4096) {
    tokenError = "No se concedió acceso a TickTick.";
  } else {
    try {
      tokens = await exchangeCode(
        code, env, payload.provider_redirect_uri);
    } catch {
      tokenError =
        "TickTick no pudo completar la autorización. Inténtalo otra vez.";
    }
  }
  const localUrl = new URL(payload.redirect_uri);
  localUrl.searchParams.set("state", payload.local_state);
  if (tokenError) {
    localUrl.searchParams.set("error", "authorization_failed");
  } else {
    localUrl.hash = new URLSearchParams({
      flow: payload.flow_id,
      access_token: tokens.access_token,
      refresh_token: tokens.refresh_token || "",
      expires_in: String(tokens.expires_in || ""),
    }).toString();
  }
  return new Response(null, {
    status: 302,
    headers: {
      "Cache-Control": "no-store",
      "Location": localUrl.toString(),
      "Referrer-Policy": "no-referrer",
    },
  });
}

async function exchangeCode(code, env, redirectUri) {
  if (!env.TICKTICK_CLIENT_SECRET) throw new Error("OAuth not configured");
  const credentials = btoa(
    `${env.TICKTICK_CLIENT_ID}:${env.TICKTICK_CLIENT_SECRET}`);
  const response = await fetch(TICKTICK_TOKEN_URL, {
    method: "POST",
    headers: {
      Authorization: `Basic ${credentials}`,
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      redirect_uri: redirectUri,
    }),
  });
  if (!response.ok) throw new Error("TickTick token exchange failed");
  const data = await response.json();
  if (typeof data.access_token !== "string" ||
      !data.access_token.trim()) {
    throw new Error("TickTick returned no access token");
  }
  const tokens = { access_token: data.access_token.trim() };
  if (typeof data.refresh_token === "string" && data.refresh_token.trim()) {
    tokens.refresh_token = data.refresh_token.trim();
  }
  if (Number.isInteger(data.expires_in) && data.expires_in >= 0) {
    tokens.expires_in = data.expires_in;
  }
  return tokens;
}

async function readJson(request) {
  if (Number(request.headers.get("content-length") || 0) > 4096) return null;
  try {
    const raw = await request.text();
    if (raw.length > 4096) return null;
    const body = JSON.parse(raw);
    return body && typeof body === "object" ? body : null;
  } catch {
    return null;
  }
}

function isLocalCallback(value) {
  if (typeof value !== "string" || value.length > 256) return false;
  try {
    const url = new URL(value);
    return url.protocol === "http:" &&
      ["localhost", "127.0.0.1"].includes(url.hostname) &&
      /^\d{1,5}$/.test(url.port) &&
      Number(url.port) > 0 && Number(url.port) <= 65535 &&
      url.pathname === "/oauth/callback/ticktick" &&
      !url.username && !url.password && !url.search && !url.hash;
  } catch {
    return false;
  }
}

function publicCallbackUrl(request, env) {
  const configured = publicCallbackUrlFromEnv(env, request.url);
  if (configured) return configured;
  const url = new URL(request.url);
  if (url.protocol !== "https:") return "";
  return `${url.origin}/callback`;
}

function publicCallbackUrlFromEnv(env, requestUrl) {
  const value = env.TICKTICK_REDIRECT_URI ||
    (requestUrl ? `${new URL(requestUrl).origin}/callback` : "");
  try {
    const url = new URL(value);
    return url.protocol === "https:" && url.pathname === "/callback" &&
      !url.search && !url.hash && !url.username && !url.password
      ? url.toString() : "";
  } catch {
    return "";
  }
}

async function signState(payload, secret) {
  const body = base64UrlEncode(JSON.stringify(payload));
  const signature = await hmac(body, secret);
  return `${body}.${signature}`;
}

async function verifyState(state, secret) {
  if (!secret || typeof state !== "string" || state.length > 2048) return null;
  const separator = state.lastIndexOf(".");
  if (separator <= 0) return null;
  const body = state.slice(0, separator);
  const signature = state.slice(separator + 1);
  if (!await verifyHmac(body, signature, secret)) return null;
  try {
    const payload = JSON.parse(base64UrlDecode(body));
    if (!/^[a-f0-9]{64}$/.test(payload.flow_id || "") ||
        !/^[A-Za-z0-9_-]{32,128}$/.test(payload.local_state || "")) {
      return null;
    }
    return payload;
  } catch {
    return null;
  }
}

async function hmac(value, secret) {
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signature = await crypto.subtle.sign(
    "HMAC", key, new TextEncoder().encode(value));
  return base64UrlEncodeBytes(new Uint8Array(signature));
}

async function verifyHmac(value, signature, secret) {
  try {
    const key = await crypto.subtle.importKey(
      "raw", new TextEncoder().encode(secret),
      { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
    return await crypto.subtle.verify(
      "HMAC", key, base64UrlDecodeBytes(signature),
      new TextEncoder().encode(value));
  } catch {
    return false;
  }
}

function base64UrlEncode(value) {
  return base64UrlEncodeBytes(new TextEncoder().encode(value));
}

function base64UrlEncodeBytes(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replaceAll("+", "-").replaceAll("/", "_")
    .replaceAll("=", "");
}

function base64UrlDecode(value) {
  return new TextDecoder().decode(base64UrlDecodeBytes(value));
}

function base64UrlDecodeBytes(value) {
  const base64 = value.replaceAll("-", "+").replaceAll("_", "/");
  const binary = atob(base64 + "=".repeat((4 - base64.length % 4) % 4));
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}
