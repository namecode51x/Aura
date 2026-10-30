/* AURA — cliente de la barra flotante.
   Vanilla JS, sin framework ni build. Habla con el proceso AURA solo por
   loopback: un POST /api/send, un stream SSE y un token de arranque leído
   de /api/state (solo mismo origen, así ninguna página externa la maneja).

   La ventana ES la barra (el proceso le quita el marco con Win32). El panel
   de respuesta está oculto hasta que hay algo que decir: la ventana se mide
   al contenido, se centra sola y crece hacia abajo solo cuando hace falta. */

"use strict";

const $ = (sel) => document.querySelector(sel);

const appEl = $("#app");
const logEl = $("#log");
const innerEl = $("#log-inner");
const inputEl = $("#input");
const thinkEl = $("#think-line");
const liveStatusEl = $("#live-status");
const activityFeedEl = $("#activity-feed");
const composerEl = $("#composer");
const barEl = $("#input-box");
const composerError = $("#composer-error");
const panelEl = $("#panel");
const settingsViewEl = $("#settings-view");
const toastsEl = $("#toasts");
const micEl = $("#mic");
const sendEl = $("#send");
const voiceStopEl = $("#voice-stop");
const settingsClose = $("#settings-close");
const themeSelect = $("#theme");
const voiceColorInput = $("#voice-color");
const voiceColorValue = $("#voice-color-value");
const drawerState = $("#drawer-state");
const drawerHotkey = $("#drawer-hotkey");
const drawerBrain = $("#drawer-brain");
const drawerVersion = $("#drawer-version");
const brainProvider = $("#brain-provider");
const brainKey = $("#brain-key");
const brainEye = $("#brain-eye");
const brainSave = $("#brain-save");
const brainTest = $("#brain-test");
const brainForget = $("#brain-forget");
const brainStatus = $("#brain-status");
const notionTarget = $("#notion-target");
const notionClientId = $("#notion-client-id");
const notionClientSecret = $("#notion-client-secret");
const notionOauthSave = $("#notion-oauth-save");
const notionOauthStart = $("#notion-oauth-start");
const notionTargetSave = $("#notion-target-save");
const notionToken = $("#notion-token");
const notionTokenSave = $("#notion-token-save");
const notionTest = $("#notion-test");
const notionForget = $("#notion-forget");
const ticktickTarget = $("#ticktick-target");
const ticktickClientId = $("#ticktick-client-id");
const ticktickClientSecret = $("#ticktick-client-secret");
const ticktickOauthSave = $("#ticktick-oauth-save");
const ticktickOauthStart = $("#ticktick-oauth-start");
const ticktickTargetSave = $("#ticktick-target-save");
const ticktickTest = $("#ticktick-test");
const ticktickForget = $("#ticktick-forget");
const notionRedirectUri = $("#notion-redirect-uri");
const ticktickRedirectUri = $("#ticktick-redirect-uri");
const integrationStatus = $("#integration-status");
const integrationSync = $("#integration-sync");

const SETTINGS_WORDS = ["/settings", "/ajustes", "/config", "/opciones"];

/* false = solo la barra para escribir: no se muestra la conversación (Aura
   responde por voz). Poner true para volver a ver el historial del chat. */
const SHOW_CHAT = false;

let token = null;
let thinking = false;
let listening = false;
let settingsShown = false;

/* ── la ventana: mide el contenido y le pide su alto a AURA ─────────────── */

let fitPending = false;
let lastSent = -1;

/* La barra no se redimensiona sola (la ventana es de AURA, no del
   navegador): la página mide su contenido y le manda el alto exacto al
   proceso, que es quien redimensiona de verdad. Así la barra mide justo lo
   que mide su HTML, sin mínimos ni franjas oscuras. */
function fitWindow() {
  if (fitPending) return;
  fitPending = true;
  requestAnimationFrame(() => {
    fitPending = false;
    let height;
    try {
      height = Math.ceil(appEl.getBoundingClientRect().height);
    } catch (_) {
      return;
    }
    if (!height || height === lastSent) return;   // ya está así: nada
    lastSent = height;
    // CSS px -> píxeles físicos: la ventana se redimensiona en píxeles
    // reales, así el DPI (125%, 150%) no recorta ni deja aire de más.
    postWindow("size", {
      height: Math.round(height * (window.devicePixelRatio || 1)),
      anchor: panelHasContent() ? "top" : "center",
    });
  });
}

if (typeof ResizeObserver === "function") {
  new ResizeObserver(fitWindow).observe(appEl);
}
window.addEventListener("focus", fitWindow);

/* ── render de mensajes ───────────────────────────────────────────────── */

