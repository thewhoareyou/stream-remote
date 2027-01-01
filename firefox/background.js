/* stream-remote background: native port lifecycle, enrollment, dispatch. */
"use strict";

const NATIVE_APP = "net.stream_remote.bridge";
const MAX_BACKOFF = 120000;

let port = null;
let installationId = null;
let managedTabId = null;
let backoff = 1000;
let generation = 0;

async function getInstallationId() {
  if (installationId) return installationId;
  const s = await browser.storage.local.get("installation_id");
  if (s.installation_id) {
    installationId = s.installation_id;
    return installationId;
  }
  installationId = crypto.randomUUID();
  await browser.storage.local.set({ installation_id: installationId });
  return installationId;
}

function connect() {
  try {
    port = browser.runtime.connectNative(NATIVE_APP);
    if (browser.runtime.lastError)
      console.error("connectNative lastError:", browser.runtime.lastError.message);
  } catch (e) {
    console.error("connectNative threw:", e && e.message);
    scheduleReconnect();
    return;
  }
  port.onDisconnect.addListener(() => {
    const err = browser.runtime.lastError;
    console.error("native port disconnected:", err ? err.message : "clean");
    port = null;
    scheduleReconnect();
  });
  port.onMessage.addListener((msg) => onCommand(msg));
  backoff = 1000;
}

function scheduleReconnect() {
  // Each retry respawns the native helper — a dead controller would
  // otherwise churn a Python process every 30s forever. Jitter keeps
  // several managed profiles from reconnecting in lockstep.
  setTimeout(connect, backoff * (0.75 + Math.random() * 0.5));
  backoff = Math.min(backoff * 2, MAX_BACKOFF);
}

async function onCommand(msg) {
  const { request_id, generation: gen, deadline_ms, ...cmd } = msg;
  console.error("[sr] cmd", cmd.op, "deadline_ms:", deadline_ms);
  if (gen < generation) {
    // stale generation: refuse to replay a command minted by an older
    // controller session. Newer generations are adopted — the port they
    // arrive on is the live one by construction.
    reply(request_id, { status: "rejected", code: "stale_generation",
      message: "Command predates this browser session.", observed: {} });
    return;
  }
  generation = gen;
  const deadline = Date.now() + (deadline_ms || 4000);
  try {
    const result = await dispatch(cmd, deadline);
    reply(request_id, result);
  } catch (e) {
    reply(request_id, { status: "unknown", code: "adapter_error",
      message: String(e && e.message || e), observed: {} });
  }
}

function reply(request_id, result) {
  if (port) {
    try { port.postMessage({ request_id, ...result }); } catch (_) {}
  }
}

/* Managed-tab ownership: one Disney+ tab per browser lifetime. Only
   navigation ops (watch/details) use it — they launch the catalog
   target there. */
async function ownedTab(createIfMissing, url) {
  if (managedTabId !== null) {
    try {
      const t = await browser.tabs.get(managedTabId);
      if (t && t.url && t.url.startsWith("https://www.disneyplus.com/"))
        return t;
    } catch (_) {}
    managedTabId = null;
  }
  const candidates = await browser.tabs.query({
    url: "https://www.disneyplus.com/*" });
  if (candidates.length > 1)
    throw { status: "unknown", code: "ambiguous_target",
            message: "Multiple Disney+ tabs; owner must pick one." };
  if (candidates.length === 1) {
    managedTabId = candidates[0].id;
    return candidates[0];
  }
  if (!createIfMissing) return null;
  const tab = await browser.tabs.create({ url, active: true });
  managedTabId = tab.id;
  return tab;
}

function waitForTabComplete(tabId, deadline) {
  return new Promise((resolve, reject) => {
    const check = () => {
      if (Date.now() > deadline) { reject(new Error("nav_deadline")); return; }
      browser.tabs.get(tabId).then((t) => {
        if (!t) return reject(new Error("tab_gone"));
        if (t.status === "complete") resolve(t); else setTimeout(check, 250);
      }).catch(reject);
    };
    check();
  });
}

async function queryAdapter(tabId, request) {
  return browser.tabs.sendMessage(tabId, request);
}

/* The adapter lives in the tab's document — if the extension reloaded
 * after the document did (every Firefox start temp-loads the add-on),
 * the listener is orphaned: sendMessage says "receiving end does not
 * exist". The only heal is a fresh document: reload once, retry once. */
