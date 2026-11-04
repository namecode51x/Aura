import test from "node:test";
import assert from "node:assert/strict";
import worker from "./worker.mjs";

const env = {
  TICKTICK_CLIENT_ID: "ticktick-client",
  TICKTICK_CLIENT_SECRET: "ticktick-client-secret",
  AURA_BROKER_API_KEY: "broker-api-key-0123456789-abcdefghijklmnop",
  AURA_STATE_SECRET: "separate-state-signing-secret-with-256-bit-entropy",
};

function startRequest(overrides = {}, apiKey = env.AURA_BROKER_API_KEY) {
  return new Request("https://aura-oauth.example.workers.dev/v1/start", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
    },
    body: JSON.stringify({
      flow_id: "a".repeat(64),
      local_state: "local-state-0123456789-abcdefghijklmnopqrstuvwxyz",
      redirect_uri: "http://localhost:8737/oauth/callback/ticktick",
      ...overrides,
    }),
  });
}

test("start requires the private broker key", async () => {
  const response = await worker.fetch(startRequest({}, "wrong-key"), env);
  assert.equal(response.status, 401);
});

test("start creates a signed TickTick authorization request", async () => {
  const response = await worker.fetch(startRequest(), env);
  assert.equal(response.status, 200);
  const { authorize_url: authorizeUrl } = await response.json();
  const authorize = new URL(authorizeUrl);
  assert.equal(authorize.origin, "https://ticktick.com");
  assert.equal(authorize.pathname, "/oauth/authorize");
  assert.equal(authorize.searchParams.get("client_id"), env.TICKTICK_CLIENT_ID);
  assert.equal(
    authorize.searchParams.get("scope"), "tasks:read tasks:write");
  assert.equal(
    authorize.searchParams.get("redirect_uri"),
    "https://aura-oauth.example.workers.dev/callback");
  assert.ok(authorize.searchParams.get("state"));
  assert.equal(response.headers.get("cache-control"), "no-store");
});

test("start rejects non-loopback local callback URLs", async () => {
  const response = await worker.fetch(startRequest({
    redirect_uri: "http://attacker.example/oauth/callback/ticktick",
  }), env);
  assert.equal(response.status, 400);
});

test("callback exchanges code and returns tokens only in the local fragment",
  async (t) => {
    const startResponse = await worker.fetch(startRequest(), env);
    const { authorize_url: authorizeUrl } = await startResponse.json();
    const signedState = new URL(authorizeUrl).searchParams.get("state");
    const originalFetch = globalThis.fetch;
    t.after(() => { globalThis.fetch = originalFetch; });
    let tokenRequest;
    globalThis.fetch = async (url, options) => {
      tokenRequest = { url: String(url), options };
      return Response.json({
        access_token: "private-access-token",
        refresh_token: "private-refresh-token",
        expires_in: 3600,
      });
    };

    const callback = await worker.fetch(new Request(
      "https://aura-oauth.example.workers.dev/callback?" +
      new URLSearchParams({ state: signedState, code: "authorization-code" }),
    ), env);
    assert.equal(callback.status, 302);
    const localUrl = new URL(callback.headers.get("location"));
    assert.equal(localUrl.origin, "http://localhost:8737");
    assert.equal(
      localUrl.pathname, "/oauth/callback/ticktick");
    assert.equal(localUrl.searchParams.get("state"),
      "local-state-0123456789-abcdefghijklmnopqrstuvwxyz");
    assert.equal(localUrl.searchParams.get("code"), null);
    const fragment = new URLSearchParams(localUrl.hash.slice(1));
    assert.equal(fragment.get("access_token"), "private-access-token");
    assert.equal(fragment.get("refresh_token"), "private-refresh-token");
    assert.ok(!localUrl.search.includes("private-access-token"));
    assert.ok(!localUrl.search.includes("private-refresh-token"));
    assert.equal(callback.headers.get("cache-control"), "no-store");
    assert.equal(tokenRequest.url, "https://ticktick.com/oauth/token");
    assert.equal(
      tokenRequest.options.headers.Authorization,
      `Basic ${btoa(env.TICKTICK_CLIENT_ID + ":" +
        env.TICKTICK_CLIENT_SECRET)}`);
    assert.equal(
      new URLSearchParams(tokenRequest.options.body).get("redirect_uri"),
      "https://aura-oauth.example.workers.dev/callback");
  });

test("callback rejects tampered state without contacting TickTick",
  async (t) => {
    const startResponse = await worker.fetch(startRequest(), env);
    const { authorize_url: authorizeUrl } = await startResponse.json();
    const signedState = new URL(authorizeUrl).searchParams.get("state");
    let calls = 0;
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => {
      calls += 1;
      return Response.json({ access_token: "unused" });
    };
    t.after(() => { globalThis.fetch = originalFetch; });
    const callback = await worker.fetch(new Request(
      "https://aura-oauth.example.workers.dev/callback?" +
      new URLSearchParams({
        state: signedState.slice(0, -1) + "x", code: "authorization-code",
      }),
    ), env);
    assert.equal(callback.status, 400);
    assert.equal(calls, 0);
  });

test("start fails explicitly if broker credentials are missing", async () => {
  const { AURA_BROKER_API_KEY: _key, ...incomplete } = env;
  const response = await worker.fetch(startRequest(), incomplete);
  assert.equal(response.status, 503);
});
