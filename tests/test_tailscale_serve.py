"""deploy/tailscale_serve.py: route detection and port choice must never
touch another service's Serve route or accept a Funnel/ambiguous one."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "deploy"))
import tailscale_serve as ts  # noqa: E402

HOST = "box.tail0.ts.net"


def cfg(routes, funnel=None, https=True):
    """routes: {port: proxy}"""
    return {
        "TCP": {str(p): {"HTTPS": https} for p in routes},
        "Web": {f"{HOST}:{p}": {"Handlers": {"/": {"Proxy": prox}}}
                for p, prox in routes.items()},
        **({"AllowFunnel": funnel} if funnel else {}),
    }


# the real config on the maintainer's Mac: three other services + ours
MAC = cfg({443: "http://127.0.0.1:7681", 8443: "http://127.0.0.1:4870",
           11435: "http://localhost:11434", 8999: "http://127.0.0.1:8787"})


class RouteTests(unittest.TestCase):
    def test_http_upstream(self):
        self.assertEqual(ts.route_from_config(MAC, "8787"),
                         f"https://{HOST}:8999")

    def test_tls_upstream_https_insecure(self):
        c = cfg({9443: "https+insecure://127.0.0.1:8787"})
        self.assertEqual(ts.route_from_config(c, "8787"),
                         f"https://{HOST}:9443")

    def test_port_443_has_no_port_in_url(self):
        c = cfg({443: "http://localhost:8787/"})
        self.assertEqual(ts.route_from_config(c, "8787"), f"https://{HOST}")

    def test_other_services_never_match(self):
        c = cfg({443: "http://127.0.0.1:7681", 8443: "http://127.0.0.1:4870"})
        self.assertIsNone(ts.route_from_config(c, "8787"))

    def test_funnel_rejected(self):
        c = cfg({9443: "http://127.0.0.1:8787"},
                funnel={f"{HOST}:9443": True})
        self.assertIsNone(ts.route_from_config(c, "8787"))

    def test_non_https_listener_rejected(self):
        c = cfg({9443: "http://127.0.0.1:8787"}, https=False)
        self.assertIsNone(ts.route_from_config(c, "8787"))

    def test_two_routes_is_ambiguous(self):
        c = cfg({8999: "http://127.0.0.1:8787",
                 9443: "https+insecure://127.0.0.1:8787"})
        self.assertIsNone(ts.route_from_config(c, "8787"))

    def test_other_controller_port(self):
        self.assertIsNone(ts.route_from_config(MAC, "8788"))

    def test_garbage(self):
        for c in (None, {}, {"Web": None}, "x", {"Web": {"nohost": {}}}):
            self.assertIsNone(ts.route_from_config(c, "8787"))


class PortTests(unittest.TestCase):
    def test_skips_every_used_port(self):
        p = ts.pick_port(MAC)
        self.assertNotIn(str(p), {"443", "8443", "11435", "8999"})
        self.assertEqual(p, 9443)

    def test_empty_config(self):
        self.assertEqual(ts.pick_port({}), 8999)
        self.assertEqual(ts.pick_port(None), 8999)

    def test_web_only_key_counts_as_used(self):
        c = {"Web": {f"{HOST}:8999": {}}}
        self.assertEqual(ts.pick_port(c), 9443)

    def test_all_taken(self):
        c = cfg({p: "http://x" for p in ts.CANDIDATE_PORTS})
        self.assertIsNone(ts.pick_port(c))


class UpstreamTests(unittest.TestCase):
    def test_scheme_follows_tls(self):
        self.assertEqual(ts.upstream("8787", False), "http://127.0.0.1:8787")
        self.assertEqual(ts.upstream("8787", True),
                         "https+insecure://127.0.0.1:8787")

    def test_upstreams_are_recognised(self):
        for tls in (False, True):
            self.assertIn(ts.upstream("8787", tls), ts.our_proxies("8787"))


if __name__ == "__main__":
    unittest.main()