function fmtTime(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("es-DO", { hour: "2-digit", minute: "2-digit" });
}

function panelHasContent() {
  return settingsShown
      || innerEl.children.length > 0
      || thinking
      || composerEl.classList.contains("is-error")
      || toastsEl.children.length > 0;
}

function syncPanel() {
  panelEl.hidden = !panelHasContent();
  settingsViewEl.hidden = !settingsShown;
  fitWindow();
}

function renderMessage({ role, text, ts }, { animate = true } = {}) {
  if (!SHOW_CHAT) return null;     // la conversación no se dibuja: solo la barra
  const safe = ["user", "aura", "system", "error"].includes(role) ? role : "aura";
  // Cada consulta abre un ciclo nuevo: se descarta la respuesta anterior para
  // que la barra vuelva a estar sola antes de mostrar lo siguiente.
  if (safe === "user") innerEl.replaceChildren();

  const node = document.createElement("div");
  node.className = "msg " + safe;
  if (animate) node.classList.add("reveal");

  const body = document.createElement("span");
  body.textContent = text;
  node.appendChild(body);

  const when = fmtTime(ts);
  if (when) {
    const stamp = document.createElement("time");
    stamp.textContent = when;
    node.appendChild(stamp);
  }
  innerEl.appendChild(node);
  logEl.scrollTop = logEl.scrollHeight;
  syncPanel();
  return node;
}

/* ── estado "pensando" (transitions-dev 15-shimmer-text) ───────────────── */

function setThinking(on) {
  thinking = SHOW_CHAT && on;
  if (!SHOW_CHAT) {              // solo la barra: sin línea de "pensando"
    thinkEl.replaceChildren();
    syncPanel();
    return;
  }
  if (on) {
    const el = document.createElement("span");
    el.className = "t-shimmer";
    el.dataset.text = "Aura procesa el comando…";
    el.textContent = "Aura procesa el comando…";
    thinkEl.replaceChildren(el);
    panelEl.hidden = false;
  } else {
    thinkEl.replaceChildren();
  }
  syncPanel();
}

function clearExchange() {
  innerEl.replaceChildren();
  setThinking(false);
  composerErrorClear();
  syncPanel();
}

/* ── ajustes (panel colgado de la barra, se abre con /settings) ────────── */

function settingsShow() {
  settingsShown = true;
  clearExchange();
  refreshBrainStatus();          // por si la clave cambió por chat
  themeSelect.focus({ preventScroll: true });
}

function settingsHide() {
  settingsShown = false;
  syncPanel();
  inputEl.focus();
}

function settingsToggle() {
  if (settingsShown) settingsHide();
  else settingsShow();
}

function isSettingsCommand(text) {
  return SETTINGS_WORDS.includes(text.trim().toLowerCase());
}

/* ── toasts (transitions-dev 22-toast) ─────────────────────────────────── */

function toast(kind, title, detail, holdMs = 3600) {
  const node = document.createElement("div");
  node.className = "t-toast " + kind;

  const head = document.createElement("span");
  head.className = "toast-title";
  head.textContent = title;
  node.appendChild(head);
  if (detail) {
    const body = document.createElement("span");
    body.textContent = detail;
    node.appendChild(body);
  }

  toastsEl.replaceChildren(node);
  syncPanel();
  void node.offsetWidth;          // reflow para que la transición se reproduzca
  node.classList.add("is-open");

  const close = () => {
    node.classList.remove("is-open");
    setTimeout(() => { node.remove(); syncPanel(); }, 400);
  };
  if (holdMs > 0) setTimeout(close, holdMs);
  return close;
}

/* ── confirmaciones de tarea (transitions-dev 10-success-check) ────────── */

function actionToast(payload) {
  const titles = {
    task_created: "Agregada",
    task_done: "Completada",
    task_rescheduled: "Movida",
    brain_ok: "Cerebro conectado",
    brain_fail: "Cerebro falló",
  };
  const kind = titles[payload.kind] ? payload.kind : null;
  if (!kind) return;
  const okKind = payload.kind !== "brain_fail";
  const close = toast(okKind ? "success" : "warn", titles[kind],
                      payload.title || "");
  if (!okKind) return;
  const check = document.createElement("span");
  check.className = "t-success-check";
  check.dataset.state = "out";
  check.setAttribute("aria-hidden", "true");
  check.innerHTML =
    '<svg viewBox="0 0 32 32" width="16" height="16" fill="none">' +
    '<path d="M7 16 L13 22 L27 8" stroke="var(--ok)" stroke-width="2.6" ' +
    'stroke-linecap="round" stroke-linejoin="round"/></svg>';
  document.querySelector(".t-toast")?.prepend(check);
  const path = check.querySelector("svg path");
  if (path && typeof path.getTotalLength === "function") {
    const len = Math.ceil(path.getTotalLength()) + 1;
    path.style.strokeDasharray = String(len);
    path.style.strokeDashoffset = String(len);
  }
  void check.offsetWidth;
  check.dataset.state = "in";
  setTimeout(close, 3200);
}

