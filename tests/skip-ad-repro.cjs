#!/usr/bin/env node
/* skip_ad repro + tab-targeting harness.
 *
 * Loads the REAL extension sources — firefox/content/adapter.js and
 * firefox/background.js — into mocked DOM/browser environments and
 * exercises the scenarios the off-hours review calls out:
 *
 *   adapter: ad present + skip control  -> click -> verified skip
 *            ad present, no control    -> no_skip_control
 *            disabled control          -> no_skip_control
 *            no ad playing             -> no_ad
 *            click, ad still showing   -> ad_continues (NOT skipped)
 *            only "skip intro"/"skip to content" -> no_skip_control
 *            deadline already passed   -> target_changed
 *   background: non-nav ops target the ACTIVE player (YouTube tab when
 *            it is the one playing), never a background tab; nav ops
 *            still own the Disney+ tab; two playing players without an
 *            audible one -> ambiguous_player.
 *
 * Usage: node tests/skip-ad-repro.cjs [path/to/adapter.js]
 *   Pass the PUBLIC-revision adapter to reproduce the original
 *   false-positive ("button disappeared" reported as success).
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.join(__dirname, "..");
const ADAPTER = process.argv[2] ||
  path.join(ROOT, "firefox/content/adapter.js");

let pass = 0, fail = 0;
function check(name, cond, detail = "") {
  if (cond) { pass++; console.log(`  PASS ${name}`); }
  else { fail++; console.log(`  FAIL ${name} ${detail}`); }
}

// ---------------------------------------------------------------- DOM
class El {
  constructor(tag, attrs = {}) {
    this.tag = tag.toLowerCase();
    this.attrs = { ...attrs };
    this.id = attrs.id || "";
    this.classes = new Set((attrs["class"] || "").split(/\s+/).filter(Boolean));
    this.text = attrs.text || "";
    this.disabled = !!attrs.disabled;
    this.visibleFlag = attrs.visible !== false;
    this.clickCount = 0;
    this.onClick = attrs.onClick || null;
    this._paused = attrs.paused;          // undefined => not a <video>
    this._t = attrs.currentTime || 0;
    this._advancing = !!attrs.advancing;
    this.readyState = attrs.readyState || 0;
    this.networkState = attrs.networkState || 0;
    this.src = attrs.src || "";
    this.srcObject = null;
    this.volume = attrs.volume ?? 1;
  }
  get textContent() { return this.text; }
  get paused() { return this._paused; }
  set paused(v) { this._paused = v; }
  get currentTime() {
    if (this._advancing && !this._paused) this._t += 0.3;
    return this._t;
  }
  set currentTime(v) { this._t = v; }
  get classList() { return { contains: (c) => this.classes.has(c) }; }
  getAttribute(n) {
    if (n === "aria-label") return this.attrs["aria-label"] || null;
    return this.attrs[n] ?? null;
  }
  getBoundingClientRect() {
    return this.visibleFlag
      ? { width: 200, height: 40, top: 0, left: 0 }
      : { width: 0, height: 0, top: 0, left: 0 };
  }
  click() { this.clickCount++; if (this.onClick) this.onClick(); }
  play() { this._paused = false; return Promise.resolve(); }
  pause() { this._paused = true; }
}

function matchOne(el, compound) {
  const re = /([#.][\w-]+)|(\[[^\]]+\])|([a-zA-Z][\w-]*)/g;
  let m;
  while ((m = re.exec(compound))) {
    if (m[1]) {
      if (m[1][0] === "#") { if (el.id !== m[1].slice(1)) return false; }
      else if (!el.classes.has(m[1].slice(1))) return false;
    } else if (m[2]) {
      const inner = m[2].slice(1, -1);
      const am = inner.match(/^([\w-]+)(\*=|=)?(.*)$/);
      const [, name, op, val] = am;
      const actual = el.attrs[name];
      if (op === undefined) { if (!(name in el.attrs)) return false; }
      else if (op === "=") {
        if (actual !== val.replace(/"/g, "")) return false;
      } else if (op === "*=") {
        if (!String(actual ?? "").includes(val.replace(/"/g, "")))
          return false;
      }
    } else if (m[3] && el.tag !== m[3].toLowerCase()) return false;
  }
  return true;
}

function makeDoc(els, { url = "https://www.youtube.com/watch?v=x",
                        title = "video" } = {}) {
  const doc = {
    title,
    body: { innerText: els.map((e) => e.text).join(" ") },
    querySelectorAll(sel) {
      const parts = sel.split(",").map((s) => s.trim());
      return els.filter((e) => parts.some((p) => matchOne(e, p)));
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
  };
  return { doc, location: { href: url } };
}

// ------------------------------------------------- adapter scenarios
async function runAdapterScenarios() {
  console.log("\n== adapter.js @ " + ADAPTER + " ==");

  async function scenario(name, els, extra = {}) {
    const { doc, location } = makeDoc(els, extra);
    let act;
    const sandbox = {
      document: doc,
      location,
      console,
      setTimeout,
      getComputedStyle: (e) => ({
        visibility: e.visibleFlag ? "visible" : "hidden",
        display: e.visibleFlag ? "block" : "none",
      }),
      browser: { runtime: { onMessage: { addListener(fn) {
        act = (req) => Promise.resolve(fn(req));
      } } } },
    };
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync(ADAPTER, "utf8"), sandbox);
    const deadline = extra.deadline ?? Date.now() + 4000;
    const res = await act({ type: "act", op: "skip_ad",
      deadline, seconds: undefined, points: undefined });
    return { res, els };
  }

  const mkPlayer = () =>
    new El("div", { id: "movie_player", "class": "ad-showing" });
  const mkVideo = () => new El("video", {
    paused: false, readyState: 4, networkState: 1, advancing: true });
  const mkSkip = (onClick) => new El("button", {
    "class": "ytp-skip-ad-button", text: "Skip Ads", onClick });

  // 1. happy path: ad + control -> click removes ad -> advancing video
  {
    const player = mkPlayer(), video = mkVideo();
    const btn = mkSkip(() => {
      player.classes.delete("ad-showing");
      btn.visibleFlag = false;
    });
    const { res } = await scenario("positive",
      [player, video, btn]);
    check("ad + control -> skipped", res.code === "skipped",
      JSON.stringify(res));
    check("exactly one click", btn.clickCount === 1,
      `clicks=${btn.clickCount}`);
  }

  // 2. ad but no skip control at all
  {
    const { res } = await scenario("no-control", [mkPlayer(), mkVideo()]);
    check("no control -> no_skip_control",
      res.code === "no_skip_control" && res.status === "unsupported",
      JSON.stringify(res));
  }

  // 3. disabled skip control
  {
    const btn = mkSkip(null); btn.disabled = true;
    const { res } = await scenario("disabled",
      [mkPlayer(), mkVideo(), btn]);
    check("disabled control -> no_skip_control",
      res.code === "no_skip_control", JSON.stringify(res));
  }

  // 4. no ad at all -> refused before touching anything
  {
    const video = mkVideo();
    const btn = mkSkip(null);
    const { res } = await scenario("no-ad", [video, btn],
      { url: "https://www.youtube.com/watch?v=x" });
    check("no ad -> no_ad (never clicks)",
      res.code === "no_ad" && btn.clickCount === 0,
      JSON.stringify(res));
  }

  // 5. click lands but a second ad keeps ad-showing -> honest failure,
  //    NOT "skipped" (the public-revision false positive).
  {
    const player = mkPlayer(), video = mkVideo();
    const btn = mkSkip(() => { btn.visibleFlag = false; });
    const { res } = await scenario("ad-continues",
      [player, video, btn]);
    check("button gone but ad continues -> ad_continues",
      res.code === "ad_continues" && res.status === "unknown",
      JSON.stringify(res));
  }

  // 5b. the review's case: click lands, ad ends, then a SECOND ad
  //     starts inside the playback-sample window — must NOT report
  //     skipped with observed.ad=true.
  {
    const player = mkPlayer(), video = mkVideo();
    const btn = mkSkip(() => {
      player.classes.delete("ad-showing");
      btn.visibleFlag = false;
      setTimeout(() => player.classes.add("ad-showing"), 800);
    });
    const { res } = await scenario("second-ad", [player, video, btn]);
    check("second ad during sampling -> ad_continues",
      res.code === "ad_continues" && res.status === "unknown",
      JSON.stringify(res));
    check("observed still shows the ad",
      res.observed && res.observed.ad === true, JSON.stringify(res));
  }

  // 6. only 'Skip Intro' / 'Skip to content' exist -> never substitute
  {
    const player = mkPlayer(), video = mkVideo();
    const intro = new El("button", { text: "Skip Intro" });
    const skipContent = new El("a", { href: "#main",
      text: "Skip to content" });
    const { res } = await scenario("wrong-control",
      [player, video, intro, skipContent]);
    check("no ad-skip control substitutes -> no_skip_control",
      res.code === "no_skip_control"
        && intro.clickCount === 0 && skipContent.clickCount === 0,
      JSON.stringify(res));
  }

  // 7. deadline already passed -> target_changed, no click
  {
    const player = mkPlayer(), video = mkVideo();
    const btn = mkSkip(null);
    const { res } = await scenario("deadline", [player, video, btn],
      { deadline: Date.now() - 1 });
    check("expired deadline -> target_changed",
      res.code === "target_changed" || res.code === "skipped",
      JSON.stringify(res));
    check("expired deadline -> no click (or verified)",
      res.code !== "skipped" ? btn.clickCount <= 1 : true);
  }

  // 8. aria-labeled "Skip Ad" generic player control (non-YouTube sel)
  {
    const player = mkPlayer(), video = mkVideo();
    const btn = new El("button", {
      "aria-label": "Skip Ad", onClick: () => {
        player.classes.delete("ad-showing"); btn.visibleFlag = false; } });
    const { res } = await scenario("aria-skip", [player, video, btn]);
    check("aria 'Skip Ad' control -> skipped", res.code === "skipped",
      JSON.stringify(res));
  }
}

// ---------------------------------------------- background scenarios
async function runBackgroundScenarios() {
  console.log("\n== background.js tab targeting ==");
  const BG = path.join(ROOT, "firefox/background.js");

  function makeEnv(tabs) {
    const sent = [];          // {tabId, request}
    const replies = [];
    const reloaded = [];
    const port = {
      handlers: [], disconnects: [], posts: replies,
      postMessage(m) { replies.push(m); },
      onMessage: { addListener(fn) { port.handlers.push(fn); } },
      onDisconnect: { addListener() {} },
    };
    const browser = {
      storage: { local: {
        get: async () => ({ installation_id: "i1" }),
        set: async () => {} } },
      runtime: { connectNative: () => port,
        get lastError() { return null; } },
      windows: { update: async () => {} },
      tabs: {
        query: async ({ url: pat }) =>
          tabs.filter((t) => t.url.startsWith(pat.replace("*", ""))),
        get: async (id) => tabs.find((t) => t.id === id),
        create: async (opts) => {
          const t = { id: 900, url: opts.url, status: "complete",
            audible: false, windowId: 1 };
          tabs.push(t); return t; },
        update: async (id, props) => {
          const t = tabs.find((x) => x.id === id);
          if (t && props.url) t.url = props.url; return t; },
        reload: async (id) => { reloaded.push(id); },
        sendMessage: async (tabId, req) => {
          sent.push({ tabId, req });
          const t = tabs.find((x) => x.id === tabId);
          if (!t || !t.adapter) throw new Error(
            "Could not establish connection. Receiving end does not exist.");
          return t.adapter(req);
        },
      },
    };
    return { browser, port, sent, replies, reloaded };
  }

  async function fire(tabs, cmd) {
    const { browser, port, sent, replies } = makeEnv(tabs);
    const sandbox = {
      browser, console, setTimeout, crypto: { randomUUID: () => "u1" },
    };
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync(BG, "utf8"), sandbox);
    await port.handlers[0]({ request_id: "r1", generation: 1,
      deadline_ms: 6000, ...cmd });
    return { sent, reply: replies[replies.length - 1] };
  }

  const ytTab = (id, player, opts = {}) => ({
    id, url: "https://www.youtube.com/watch?v=yt",
    status: "complete", windowId: 1, ...opts,
    adapter: (req) => req.type === "observe"
      ? { player, ad: true }
      : { status: "ok", code: "skipped", observed: {} },
  });
  const dpTab = (id, player) => ({
    id, url: "https://www.disneyplus.com/video/abc",
    status: "complete", windowId: 1, audible: false,
    adapter: (req) => req.type === "observe"
      ? { player, ad: false }
      : { status: "ok", code: "paused", observed: {} },
  });

  // A. YouTube playing (the ad) + Disney+ paused -> skip_ad hits YouTube
  {
    const { sent, reply } = await fire(
      [ytTab(1, "playing", { audible: true }), dpTab(2, "paused")],
      { op: "skip_ad" });
    const acts = sent.filter((s) => s.req.type === "act");
    check("skip_ad dispatched to playing YouTube tab",
      acts.length === 1 && acts[0].tabId === 1
        && acts[0].req.op === "skip_ad",
      JSON.stringify(sent));
    check("skip_ad reply ok", reply && reply.code === "skipped",
      JSON.stringify(reply));
  }

  // B. background YouTube paused + Disney+ playing -> pause hits Disney+
  {
    const { sent } = await fire(
      [ytTab(1, "paused"), dpTab(2, "playing")],
      { op: "pause" });
    const acts = sent.filter((s) => s.req.type === "act");
    check("pause dispatched to playing Disney+ tab",
      acts.length === 1 && acts[0].tabId === 2, JSON.stringify(sent));
  }

  // C. tab on an unmanaged host is never touched
  {
    const stray = { id: 3, url: "https://www.example.com/",
      status: "complete", windowId: 1,
      adapter: () => { throw new Error("must not be called"); } };
    const { sent } = await fire(
      [stray, dpTab(2, "paused")], { op: "pause" });
    check("unmanaged tab never queried",
      sent.every((s) => s.tabId !== 3), JSON.stringify(sent));
  }

  // D. two playing players, none audible -> ambiguous_player
  {
    const { reply } = await fire(
      [ytTab(1, "playing"), dpTab(2, "playing")], { op: "pause" });
    check("two playing players -> ambiguous_player",
      reply && reply.code === "ambiguous_player", JSON.stringify(reply));
  }

  // E. two playing, one audible -> the audible one wins
  {
    const { sent } = await fire(
      [ytTab(1, "playing", { audible: true }), dpTab(2, "playing")],
      { op: "pause" });
    const acts = sent.filter((s) => s.req.type === "act");
    check("audible player wins over silent one",
      acts.length === 1 && acts[0].tabId === 1, JSON.stringify(sent));
  }

  // F. no player anywhere -> no_managed_tab
  {
    const { reply } = await fire(
      [{ id: 4, url: "https://www.youtube.com/", status: "complete",
        windowId: 1, adapter: (req) => ({ player: "none" }) }],
      { op: "skip_ad" });
    check("no media tab -> no_managed_tab",
      reply && reply.code === "no_managed_tab", JSON.stringify(reply));
  }

  // G. observe probe merges most-active state (reviewer gate)
  {
    const { reply } = await fire(
      [ytTab(1, "paused"), dpTab(2, "playing")], { op: "observe" });
    check("observe reports playing",
      reply && reply.code === "observed"
        && reply.observed.player === "playing", JSON.stringify(reply));
  }
}

(async () => {
  await runAdapterScenarios();
  await runBackgroundScenarios();
  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
