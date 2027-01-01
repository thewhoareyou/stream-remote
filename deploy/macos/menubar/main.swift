// Stream Remote — Mac pairing + status window.
// The pairing UI is a normal SwiftUI window; a menu-bar item reopens it.
// All calls go to the LOCAL controller's loopback endpoints: the invite
// mint and the approve click must originate here, never on the phone.
// HTTPS installs are pinned to the controller's own certificate.
import SwiftUI
import AppKit
import CoreImage.CIFilterBuiltins
import CryptoKit
import Security

// ---------- environment (shared with deploy/env-paths.sh resolution) ----------
let envFile: String? = {
    let home = FileManager.default.homeDirectoryForCurrentUser
    for c in [home.appendingPathComponent(
                  ".config/stream-remote/controller.env").path,
              home.appendingPathComponent(
                  "stream-remote/deploy/macos/controller.env").path,
              home.appendingPathComponent(
                  "Code/stream-remote/deploy/macos/controller.env").path,
              home.appendingPathComponent(
                  "stream-remote/deploy/controller.env").path] {
        if FileManager.default.fileExists(atPath: c) { return c }
    }
    return nil
}()

let envVars: [String: String] = {
    guard let envFile, let raw = try? String(contentsOfFile: envFile)
    else { return [:] }
    var out: [String: String] = [:]
    for line in raw.split(separator: "\n") {
        let s = line.trimmingCharacters(in: .whitespaces)
        guard !s.isEmpty, !s.hasPrefix("#"),
              let eq = s.firstIndex(of: "=") else { continue }
        out[String(s[..<eq])] = String(s[s.index(after: eq)...])
    }
    return out
}()

let TLS_CERT = envVars["STREAM_REMOTE_TLS_CERT"] ?? ""
let CTRL_PORT = envVars["STREAM_REMOTE_PORT"] ?? "8787"
let CTRL = (TLS_CERT.isEmpty ? "http" : "https") + "://127.0.0.1:" + CTRL_PORT

/// sha256 of the LEAF cert in a PEM file — the exact bytes a TLS
/// handshake presents, hashed the way OpenSSL reports it. Handles
/// whitespace/CRLF and chain files; rejects anything it can't parse
/// instead of emitting a wrong pin.
func pemFingerprint(_ path: String) -> String? {
    guard let pem = try? String(contentsOfFile: path, encoding: .utf8),
          let start = pem.range(of: "-----BEGIN CERTIFICATE-----"),
          let end = pem.range(of: "-----END CERTIFICATE-----",
                              range: start.upperBound..<pem.endIndex)
    else { return nil }
    let body = pem[start.upperBound..<end.lowerBound]
        .filter { !$0.isWhitespace }
    guard let der = Data(base64Encoded: String(body)),
          let cert = SecCertificateCreateWithData(nil, der as CFData)
    else { return nil }
    return SHA256.hash(data: SecCertificateCopyData(cert) as Data)
        .map { String(format: "%02X", $0) }.joined(separator: ":")
}

/// Accepts ONLY the cert the env file configured — the same pin the
/// phone gets, applied to the loopback channel too.
final class PinnedDelegate: NSObject, URLSessionDelegate {
    let pin: String
    init(pin: String) { self.pin = pin }
    func urlSession(_ session: URLSession,
                    didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping
                    (URLSession.AuthChallengeDisposition,
                     URLCredential?) -> Void) {
        guard challenge.protectionSpace.authenticationMethod
                == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust,
              let chain = SecTrustCopyCertificateChain(trust)
                  as? [SecCertificate],
              let leaf = chain.first else {
            completionHandler(.cancelAuthenticationChallenge, nil); return
        }
        let fp = SHA256.hash(data: SecCertificateCopyData(leaf) as Data)
            .map { String(format: "%02X", $0) }.joined(separator: ":")
        if fp.caseInsensitiveCompare(pin) == .orderedSame {
            completionHandler(.useCredential, URLCredential(trust: trust))
        } else {
            completionHandler(.cancelAuthenticationChallenge, nil)
        }
    }
}

