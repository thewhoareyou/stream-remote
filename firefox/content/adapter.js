/* stream-remote Disney+ adapter — runs as an isolated content script.
   Reports state and performs verified controls only; the background
   script owns navigation decisions. */
"use strict";

const EXPECTED_TITLE_HINTS = ["bluey"];   // fallback when no expected sent

function visible(el) {
  if (!el) return false;
  const r = el.getBoundingClientRect();
  const cs = getComputedStyle(el);
  return r.width > 0 && r.height > 0 && cs.visibility !== "hidden"
    && cs.display !== "none";
}

function byAccName(names) {
  // accessible-name match on buttons/links — locale-checked labels
  const want = names.map((n) => n.toLowerCase());
  for (const el of document.querySelectorAll(
      "button, [role=button], a[href]")) {
    const label = ((el.getAttribute("aria-label") || "") + " " +
                   (el.textContent || "")).trim().toLowerCase();
    if (want.some((w) => label.includes(w)) && visible(el)
        && !el.disabled) return el;
  }
  return null;
}

/* YouTube marks ad playback on the player element and mounts overlay
   nodes while an ad runs. Both signals are DOM-observable — use them
   instead of guessing from pixels. */
const AD_SEL = ".ytp-skip-ad-button, .ytp-ad-skip-button, " +
  ".ytp-ad-skip-button-modern";

function adShowing() {
  const p = document.querySelector("#movie_player");
  if (p && p.classList.contains("ad-showing")) return true;
  return !!document.querySelector(
    ".ytp-ad-player-overlay, .ytp-ad-player-overlay-layout");
}