async function healAdapter(tabId, deadline) {
  await browser.tabs.reload(tabId).catch(() => {});
  await waitForTabComplete(tabId, deadline).catch(() => {});
  // document_idle (adapter injection) can lag status=complete a beat —
  // but bound the settle to the remaining budget.
  const left = deadline - Date.now();
  if (left > 0)
    await new Promise((r) => setTimeout(r, Math.min(800, left)));
}

const NO_LISTENER = /receiving end does not exist|establish connection/i;

/* Hosts that carry the content adapter — commands for "the current
   player" resolve against these only. Every other tab is a background
   tab and is left alone. */
const PLAYER_URLS = [
  "https://www.disneyplus.com/*",
  "https://www.youtube.com/*",
];
let lastPlayerTabId = null;

/* The active player = the injected tab whose adapter reports media.
   Prefer audible+playing, then any playing, then the last player we
   acted on, then any paused player. Two playing players at once is
   genuinely ambiguous unless one is audible. */
async function playerTab() {
  const tabs = [];
  for (const pat of PLAYER_URLS)
    tabs.push(...await browser.tabs.query({ url: pat }).catch(() => []));
  const withMedia = [];
  for (const t of tabs) {
    const st = await queryAdapter(t.id, { type: "observe" })
      .catch(() => null);
    if (st && st.player && st.player !== "none")
      withMedia.push({ t, st });
  }
  if (!withMedia.length) return null;
  const playing = withMedia.filter((x) => x.st.player === "playing");
  const pool = playing.length ? playing : withMedia;
  if (pool.length > 1) {
    const aud = pool.find((x) => x.t.audible);
    if (aud) return aud.t;
    if (playing.length > 1)
      throw { status: "unknown", code: "ambiguous_player",
        message: "Two players are active; point at one first." };
  }
  const last = pool.find((x) => x.t.id === lastPlayerTabId);
  return (last || pool[0]).t;
}

async function dispatch(cmd, deadline) {
  const op = cmd.op;
  const needsNav = op === "watch" || op === "details";
  const url = cmd.title_url;
  // Internal read-only probe (reviewer gates on live playback state) —
  // never reaches the act loop and mutates nothing. Reports the most
  // active player state found across managed tabs.
  if (op === "observe") {
    const tabs = [];
    for (const pat of PLAYER_URLS)
      tabs.push(...await browser.tabs.query({ url: pat }).catch(() => []));
    let best = null, answered = false;
    for (const t of tabs) {
      const st = await queryAdapter(t.id, { type: "observe" })
        .catch(() => null);
      if (st) answered = true;
      if (st && st.player && st.player !== "none") {
        best = st;
        if (st.player === "playing") break;
      }
    }
    if (!best)
      // Player tabs exist but no adapter answered — the listener is
      // orphaned, not absent. That is UNKNOWN, not "no player": the
      // reviewer's idle gate must defer rather than run blind.
      return tabs.length && !answered
        ? { status: "unknown", code: "adapter_absent",
          message: "Player tabs are open but the adapter is not " +
            "answering.", observed: {} }
        : { status: "unavailable", code: "no_managed_tab",
          message: "No managed player is open on this display.",
          observed: {} };
    return { status: "ok", code: "observed", observed: best };
  }
  let tab;
  try {
    tab = needsNav ? await ownedTab(true, url) : await playerTab();
  } catch (e) {
    // playerTab throws a result-shaped object for genuine ambiguity —
    // pass it through rather than mangling it into adapter_error.
    if (e && e.code) return e;
    throw e;
  }

  if (!tab)
    return { status: "unavailable", code: "no_managed_tab",
      message: needsNav
        ? "No Disney+ tab and this command cannot create one."
        : "No managed player is open on this display.",
      observed: {} };
  if (!needsNav) lastPlayerTabId = tab.id;

  await browser.tabs.update(tab.id, { active: true });
  await browser.windows.update(tab.windowId, { focused: true }).catch(() => {});

  if (needsNav) {
    await waitForTabComplete(tab.id, deadline).catch(() => {});
    const expected = cmd.expected_identity || cmd.title;
    let state = await queryAdapter(tab.id,
      { type: "observe", expected }).catch(() => null);
    if (!state) {
      if (Date.now() < deadline)
        await healAdapter(tab.id, deadline);
      state = await queryAdapter(tab.id,
        { type: "observe", expected }).catch(() => null);
    }
    if (!state)
      return { status: "unknown", code: "adapter_absent",
        message: "Content adapter not present on this tab.",
        observed: {} };
    const result = await navigateAndAct(tab.id, cmd, url, state, deadline);
    return result;
  }

  // Non-navigation ops run against the managed tab's adapter — one
  // heal+retry when the listener is genuinely absent (a mid-SPA race
  // also produces this error; the reload is cheap insurance either way).
  for (let attempt = 0; attempt < 2; attempt++) {
    const result = await queryAdapter(tab.id,
      { type: "act", op, seconds: cmd.seconds, points: cmd.points,
        deadline }).catch((e) => e);
    if (!(result instanceof Error) || !NO_LISTENER.test(String(result)))
      return result instanceof Error
        ? { status: "unknown", code: "adapter_error",
            message: String(result), observed: {} }
        : result;
    if (attempt === 0 && Date.now() < deadline)
      await healAdapter(tab.id, deadline);
  }
  return { status: "unknown", code: "adapter_error",
    message: "Could not establish connection. Receiving end does not exist.",
    observed: {} };
}