let session: URLSession = {
    if !TLS_CERT.isEmpty, let fp = pemFingerprint(TLS_CERT) {
        return URLSession(configuration: .default,
                          delegate: PinnedDelegate(pin: fp),
                          delegateQueue: nil)
    }
    return URLSession.shared
}()

func call(_ method: String, _ path: String,
          _ body: [String: String]? = nil) async -> [String: Any]? {
    var req = URLRequest(url: URL(string: CTRL + path)!)
    req.httpMethod = method
    req.timeoutInterval = 6
    if let body {
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        req.setValue("application/json", forHTTPHeaderField: "content-type")
    }
    guard let (data, _) = try? await session.data(for: req),
          let obj = try? JSONSerialization.jsonObject(with: data)
                as? [String: Any]
    else { return nil }
    return obj
}

func qrImage(_ string: String, px: CGFloat = 220) -> NSImage? {
    let filter = CIFilter.qrCodeGenerator()
    filter.message = Data(string.utf8)
    filter.correctionLevel = "M"
    guard let out = filter.outputImage else { return nil }
    let scale = px / out.extent.width
    let big = out.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
    let rep = NSCIImageRep(ciImage: big)
    let img = NSImage(size: rep.size)
    img.addRepresentation(rep)
    return img
}

func lanIP() -> String {
    var ifs: UnsafeMutablePointer<ifaddrs>?
    guard getifaddrs(&ifs) == 0, let first = ifs else { return "127.0.0.1" }
    defer { freeifaddrs(ifs) }
    var cur: UnsafeMutablePointer<ifaddrs>? = first
    while let c = cur {
        let flags = Int32(c.pointee.ifa_flags)
        let up = (flags & IFF_UP) != 0 && (flags & IFF_LOOPBACK) == 0
        if up, let a = c.pointee.ifa_addr,
           a.pointee.sa_family == sa_family_t(AF_INET) {
            var name = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            if getnameinfo(a, socklen_t(a.pointee.sa_len), &name,
                           socklen_t(name.count), nil, 0,
                           NI_NUMERICHOST) == 0 {
                return String(cString: name)
            }
        }
        cur = c.pointee.ifa_next
    }
    return "127.0.0.1"
}

// ---------- phone-facing route ----------
/// Parse `tailscale serve status --json` for THE route that proxies /
/// to this controller. Ambiguity, Funnel, non-HTTPS listeners and
/// proxies to other services all resolve to nil — never guess.
func controllerRoute(_ data: Data) -> String? {
    typealias Map = [String: Any]
    guard let config = try? JSONSerialization.jsonObject(with: data) as? Map,
          let web = config["Web"] as? [String: Map],
          let tcp = config["TCP"] as? [String: Map] else { return nil }
    let funnel = config["AllowFunnel"] as? [String: Bool] ?? [:]
    // plain-HTTP controller, or its own self-signed HTTPS behind Serve
    let ours = Set(["http", "https+insecure"].flatMap { scheme in
        ["127.0.0.1", "localhost"].flatMap { host in
            ["\(scheme)://\(host):\(CTRL_PORT)",
             "\(scheme)://\(host):\(CTRL_PORT)/"] } })
    var found = Set<String>()
    for (key, site) in web {
        guard key.range(of: #"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\.ts\.net:[0-9]{1,5}$"#,
                        options: .regularExpression) != nil,
              let url = URL(string: "https://" + key), let host = url.host,
              let port = url.port, (1...65535).contains(port),
              tcp[String(port)]?["HTTPS"] as? Bool == true,
              funnel[key] != true,
              let handlers = site["Handlers"] as? [String: Map],
              let proxy = handlers["/"]?["Proxy"] as? String,
              ours.contains(proxy) else { continue }
        found.insert("https://" + (port == 443 ? host : key))
    }
    return found.count == 1 ? found.first : nil
}

func findRoute() -> String? {
    let executable = ["/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale",
                      "/Applications/Tailscale.app/Contents/MacOS/Tailscale"].first {
        FileManager.default.isExecutableFile(atPath: $0)
    }
    guard let executable else { return nil }
    let p = Process()
    let pipe = Pipe()
    p.executableURL = URL(fileURLWithPath: executable)
    p.arguments = ["serve", "status", "--json"]
    p.standardOutput = pipe
    p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return nil }
    DispatchQueue.global().asyncAfter(deadline: .now() + 10) {
        if p.isRunning { p.terminate() }
    }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return p.terminationStatus == 0 ? controllerRoute(data) : nil
}