/* ── error del compositor (transitions-dev 12-error-state-shake) ───────── */

let revertTimer = null;

function composerErrorShow(message) {
  composerError.textContent = message;
  composerEl.classList.add("is-error");
  barEl.classList.add("is-error");
  barEl.classList.remove("is-shaking");
  void barEl.offsetWidth;
  barEl.classList.add("is-shaking");
  setTimeout(() => barEl.classList.remove("is-shaking"), 300);
  syncPanel();
  if (revertTimer) clearTimeout(revertTimer);
  revertTimer = setTimeout(() => {
    revertTimer = null;
    composerEl.classList.remove("is-error");
    barEl.classList.remove("is-error");
    syncPanel();
  }, 3300);
}

function composerErrorClear() {
  if (revertTimer) {
    clearTimeout(revertTimer);
    revertTimer = null;
  }
  composerEl.classList.remove("is-error");
  barEl.classList.remove("is-error");
}

/* ── transporte ────────────────────────────────────────────────────────── */

async function apiPost(path, body) {
  const resp = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-AURA-Token": token || "" },
    body: JSON.stringify(body || {}),
  });
  if (!resp.ok && resp.status === 403) {
    composerErrorShow("La sesión expiró; recarga la ventana.");
  }
  return resp.ok;
}

function postWindow(action, extra) {
  // Sin credencial no se manda nada: /api/state la trae al arrancar y los
  // reintentos de boot() vuelven a ajustar la ventana. Así una llamada de
  // fondo nunca pinta el aviso de "sesión expirada" encima de la barra.
  if (!token) return;
  apiPost("/api/window", Object.assign({ action }, extra || {}));
}

/* ── entrada y salida de la barra ─────────────────────────────────────────
   La ventana del sistema aparece/desaparece de golpe, así que la animación
   vive en el HTML: entrada con las keyframes bar-enter y salida con
   .bar-exit antes de pedirle a AURA que esconda la ventana. El atajo
   (evento "focus") re-reproduce la entrada para que siempre sienta viva. */

const BAR_EXIT_MS = 170;      // sincronizado con la duración de bar-exit

function closeBar() {
  if (document.body.dataset.closing === "1") return;
  document.body.dataset.closing = "1";
  appEl.classList.add("bar-exit");
  setTimeout(() => {
    postWindow("hide");
    setTimeout(() => {                 // queda listo para el próximo show
      appEl.classList.remove("bar-exit");
      document.body.dataset.closing = "0";
    }, 60);
  }, BAR_EXIT_MS);
}

function playEntrance() {
  document.body.dataset.closing = "0";
  appEl.classList.remove("bar-exit", "bar-enter-replay");
  void appEl.offsetWidth;              // reinicia la animación del CSS
  appEl.classList.add("bar-enter-replay");
}

function send() {
  const text = inputEl.value.trim();
  if (!text) {
    composerErrorShow("Escribe un comando primero.");
    inputEl.focus();
    return;
  }
  if (isSettingsCommand(text)) {
    // /settings abre (o cierra) los ajustes; no viaja al cerebro.
    composerErrorClear();
    inputEl.value = "";
    autosize();
    if (settingsShown) settingsHide();
    else settingsShow();
    return;
  }
   composerErrorClear();
   inputEl.value = "";
   autosize();
   setThinking(true);
   apiPost("/api/send", { text });
   closeBar();  // "enviar y cerrar": la barra se va con su animacion
   // (la respuesta llega por voz; con el atajo vuelve a abrirse)
 }

/* ── actividad en vivo (compacta, sin historial en la barra) ───────────── */

const ACTIVITY_LIMIT = 5;

function pushActivity(item) {
  if (!item || !item.text || !activityFeedEl) return;
  const row = document.createElement("div");
  row.className = "activity-row" +
    (item.kind === "proactive" ? " proactive" : "");
  const dot = document.createElement("span");
  dot.className = "activity-dot";
  if (item.verified) dot.classList.add("verified");
  if (item.delivery === "deferred" || item.delivery === "notified") {
    dot.classList.add("deferred");
  }
  const text = document.createElement("span");
  text.className = "activity-text";
  text.textContent = String(item.text);
  row.append(dot, text);
  activityFeedEl.prepend(row);
  while (activityFeedEl.children.length > ACTIVITY_LIMIT) {
    activityFeedEl.lastElementChild.remove();
  }
}

