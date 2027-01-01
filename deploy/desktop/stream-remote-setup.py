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
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

CTRL = "http://127.0.0.1:8787"
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def call(method, path, body=None, timeout=6):
    req = urllib.request.Request(
        CTRL + path, method=method,
        data=json.dumps(body or {}).encode() if body is not None else None,
        headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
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

        self.nb = Gtk.Notebook()
        self.add(self.nb)
        self._build_status_tab()
        self._build_pair_tab()
        self._build_devices_tab()
        self.connect("destroy", self._quit)
        GLib.timeout_add_seconds(3, self._refresh_status)
        GLib.timeout_add_seconds(2, self._poll_pending)

    # ---------- Status ----------

    def _build_status_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)
        self.status_lbl = Gtk.Label(label="checking…", xalign=0)
        self.status_lbl.set_line_wrap(True)
        box.pack_start(self.status_lbl, False, False, 0)
        hint = Gtk.Label(
            xalign=0, use_markup=True,
            label=("start: <tt>deploy/run-controller.sh</tt>\n"
                   "bridge hosts: <tt>deploy/run-firefox.sh</tt> "
                   "opens the managed Firefox"))
        hint.set_line_wrap(True)
        box.pack_start(hint, False, False, 0)
        self.nb.append_page(box, Gtk.Label(label="Status"))

    def _refresh_status(self):
        res, code = call("GET", "/v1/state")
        if res is None:
            self.status_lbl.set_text(
                f"Controller: offline ({code})\n"
                "Start it with deploy/run-controller.sh")
            return True
        caps = res.get("capabilities", {})
        lines = [
            f"Controller: {res.get('status', '?')}",
            f"Firefox bridge: "
            f"{'connected' if caps.get('browser_connected') else 'not connected'}",
            f"Task tier armed: {'yes' if caps.get('task_armed') else 'no'}",
            f"Media controls: {'yes' if caps.get('media_ops') else 'no'}",
        ]
        self.status_lbl.set_text("\n".join(lines))
        return True

    # ---------- Pair ----------

    def _build_pair_tab(self):
        self.pair_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                spacing=10)
        self.pair_box.set_border_width(12)
        start = Gtk.Button(label="Pair phone")
        start.connect("clicked", self._make_invite)
        self.pair_box.pack_start(start, False, False, 0)
        self.pair_info = Gtk.Label(
            xalign=0, use_markup=True,
            label="Creates a single-use code (~2 min). "
                  "The phone scans or pastes it, then you approve here.")
        self.pair_info.set_line_wrap(True)
        self.pair_box.pack_start(self.pair_info, False, False, 0)
        self.nb.append_page(self.pair_box, Gtk.Label(label="Pair"))

    def _make_invite(self, _btn):
        if self.invite:      # cancel any earlier open invite first
            call("POST", "/v1/pair/cancel", {"invite": self.invite})
            self.invite = None
        fp = tls_identity()
        endpoint = f"https://{lan_ip()}:8787"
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
        for child in list(self.pair_box.get_children())[2:]:
            self.pair_box.remove(child)
        qr = qr_image(uri)
        if qr:
            img, self._qr_tmp = qr
            self.pair_box.pack_start(img, False, False, 0)
            img.show()
        uri_lbl = Gtk.Label(label=uri, xalign=0)
        uri_lbl.set_selectable(True)
        uri_lbl.set_line_wrap(True)
        self.pair_box.pack_start(uri_lbl, False, False, 0)
        self.pair_box.show_all()
        self.pair_info.set_text(
            "Point the phone's 'Pair with code' at this — "
            "it stops working after the window or on approval.")

    def _poll_pending(self):
        res, _ = call("GET", "/v1/pair/pending")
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
        return True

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
        GLib.timeout_add_seconds(5, self._refresh_devices)
        GLib.idle_add(self._refresh_devices)

    def _refresh_devices(self):
        for child in list(self.dev_box.get_children()):
            self.dev_box.remove(child)
        res, code = call("GET", "/v1/devices")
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
        return True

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
