"""Tests for the leads flow, research tools, Google Business Profile, citations, client logins and SERP features.
Run: python -m unittest discover -s tests      (network-free: a tiny local web server stands in for websites; Google is mocked)
"""

import datetime as dt
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import clients  # noqa: E402
import seo_citations  # noqa: E402
import seo_gbp  # noqa: E402
import seo_integrations  # noqa: E402
import seo_leads  # noqa: E402
import seo_research  # noqa: E402

PAGES = {
    "/": ("Acme Plumbing | Shelton", "Plumbers in Shelton", "We handle drain cleaning in Shelton and water heater repair for homes.", ["/drain.html", "/heater.html"]),
    "/drain.html": ("Drain Cleaning in Shelton", "Drain cleaning in Shelton", "Clogged drains? We also check water heater repair needs. " * 8, ["/"]),
    "/heater.html": ("Water Heater Repair", "Water heater repair", "Tank and tankless water heater repair and replacement. " * 8, ["/"]),
    "/blog/pipes.html": ("Frozen pipes", "How do I stop pipes freezing?", "Insulate pipes. Drain cleaning in Shelton before winter helps. " * 6, ["/"]),
    "/comp/": ("Rival Plumbing", "Rival plumbing", "Sewer line replacement and sump pump installation in Shelton.", ["/comp/sump.html", "/comp/sewer.html"]),
    "/comp/sump.html": ("Sump Pump Installation", "Sump pump installation", "We install sump pumps and battery backup sump pumps. " * 10, []),
    "/comp/sewer.html": ("Sewer Line Replacement", "Sewer line replacement", "Trenchless sewer line replacement and sewer camera inspection. " * 10, []),
}


class Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = PAGES.get(self.path)
        if not p:
            self.send_response(404)
            self.end_headers()
            return
        t, h1, body, links = p
        html = (f"<!doctype html><html><head><title>{t}</title></head><body><h1>{h1}</h1><h2>Why choose us?</h2><p>{body}</p>"
                + "".join(f'<a href="{x}">{x}</a>' for x in links) + "</body></html>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)


def serve():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class LeadsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_old_file_is_upgraded_with_ids_and_names(self):
        with open(os.path.join(self.d, "leads.csv"), "w") as f:
            f.write("date,source,name,email\n2026-01-01,Website form,Jane Smith,jane@x.com\n")
        rows = seo_leads.load_leads(self.d)
        self.assertTrue(rows[0]["id"])
        self.assertEqual((rows[0]["first_name"], rows[0]["last_name"], rows[0]["status"], rows[0]["tags"]), ("Jane", "Smith", "New", "Website form"))

    def test_update_and_crm_needs_last_name(self):
        lead = seo_leads.save_lead(self.d, {"company": "Joe's", "tags": "No website", "source": "No-website finder"})
        with mock.patch.dict(os.environ, {"ZOHO_REFRESH_TOKEN": "x"}):
            with self.assertRaisesRegex(ValueError, "last name"):
                seo_leads.push_to_crm(seo_leads.get_lead(self.d, lead["id"]))
        seo_leads.update_lead(self.d, lead["id"], {"first_name": "Joe", "last_name": "Rossi"})
        got = seo_leads.get_lead(self.d, lead["id"])
        self.assertEqual(got["name"], "Joe Rossi")
        rec = seo_leads.crm_record(got, "No-website finder")
        self.assertEqual((rec["First_Name"], rec["Last_Name"], rec["Company"]), ("Joe", "Rossi", "Joe's"))

    def test_formula_injection_is_neutralised(self):
        seo_leads.save_lead(self.d, {"name": "=HYPERLINK(1)", "email": "a@b.co"})
        with open(os.path.join(self.d, "leads.csv")) as f:
            raw = f.read()
        self.assertIn("'=HYPERLINK", raw)

    def test_webhook_requires_https_and_posts_json(self):
        with self.assertRaises(ValueError):
            seo_leads.send_webhook({"id": "1"}, "http://insecure.example")
        seen = {}

        class R:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

        def fake(req, timeout=0):
            seen["body"] = json.loads(req.data)
            return R()
        with mock.patch("urllib.request.urlopen", fake):
            self.assertEqual(seo_leads.send_webhook({"id": "1", "last_name": "Rossi", "secret": "x"}, "https://flow.zoho.com/hook"), 200)
        self.assertEqual(seen["body"]["last_name"], "Rossi")
        self.assertNotIn("secret", seen["body"])


class ResearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.base = serve()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def docs(self, paths):
        return [seo_research.fetch_doc(self.base + p) for p in paths]

    def test_internal_links_finds_unlinked_mentions(self):
        docs = self.docs(["/", "/drain.html", "/heater.html", "/blog/pipes.html"])
        for d, p in zip(docs, ["/", "/drain.html", "/heater.html", "/blog/pipes.html"]):
            d["links"] = [self.base + x for x in PAGES[p][3]]
        sug = seo_research.internal_links(docs, "Acme Plumbing")
        by_target = {s["target"]: s for s in sug}
        self.assertIn(self.base + "/heater.html", by_target)
        self.assertIn(self.base + "/drain.html", by_target[self.base + "/heater.html"]["sources"])
        self.assertEqual(by_target[self.base + "/drain.html"]["anchor"], "drain cleaning in shelton")

    def test_compare_finds_competitor_topics(self):
        ours = self.docs(["/", "/drain.html", "/heater.html"])
        res = seo_research.compare(ours, self.base + "/comp/", log=lambda *a: None)
        topics = " | ".join(g["topic"] for g in res["gap"])
        self.assertIn("sump pump installation", topics)
        self.assertIn("sewer line replacement", topics)
        self.assertNotIn("drain cleaning", topics)

    def test_brief_and_grade(self):
        b = seo_research.make_brief("sump pump installation", {}, [], [self.base + "/comp/sump.html", self.base + "/comp/sewer.html"], log=lambda *a: None)
        self.assertEqual(len(b["sources"]), 2)
        self.assertTrue(b["terms"])
        good = "# Sump pump installation in Shelton\n## Why choose us?\n" + ("We install sump pumps and battery backup sump pumps. Trenchless sewer line replacement too. " * 12)
        bad = "# Our company\nWe are great. " * 6
        self.assertGreater(seo_research.grade(b, good)["score"], seo_research.grade(b, bad)["score"])
        with self.assertRaises(ValueError):
            seo_research.grade(b, "too short")


class GBPTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        seo_gbp.choose(self.d, "accounts/1", "locations/2", "Acme", "PLACE")
        self.env = mock.patch.dict(os.environ, {"GBP_CLIENT_ID": "a", "GBP_CLIENT_SECRET": "b", "GBP_REFRESH_TOKEN": "c"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.d)

    def test_scheduled_post_publishes_when_due(self):
        calls = []
        p = seo_gbp.save_post(self.d, {"text": "Winter tip", "type": "STANDARD", "status": "Scheduled", "when": "2026-12-20T09:00", "cta": "LEARN_MORE", "url": "https://acme.com"})
        with mock.patch.object(seo_gbp, "_http", lambda url, data=None, **k: calls.append((url, data)) or {"name": "x", "searchUrl": "https://g/x"}):
            self.assertEqual(seo_gbp.publish_due(self.d, now=dt.datetime(2026, 12, 20, 8, 0)), 0)
            self.assertEqual(seo_gbp.publish_due(self.d, now=dt.datetime(2026, 12, 20, 9, 1)), 1)
        self.assertTrue(calls[0][0].endswith("accounts/1/locations/2/localPosts"))
        self.assertEqual(calls[0][1]["callToAction"], {"actionType": "LEARN_MORE", "url": "https://acme.com"})
        self.assertEqual(next(x for x in seo_gbp.posts(self.d) if x["id"] == p["id"])["status"], "Published")

    def test_insights_split_into_two_periods(self):
        def series(metric, v_now, v_before):
            pts = []
            for i in range(56):
                day = dt.date(2026, 12, 17) - dt.timedelta(days=i)
                pts.append({"date": {"year": day.year, "month": day.month, "day": day.day}, "value": str(v_now if i < 28 else v_before)})
            return {"dailyMetric": metric, "timeSeries": {"datedValues": pts}}
        fake = {"multiDailyMetricTimeSeries": [{"dailyMetricTimeSeries": [series("CALL_CLICKS", 2, 1)]}]}
        with mock.patch.object(seo_gbp, "_http", return_value=fake):
            res = seo_gbp.fetch_insights(self.d, today=dt.date(2026, 12, 19))
        calls = next(m for m in res["metrics"] if m["key"] == "CALL_CLICKS")
        self.assertEqual((calls["now"], calls["before"]), (56, 28))

    def test_reviews_new_ones_reported_after_first_check(self):
        page1 = {"reviews": [{"reviewId": "r1", "starRating": "FIVE", "comment": "Great", "reviewer": {"displayName": "Ann"}}], "averageRating": 5, "totalReviewCount": 1}
        page2 = {"reviews": page1["reviews"] + [{"reviewId": "r2", "starRating": "TWO", "comment": "Late", "reviewer": {"displayName": "Bob"}}]}
        with mock.patch.object(seo_gbp, "_http", return_value=page1):
            self.assertEqual(seo_gbp.fetch_reviews(self.d, {}), [])  # first run: nothing is "new"
        with mock.patch.object(seo_gbp, "_http", return_value=page2):
            new = seo_gbp.fetch_reviews(self.d, {})
        self.assertEqual([r["rating"] for r in new], [2])
        self.assertEqual(seo_gbp.review_link(self.d, {}), "https://search.google.com/local/writereview?placeid=PLACE")


class CitationsTest(unittest.TestCase):
    def test_industry_filter_and_status(self):
        cfg = {"industry": "plumbing", "services": ["drain cleaning"]}
        names = [d["name"] for d in seo_citations.for_business(cfg)]
        self.assertIn("Angi", names)
        self.assertNotIn("Avvo", names)
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "link_accounts.csv")
            import seo_outreach
            seo_citations.set_status(p, seo_outreach.ACCOUNT_COLS, "Yelp", "https://biz.yelp.com", "Live", "https://yelp.com/biz/acme")
            rows = seo_citations.tracker(cfg, d, lambda: list(__import__("csv").DictReader(open(p))))
            yelp = next(r for r in rows if r["name"] == "Yelp")
            self.assertEqual((yelp["status"], yelp["live_link_url"]), ("Live", "https://yelp.com/biz/acme"))
        finally:
            shutil.rmtree(d)


class ClientsTest(unittest.TestCase):
    def test_password_cookie_and_reset(self):
        d = tempfile.mkdtemp()
        try:
            pw = clients.upsert(d, "Acme", "Acme Plumbing", ["acme.com"])
            self.assertTrue(clients.check_password(d, "acme", pw))
            self.assertFalse(clients.check_password(d, "acme", pw + "x"))
            ck = clients.make_cookie(d, "secret", "acme")
            self.assertEqual(clients.from_cookie(d, "secret", ck)["sites"], ["acme.com"])
            self.assertIsNone(clients.from_cookie(d, "other-secret", ck))
            self.assertIsNone(clients.from_cookie(d, "secret", ck[:-1] + ("0" if ck[-1] != "0" else "1")))
            clients.upsert(d, "acme", "Acme Plumbing", ["acme.com"], password="")  # reset signs them out
            self.assertIsNone(clients.from_cookie(d, "secret", ck))
            with self.assertRaises(ValueError):
                clients.upsert(d, "admin")
        finally:
            shutil.rmtree(d)


class SerpFeaturesTest(unittest.TestCase):
    def test_dataforseo_features_and_ownership(self):
        res = {"items": [
            {"type": "featured_snippet", "domain": "rival.com", "url": "https://rival.com/x"},
            {"type": "people_also_ask", "items": [{"title": "How much does a plumber cost?", "expanded_element": [{"url": "https://www.acme.com/cost"}]},
                                                  {"title": "Do plumbers fix water heaters?", "expanded_element": [{"url": "https://rival.com/y"}]}]},
            {"type": "organic", "rank_group": 4, "url": "https://acme.com/", "domain": "acme.com"}]}
        r = seo_integrations.parse_dfs_serp(res, "acme.com")
        self.assertEqual(r["position"], 4)
        self.assertFalse(r["serp"]["featured_snippet"]["ours"])
        self.assertEqual(r["serp"]["featured_snippet"]["domain"], "rival.com")
        self.assertTrue(r["serp"]["people_also_ask"]["ours"])
        self.assertEqual(len(r["serp"]["people_also_ask"]["questions"]), 2)


if __name__ == "__main__":
    unittest.main()


class EmailTest(unittest.TestCase):
    def test_intro_email_with_attachment_and_reply_to(self):
        import seo_alerts
        sent = {}

        class FakeSMTP:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def login(self, *a):
                pass

            def send_message(self, m):
                sent["m"] = m
        env = {"SMTP_HOST": "smtp.zoho.com", "SMTP_PORT": "465", "SMTP_USER": "me@agency.com", "SMTP_PASSWORD": "x"}
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(seo_alerts.smtplib, "SMTP_SSL", FakeSMTP):
            os.environ.pop("ALERT_EMAIL", None)
            ok = seo_alerts.send_email("A website for Joe's", "Hi", to="joe@example.com", reply_to="me@agency.com",
                                       attachments=[("draft.html", b"<html></html>", "text/html")], raise_errors=True)
        self.assertTrue(ok)
        m = sent["m"]
        self.assertEqual((m["To"], m["Reply-To"]), ("joe@example.com", "me@agency.com"))
        self.assertEqual([p.get_filename() for p in m.iter_attachments()], ["draft.html"])
        with mock.patch.dict(os.environ, {"SMTP_HOST": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                seo_alerts.send_email("s", "b", to="x@y.com", raise_errors=True)


class FullUrlTest(unittest.TestCase):
    """Addresses can be typed without https://."""

    def test_full_url(self):
        import app
        self.assertEqual(app.full_url("www.site.com"), "https://www.site.com")
        self.assertEqual(app.full_url(" site.com/page "), "https://site.com/page")
        self.assertEqual(app.full_url("http://site.com"), "http://site.com")
        self.assertEqual(app.full_url("HTTPS://site.com"), "HTTPS://site.com")
        self.assertEqual(app.full_url("//site.com"), "https://site.com")
        self.assertEqual(app.full_url(""), "")

    def test_no_browser_url_check(self):
        import app
        self.assertNotIn("<input type=url", app.home_html(""))
        self.assertIn("inputmode=url", app.home_html(""))
