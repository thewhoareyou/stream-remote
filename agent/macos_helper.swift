// streamremote-helper — the only binary stream-remote needs TCC grants for.
//
// One signed executable owns both grants (Screen Recording + Accessibility)
// and brokers a narrow JSON-lines protocol over a unix socket. The controller
// and agent never exec screencapture/cliclick/osascript.
//
// Runs as its own LaunchAgent so launchd makes IT the TCC-responsible
// process — grants bind to this binary, not to whatever spawned it.
//
// Usage: streamremote-helper --sock <path> --key-file <path>
//
// Caller gate: peer uid must match ours (getpeereid) AND every request
// must carry the shared key from --key-file (a 0600 repo-local file —
// the same trust boundary as the controller's bearer token).
//
// Protocol (one request per connection, newline-terminated JSON each way):
//   {"op":"ping"}                        -> {"ok":true}
//   {"op":"status"}                      -> {"ok":true,"screen_recording":bool,
//                                           "accessibility":bool}
//   {"op":"request"}                     -> prompts the native macOS grant
//                                          dialogs for both missing services
//   {"op":"capture"}                     -> {"ok":true,"png":"<base64>"}
//   {"op":"click","x":n,"y":n}           -> left click at point
//   {"op":"type","text":"..."}           -> unicode keystrokes
//   {"op":"scroll","dx":n,"dy":n}        -> wheel deltas; dy>0 scrolls down
//   {"op":"key","key":"return|esc|tab|delete|space|arrows"}

import CoreGraphics
import ApplicationServices
import Foundation
import ImageIO
import ScreenCaptureKit
import Darwin

// MARK: - args

var sockPath = ""
var keyFile = ""
var i = 1
while i < CommandLine.arguments.count {
    switch CommandLine.arguments[i] {
    case "--sock": i += 1; sockPath = CommandLine.arguments[i]
    case "--key-file": i += 1; keyFile = CommandLine.arguments[i]
    default: break
    }
    i += 1
}
guard !sockPath.isEmpty, !keyFile.isEmpty else {
    fatalError("--sock and --key-file required")
}

let expectedKey = try! String(
    contentsOfFile: keyFile, encoding: .utf8)
    .trimmingCharacters(in: .whitespacesAndNewlines)

// MARK: - peer check

func peerOK(_ fd: Int32) -> Bool {
    var euid = uid_t(0), egid = gid_t(0)
    return getpeereid(fd, &euid, &egid) == 0 && euid == getuid()
}

// MARK: - actuation

func capture() -> Data? {
    guard CGPreflightScreenCaptureAccess() else { return nil }
    var result: Data? = nil
    let sem = DispatchSemaphore(value: 0)
    Task {
        defer { sem.signal() }
        do {
            let content = try await SCShareableContent.current
            guard let display = content.displays.first else { return }
            let filter = SCContentFilter(display: display,
                                         excludingWindows: [])
            let cfg = SCStreamConfiguration()
            cfg.width = display.width
            cfg.height = display.height
            cfg.showsCursor = false
            let img = try await SCScreenshotManager.captureImage(
                contentFilter: filter, configuration: cfg)
            let out = NSMutableData()
            guard let dest = CGImageDestinationCreateWithData(
                out, "public.png" as CFString, 1, nil) else { return }
            CGImageDestinationAddImage(dest, img, nil)
            if CGImageDestinationFinalize(dest) {
                result = out as Data
            }
        } catch { }
    }
    _ = sem.wait(timeout: .now() + 10)
    return result
}

func click(_ x: Double, _ y: Double) {
    let p = CGPoint(x: x, y: y)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
            mouseCursorPosition: p, mouseButton: .left)?.post(
        tap: .cghidEventTap)
    usleep(30_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp,
            mouseCursorPosition: p, mouseButton: .left)?.post(
        tap: .cghidEventTap)
}

func typeText(_ s: String) {
    for c in s.utf16 {
        guard let ev = CGEvent(keyboardEventSource: nil,
                               virtualKey: 0, keyDown: true)
        else { continue }
        var u = c
        ev.keyboardSetUnicodeString(
            stringLength: 1, unicodeString: &u)
        ev.post(tap: .cghidEventTap)
        usleep(5_000)
    }
}