function setLiveStatus(line) {
  if (liveStatusEl) liveStatusEl.textContent = line || "";
}

/* ── stream de eventos ─────────────────────────────────────────────────── */

function connectStream() {
  const es = new EventSource("/api/stream");
  es.addEventListener("msg", (ev) => {
    try {
      const payload = JSON.parse(ev.data);
      renderMessage(payload, { animate: payload.role !== "user" });
    } catch (_) { /* evento malformado: se ignora */ }
    if (thinking) setThinking(false);
  });
  es.addEventListener("status", (ev) => {
    try {
      drawerState.textContent = JSON.parse(ev.data).line || "—";
    } catch (_) {}
  });
  es.addEventListener("listening", (ev) => {
    try { applyListening(!!JSON.parse(ev.data).on); } catch (_) {}
  });
  es.addEventListener("activity", (ev) => {
    try { pushActivity(JSON.parse(ev.data)); } catch (_) {}
  });
  es.addEventListener("narration", (ev) => {
    try { setLiveStatus(JSON.parse(ev.data).line); } catch (_) {}
  });
  es.addEventListener("settings", (ev) => {
    try {
      const patch = JSON.parse(ev.data);
      if (patch.theme) applyTheme(patch.theme);
      if (patch.voice_color) applyVoiceColor(patch.voice_color);
      if (patch.brain_ready !== undefined) {
        drawerBrain.textContent = patch.brain_ready ? "conectado" : "sin clave";
      }
      if (patch.panel === "open") {
        // escrito "/settings" (o sus primos) desde la barra nativa
        if (!settingsShown) settingsShow();
      }
    } catch (_) {}
  });
  es.addEventListener("action", (ev) => {
    try { actionToast(JSON.parse(ev.data)); } catch (_) {}
  });
  es.addEventListener("focus", () => {
    // El atajo siempre devuelve la barra a su estado limpio: solo la barra.
    settingsShown = false;
    clearExchange();
    lastSent = -1;               // el proceso pudo cambiar de tamaño dormida
    window.focus();
    inputEl.focus();
    inputEl.select();
    document.title = "AURA";
    fitWindow();
    playEntrance();              // re-anima la entrada al volver con el atajo
  });
}

/* ── ajustes y lectura de estado ───────────────────────────────────────── */

function applySettings(state) {
  applyTheme(state.theme || "night");
  applyVoiceColor(state.voice_color || "#ffb457");

  if (themeSelect) themeSelect.value = state.theme || "night";
  if (voiceColorInput) voiceColorInput.value = state.voice_color || "#ffb457";
  if (voiceColorValue) voiceColorValue.textContent = state.voice_color || "#ffb457";
}

function applyLiveState(state) {
  drawerHotkey.textContent = state.hotkey || "—";
  drawerState.textContent = state.status || "—";
  drawerVersion.textContent = state.version || "—";
  drawerBrain.textContent = state.brain_ready ? "conectado" : "sin clave";
}

function applyTheme(name) {
  document.body.dataset.theme = name;
}

function applyVoiceColor(color) {
  document.documentElement.style.setProperty("--voice-color", color);
  if (voiceColorValue) voiceColorValue.textContent = color;
}

function applyListening(on) {
  listening = on;
  micEl.classList.toggle("is-listening", listening);
  micEl.setAttribute("aria-pressed", String(listening));
  micEl.textContent = listening ? "🔇" : "🎙";
  micEl.setAttribute("aria-label",
    listening ? "Apagar el micrófono" : "Encender el micrófono");
}

async function saveSetting(key, value) {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-AURA-Token": token || "" },
    body: JSON.stringify({ key, value }),
  });
}

const connectionWaveControls = [
  ["#connection-wave-enabled", "connection_wave_enabled", Boolean],
  ["#connection-wave-play-on", "connection_wave_play_on", String],
  ["#connection-wave-duration", "connection_wave_duration", String],
  ["#connection-wave-origin", "connection_wave_origin", String],
  ["#connection-wave-monitors", "connection_wave_monitors", String],
  ["#connection-wave-sound", "connection_wave_sound", Boolean],
  ["#connection-wave-status-text", "connection_wave_status_text", Boolean],
];

function applyConnectionWaveSettings(state) {
  for (const [selector, key, parse] of connectionWaveControls) {
    const el = $(selector);
    if (!el || state[key] === undefined || state[key] === null) continue;
    if (el.type === "checkbox") el.checked = Boolean(state[key]);
    else el.value = state[key];
  }
}

