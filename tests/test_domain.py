"""Tests for seo_domain.py. Run: python -m unittest discover -s tests

Network-free: DNS answers, RDAP and certificates are mocked, except the DNS wire-format test, which runs a tiny
DNS server on 127.0.0.1, and the SSL test, which runs a local TLS server with a self-signed certificate.
"""

import datetime as dt
import os
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import seo_audit  # noqa: E402
import seo_domain as sd  # noqa: E402

NOW = dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc)
KEY2048 = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA" + "A" * 348


def fake_dns(zone):
    def resolve(name, qtype):
        v = zone.get((name.lower(), qtype))
        if v == "FAIL":
            return None
        return list(v) if v is not None else []
    return resolve


def run(zone, cfg=None, rdap=None, certs=None, env=None):
    rdap = rdap or {"events": [{"eventAction": "expiration", "eventDate": "2028-01-01T00:00:00Z"}]}
    certs = certs or {}

    def cert(host):
        c = certs.get(host, {"expires": NOW + dt.timedelta(days=80), "issuer": "Let's Encrypt"})
        if isinstance(c, Exception):
            raise c
        return c
    with mock.patch.object(sd, "resolve", fake_dns(zone)), mock.patch.object(sd, "rdap", side_effect=rdap if callable(rdap) else (lambda d: rdap)), \
            mock.patch.object(sd, "cert_info", side_effect=cert), mock.patch.dict(os.environ, env or {}, clear=False):
        return sd.domain_health(cfg or {}, "www.example.com", seo_audit.make_issue, seo_audit.fix, log=lambda *a: None, now=NOW)


GOOD = {
    ("example.com", "MX"): [(10, "aspmx.l.google.com")],
    ("aspmx.l.google.com", "A"): ["142.250.1.27"],
    ("example.com", "TXT"): ["google-site-verification=x", "v=spf1 include:_spf.google.com ~all"],
    ("_spf.google.com", "TXT"): ["v=spf1 include:_netblocks.google.com include:_netblocks2.google.com ~all"],
    ("_netblocks.google.com", "TXT"): ["v=spf1 ip4:35.190.247.0/24 ~all"],
    ("_netblocks2.google.com", "TXT"): ["v=spf1 ip6:2001:4860:4000::/36 ~all"],
    ("_dmarc.example.com", "TXT"): ["v=DMARC1; p=reject; rua=mailto:d@example.com"],
    ("google._domainkey.example.com", "TXT"): ["v=DKIM1; k=rsa; p=" + KEY2048],
    ("example.com", "A"): ["93.184.215.14"],
}