func scroll(_ dx: Double, _ dy: Double) {
    CGEvent(scrollWheelEvent2Source: nil,
            units: .pixel, wheelCount: 2,
            wheel1: Int32(-dy), wheel2: Int32(dx), wheel3: 0)?
        .post(tap: .cghidEventTap)
}

let KEYCODES: [String: CGKeyCode] = [
    "return": 36, "esc": 53, "tab": 48, "delete": 51, "space": 49,
    "left": 123, "right": 124, "down": 125, "up": 126,
]

func key(_ name: String) -> Bool {
    guard let code = KEYCODES[name] else { return false }
    CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: true)?
        .post(tap: .cghidEventTap)
    CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: false)?
        .post(tap: .cghidEventTap)
    return true
}

// MARK: - dispatch

func handle(_ req: [String: Any]) -> [String: Any] {
    if (req["key"] as? String) != expectedKey {
        return ["ok": false, "err": "bad_key"]
    }
    switch req["op"] as? String {
    case "ping": return ["ok": true]
    case "status": return [
        "ok": true,
        "screen_recording": CGPreflightScreenCaptureAccess(),
        "accessibility": AXIsProcessTrusted(),
    ]
    case "request":
        var prompted: [String] = []
        if !CGPreflightScreenCaptureAccess() {
            _ = CGRequestScreenCaptureAccess()
            prompted.append("screen_recording")
        }
        if !AXIsProcessTrusted() {
            let opts = [kAXTrustedCheckOptionPrompt.takeRetainedValue()
                as String: true] as CFDictionary
            _ = AXIsProcessTrustedWithOptions(opts)
            prompted.append("accessibility")
        }
        return ["ok": true, "prompted": prompted]
    case "capture":
        guard let png = capture() else {
            return ["ok": false, "err": "no_screen_recording"]
        }
        return ["ok": true, "png": png.base64EncodedString()]
    case "click":
        guard let x = (req["x"] as? NSNumber)?.doubleValue,
              let y = (req["y"] as? NSNumber)?.doubleValue
        else { return ["ok": false, "err": "bad_xy"] }
        click(x, y); return ["ok": true]
    case "type":
        guard let t = req["text"] as? String
        else { return ["ok": false, "err": "bad_text"] }
        typeText(t); return ["ok": true]
    case "scroll":
        scroll((req["dx"] as? NSNumber)?.doubleValue ?? 0,
               (req["dy"] as? NSNumber)?.doubleValue ?? 0)
        return ["ok": true]
    case "key":
        // "key" is the auth field — the key name lives in "name".
        guard let k = req["name"] as? String, key(k)
        else { return ["ok": false, "err": "bad_key_name"] }
        return ["ok": true]
    default: return ["ok": false, "err": "bad_op"]
    }
}

// MARK: - server

unlink(sockPath)
let srv = socket(AF_UNIX, SOCK_STREAM, 0)
var addr = sockaddr_un()
addr.sun_family = sa_family_t(AF_UNIX)
_ = withUnsafeMutablePointer(to: &addr.sun_path) {
    strcpy(UnsafeMutableRawPointer($0)
        .assumingMemoryBound(to: CChar.self), sockPath)
}
let addrLen = socklen_t(MemoryLayout<sockaddr_un>.size)
let bound = withUnsafePointer(to: &addr) {
    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
        bind(srv, $0, addrLen)
    }
}
guard bound == 0, listen(srv, 8) == 0 else {
    fatalError("bind/listen failed on \(sockPath)")
}
chmod(sockPath, 0o600)

while true {
    let c = accept(srv, nil, nil)
    if c < 0 { continue }
    var resp: [String: Any]
    if !peerOK(c) {
        resp = ["ok": false, "err": "bad_peer"]
    } else {
        var data = Data()
        var chunk = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = read(c, &chunk, chunk.count)
            if n <= 0 { break }
            data.append(contentsOf: chunk[0..<n])
        }
        if let req = try? JSONSerialization
            .jsonObject(with: data) as? [String: Any] {
            resp = handle(req)
        } else {
            resp = ["ok": false, "err": "bad_json"]
        }
    }
    if let out = try? JSONSerialization.data(withJSONObject: resp) {
        _ = out.withUnsafeBytes { write(c, $0.baseAddress, out.count) }
    }
    close(c)
}