for (const [selector, key, parse] of connectionWaveControls) {
  const el = $(selector);
  if (!el) continue;
  el.addEventListener("change", () => {
    const value = el.type === "checkbox" ? el.checked : parse(el.value);
    saveSetting(key, value);
  });
}

/* ── Spotify: integración y automatización del botón Play ─────────────── */

const spotifyControls = [
  ["#spotify-integration-enabled", "spotify_integration_enabled", Boolean],
  ["#spotify-ui-automation", "spotify_ui_automation", Boolean],
  ["#spotify-uri-variant", "spotify_uri_variant", String],
];

function applySpotifySettings(state) {
  for (const [selector, key, parse] of spotifyControls) {
    const el = $(selector);
    if (!el || state[key] === undefined || state[key] === null) continue;
    if (el.type === "checkbox") el.checked = Boolean(state[key]);
    else el.value = state[key];
  }
}

for (const [selector, key, parse] of spotifyControls) {
  const el = $(selector);
  if (!el) continue;
  el.addEventListener("change", () => {
    const value = el.type === "checkbox" ? el.checked : parse(el.value);
    saveSetting(key, value);
  });
}

/* ── cerebro IA: la clave se pega aquí (o se guarda por chat) ──────────── */

const BRAIN_NAMES = { groq: "Groq", openrouter: "OpenRouter",
                      elevenlabs: "ElevenLabs", openai: "OpenAI" };
const BRAIN_HINTS = { groq: "gsk_…", openrouter: "sk-or-…",
                      elevenlabs: "sk_…", openai: "sk-…" };

let forgetArmed = false;
let forgetTimer = 0;

function renderBrainStatus(providers) {
  brainStatus.replaceChildren(...Object.keys(BRAIN_NAMES).map((id) => {
    const has = !!(providers && providers[id]);
    const pill = document.createElement("span");
    pill.className = "brain-pill" + (has ? " has-key" : "");
    pill.textContent = BRAIN_NAMES[id] + (has ? " ✓" : " —");
    return pill;
  }));
}

async function refreshBrainStatus() {
  try {
    const resp = await fetch("/api/api_key");
    renderBrainStatus((await resp.json()).providers);
  } catch (_) { /* el panel funciona igual sin esto */ }
}

function brainHint() {
  brainKey.placeholder = BRAIN_HINTS[brainProvider.value] || "clave…";
}

async function brainPost(payload) {
  const resp = await fetch("/api/api_key", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-AURA-Token": token || "" },
    body: JSON.stringify(payload),
  });
  let data = {};
  try { data = await resp.json(); } catch (_) {}
  return { ok: resp.ok, status: resp.status, data };
}

function brainEyeSet(show) {
  brainKey.type = show ? "text" : "password";
  brainEye.classList.toggle("is-on", show);
  brainEye.setAttribute("aria-pressed", String(show));
}

async function saveBrainKey() {
  const provider = brainProvider.value;
  const key = (brainKey.value || "").trim();
  if (key.length < 8) {
    toast("warn", "La clave es muy corta", "revisa el pegado", 3200);
    brainKey.focus();
    return;
  }
  const { ok, status, data } = await brainPost({ provider, key });
  if (!ok) {
    toast("warn", "No se pudo guardar", data.error || ("HTTP " + status), 4200);
    return;
  }
  brainKey.value = "";
  brainEyeSet(false);
  renderBrainStatus(data.providers);
  toast("success", "Clave de " + BRAIN_NAMES[provider] + " guardada",
        "Administrador de credenciales · «Probar» para chequear", 4200);
}

function forgetDisarm() {
  forgetArmed = false;
  clearTimeout(forgetTimer);
  brainForget.classList.remove("is-armed");
  brainForget.textContent = "Borrar";
}

async function forgetBrainKey() {
  const provider = brainProvider.value;
  if (!forgetArmed) {              // primer clic: el segundo confirma
    forgetArmed = true;
    brainForget.classList.add("is-armed");
    brainForget.textContent = "¿Seguro?";
    forgetTimer = setTimeout(forgetDisarm, 4000);
    return;
  }
  forgetDisarm();
  const { ok, status, data } = await brainPost({ provider, delete: true });
  if (!ok) {
    toast("warn", "No se pudo borrar", data.error || ("HTTP " + status), 4200);
    return;
  }
  renderBrainStatus(data.providers);
  toast("info", "Clave de " + BRAIN_NAMES[provider],
        data.removed ? "borrada del Credential Manager"
                     : "no había clave guardada", 3600);
}