class DomainHealth(unittest.TestCase):
    def ids(self, r):
        return sorted(i["id"] for i in r["issues"])

    def test_healthy_domain(self):
        r = run(GOOD)
        self.assertEqual(self.ids(r), [])
        self.assertEqual(r["score"], 100)
        self.assertEqual(r["email"]["provider"], "Google Workspace")
        self.assertEqual(r["email"]["spf"]["lookups"], 3)
        self.assertEqual(r["email"]["dkim"]["found"][0]["selector"], "google")
        self.assertEqual(r["email"]["dkim"]["found"][0]["key_bits"], 2048)
        self.assertEqual([s["host"] for s in r["ssl"]], ["www.example.com", "example.com"])
        self.assertEqual(r["registration"]["days"], 384)
        self.assertTrue(all(b["listed"] is False for b in r["blacklists"]))
        self.assertEqual(len(r["blacklists"]), 3 + 5)  # 3 domain lists + 5 IP lists for one MX IP

    def test_missing_records(self):
        z = {("example.com", "MX"): [(10, "mx.zoho.com")], ("mx.zoho.com", "A"): ["204.141.33.44"]}
        r = run(z)
        self.assertEqual(self.ids(r), ["dkim_not_found", "dmarc_missing", "spf_missing"])
        spf = next(i for i in r["issues"] if i["id"] == "spf_missing")
        self.assertIn("include:zohomail.com -all", spf["fix"]["value"])
        self.assertIn("p=none", next(i for i in r["issues"] if i["id"] == "dmarc_missing")["fix"]["value"])

    def test_no_mail_domain_gets_null_spf(self):
        r = run({})
        self.assertEqual(self.ids(r), ["dmarc_missing", "spf_missing"])  # no DKIM nag without MX
        self.assertIn('"v=spf1 -all"', r["issues"][0]["fix"]["value"])

    def test_bad_spf_and_dmarc(self):
        z = dict(GOOD)
        z[("example.com", "TXT")] = ["v=spf1 a mx +all"]
        z[("_dmarc.example.com", "TXT")] = ["v=DMARC1; p=none"]
        r = run(z)
        self.assertEqual(self.ids(r), ["dmarc_no_reports", "dmarc_none", "spf_permissive"])
        self.assertEqual(next(i for i in r["issues"] if i["id"] == "spf_permissive")["fix"]["value"], "v=spf1 a mx -all")

    def test_multiple_spf_and_too_many_lookups(self):
        z = dict(GOOD)
        z[("example.com", "TXT")] = ["v=spf1 ~all", "v=spf1 -all"]
        self.assertIn("spf_multiple", self.ids(run(z)))
        z[("example.com", "TXT")] = ["v=spf1 " + " ".join(f"include:s{i}.example.net" for i in range(12)) + " -all"]
        for i in range(12):
            z[(f"s{i}.example.net", "TXT")] = ["v=spf1 ip4:1.2.3.4 -all"]
        r = run(z)
        self.assertIn("spf_too_many_lookups", self.ids(r))
        self.assertEqual(r["email"]["spf"]["lookups"], 12)

    def test_spf_include_loop_terminates(self):
        z = dict(GOOD)
        z[("example.com", "TXT")] = ["v=spf1 include:loop.example.net -all"]
        z[("loop.example.net", "TXT")] = ["v=spf1 include:example.com -all"]
        r = run(z)
        self.assertIn("include loop", r["email"]["spf"]["problems"])

    def test_custom_dkim_selector(self):
        z = dict(GOOD)
        del z[("google._domainkey.example.com", "TXT")]
        z[("mycustom._domainkey.example.com", "TXT")] = ["v=DKIM1; p=" + KEY2048]
        r = run(z, cfg={"domain_health": {"dkim_selectors": ["mycustom"]}})
        self.assertEqual([k["selector"] for k in r["email"]["dkim"]["found"]], ["mycustom"])
        self.assertNotIn("dkim_not_found", self.ids(r))

    def test_blacklisted(self):
        z = dict(GOOD)
        z[("27.1.250.142.bl.spamcop.net", "A")] = ["127.0.0.2"]
        z[("example.com.multi.uribl.com", "A")] = ["127.0.0.4"]
        r = run(z)
        self.assertEqual(self.ids(r).count("blacklisted"), 2)
        self.assertIn("domain|bl|bl.spamcop.net|142.250.1.27", r["alerts"])
        self.assertIn("domain|bl|multi.uribl.com|example.com", r["alerts"])

    def test_refused_lookups_are_unknown_not_clean(self):
        z = dict(GOOD)
        z[("27.1.250.142.zen.spamhaus.org", "A")] = ["127.255.255.254"]
        z[("example.com.dbl.spamhaus.org", "A")] = ["127.255.255.254"]
        z[("example.com.multi.uribl.com", "A")] = ["127.0.0.1"]
        r = run(z)
        self.assertNotIn("blacklisted", self.ids(r))
        unk = [b for b in r["blacklists"] if b["listed"] is None]
        self.assertEqual(len(unk), 3)
        self.assertIn("DQS", next(b for b in unk if b["list"] == "Spamhaus ZEN")["error"])

    def test_dqs_key_changes_zone(self):
        z = dict(GOOD)
        z[("27.1.250.142.KEY123.zen.dq.spamhaus.net".lower(), "A")] = ["127.0.0.4"]
        r = run(z, env={"SPAMHAUS_DQS_KEY": "KEY123"})
        listed = [b for b in r["blacklists"] if b["listed"]]
        self.assertEqual([b["list"] for b in listed], ["Spamhaus ZEN"])
        self.assertTrue(r["dqs"])

    def test_expiry_warnings(self):
        rd = {"events": [{"eventAction": "expiration", "eventDate": "2026-12-18T04:00:00.000Z"}],
              "entities": [{"roles": ["registrar"], "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Example Registrar, Inc."]]]}]}
        certs = {"www.example.com": {"expires": NOW + dt.timedelta(days=10), "issuer": "R11"},
                 "example.com": ssl.SSLCertVerificationError(1, "certificate verify failed")}
        r = run(GOOD, rdap=rd, certs=certs)
        self.assertEqual(sorted(self.ids(r)), ["domain_expiry_critical", "ssl_expiry_warning", "ssl_invalid"])
        self.assertEqual(r["registration"]["registrar"], "Example Registrar, Inc.")
        self.assertEqual(r["registration"]["days"], 5)
        self.assertEqual(len([k for k in r["alerts"] if k.startswith("domain|ssl") or k.startswith("domain|reg")]), 3)

    def test_rdap_subdomain_walks_up(self):
        calls = []

        def rd(d):
            calls.append(d)
            if d != "example.co.uk":
                raise urllib.error.HTTPError("u", 404, "nf", {}, None)
            return {"events": [{"eventAction": "expiration", "eventDate": "2027-06-01T00:00:00Z"}]}
        with mock.patch.object(sd, "rdap", side_effect=rd):
            out = sd.registration("shop.example.co.uk", NOW)
        self.assertEqual(calls, ["shop.example.co.uk", "example.co.uk"])
        self.assertEqual(out["expires"], "2027-06-01")

    def test_dns_failure_is_unknown(self):
        r = run({("example.com", "MX"): "FAIL", ("example.com", "TXT"): "FAIL", ("_dmarc.example.com", "TXT"): "FAIL"})
        self.assertEqual(self.ids(r), [])
        self.assertTrue(all(c["ok"] is None for c in r["checks"] if c["group"] == "Email"))

    def test_email_issues_do_not_lower_score(self):
        iss = [seo_audit.make_issue("dmarc_missing"), seo_audit.make_issue("blacklisted")]
        self.assertEqual(seo_audit.score_site([], iss)["seo"], seo_audit.score_site([], [])["seo"])
        self.assertLess(seo_audit.score_site([], [seo_audit.make_issue("ssl_invalid")])["seo"], seo_audit.score_site([], [])["seo"])