/// The URL the PHONE can reach + the pin it should demand there.
/// - Tailscale Serve (preferred when present): works at home and away;
///   a DIFFERENT cert fronts the controller, so normal CA verification,
///   no pin.
/// - Direct LAN HTTPS: the controller's own TLS cert is the identity —
///   fingerprint embedded so the phone pins it before redeeming. Used
///   when there's no Serve route, or when the user picks home Wi-Fi.
/// - Neither: pairing can't produce a working code — say so.
func phoneEndpoint(preferLAN: Bool = false) async -> (url: String, pin: String)? {
    func lan() -> (url: String, pin: String)? {
        guard !TLS_CERT.isEmpty,
              FileManager.default.fileExists(atPath: TLS_CERT),
              let fp = pemFingerprint(TLS_CERT) else { return nil }
        return ("https://\(lanIP()):\(CTRL_PORT)",
                fp.replacingOccurrences(of: ":", with: ""))
    }
    if preferLAN, let l = lan() { return l }
    if let url = await Task.detached(priority: .userInitiated,
                                     operation: { findRoute() }).value {
        return (url, "")
    }
    return lan()
}

// ---------- Tailscale setup (shared helper: deploy/tailscale_serve.py) ----------
/// Where the installer put the runtime (baked into Info.plist at build).
let RUNTIME = Bundle.main.object(forInfoDictionaryKey: "StreamRemoteRuntime")
    as? String ?? ""

/// Runs the shared helper and returns its JSON reply. `--status` never
/// changes anything; `--enable` only ADDS a tailnet-only route on an
/// unused port and is only called from the button.
func tailscaleHelper(_ action: String) -> [String: Any]? {
    let script = RUNTIME + "/deploy/tailscale_serve.py"
    guard !RUNTIME.isEmpty, FileManager.default.fileExists(atPath: script)
    else { return nil }
    let p = Process()
    let pipe = Pipe()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    p.arguments = [script, action, "--json"]
    var env = ProcessInfo.processInfo.environment
    if let envFile { env["STREAM_REMOTE_ENV"] = envFile }
    p.environment = env
    p.standardOutput = pipe
    p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return nil }
    DispatchQueue.global().asyncAfter(deadline: .now() + 45) {
        if p.isRunning { p.terminate() }
    }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
}

// ---------- model ----------
@MainActor
final class Model: ObservableObject {
    @Published var statusLine = "checking…"
    @Published var routeLine = ""
    @Published var tsState = ""      // route | none | unavailable | ""
    @Published var tsMessage = ""
    @Published var preferLAN = false
    @Published var pending: [[String: Any]] = []
    @Published var devices: [[String: Any]] = []
    @Published var inviteURI = ""
    @Published var inviteID = ""
    @Published var expiresIn = 0.0
    var invitedAt = Date.distantPast

    func refresh() async {
        if let s = await call("GET", "/v1/state"),
           s["status"] as? String == "ok" {
            let caps = s["capabilities"] as? [String: Any] ?? [:]
            // browser_connected describes the Linux Firefox bridge —
            // a Mac host is 'agent': apps/sites via scripts (+helper).
            let mode = (caps["media_ops"] as? Bool ?? false)
                ? ((caps["browser_connected"] as? Bool ?? false)
                   ? "Firefox connected" : "Firefox not connected")
                : "ready — apps and websites"
            statusLine = "controller ok — \(mode)"
        } else {
            statusLine = "controller offline — run deploy/install.sh"
        }
        if let p = await call("GET", "/v1/pair/pending") {
            pending = (p["pending"] as? [[String: Any]] ?? [])
                .filter { ($0["invite_id"] as? String) == inviteID }
        }
        if let d = await call("GET", "/v1/devices") {
            devices = d["devices"] as? [[String: Any]] ?? []
        }
    }