brainProvider.addEventListener("change", brainHint);
brainSave.addEventListener("click", saveBrainKey);
brainEye.addEventListener("click", () => {
  brainEyeSet(brainKey.type === "password");
  brainKey.focus();
});
brainKey.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    saveBrainKey();
  }
});
brainForget.addEventListener("click", forgetBrainKey);
brainTest.addEventListener("click", () => {
  // Transparente: manda el mismo comando que si lo escribieras en la barra.
  settingsHide();
  inputEl.value = "prueba el cerebro";
  send();
});

/* ── Notion / TickTick: credentials never return from the local API ─────── */

const INTEGRATION_NAMES = { notion: "Notion", ticktick: "TickTick" };

function renderIntegrationStatus(providers) {
  integrationStatus.replaceChildren(...Object.keys(INTEGRATION_NAMES).map((id) => {
    const provider = (providers && providers[id]) || {};
    const pill = document.createElement("span");
    pill.className = "brain-pill" +
      (provider.connected ? " has-key" : "");
    const state = provider.pending ? "esperando navegador"
      : provider.connected ? "conectado"
        : provider.authorized ? "autorizado · falta destino"
          : provider.oauth_ready ? "listo para conectar" : "configurar";
    pill.textContent = INTEGRATION_NAMES[id] + " · " + state;
    return pill;
  }));
}

async function refreshIntegrations() {
  try {
    const response = await fetch("/api/integrations");
    if (!response.ok) throw new Error("HTTP " + response.status);
    const data = await response.json();
    renderIntegrationStatus(data.providers);
    notionTarget.value = (data.providers.notion || {}).target_id || "";
    ticktickTarget.value = (data.providers.ticktick || {}).target_id || "";
    notionRedirectUri.textContent =
      (data.providers.notion || {}).redirect_uri || "no disponible";
    ticktickRedirectUri.textContent =
      (data.providers.ticktick || {}).redirect_uri || "no disponible";
    notionOauthStart.disabled = !(data.providers.notion || {}).oauth_ready ||
      !!(data.providers.notion || {}).pending;
    ticktickOauthStart.disabled = !(data.providers.ticktick || {}).oauth_ready ||
      !!(data.providers.ticktick || {}).pending;
    return data.providers;
  } catch (_) {
    integrationStatus.textContent = "No se pudo leer el estado";
    return null;
  }
}

async function integrationPost(payload) {
  const response = await fetch("/api/integrations", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-AURA-Token": token || "" },
    body: JSON.stringify(payload),
  });
  let data = {};
  try { data = await response.json(); } catch (_) {}
  return { ok: response.ok, status: response.status, data };
}

async function configureOAuth(service, clientIdInput, clientSecretInput,
                              targetInput) {
  const clientId = (clientIdInput.value || "").trim();
  const clientSecret = (clientSecretInput.value || "").trim();
  if (!clientId || clientSecret.length < 8) {
    toast("warn", "Falta la configuración OAuth",
          "revisa el Client ID y el Client Secret", 3800);
    (clientId ? clientSecretInput : clientIdInput).focus();
    return;
  }
  const { ok, status, data } = await integrationPost({
    integration: service,
    action: "configure_oauth",
    client_id: clientId,
    client_secret: clientSecret,
    target_id: (targetInput.value || "").trim(),
  });
  if (!ok) {
    toast("warn", "No se pudo guardar",
          data.error || ("HTTP " + status), 4200);
    return;
  }
  clientSecretInput.value = "";
  renderIntegrationStatus(data.providers);
  await refreshIntegrations();
  toast("success", "Configuración de " + INTEGRATION_NAMES[service] + " guardada",
        "se almacenó en el Administrador de credenciales", 3800);
}

async function startOAuth(service) {
  const { ok, status, data } = await integrationPost({
    integration: service, action: "oauth_start",
  });
  if (!ok) {
    toast("warn", "No se pudo abrir el inicio de sesión",
          data.error || ("HTTP " + status), 4600);
    return;
  }
  toast("info", "Continúa en el navegador",
        "esperando la autorización de " + INTEGRATION_NAMES[service], 4000);
  const deadline = Date.now() + 10 * 60 * 1000;
  const poll = async () => {
    const providers = await refreshIntegrations();
    if (!providers) return;
    const provider = providers[service] || {};
    if (!provider.pending) {
      if (provider.authorized) {
        toast("success", INTEGRATION_NAMES[service] + " autorizado",
              provider.connected ? "cuenta conectada" :
                "ahora indica el destino de tareas", 4000);
      } else {
        toast("info", "Autorización detenida",
              "puedes volver a intentarlo cuando quieras", 3800);
      }
      return;
    }
    if (Date.now() >= deadline) {
      toast("warn", "Tiempo de autorización agotado",
            "puedes volver a abrir el navegador e intentarlo de nuevo", 4200);
      return;
    }
    window.setTimeout(poll, 1800);
  };
  window.setTimeout(poll, 1800);
}