function detectGate() {
  const body = (document.body && document.body.innerText || "")
    .toLowerCase();
  if (/sign in|log in|logg? ?in/.test(body) &&
      !document.querySelector("video"))
    return "sign_in";
  if (/who'?s watching|choose your profile|select profile/.test(body))
    return "profile_picker";
  if (/enter your pin|parental controls/.test(body))
    return "pin_gate";
  if (/something went wrong|error code/.test(body) &&
      document.querySelector("video") === null)
    return "error_page";
  return null;
}

function hasMedia(v) {
  return v.readyState >= 1 || v.networkState >= 1 || !!v.src || !!v.srcObject;
}

function primaryVideo() {
  const vids = [...document.querySelectorAll("video")].filter(visible);
  if (!vids.length) return null;
  // Disney+ mounts an empty placeholder shell next to the real stream:
  // prefer videos that actually carry media, then largest.
  vids.sort((a, b) =>
    (hasMedia(b) - hasMedia(a)) ||
    (b.getBoundingClientRect().width * b.getBoundingClientRect().height -
     a.getBoundingClientRect().width * a.getBoundingClientRect().height));
  return vids[0];
}

function classify(expected) {
  const url = location.href.toLowerCase();
  const h1 = [...document.querySelectorAll("h1, [data-testid*=title]")]
    .map((e) => (e.textContent || "").trim().toLowerCase()).join(" ");
  const titleText = (document.title || "").toLowerCase() + " " + h1;
  // An expected identity from the command REPLACES the default hints —
  // a Bluey page must not verify as "the office".
  const hints = expected ? [String(expected).toLowerCase()]
                         : EXPECTED_TITLE_HINTS;
  const identity = hints.some((t) => titleText.includes(t));

  const gate = detectGate();
  const video = primaryVideo();
  const kind = /series|entity|browse/.test(url) ? "series" :
               /play|video|watch/.test(url) ? "player" : "other";
  const page = video ? "player" : (kind === "series" ? "series" : "other");

  return {
    page,
    url_kind: kind,
    identity_match: identity,
    gate,
    player: video ? (video.paused ? "paused" : "playing") : "none",
    player_time: video ? video.currentTime : null,
    ad: adShowing(),
    title_hint: titleText.slice(0, 80)
  };
}

/* Verify the media clock advances: sample currentTime twice. */
async function advancing(video, ms = 1600, samples = 3) {
  const times = [];
  for (let i = 0; i < samples; i++) {
    times.push(video.currentTime);
    await new Promise((r) => setTimeout(r, ms / samples));
  }
  return times[times.length - 1] > times[0] + 0.05;
}

async function act(op, args) {
  const deadline = args.deadline || (Date.now() + 4000);
  const remain = () => Math.max(0, deadline - Date.now());
  const expected = args.expected || null;
  const title = expected || "the video";
  const obs = () => classify(expected);
  const state = obs();

  if (state.gate)
    return { status: "needs_input", code: state.gate,
      message: `Manual step needed (${state.gate}).`, observed: state };

  const video = primaryVideo();

  // Success for targeted ops (watch/details) requires the page to
  // actually be the requested title — a playing video for a DIFFERENT
  // show is not a successful "watch the office".
  const verified = (status, code, message) => {
    const o = obs();
    if (o.identity_match !== true)
      return { status: "unknown", code: "wrong_title",
        message: `Playing, but the page looks like a different title ` +
          `(${o.title_hint || "unidentified"}).`, observed: o };
    return { status, code, message, observed: o };
  };

  if (op === "watch") {
    if (video && !video.paused && await advancing(video))
      return verified("ok", "already_playing",
        `${title} is already playing.`);
    if (video && video.paused) {
      video.play().catch(() => {});
      if (await advancing(video, Math.min(2000, remain() || 2000)))
        return verified("ok", "playing", `Resumed ${title}.`);
    }
    // On series page: Disney's primary action is
    // a[data-testid="playback-action-button"] (CONTINUE/RESTART/PLAY).
    // Prefer a resume-style label; NEVER auto-click a bare RESTART —
    // restarting a finished show is not a safe default.
    // The SPA mounts content well after document-complete — poll for
    // the control until ~1.2s before the deadline.
    const label = (b) => b.getAttribute("aria-label") || "";
    const actions = () => [...document.querySelectorAll(
      'a[data-testid="playback-action-button"]')].filter(visible);
    const isRestart = (b) =>
      /restart|start over|from the beginning/i.test(label(b));
    const findCtrl = () => {
      const acts = actions();
      return acts.find((b) =>
          /continue|resume|play|watch/i.test(label(b)))
        || acts.find((b) => !isRestart(b))
        || byAccName(["continue", "resume", "play", "watch now"]);
    };
    const restartOnly = () => {
      const acts = actions();
      return acts.length > 0 && acts.every(isRestart);
    };
    let ctrl = null;
    while (!ctrl && Date.now() < deadline - 1200) {
      ctrl = findCtrl();
      if (!ctrl) await new Promise((r) => setTimeout(r, 350));
    }
    if (ctrl) {
      ctrl.click();
      await new Promise((r) => setTimeout(r, 1200));
      // The player mounts an empty shell first; the real stream video
      // follows. Keep sampling until one is actually advancing.
      while (Date.now() < deadline - 1500) {
        const v2 = primaryVideo();
        if (v2 && !v2.paused
            && await advancing(v2, Math.min(2500, remain() || 2500)))
          return verified("ok", "playing",
            `${title} is playing in Firefox.`);
        if (v2 && v2.paused && hasMedia(v2))
          v2.play().catch(() => {});
        await new Promise((r) => setTimeout(r, 350));
      }
      return { status: "unknown", code: "click_unverified",
        message: "Pressed the control but could not verify playback.",
        observed: obs() };
    }
    if (restartOnly())
      return { status: "needs_input", code: "restart_only",
        message: `${title} would restart from the beginning —` +
          " confirm on screen first.",
        observed: obs() };
    return { status: "unsupported", code: "no_verified_control",
      message: "On the right page but no usable Play control was found.",
      observed: obs() };
  }

  if (op === "pause") {
    if (!video)
      return { status: "unavailable", code: "no_player",
        message: "No playing media to pause.", observed: obs() };
    if (video.paused)
      return { status: "ok", code: "already_paused",
        message: "Already paused.", observed: obs() };
    video.pause();
    return { status: "ok", code: "paused", message: "Paused.",
      observed: obs() };
  }

  if (op === "resume") {
    if (!video)
      return { status: "unavailable", code: "no_player",
        message: "No player to resume.", observed: obs() };
    if (!video.paused)
      return { status: "ok", code: "already_playing",
        message: "Already playing.", observed: obs() };
    video.play().catch(() => {});
    if (await advancing(video, Math.min(2000, remain() || 2000)))
      return { status: "ok", code: "playing", message: "Resumed.",
        observed: obs() };
    return { status: "unknown", code: "resume_unverified",
      message: "Resume could not be verified.", observed: obs() };
  }

  if (op === "seek") {
    if (!video)
      return { status: "unavailable", code: "no_player",
        message: "No player to seek.", observed: obs() };
    const t = video.currentTime;
    const end = video.seekable && video.seekable.length
      ? video.seekable.end(video.seekable.length - 1) : (video.duration || t);
    const target = Math.min(Math.max(0, t + (args.seconds || 0)), end);
    video.currentTime = target;
    await new Promise((r) => setTimeout(r, 300));
    const ok = Math.abs(video.currentTime - target) < 1.5;
    return { status: ok ? "ok" : "unknown",
      code: ok ? "seek_done" : "seek_unverified",
      message: ok ? `Seeked to ${Math.round(target)}s.` : "Seek unverified.",
      observed: obs() };
  }

  if (op === "volume_step") {
    if (!video)
      return { status: "unavailable", code: "no_player",
        message: "No player volume to change.", observed: obs() };
    const was = video.volume;
    video.volume = Math.min(1, Math.max(0, was + (args.points || 0) / 100));
    return { status: "ok", code: "volume_set",
      message: `Volume ${Math.round(video.volume * 100)}%.`,
      observed: { ...obs(), volume: video.volume } };
  }

  if (op === "next_episode" || op === "skip_intro") {
    // No bare "skip" fallback — it matches Skip AD and "skip
    // navigation" links. Only the labeled intro control counts.
    const names = op === "next_episode"
      ? ["next episode"] : ["skip intro"];
    const btn = byAccName(names);
    if (!btn)
      return { status: "unsupported",
        code: op === "next_episode" ? "no_next_control" : "no_skip_control",
        message: "The control is not currently available.",
        observed: obs() };
    btn.click();
    return { status: "ok", code: op + "_clicked",
      message: "Control activated.", observed: {} };
  }

  if (op === "skip_ad") {
    // Gate on an ad actually showing, then click ONLY the ad-skip
    // control — never Skip Intro, "skip to content", or a saved
    // coordinate. Recheck before the click; verify the player left
    // the ad after it.
    if (!adShowing())
      return { status: "unsupported", code: "no_ad",
        message: "No ad is playing.", observed: obs() };
    const btn = [...document.querySelectorAll(AD_SEL)].find(visible) ||
      byAccName(["skip ad", "skip ads", "skip this ad",
                 "skip advertisement"]);
    if (!btn || btn.disabled)
      return { status: "unsupported", code: "no_skip_control",
        message: "This ad cannot be skipped yet.", observed: obs() };
    if (Date.now() >= deadline || !adShowing()
        || !visible(btn) || btn.disabled)
      return { status: "unknown", code: "target_changed",
        message: "The ad state changed before the click landed.",
        observed: obs() };
    btn.click();
    await new Promise((r) => setTimeout(r, 600));
    if (!adShowing()) {
      const v2 = primaryVideo();
      const resumed = v2 && !v2.paused
        && await advancing(v2, Math.min(1600, remain() || 1600));
      // The sample window is long enough for a SECOND ad to start —
      // recheck after it; 'skipped' while observed.ad=true was a real
      // false-success report.
      if (adShowing())
        return { status: "unknown", code: "ad_continues",
          message: "A second ad started after the skip.",
          observed: obs() };
      if (resumed)
        return { status: "ok", code: "skipped",
          message: "Ad skipped.", observed: obs() };
      return { status: "unknown", code: "skip_unverified",
        message: "The ad ended but playback did not resume cleanly.",
        observed: obs() };
    }
    return { status: "unknown", code: "ad_continues",
      message: "An ad is still playing — the click may have missed " +
        "or another ad started.", observed: obs() };
  }

  return { status: "rejected", code: "unknown_op",
    message: "Unsupported operation.", observed: {} };
}

browser.runtime.onMessage.addListener((req) => {
  if (req.type === "observe")
    return Promise.resolve(classify(req.expected));
  if (req.type === "act") return act(req.op, req);
  return Promise.resolve(null);
});