    func refreshTailscale() async {
        let r = await Task.detached(priority: .utility,
                                    operation: { tailscaleHelper("--status") }).value
        tsState = r?["state"] as? String ?? ""
        tsMessage = r?["message"] as? String ?? ""
    }

    func enableTailscale() async -> String {
        let r = await Task.detached(priority: .userInitiated,
                                    operation: { tailscaleHelper("--enable") }).value
        await refreshTailscale()
        return r?["message"] as? String
            ?? "Couldn't run the Tailscale setup — reinstall Stream Remote."
    }

    func startPairing() async -> String? {
        await cancelInvite()
        guard let ep = await phoneEndpoint(
            preferLAN: preferLAN && tsState == "route") else {
            return !TLS_CERT.isEmpty
                ? "TLS configured but the certificate at \(TLS_CERT) " +
                  "is missing or invalid — run deploy/tls.sh to repair, " +
                  "then try again."
                : "No address the phone can reach yet. Click “Set up " +
                  "Tailscale access”, or run deploy/tls.sh for " +
                  "same-Wi-Fi pairing. Then try again."
        }
        routeLine = ep.pin.isEmpty
            ? "over Tailscale (\(ep.url)) — works anywhere while " +
              "Tailscale is on, on the phone and this Mac"
            : "over your home Wi-Fi (\(ep.url)) — the phone must be " +
              "on the same network"
        let res = await call("POST", "/v1/pair/invite", [
            "endpoint": ep.url, "fingerprint": ep.pin,
            "label": Host.current().localizedName ?? "Mac"])
        guard let uri = res?["uri"] as? String,
              let i = res?["invite"] as? String else {
            return "Could not create an invite — controller offline?"
        }
        inviteURI = uri
        inviteID = i
        invitedAt = Date()
        // server is authoritative on lifetime
        expiresIn = (res?["expires_in"] as? NSNumber)?.doubleValue ?? 120
        return nil
    }

    func cancelInvite() async {
        guard !inviteID.isEmpty else { return }
        _ = await call("POST", "/v1/pair/cancel", ["invite": inviteID])
        inviteURI = ""; inviteID = ""; pending = []
    }

    /// Best-effort cancel on quit — give it a short window to land.
    func cancelInviteSync() {
        guard !inviteID.isEmpty else { return }
        let i = inviteID
        let sem = DispatchSemaphore(value: 0)
        Task {
            _ = await call("POST", "/v1/pair/cancel", ["invite": i])
            sem.signal()
        }
        _ = sem.wait(timeout: .now() + 3)
    }

    func secondsLeft() -> Int {
        max(0, Int(expiresIn - Date().timeIntervalSince(invitedAt)))
    }
}

// ---------- pairing window ----------
struct PairingView: View {
    @StateObject private var model = Model()
    @State private var busy = false
    @State private var note = ""
    @State private var now = Date()
    @State private var tick = 0
    private let timer = Timer.publish(every: 1, on: .main, in: .common)
        .autoconnect()

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                Text("Stream Remote").font(.title2.bold())
                Text(Host.current().localizedName ?? "This Mac")
                    .font(.callout).foregroundStyle(.secondary)
                Text(model.statusLine)
                    .font(.callout).foregroundStyle(.secondary)
                if !model.routeLine.isEmpty {
                    Text(model.routeLine).font(.caption)
                        .foregroundStyle(.secondary)
                }
                if model.tsState == "none" {
                    Button(busy ? "Working…" : "Set up Tailscale access") {
                        busy = true
                        Task {
                            note = await model.enableTailscale()
                            busy = false
                        }
                    }.disabled(busy)
                    .help("Adds a Tailscale Serve route so paired phones " +
                          "can reach this Mac from anywhere on your " +
                          "tailnet, including mobile data. Tailnet only, " +
                          "never public. Other Serve routes are left alone.")
                } else if model.tsState == "route", !TLS_CERT.isEmpty {
                    Toggle("Use home Wi-Fi address instead of Tailscale",
                           isOn: $model.preferLAN).font(.caption)
                }

