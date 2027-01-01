#!/usr/bin/env python3
"""stream-remote desktop setup — the 'Pair phone' + device-management
UI the desktop brief calls for. Pure GTK3 (python3-gi / PyGObject from
apt; qrcode via apt/pip is optional — the URI text is the fallback).

Everything it does goes through the controller's loopback-only
endpoints — no token is needed and nothing is stored here:
  POST /v1/pair/invite   mint a single-use invitation + URI
  GET  /v1/pair/pending  phones waiting for approval
  POST /v1/pair/approve  grant a pending phone its credential
  POST /v1/pair/cancel   drop the open invite
  GET  /v1/devices       paired phones
  POST /v1/devices/revoke
  GET  /v1/state         controller liveness + capabilities
"""
import json
import os
import shlex
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "deploy"))
import tailscale_serve  # noqa: E402  shared with the Mac app + installers


def _env_file():
    """Same resolution as deploy/env-paths.sh: XDG first, then the
    legacy repo-side env files."""
    if os.environ.get("STREAM_REMOTE_ENV"):
        return os.environ["STREAM_REMOTE_ENV"]
    for c in (os.path.join(os.environ.get(
                    "XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                    "stream-remote", "controller.env"),
              os.path.join(REPO, "deploy", "macos", "controller.env"),
              os.path.join(REPO, "deploy", "controller.env")):
        if os.path.exists(c):
            return c
    return None


def _env_vars():
    env = _env_file()
    out = {}
    if env:
        for line in open(env):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    return out


# One source of truth for local transport: https when the env enables
# TLS — a TLS listener rejects plain HTTP, which is how 'working
# controller shows offline' happens. `_reload()` recomputes it after
# First-time setup so the window doesn't need a restart.
def _reload():
    global _ENV, CTRL, _CTX, _PORT, _TLS_CERT
    _ENV = _env_vars()
    _PORT = _ENV.get("STREAM_REMOTE_PORT", "8787")
    _TLS_CERT = _ENV.get("STREAM_REMOTE_TLS_CERT", "")
    CTRL = (f"https://127.0.0.1:{_PORT}" if _TLS_CERT
            else f"http://127.0.0.1:{_PORT}")
    _CTX = (ssl.create_default_context(cafile=_TLS_CERT) if _TLS_CERT
            else None)


_reload()


def call(method, path, body=None, timeout=6):
    req = urllib.request.Request(
        CTRL + path, method=method,
        data=json.dumps(body or {}).encode() if body is not None else None,
        headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout,
                                    context=_CTX) as r:
            return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read()), e.code
        except Exception:
            return {"status": "rejected", "message": str(e)}, e.code
    except Exception as e:
        return None, str(e)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 1))       # no traffic — picks the route
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def tls_identity():
    """cert fingerprint for the pairing URI — the phone pins it."""
    cert = None
    for d in (os.path.expanduser("~/.local/share/stream-remote/tls"),
              os.path.join(REPO, "deploy", "tls")):
        c = os.path.join(d, "cert.pem")
        if os.path.exists(c):
            cert = c
            break
    if not cert:
        return None
    try:
        out = subprocess.run(
            ["openssl", "x509", "-in", cert, "-noout",
             "-fingerprint", "-sha256"],
            capture_output=True, text=True, timeout=5)
        fp = out.stdout.split("=", 1)[-1].strip().replace(":", "")
        return fp or None
    except Exception:
        return None


def tailscale_route():
    """The phone-facing Tailscale Serve URL for THIS controller, or None
    (see deploy/tailscale_serve.py for the matching rules)."""
    state, url, _ = tailscale_serve.status(_PORT)
    return url if state == "route" else None


def lan_endpoint():
    """(url, pin, note) for direct home-network HTTPS, or an error."""
    if not _TLS_CERT:
        return None, None, None
    fp = tls_identity()
    if not fp:
        return None, None, (f"TLS is configured but {_TLS_CERT} is "
                            "missing or unreadable — run deploy/tls.sh")
    return (f"https://{lan_ip()}:{_PORT}", fp,
            "over your home Wi-Fi — the phone must be on the same network")


