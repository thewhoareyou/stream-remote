// Stream Remote — menu-bar companion (macOS 13+).
// Same job as the GTK setup app on Linux: controller status, "Pair
// phone" (invite + QR), approval prompts, paired-device revoke — all
// over the controller's loopback-only endpoints, no token stored here.
import SwiftUI
import AppKit
import CoreImage.CIFilterBuiltins
import CryptoKit
import Security

// One source of truth for local transport — same resolution as
// deploy/env-paths.sh: https when the env file configures TLS (a TLS
// listener rejects plain HTTP and the controller reads as offline).
let envFile: String? = {
    let xdg = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent(".config/stream-remote/controller.env").path
    for c in [xdg,
              FileManager.default.homeDirectoryForCurrentUser
                  .appendingPathComponent(
                      "stream-remote/deploy/macos/controller.env").path] {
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
let CTRL = (TLS_CERT.isEmpty
            ? "http" : "https") + "://127.0.0.1:" +
           (envVars["STREAM_REMOTE_PORT"] ?? "8787")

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
            completionHandler(.useCredential,
                              URLCredential(trust: trust))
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
    // first non-loopback IPv4 interface address (en0, en1, …)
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

/// The URL the PHONE can reach + the pin it should demand there.
/// - Direct LAN HTTPS: the controller's own TLS cert is the identity —
///   fingerprint embedded so the phone pins it before redeeming.
/// - Tailscale Serve: a DIFFERENT cert (and maybe port) fronts the
///   controller — the phone must use normal CA verification, so no pin.
/// - Neither configured: pairing can't produce a working code — say so.
func phoneEndpoint() -> (url: String, pin: String)? {
    if !TLS_CERT.isEmpty {
        guard FileManager.default.fileExists(atPath: TLS_CERT),
              let fp = pemFingerprint(TLS_CERT) else { return nil }
        return ("https://\(lanIP()):8787",
                fp.replacingOccurrences(of: ":", with: ""))
    }
    // tailscale serve fronts the loopback HTTP listener — ask it for
    // the phone-facing https URL it publishes.
    let p = Process(), o = Pipe()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    p.arguments = ["tailscale", "serve", "status"]
    p.standardOutput = o; p.standardError = FileHandle.nullDevice
    guard (try? p.run()) != nil else { return nil }
    p.waitUntilExit()
    let text = String(data: o.fileHandleForReading.readDataToEndOfFile(),
                      encoding: .utf8) ?? ""
    for word in text.split(whereSeparator: { $0.isWhitespace }) {
        let w = String(word).trimmingCharacters(
            in: CharacterSet(charactersIn: "https://"))
        if w.hasSuffix(".ts.net") || w.contains(".ts.net:") {
            return ("https://" + w, "")
        }
    }
    return nil
}

@MainActor
final class Model: ObservableObject {
    @Published var statusLine = "checking…"
    @Published var pending: [[String: Any]] = []
    @Published var devices: [[String: Any]] = []
    @Published var inviteURI = ""
    @Published var pairing = false
    var inviteID = ""

    func refresh() async {
        if let s = await call("GET", "/v1/state") {
            let caps = s["capabilities"] as? [String: Any] ?? [:]
            // browser_connected describes the Linux Firefox bridge —
            // a Mac host is 'agent': apps/sites via helper + scripts.
            let mode = (caps["media_ops"] as? Bool ?? false)
                ? ((caps["browser_connected"] as? Bool ?? false)
                   ? "Firefox connected" : "Firefox not connected")
                : "agent host"
            statusLine = "controller: \(s["status"] ?? "?") — \(mode)"
        } else {
            statusLine = "controller: offline"
        }
        if let p = await call("GET", "/v1/pair/pending") {
            pending = p["pending"] as? [[String: Any]] ?? []
        }
        if let d = await call("GET", "/v1/devices") {
            devices = d["devices"] as? [[String: Any]] ?? []
        }
    }

    func startPairing() async {
        if !inviteID.isEmpty {
            _ = await call("POST", "/v1/pair/cancel", ["invite": inviteID])
        }
        guard let ep = phoneEndpoint() else {
            // never emit a code with a missing/empty pin — the phone
            // would pin nothing at all
            if !TLS_CERT.isEmpty {
                statusLine = "TLS configured but cert unreadable " +
                    "or invalid: \(TLS_CERT) — run deploy/tls.sh"
            } else {
                statusLine = "No phone-reachable endpoint — run " +
                    "deploy/tls.sh or 'tailscale serve' first"
            }
            return
        }
        let res = await call("POST", "/v1/pair/invite", [
            "endpoint": ep.url, "fingerprint": ep.pin,
            "label": Host.current().localizedName ?? "Mac"])
        if let uri = res?["uri"] as? String, let i = res?["invite"] as? String {
            inviteURI = uri
            inviteID = i
            pairing = true
        } else {
            statusLine = "Couldn't create an invite — controller offline?"
        }
    }

    func approve(_ inv: String, _ dev: String) async {
        _ = await call("POST", "/v1/pair/approve",
                       ["invite": inv, "label": dev])
        await refresh()
    }

    func revoke(_ id: String) async {
        _ = await call("POST", "/v1/devices/revoke", ["device_id": id])
        await refresh()
    }
}

struct PairView: View {
    @ObservedObject var model: Model
    var body: some View {
        VStack(spacing: 14) {
            Text("Pair phone").font(.headline)
            if let img = qrImage(model.inviteURI) {
                Image(nsImage: img)
                    .interpolation(.none).resizable()
                    .frame(width: 220, height: 220)
            }
            Text(model.inviteURI).font(.caption)
                .textSelection(.enabled).lineLimit(3)
                .frame(maxWidth: 260)
            Text("Single use — expires shortly. Approve on this Mac "
                 + "when the phone asks.")
                .font(.caption).foregroundStyle(.secondary)
            Button("Done") { model.pairing = false }
        }
        .padding(24)
    }
}

struct MenuView: View {
    @ObservedObject var model: Model
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Text(model.statusLine)
        Divider()
        Button("Pair phone…") {
            Task {
                await model.startPairing()
                openWindow(id: "pair")
            }
        }
        ForEach(Array(model.pending.enumerated()), id: \.offset) { _, p in
            let inv = p["invite_id"] as? String ?? ""
            let dev = p["device"] as? String ?? "phone"
            Button("Approve \(dev)?") {
                Task { await model.approve(inv, dev) }
            }
        }
        if !model.devices.isEmpty {
            Divider()
            Text("Paired phones")
            ForEach(Array(model.devices.enumerated()), id: \.offset) { _, d in
                Button("Revoke \(d["label"] as? String ?? "device")") {
                    Task { await model.revoke(d["device_id"] as? String ?? "") }
                }
            }
        }
        Divider()
        Button("Quit") { NSApp.terminate(nil) }
    }
}

@main
struct StreamRemoteApp: App {
    @StateObject private var model = Model()
    private let timer = Timer.publish(every: 3, on: .main,
                                      in: .common).autoconnect()

    var body: some Scene {
        MenuBarExtra("Stream Remote",
                     systemImage: "dot.radiowaves.left.and.right") {
            MenuView(model: model)
                .onReceive(timer) { _ in Task { await model.refresh() } }
                .task { await model.refresh() }
        }
        Window("Pair phone", id: "pair") {
            PairView(model: model)
        }
        .defaultSize(width: 320, height: 400)
        .windowResizability(.contentSize)
        .handlesExternalEvents(matching: ["pair"])
    }
}