                if !model.inviteURI.isEmpty, model.secondsLeft() > 0 {
                    if let qr = qrImage(model.inviteURI, px: 768) {
                        Image(nsImage: qr).interpolation(.none).resizable()
                            .frame(width: 248, height: 248).padding(14)
                            .background(.white)
                    }
                    Text("Scan with your camera and choose Stream Remote.")
                    Text("Valid for about \(model.secondsLeft()) seconds")
                        .foregroundStyle(.secondary)
                    DisclosureGroup("Show the code for manual entry") {
                        Text(model.inviteURI).font(.caption.monospaced())
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    ForEach(Array(model.pending.enumerated()),
                            id: \.offset) { _, item in
                        let name = item["device"] as? String ?? "phone"
                        Button("Approve \(name) on this Mac") {
                            busy = true
                            Task {
                                let reply = await call("POST",
                                    "/v1/pair/approve",
                                    ["invite": model.inviteID,
                                     "label": name])
                                if reply?["status"] as? String == "ok" {
                                    model.inviteURI = ""
                                    model.inviteID = ""
                                    model.pending = []
                                    note = "Approved. Check the phone " +
                                        "for Connected, then say " +
                                        "“Launch Calculator.”"
                                } else {
                                    note = "Could not approve — check " +
                                        "the phone or make a new code."
                                }
                                busy = false
                            }
                        }.buttonStyle(.borderedProminent).disabled(busy)
                    }
                } else if !model.inviteURI.isEmpty {
                    Text("That code expired — make a new one.")
                } else if note.isEmpty {
                    Text("Approve only the phone you are pairing.")
                }
                if !note.isEmpty {
                    Text(note).multilineTextAlignment(.center)
                }
                HStack {
                    Button(busy ? "Working…"
                           : (model.inviteID.isEmpty
                              ? "Pair phone…" : "New code")) {
                        busy = true
                        Task {
                            note = ""
                            model.inviteURI = ""
                            model.pending = []
                            if let err = await model.startPairing() {
                                note = err
                            }
                            busy = false
                        }
                    }.disabled(busy)
                    if !model.inviteID.isEmpty {
                        Button("Cancel") {
                            Task { await model.cancelInvite() }
                        }
                    }
                }

                if !model.devices.isEmpty {
                    Divider()
                    Text("Paired devices").font(.headline)
                    ForEach(Array(model.devices.enumerated()),
                            id: \.offset) { _, d in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(d["label"] as? String ?? "device")
                                if let last = d["last_used"] as? Double,
                                   last > 0 {
                                    Text("last used " + Date(
                                        timeIntervalSince1970: last)
                                        .formatted(.relative(
                                            presentation: .named)))
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                }
                            }
                            Spacer()
                            if let id = d["device_id"] as? String {
                                Button("Revoke") {
                                    Task {
                                        _ = await call("POST",
                                            "/v1/devices/revoke",
                                            ["device_id": id])
                                        await model.refresh()
                                    }
                                }
                            }
                        }.font(.callout)
                    }
                }
            }.padding(24).frame(width: 460)
        }
        .onReceive(timer) { _ in
            // the 1s tick only redraws the countdown; controller calls
            // run every tick while a pairing is open, else every 15s
            now = Date()
            tick += 1
            if !busy, !model.inviteID.isEmpty || tick % 15 == 0 {
                Task { await model.refresh() }
            }
        }
        .task {
            NSApp.activate(ignoringOtherApps: true)
            await model.refresh()
            await model.refreshTailscale()
        }
        .onReceive(NotificationCenter.default.publisher(
            for: NSApplication.willTerminateNotification)) { _ in
            model.cancelInviteSync()
        }
    }
}

// ---------- menu-bar extra ----------
struct MenuBarContent: View {
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Button("Open Stream Remote") {
            openWindow(id: "main")
            NSApp.activate(ignoringOtherApps: true)
        }
        Divider()
        Button("Quit") { NSApp.terminate(nil) }
    }
}

@main
struct StreamRemoteApp: App {
    var body: some Scene {
        Window("Stream Remote", id: "main") {
            PairingView()
        }.windowResizability(.contentSize)
        MenuBarExtra("Stream Remote",
                     systemImage: "iphone.radiowaves.left.and.right") {
            MenuBarContent()
        }
    }
}