def phone_endpoint(prefer_lan=False):
    """(url, pin, note) the phone should reach. A Tailscale route wins
    when one exists — it works at home AND away, with a real
    certificate (no pin). Home-network HTTPS, pinned to the controller's
    own certificate, is the fallback or the user's explicit choice."""
    ts_url = tailscale_route()
    lan = lan_endpoint()
    if ts_url and not (prefer_lan and lan[0]):
        return ts_url, "", ("over Tailscale — works anywhere while "
                            "Tailscale is on, on the phone and here")
    if lan[0] or lan[2]:
        return lan
    return None, None, (
        "No address the phone can reach yet. Click 'Set up Tailscale "
        "access', or run deploy/tls.sh for same-Wi-Fi pairing, then "
        "try again.")


def qr_image(uri, px=220):
    """Render the URI to a GdkPixbuf-loadable PNG via python3-qrcode;
    None when the lib is absent (the text URI is the fallback)."""
    try:
        import qrcode
    except ImportError:
        return None
    img = qrcode.make(uri, box_size=6, border=2)
    fd, path = tempfile.mkstemp(suffix=".png", prefix="sr-pair-")
    os.close(fd)
    img.save(path)
    return Gtk.Image.new_from_file(path), path


class SetupWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="Stream Remote — setup")
        self.set_default_size(420, 480)
        self.set_border_width(14)
        self.invite = None
        self._qr_tmp = None
        self._poll_src = None
        self._pending_rows = []

        self.nb = Gtk.Notebook()
        self.add(self.nb)
        self._build_status_tab()
        self._build_pair_tab()
        self._build_devices_tab()
        self.connect("destroy", self._quit)
        # Polls run HTTP calls on worker threads — a synchronous urlopen
        # on the GTK main loop stalls the whole window while the
        # controller is down, and three always-on timers burned idle
        # CPU. Pending sweeps drop to ~16s unless an invite is open.
        self._pp_tick = 0
        GLib.timeout_add_seconds(15, self._refresh_status)
        GLib.timeout_add_seconds(2, self._poll_pending)

    # ---------- Status ----------

    def _build_status_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)
        self.status_lbl = Gtk.Label(label="checking…", xalign=0)
        self.status_lbl.set_line_wrap(True)
        box.pack_start(self.status_lbl, False, False, 0)

        self.init_btn = Gtk.Button(label="First-time setup…")
        self.init_btn.connect("clicked", self._initialize)
        self.init_btn.set_tooltip_text(
            "Create config, TLS cert, pairing token and the managed "
            "Firefox profile — per-user init, safe on a .deb install")
        box.pack_start(self.init_btn, False, False, 0)

        self.start_btn = Gtk.Button(label="Start controller")
        self.start_btn.connect("clicked", self._start_controller)
        box.pack_start(self.start_btn, False, False, 0)

        ff_btn = Gtk.Button(label="Open Firefox (managed)")
        ff_btn.connect("clicked", self._open_firefox)
        ff_btn.set_tooltip_text("deploy/run-firefox.sh — the bridge "
                                "profile with the extension loaded")
        box.pack_start(ff_btn, False, False, 0)

        self.status_msg = Gtk.Label(label="", xalign=0)
        self.status_msg.set_line_wrap(True)
        box.pack_start(self.status_msg, False, False, 0)
        self.nb.append_page(box, Gtk.Label(label="Status"))

    def _initialize(self, _b):
        env = _env_file()
        if env and os.path.exists(env):
            self.status_msg.set_text(
                f"Config already exists ({env}) — nothing to initialize.")
            return
        script = os.path.join(REPO, "deploy", "desktop", "user-init.sh")
        if not os.path.exists(script):
            self.status_msg.set_text("No user-init script at " + script)
            return
        self.status_msg.set_text(
            "Initializing — creating config, cert and profile…")
        def run():
            p = subprocess.run(["bash", script],
                               capture_output=True, text=True)
            tail = "\n".join((p.stdout + p.stderr).splitlines()[-6:])
            def done():
                # env/cert may have just been created — re-resolve the
                # controller URL + TLS context instead of showing a
                # stale offline/http route.
                _reload()
                self._refresh_route()
                self.status_msg.set_text(
                    tail or "done — start the controller next")
                self._refresh_status()
            GLib.idle_add(done)
        import threading
        threading.Thread(target=run, daemon=True).start()

    def _controller_running(self):
        res, _ = call("GET", "/v1/pair/pending", timeout=2)
        return res is not None

    def _start_controller(self, _b):
        if self._controller_running():
            self.status_msg.set_text("Controller is already running.")
            return
        env = _env_file()
        if not env:
            self.status_msg.set_text(
                "No config yet — run First-time setup first.")
            return
        # a user unit takes precedence; fall back to the script
        try:
            subprocess.run(
                ["systemctl", "--user", "start",
                 "stream-remote-controller"],
                capture_output=True, timeout=10, check=True)
            self.status_msg.set_text("Controller started (systemd --user).")
        except Exception:
            launcher = os.path.join(REPO, "deploy", "run-controller.sh")
            if os.path.exists(launcher):
                subprocess.Popen(
                    ["bash", launcher],
                    stdout=open("/tmp/sr-controller.log", "ab"),
                    stderr=subprocess.STDOUT,
                    start_new_session=True)
                self.status_msg.set_text(
                    "Controller launching — log: /tmp/sr-controller.log")
            else:
                self.status_msg.set_text("No launcher found.")

    def _open_firefox(self, _b):
        launcher = os.path.join(REPO, "deploy", "run-firefox.sh")
        if not os.path.exists(launcher):
            self.status_msg.set_text(
                "No managed Firefox on this host (agent install).")
            return
        subprocess.Popen(["bash", launcher],
                         stdout=open("/tmp/sr-firefox.log", "ab"),
                         stderr=subprocess.STDOUT, start_new_session=True)
        self.status_msg.set_text("Firefox launching — sign in to your "
                                 "streaming service in that window.")

    def _bg_call(self, method, path, then):
        """HTTP off the GTK main loop; `then(res, code)` runs via
        idle_add so widget updates stay on the UI thread."""
        def run():
            res, code = call(method, path, timeout=4)
            GLib.idle_add(then, res, code)
        threading.Thread(target=run, daemon=True).start()

    def _refresh_status(self):
        def upd(res, code):
            if res is None:
                self.status_lbl.set_text(
                    f"Controller: offline ({code})\n"
                    "Start it with deploy/run-controller.sh")
                return
            caps = res.get("capabilities", {})
            lines = [
                f"Controller: {res.get('status', '?')}",
                f"Firefox bridge: "
                f"{'connected' if caps.get('browser_connected') else 'not connected'}",
                f"Task tier armed: {'yes' if caps.get('task_armed') else 'no'}",
                f"Media controls: {'yes' if caps.get('media_ops') else 'no'}",
            ]
            self.status_lbl.set_text("\n".join(lines))
        self._bg_call("GET", "/v1/state", upd)
        return True

    # ---------- Pair ----------

    def _build_pair_tab(self):
        self.pair_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                spacing=10)
        self.pair_box.set_border_width(12)
        start = Gtk.Button(label="Pair phone")
        start.connect("clicked", self._make_invite)
        self.pair_box.pack_start(start, False, False, 0)

        # Route controls: shown only when they apply (see _refresh_route)
        self.ts_btn = Gtk.Button(label="Set up Tailscale access")
        self.ts_btn.set_tooltip_text(
            "Adds a Tailscale Serve route so paired phones can reach this "
            "computer from anywhere on your tailnet, including mobile "
            "data. Tailnet only — never public. Other Serve routes are "
            "left alone.")
        self.ts_btn.connect("clicked", self._enable_tailscale)
        self.pair_box.pack_start(self.ts_btn, False, False, 0)
        self.lan_chk = Gtk.CheckButton(
            label="Use home Wi-Fi address instead of Tailscale")
        self.pair_box.pack_start(self.lan_chk, False, False, 0)
        self.route_lbl = Gtk.Label(xalign=0)
        self.route_lbl.set_line_wrap(True)
        self.pair_box.pack_start(self.route_lbl, False, False, 0)

        self.pair_info = Gtk.Label(
            xalign=0, use_markup=True,
            label="Creates a single-use code (~2 min). "
                  "The phone scans or pastes it, then you approve here.")
        self.pair_info.set_line_wrap(True)
        self.pair_box.pack_start(self.pair_info, False, False, 0)
        self.qr_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                              spacing=6)
        self.pair_box.pack_start(self.qr_box, False, False, 0)
        self.nb.append_page(self.pair_box, Gtk.Label(label="Pair"))
        self.ts_btn.set_no_show_all(True)
        self.lan_chk.set_no_show_all(True)
        self._refresh_route()

    def _refresh_route(self):
        """Tailscale status off the UI thread; show the setup button
        only when Tailscale is connected but has no route for us, and
        the Wi-Fi/Tailscale choice only when both routes exist."""
        def run():
            state, url, msg = tailscale_serve.status(_PORT)
            GLib.idle_add(self._apply_route, state, url, msg)
        threading.Thread(target=run, daemon=True).start()

    def _apply_route(self, state, url, msg):
        self.ts_btn.set_visible(state == "none")
        self.lan_chk.set_visible(state == "route" and bool(_TLS_CERT))
        self.route_lbl.set_text(
            msg if state != "unavailable" or not _TLS_CERT else
            "Pairing uses your home Wi-Fi. " + msg +
            " (Optional: Tailscale lets the phone work away from home.)")

    def _enable_tailscale(self, _b):
        self.ts_btn.set_sensitive(False)
        self.route_lbl.set_text("Setting up Tailscale access…")
        def run():
            ok, url, msg = tailscale_serve.enable(_PORT, bool(_TLS_CERT))
            def done():
                self.ts_btn.set_sensitive(True)
                self.route_lbl.set_text(msg)
                if ok:
                    self._refresh_route()
            GLib.idle_add(done)
        threading.Thread(target=run, daemon=True).start()

    def _make_invite(self, _btn):
        if self.invite:      # cancel any earlier open invite first
            call("POST", "/v1/pair/cancel", {"invite": self.invite})
            self.invite = None
        endpoint, fp, note = phone_endpoint(
            prefer_lan=self.lan_chk.get_visible() and self.lan_chk.get_active())
        if not endpoint:
            self.pair_info.set_text(note)
            return
        res, code = call("POST", "/v1/pair/invite", {
            "endpoint": endpoint, "fingerprint": fp or "",
            "label": socket.gethostname()})
        if res is None or res.get("status") != "ok":
            self.pair_info.set_text(
                f"Couldn't create an invite ({code}) — "
                "is the controller running?")
            return
        self.invite = res["invite"]
        uri = res["uri"]
        self._route_note = note
        for child in list(self.qr_box.get_children()):
            self.qr_box.remove(child)
        qr = qr_image(uri)
        if qr:
            img, self._qr_tmp = qr
            self.qr_box.pack_start(img, False, False, 0)
        uri_lbl = Gtk.Label(label=uri, xalign=0)
        uri_lbl.set_selectable(True)
        uri_lbl.set_line_wrap(True)
        self.qr_box.pack_start(uri_lbl, False, False, 0)
        self.qr_box.show_all()
        self.pair_info.set_text(
            f"{note} — point the phone's 'Pair with code' at this; "
            "it stops working after the window or on approval.")

    def _poll_pending(self):
        # 2s while a pairing is live; ~16s idle sweep so pending rows
        # minted by pair-phone.sh still surface without constant HTTP.
        self._pp_tick += 1
        if self.invite or self._pending_rows or self._pp_tick % 8 == 0:
            self._bg_call("GET", "/v1/pair/pending", self._apply_pending)
        return True

    def _apply_pending(self, res, _code):
        pend = (res or {}).get("pending", [])
        if getattr(self, "_pending_rows", None):
            for w in self._pending_rows:
                self.pair_box.remove(w)
        self._pending_rows = []
        for p in pend:
            row = Gtk.Box(spacing=8)
            row.pack_start(Gtk.Label(
                label=f"{p.get('device') or 'A phone'} wants to pair — "
                      "approve?"), True, True, 0)
            ok = Gtk.Button(label="Approve")
            no = Gtk.Button(label="Deny")
            inv = p["invite_id"]
            ok.connect("clicked", lambda _b, i=inv, d=p.get("device"):
                       self._approve(i, d))
            no.connect("clicked", lambda _b, i=inv:
                       call("POST", "/v1/pair/cancel", {"invite": i}))
            row.pack_start(ok, False, False, 0)
            row.pack_start(no, False, False, 0)
            self.pair_box.pack_start(row, False, False, 0)
            row.show_all()
            self._pending_rows.append(row)

    def _approve(self, invite, device):
        res, _ = call("POST", "/v1/pair/approve",
                      {"invite": invite, "label": device or "phone"})
        self.pair_info.set_text((res or {}).get(
            "message", "approved") +
            " — the phone saves its own credential now.")
        if invite == self.invite:
            self.invite = None

    # ---------- Devices ----------

    def _build_devices_tab(self):
        self.dev_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                               spacing=8)
        self.dev_box.set_border_width(12)
        self.nb.append_page(self.dev_box, Gtk.Label(label="Devices"))
        GLib.timeout_add_seconds(30, self._refresh_devices)
        GLib.idle_add(self._refresh_devices)

    def _refresh_devices(self):
        self._bg_call("GET", "/v1/devices", self._apply_devices)
        return True

    def _apply_devices(self, res, code):
        for child in list(self.dev_box.get_children()):
            self.dev_box.remove(child)
        devs = (res or {}).get("devices", [])
        if not devs:
            self.dev_box.pack_start(Gtk.Label(
                xalign=0, label=("No per-device phones yet" +
                                 ("" if res else " (controller offline)"))),
                False, False, 0)
        for d in devs:
            row = Gtk.Box(spacing=8)
            used = d.get("last_used")
            sub = (f"last used {int(used)}" if used else "never used")
            row.pack_start(Gtk.Label(
                xalign=0, label=f"{d['label']}  ({sub})"), True, True, 0)
            btn = Gtk.Button(label="Revoke")
            btn.connect("clicked", lambda _b, i=d["device_id"],
                        l=d["label"]: self._revoke(i, l))
            row.pack_start(btn, False, False, 0)
            self.dev_box.pack_start(row, False, False, 0)
        self.dev_box.show_all()

    def _revoke(self, device_id, label):
        call("POST", "/v1/devices/revoke", {"device_id": device_id})
        self._refresh_devices()

    def _quit(self, *_):
        if self.invite:
            call("POST", "/v1/pair/cancel", {"invite": self.invite})
        if self._qr_tmp and os.path.exists(self._qr_tmp):
            os.unlink(self._qr_tmp)
        Gtk.main_quit()


if __name__ == "__main__":
    try:
        win = SetupWindow()
        win.show_all()
        Gtk.main()
    except Exception as e:
        sys.exit(f"stream-remote-setup needs GTK3 + PyGObject "
                 f"(sudo apt install python3-gi; qrcode optional: "
                 f"python3-qrcode): {e}")
