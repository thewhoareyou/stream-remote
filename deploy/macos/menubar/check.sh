#!/bin/bash
# Offline checks for the pairing window's pure functions — extracts
# controllerRoute + pemFingerprint from the PRODUCTION main.swift and
# exercises them. No installer, no GUI, no controller, no invites.
#
#   deploy/macos/menubar/check.sh
set -euo pipefail
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/main.swift"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/sr-window-check.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
cd "$TMP"
export SWIFT_MODULECACHE_PATH="$TMP/modules"
export CLANG_MODULE_CACHE_PATH="$TMP/modules"
mkdir -p "$TMP/modules"

extract() {   # pull one top-level `func` (incl. its leading doc lines)
    awk -v name="$1" '($1 == "func" && index($2, name "(") == 1) { copying=1 }
        copying {print}
        copying && /^}/ {found=1; exit}
        END {if (!found) exit 1}' "$SRC"
}

# ---------- route checks (16) ----------
{
    echo 'import Foundation'
    echo 'let CTRL_PORT = "8787"'   # controllerRoute reads the const
    extract controllerRoute
    cat <<'SWIFT'
typealias Config = [String: Any]
var passes = 0
func verify(_ title: String, _ got: String?, _ expected: String?) {
    guard got == expected else { fatalError("FAIL " + title +
        " — got \(got ?? "nil")") }
    passes += 1
    print("PASS  " + title)
}
func route(_ host: String = "stream.demo.ts.net",
           port: String = "443", tls: Bool = true,
           funnel: Bool = false, proxy: String = "http://127.0.0.1:8787",
           path: String = "/", second: String? = nil) -> String? {
    let key = host + ":" + port
    var web: Config = [key: ["Handlers": [path: ["Proxy": proxy]]]]
    var tcp: Config = [port: ["HTTPS": tls]]
    if let second {
        web["other.demo.ts.net:9888"] = ["Handlers": ["/": ["Proxy": second]]]
        tcp["9888"] = ["HTTPS": true]
    }
    let data: Config = ["Web": web, "TCP": tcp,
                        "AllowFunnel": [key: funnel]]
    return controllerRoute(
        try! JSONSerialization.data(withJSONObject: data))
}
let expected = "https://stream.demo.ts.net"
verify("standard HTTPS and full hostname", route(), expected)
verify("custom HTTPS port", route(port: "8999"), expected + ":8999")
verify("trailing slash on loopback proxy",
       route(proxy: "http://localhost:8787/"), expected)
verify("TLS controller behind Serve (https+insecure)",
       route(port: "9443", proxy: "https+insecure://127.0.0.1:8787"),
       expected + ":9443")
verify("TLS upstream with localhost and slash",
       route(proxy: "https+insecure://localhost:8787/"), expected)
verify("TLS upstream on another port is not ours",
       route(proxy: "https+insecure://127.0.0.1:3000"), nil)
verify("unrelated web service also present",
       route(second: "http://127.0.0.1:3000"), expected)
verify("two matching routes require a decision",
       route(second: "http://127.0.0.1:8787"), nil)
verify("Funnel is excluded", route(funnel: true), nil)
verify("HTTP listener on phone side", route(tls: false), nil)
verify("unrelated controller port",
       route(proxy: "http://127.0.0.1:3000"), nil)
verify("unrelated domain suffix",
       route("mac.demo.ts.net.example"), nil)
verify("out of range port", route(port: "65536"), nil)
verify("path prefix unsupported", route(path: "/other"), nil)
verify("empty config", controllerRoute(Data("{}".utf8)), nil)
verify("unreadable JSON", controllerRoute(Data("invalid".utf8)), nil)
print(String(passes) + " route checks passed")
SWIFT
} > routes.swift
swiftc routes.swift -o routes
./routes

# ---------- certificate checks (6) ----------
{
    echo 'import Foundation'; echo 'import Security'; echo 'import CryptoKit'
    extract pemFingerprint
    cat <<'SWIFT'
let expected = CommandLine.arguments[1]
for path in ["cert.pem", "crlf.pem", "chain.pem"] {
    precondition(pemFingerprint(path) == expected,
                 "Fingerprint mismatch for " + path)
    print("PASS  " + path + " matches OpenSSL leaf fingerprint")
}
for path in ["malformed.pem", "partial.pem", "missing.pem"] {
    precondition(pemFingerprint(path) == nil,
                 "Unexpected certificate in " + path)
    print("PASS  " + path + " rejected")
}
print("6 certificate checks passed")
SWIFT
} > certs.swift
swiftc certs.swift -o certs
for name in cert second; do
    openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
        -subj "/CN=$name.example.invalid" \
        -keyout "$name.key" -out "$name.pem" 2>/dev/null
done
cat cert.pem second.pem > chain.pem
awk '{printf "%s\r\n",$0}' cert.pem > crlf.pem
sed '$d' cert.pem > partial.pem
printf '%s\n' '-----BEGIN CERTIFICATE-----' 'YWJj' \
    '-----END CERTIFICATE-----' > malformed.pem
./certs "$(openssl x509 -in cert.pem -noout -fingerprint -sha256 | cut -d= -f2)"

# ---------- the app itself compiles as a library ----------
swiftc -parse-as-library -target arm64-apple-macosx13.0 \
    -framework SwiftUI -framework AppKit -framework CoreImage \
    "$SRC" -o "$TMP/PairingWindow"
codesign --force --sign - --timestamp=none "$TMP/PairingWindow"
codesign --verify --strict "$TMP/PairingWindow"
echo "PASS  window compiles and ad-hoc signature verifies (not launched)"
