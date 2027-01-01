// Stream Remote — menu-bar companion (macOS 13+).
// Same job as the GTK setup app on Linux: controller status, "Pair
// phone" (invite + QR), approval prompts, paired-device revoke — all
// over the controller's loopback-only endpoints, no token stored here.
import SwiftUI
import AppKit
import CoreImage.CIFilterBuiltins

let CTRL = "http://127.0.0.1:8787"

func call(_ method: String, _ path: String,
          _ body: [String: String]? = nil) async -> [String: Any]? {
    var req = URLRequest(url: URL(string: CTRL + path)!)
    req.httpMethod = method
    req.timeoutInterval = 6
    if let body {
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        req.setValue("application/json", forHTTPHeaderField: "content-type")
    }
    guard let (data, _) = try? await URLSession.shared.data(for: req),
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

func tlsFingerprint() -> String {
    for dir in [
        NSHomeDirectory() + "/.local/share/stream-remote/tls",
        Bundle.main.bundlePath + "/../../tls"] {
        let cert = dir + "/cert.pem"
        if FileManager.default.fileExists(atPath: cert) {
            let p = Process(), o = Pipe()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/openssl")
            p.arguments = ["x509", "-in", cert, "-noout",
                           "-fingerprint", "-sha256"]
            p.standardOutput = o
            try? p.run(); p.waitUntilExit()
            let s = String(data: o.fileHandleForReading.readDataToEndOfFile(),
                           encoding: .utf8) ?? ""
            return s.components(separatedBy: "=").last?
                .trimmingCharacters(in: .whitespacesAndNewlines)
                .replacingOccurrences(of: ":", with: "") ?? ""
        }
    }
    return ""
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
            let br = caps["browser_connected"] as? Bool ?? false
            statusLine = "controller: \(s["status"] ?? "?")" +
                " — \(br ? "helper connected" : "no helper")"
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
        let ep = "https://\(lanIP()):8787"
        let res = await call("POST", "/v1/pair/invite", [
            "endpoint": ep, "fingerprint": tlsFingerprint(),
            "label": Host.current().localizedName ?? "Mac"])
        if let uri = res?["uri"] as? String, let i = res?["invite"] as? String {
            inviteURI = uri
            inviteID = i
            pairing = true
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