async function navigateAndAct(tabId, cmd, url, state, deadline) {
  const wantTitle = cmd.title;
  const onSeriesPage = state.page === "series"
    && state.identity_match === true;

  if (!onSeriesPage) {
    // A player for the right title stays in place — resume/verify here
    // rather than navigating away to the series page. Only for watch:
    // details must still navigate to its page, not resume the player.
    if (cmd.op === "watch"
        && state.identity_match === true && state.player !== "none") {
      if (state.player === "playing" && state.player_time != null) {
        // "playing" is a snapshot claim; verify the clock advances
        // before reporting already_playing (frozen video stays paused-
        // false with a stuck clock).
        const t0 = state.player_time;
        await new Promise((r) => setTimeout(r, 1600));
        const again = await queryAdapter(tabId,
          { type: "observe", expected: cmd.expected_identity || wantTitle })
          .catch(() => null);
        if (again && again.player === "playing"
            && again.player_time != null
            && again.player_time > t0 + 0.05) {
          return { status: "ok", code: "already_playing",
            message: `${wantTitle} is already playing.`,
            observed: again };
        }
        if (again) state = again;
      }
      // paused or frozen: act() resumes/verifies in place
      return queryAdapter(tabId,
        { type: "act", op: "watch", deadline,
          expected: cmd.expected_identity || wantTitle });
    }
    const cur = await browser.tabs.get(tabId).catch(() => null);
    if (!cur || !cur.url || !cur.url.startsWith(url))
      await browser.tabs.update(tabId, { url });
    await waitForTabComplete(tabId, deadline).catch(() => {});
    // The SPA mounts its details view well after document-complete —
    // keep observing until it reports the title/controls, leaving ~10s
    // of the deadline for act() to find and click the play control.
    let after = null;
    while (Date.now() < deadline - 10000) {
      after = await queryAdapter(tabId,
        { type: "observe", expected: cmd.expected_identity || wantTitle })
        .catch(() => null);
      if (!after) break;
      if (after.identity_match || after.player !== "none"
          || (after.page === "series" && after.title_hint
              && !/^disney\+/.test(after.title_hint)))
        break;
      await new Promise((r) => setTimeout(r, 500));
    }
    if (!after)
      return { status: "unknown", code: "adapter_absent",
        message: "Page loaded but adapter did not report.", observed: {} };
    state = after;
  }

  if (state.gate)
    return { status: "needs_input", code: state.gate,
      message: `${wantTitle}: manual step needed (${state.gate}).`,
      observed: state };

  if (cmd.op === "details") {
    if (state.identity_match !== true)
      return { status: "unknown", code: "wrong_page",
        message: `Loaded a page but it does not look like ${wantTitle}.`,
        observed: state };
    return { status: "ok", code: "details_shown",
      message: `${wantTitle} details page is showing.`, observed: state };
  }

  // watch: find the verified primary action and verify playback advances
  return queryAdapter(tabId, { type: "act", op: "watch", deadline,
    expected: cmd.expected_identity || wantTitle });
}

connect();