async function saveIntegrationTarget(service, targetInput) {
  const { ok, status, data } = await integrationPost({
    integration: service,
    action: "save_target",
    target_id: (targetInput.value || "").trim(),
  });
  if (!ok) {
    toast("warn", "No se pudo guardar el destino",
          data.error || ("HTTP " + status), 4200);
    return;
  }
  await refreshIntegrations();
  toast("success", "Destino de " + INTEGRATION_NAMES[service] + " guardado",
        "usa Probar para verificar los permisos", 3800);
}

async function testIntegration(service) {
  const { ok, status, data } = await integrationPost({
    integration: service, action: "test",
  });
  if (!ok) {
    toast("warn", "Falló la prueba de " + INTEGRATION_NAMES[service],
          data.error || ("HTTP " + status), 4600);
    return;
  }
  toast("success", INTEGRATION_NAMES[service] + " responde",
        "permisos y destino verificados", 3600);
}

async function disconnectIntegration(service) {
  if (!window.confirm("¿Borrar la credencial de " +
      INTEGRATION_NAMES[service] + " de Windows?")) return;
  const { ok, status, data } = await integrationPost({
    integration: service, action: "delete",
  });
  if (!ok) {
    toast("warn", "No se pudo desconectar",
          data.error || ("HTTP " + status), 4200);
    return;
  }
  renderIntegrationStatus(data.providers);
  toast("info", INTEGRATION_NAMES[service] + " desconectado",
        data.removed ? "credencial borrada" : "no había credencial guardada",
        3600);
}

notionOauthSave.addEventListener("click", () =>
  configureOAuth("notion", notionClientId, notionClientSecret, notionTarget));
notionOauthStart.addEventListener("click", () => startOAuth("notion"));
notionTargetSave.addEventListener("click", () =>
  saveIntegrationTarget("notion", notionTarget));
notionTest.addEventListener("click", () => testIntegration("notion"));
notionForget.addEventListener("click", () => disconnectIntegration("notion"));
notionTokenSave.addEventListener("click", async () => {
  // Camino SIN OAuth: token de integracion interna de Notion. El server
  // lo guarda en Credential Manager (nunca en settings ni logs).
  const tokenValue = (notionToken.value || "").trim();
  const targetId = (notionTarget.value || "").trim();
  if (tokenValue.length < 8 || !targetId) {
    toast("warn", "Falta información",
          tokenValue.length < 8
            ? "pega el Secret de la integración" : "falta el ID de la fuente",
          3800);
    return;
  }
  const { ok, status, data } = await integrationPost({
    integration: "notion", action: "save",
    token: tokenValue, target_id: targetId,
  });
  if (!ok) {
    toast("warn", "No se pudo guardar el token",
          data.error || ("HTTP " + status), 4200);
    return;
  }
  notionToken.value = "";     // el Secret NUNCA queda en la página
  await refreshIntegrations();
  toast("info", "Token guardado",
        "prueba la conexión o sincroniza ahora", 3600);
});
ticktickOauthSave.addEventListener("click", () =>
  configureOAuth("ticktick", ticktickClientId, ticktickClientSecret,
                 ticktickTarget));
ticktickOauthStart.addEventListener("click", () => startOAuth("ticktick"));
ticktickTargetSave.addEventListener("click", () =>
  saveIntegrationTarget("ticktick", ticktickTarget));
ticktickTest.addEventListener("click", () => testIntegration("ticktick"));
ticktickForget.addEventListener("click", () => disconnectIntegration("ticktick"));
integrationSync.addEventListener("click", async () => {
  const { ok, status, data } = await integrationPost({ action: "sync" });
  if (!ok) {
    toast("warn", "No se pudo iniciar la sincronización",
          data.error || ("HTTP " + status), 4200);
    return;
  }
  settingsHide();
  toast("info", "Sincronización iniciada",
        "el resultado aparecerá en el chat", 3600);
});

/* ── arranque ──────────────────────────────────────────────────────────── */

function autosize() {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 84) + "px";
}

/* ── voz y animación: ajustes que se guardan al soltar el control ─────── */

const voiceControls = [
  ["#tts-engine", "tts_engine", String, null],
  ["#edge-voice", "edge_voice", String, null],
  ["#edge-speed", "edge_speed", Number, "#edge-speed-value"],
  ["#edge-pitch", "edge_pitch", Number, "#edge-pitch-value"],
  ["#tts-volume", "tts_volume", Number, "#tts-volume-value"],
  ["#overlay-style", "overlay_style", String, null],
  ["#overlay-position", "overlay_position", String, null],
];