class WireFormat(unittest.TestCase):
    """Runs the built-in DNS client against a local DNS server, including name compression and TCP fallback."""

    def setUp(self):
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", 0))
        self.port = self.udp.getsockname()[1]
        self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp.bind(("127.0.0.1", self.port))
        self.tcp.listen(1)
        threading.Thread(target=self.serve_udp, daemon=True).start()
        threading.Thread(target=self.serve_tcp, daemon=True).start()

    def tearDown(self):
        self.udp.close()
        self.tcp.close()

    def answer(self, q, truncated=False):
        qid = q[:2]
        end = q.index(b"\0", 12) + 5
        question = q[12:end]
        qname, _ = sd._read_name(q, 12)
        qtype = struct.unpack(">H", q[end - 4:end - 2])[0]
        recs = []
        if qname == "nx.test":
            return qid + struct.pack(">HHHHH", 0x8183, 1, 0, 0, 0) + question
        if qtype == 16:
            for strings in ([b"v=spf1 include:a.test ", b"-all"], [b"other"]):
                rd = b"".join(bytes([len(s)]) + s for s in strings)
                recs.append(b"\xc0\x0c" + struct.pack(">HHIH", 16, 1, 60, len(rd)) + rd)
        elif qtype == 15:
            rd = struct.pack(">H", 10) + b"\x02mx\xc0\x0c"  # compressed pointer back to the question name
            recs.append(b"\xc0\x0c" + struct.pack(">HHIH", 15, 1, 60, len(rd)) + rd)
        elif qtype == 1:
            recs.append(b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + socket.inet_aton("127.0.0.2"))
        flags = 0x8180 | (0x0200 if truncated else 0)
        return qid + struct.pack(">HHHHH", flags, 1, 0 if truncated else len(recs), 0, 0) + question + (b"" if truncated else b"".join(recs))

    def serve_udp(self):
        while True:
            try:
                q, addr = self.udp.recvfrom(512)
            except OSError:
                return
            name, _ = sd._read_name(q, 12)
            self.udp.sendto(self.answer(q, truncated=name.startswith("big.")), addr)

    def serve_tcp(self):
        while True:
            try:
                c, _ = self.tcp.accept()
            except OSError:
                return
            with c:
                ln = struct.unpack(">H", c.recv(2))[0]
                q = c.recv(ln)
                a = self.answer(q)
                c.sendall(struct.pack(">H", len(a)) + a)

    def q(self, name, t):
        with mock.patch.object(sd, "_nameservers", return_value=["127.0.0.1"]), mock.patch.object(sd, "DNS_PORT", self.port), \
                mock.patch.dict(sys.modules, {"dns": None, "dns.resolver": None}):
            return sd.resolve(name, t)

    def test_txt_joins_strings(self):
        self.assertEqual(self.q("example.test", "TXT"), ["v=spf1 include:a.test -all", "other"])

    def test_mx_compression(self):
        self.assertEqual(self.q("example.test", "MX"), [(10, "mx.example.test")])

    def test_a(self):
        self.assertEqual(self.q("1.0.0.127.zen.test", "A"), ["127.0.0.2"])

    def test_nxdomain(self):
        self.assertEqual(self.q("nx.test", "A"), [])

    def test_truncated_falls_back_to_tcp(self):
        self.assertEqual(self.q("big.example.test", "TXT"), ["v=spf1 include:a.test -all", "other"])


class RealTLS(unittest.TestCase):
    def test_self_signed_is_invalid(self):
        d = tempfile.mkdtemp()
        key, crt = os.path.join(d, "k.pem"), os.path.join(d, "c.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt, "-days", "5",
                        "-subj", "/CN=localhost"], check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            c, _ = srv.accept()
            try:
                ctx.wrap_socket(c, server_side=True).close()
            except Exception:
                c.close()
        threading.Thread(target=serve, daemon=True).start()
        orig = socket.create_connection
        with mock.patch("socket.create_connection", lambda a, timeout=None: orig(("127.0.0.1", port), timeout)):
            with self.assertRaises(ssl.SSLCertVerificationError):
                sd.cert_info("localhost")
        srv.close()


if __name__ == "__main__":
    unittest.main()