function showVoiceValue(el, out, key) {
  if (!out) return;
  out.textContent = key === "tts_volume"
    ? String(Math.round(Number(el.value) * 100))
    : String(el.value);
}

function applyVoiceSettings(state) {
  for (const [sel, key, , outSel] of voiceControls) {
    const el = $(sel);
    if (!el || state[key] === undefined || state[key] === null) continue;
    el.value = state[key];
    showVoiceValue(el, outSel ? $(outSel) : null, key);
  }
}

for (const [sel, key, parse, outSel] of voiceControls) {
  const el = $(sel);
  if (!el) continue;
  const out = outSel ? $(outSel) : null;
  el.addEventListener("input", () => showVoiceValue(el, out, key));
  el.addEventListener("change", () => saveSetting(key, parse(el.value)));
}

async function boot() {
  try {
    const resp = await fetch("/api/state");
    const state = await resp.json();
    token = state.token || null;
    applySettings(state);
    applyVoiceSettings(state);
    applyConnectionWaveSettings(state);
    applySpotifySettings(state);
    applyLiveState(state);
    refreshBrainStatus();
    refreshIntegrations();
    if (location.hash === "#settings" || location.hash === "#ajustes") {
      // deep-link desde la barra nativa / bandeja: ajustes DIRECTO en la
      // seccion de integraciones (la bandeja y el panel enlazan aqui).
      settingsShow();
      const integrations = document.querySelector(".integration-provider");
      if (integrations) integrations.scrollIntoView({ block: "start" });
    }
    brainHint();
  } catch (_) {
    toast("warn", "El proceso AURA no responde", "arráncalo de la bandeja", 0);
  }

  connectStream();
  autosize();
  syncPanel();
  // La ventana la abre el proceso con un tamaño aproximado: se reintenta el
  // ajuste hasta que la barra quede exacta (y centrada mientras esté sola).
  [0, 250, 700, 1400, 2600].forEach((ms) => setTimeout(() => {
    lastSent = -1;
    fitWindow();
  }, ms));
  inputEl.focus();
}

/* ── cableado de entrada ───────────────────────────────────────────────── */

composerEl.addEventListener("submit", (ev) => {
  ev.preventDefault();
  send();
});

inputEl.addEventListener("input", () => {
  composerErrorClear();
  autosize();
  fitWindow();
});
inputEl.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) {
    ev.preventDefault();
    send();
  }
});

// clic en el cuerpo de la barra (no en los botones) enfoca el campo
barEl.addEventListener("click", (ev) => {
  if (ev.target.closest("button")) return;
  inputEl.focus();
});

document.addEventListener("keydown", (ev) => {
  // Ctrl + , abre y cierra los ajustes (igual que escribir /settings)
  if ((ev.ctrlKey || ev.metaKey) && (ev.key === "," || ev.code === "Comma")) {
    ev.preventDefault();
    settingsToggle();
    return;
  }
  if (ev.key !== "Escape") return;
  if (settingsShown) {
    settingsHide();
    return;
  }
  // Escape directo: limpia lo que haya y cierra la barra (una sola vez)
  if (inputEl.value) {
    inputEl.value = "";
    autosize();
    composerErrorClear();
    fitWindow();
  }
  if (innerEl.children.length || thinking
      || composerEl.classList.contains("is-error")) {
    clearExchange();
  }
  closeBar();
});

// Clic FUERA de la barra (la ventana pierde el foco): se cierra con
// animación, siempre, sin importar si hay respuesta visible.
window.addEventListener("blur", () => {
  closeBar();
});

sendEl.addEventListener("click", (ev) => {
  ev.preventDefault();
  send();
});
voiceStopEl.addEventListener("click", () => {
  apiPost("/api/voice_stop");
});
micEl.addEventListener("click", () => {
  applyListening(!listening);
  apiPost("/api/stt_toggle", { listening });
});

/* ── cableado de ajustes ───────────────────────────────────────────────── */

settingsClose.addEventListener("click", settingsHide);
themeSelect.addEventListener("change", async (ev) => {
  await saveSetting("theme", ev.target.value);
  applyTheme(ev.target.value);
  toast("info", "Tema", ev.target.value, 1500);
});
voiceColorInput.addEventListener("input", async (ev) => {
  applyVoiceColor(ev.target.value);
  await saveSetting("voice_color", ev.target.value);
});

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot);
} else {
  boot();
}
