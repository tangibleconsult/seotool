"""Tests for the competitor scout and the side-by-side table (network-free: every source is mocked, a local server stands in for sites)."""

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import seo_ai  # noqa: E402
import seo_local  # noqa: E402
import seo_research  # noqa: E402
import seo_scout  # noqa: E402
from test_features import serve  # noqa: E402

quiet = lambda *a: None
NO_KEYS = {k: "" for k in ("GOOGLE_PLACES_API_KEY", "SERPAPI_KEY", "DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD", "ANTHROPIC_API_KEY")}


def doc(url, title="", h1="", h2=(), text="", words=300, schema=()):
    return {"url": url, "title": title, "h1": h1, "h2": list(h2), "words": words, "text": text, "schema": list(schema), "links": []}


def place(name, url, rating=4.5, reviews=20, **k):
    return {"id": name, "displayName": {"text": name}, "websiteUri": url, "rating": rating, "userRatingCount": reviews, "formattedAddress": "Shelton, CT", **k}


class ScoutTest(unittest.TestCase):
    def find(self, env, where="Shelton, CT", fetch=None, **patches):
        fetch = fetch or (lambda u: doc(u, "Rival", text="We do drain cleaning."))
        with mock.patch.dict(os.environ, {**NO_KEYS, **env}), mock.patch("seo_leads.public_url", lambda u: u), \
                mock.patch.object(seo_research, "fetch_doc", fetch):
            return seo_scout.find_similar("acme.com", {}, ["drain cleaning", "sump pumps"], where, [], quiet)

    def test_google_results_are_merged_filtered_and_ranked(self):
        found = {"drain cleaning in Shelton, CT": [place("Rival", "http://www.rival.com/shelton?utm=1"), place("Acme", "https://acme.com", 4.9, 8),
                                                    place("Yelp page", "https://www.yelp.com/biz/x"), place("Gone", "https://gone.com"),
                                                    place("Closed", "https://closed.com", businessStatus="CLOSED_PERMANENTLY")],
                 "sump pumps in Shelton, CT": [place("Pumps R Us", "https://pumps.com"), place("Rival", "https://rival.com/")]}

        def fetch(u):
            if "gone" in u:
                raise RuntimeError("404")
            return doc(u, "Site", text="Drain cleaning all day." if "rival" in u else "Welcome.")
        with mock.patch.object(seo_local, "places", lambda path, body, fields: {"places": found[body["textQuery"]]}):
            res = self.find({"GOOGLE_PLACES_API_KEY": "k"}, fetch=fetch)
        self.assertEqual([r["domain"] for r in res["rows"]], ["rival.com", "pumps.com"])
        self.assertEqual(res["rows"][0]["url"], "https://rival.com/")
        self.assertEqual(res["rows"][0]["offers"], ["drain cleaning"])
        self.assertEqual(res["rows"][0]["why"], ["Google Maps lists them in Shelton, CT for “drain cleaning”, “sump pumps”"])
        self.assertEqual(res["ours"], {"rating": 4.9, "reviews": 8})

    def test_osm_is_the_free_fallback(self):
        seen = {}

        def http(url, data=None, *a, **k):
            seen["q"] = data
            return {"elements": [{"type": "node", "id": 1, "tags": {"name": "Bob", "website": "bobs.com", "craft": "plumber"}}]}
        with mock.patch.object(seo_local, "geocode", lambda q: (41.3, -73.1, q)), mock.patch.object(seo_local, "_http", http):
            res = self.find({})
        self.assertEqual((res["used"], [r["url"] for r in res["rows"]]), (["OpenStreetMap"], ["https://bobs.com/"]))
        self.assertIn("drain", seen["q"])

    def test_one_source_failing_keeps_the_others(self):
        with mock.patch.object(seo_local, "places", mock.Mock(side_effect=RuntimeError("quota"))), mock.patch.object(seo_ai, "ready", lambda: True), \
                mock.patch.object(seo_scout, "from_claude", lambda *a: [{"name": "Far Co", "url": "https://far.com", "why": "Same size"}]):
            res = self.find({"GOOGLE_PLACES_API_KEY": "k"})
        self.assertEqual([r["name"] for r in res["rows"]], ["Far Co"])
        self.assertIn("quota", res["skipped"][0])

    def test_nationwide_without_any_key_says_what_to_do(self):
        with self.assertRaisesRegex(RuntimeError, "town or city"):
            self.find({}, where="nationwide")

    def test_claude_resumes_a_paused_search(self):
        block = lambda t: types.SimpleNamespace(type="text", text=t)
        replies = [types.SimpleNamespace(stop_reason="pause_turn", content=[block("Looking [1] now. ")], container=types.SimpleNamespace(id="c1")),
                   types.SimpleNamespace(stop_reason="end_turn", content=[block('Done: [{"name":"Far Co","website":"https://far.com","area":"Ohio","why":"Same"}]')], container=None)]
        calls = []
        with mock.patch.object(seo_ai, "create", lambda log, **k: calls.append(k) or replies[len(calls) - 1]):
            rows = seo_scout.from_claude("acme.com", ["x"], "", {}, [], quiet)
        self.assertEqual(rows[0]["url"], "https://far.com")
        self.assertEqual((calls[1]["container"], len(calls[1]["messages"])), ("c1", 2))

    def test_same_site_and_company_filter(self):
        self.assertTrue(seo_scout.same_site("https://www.acme.com/x", "acme.com"))
        self.assertFalse(seo_scout.same_site("notacme.com", "acme.com"))
        self.assertFalse(seo_scout.is_company_site("https://m.facebook.com/acme"))
        self.assertFalse(seo_scout.is_company_site("https://sheltonct.gov"))


class GuessTest(unittest.TestCase):
    SITE = [doc("https://acme.com/", "Acme Plumbing | Plumbers in Shelton, CT", "Welcome"),
            doc("https://acme.com/services/drains", "Drain Cleaning | Acme", "Drain Cleaning in Shelton"),
            doc("https://acme.com/services", "Services | Acme", "Our Services"),
            doc("https://acme.com/services/heaters", "x", "Water Heater Repair", text="Visit us in Derby, CT or Shelton, CT.")]

    def test_reads_services_and_place_from_the_site_without_any_key(self):
        with mock.patch.dict(os.environ, NO_KEYS):
            self.assertEqual(seo_scout.guess_business({}, self.SITE, quiet), (["drain cleaning", "water heater repair"], "Shelton, CT"))

    def test_settings_win(self):
        cfg = {"services": ["roofing"], "business": {"address": {"city": "Hartford", "region": "CT"}}}
        self.assertEqual(seo_scout.guess_business(cfg, self.SITE, quiet), (["roofing"], "Hartford, CT"))

    def test_home_page_title_when_there_are_no_service_pages(self):
        self.assertEqual(seo_scout.services_from_docs(self.SITE[:1], "Acme", "Shelton, CT"), ["plumbing"])
        home = {**self.SITE[0], "url": "https://acmeplumbing.com/"}  # no business name in Settings
        self.assertEqual(seo_scout.services_from_docs([home], "", "Shelton, CT"), ["plumbers"])

    def test_address_from_structured_data(self):
        p = {"jsonld": [{"@type": "LocalBusiness", "address": {"addressLocality": "Milford", "addressRegion": "CT"}}]}
        self.assertEqual(seo_research.page_doc(p)["place"], "Milford, CT")
        self.assertEqual(seo_scout.place_from_docs(self.SITE + [{**self.SITE[0], "place": "Milford, CT"}]), "Milford, CT")

    def test_claude_fills_only_what_settings_leave_blank(self):
        reply = types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text='{"services": ["drain cleaning"], "place": "Derby, CT"}')])
        with mock.patch.object(seo_ai, "ready", lambda: True), mock.patch.object(seo_ai, "create", lambda log, **k: reply):
            self.assertEqual(seo_scout.guess_business({"location": "Shelton, CT"}, self.SITE, quiet), (["drain cleaning"], "Shelton, CT"))
        with mock.patch.object(seo_ai, "ready", lambda: True), mock.patch.object(seo_ai, "create", lambda log, **k: None):
            self.assertEqual(seo_scout.guess_business({}, self.SITE, quiet)[1], "Shelton, CT")


class SideBySideTest(unittest.TestCase):
    def test_coverage(self):
        docs = [doc("/", "Acme", text="We also do sump pumps."), doc("/d", "Drain Cleaning in Shelton")]
        self.assertEqual([seo_scout.coverage(docs, s) for s in ("drain cleaning", "sump pump", "water heaters")], ["page", "mention", ""])

    def test_table_and_gaps_from_real_comparisons(self):
        srv, base = serve()
        try:
            ours = [seo_research.fetch_doc(base + p) for p in ("/", "/drain.html")]
            c = seo_research.compare(ours, base + "/comp/", quiet, services=["drain cleaning", "sump pump installation"])
        finally:
            srv.shutdown()
        self.assertEqual(c["services"]["sump pump installation"], ["", "page"])
        a, b = {**c, "competitor": "one.com"}, {**c, "competitor": "two.com"}
        scout = {"ours": {"rating": 5, "reviews": 2}, "rows": [{"domain": "one.com", "rating": 4.8, "reviews": 90}]}
        t = seo_scout.side_by_side([a, b], scout)
        self.assertEqual(t["names"], ["You", "one.com", "two.com"])
        self.assertTrue(all(len(vals) == 3 for _, _, vals in t["rows"]))
        self.assertIn("2 of 2 competitors have a page about sump pump installation. It wasn't found on your site.", t["gaps"])
        self.assertIn("They typically have 90 Google reviews; you have 2.", t["gaps"])
        self.assertTrue(any("sump pump installation" in x["topic"] for x in t["topics"]))

    def test_comparisons_saved_before_this_feature_still_show(self):
        side = {"pages": 3, "avg_words": 100, "kinds": {"Home": 1}, "schema": []}
        t = seo_scout.side_by_side([{"competitor": "old.com", "ours": side, "theirs": side, "gap": [], "shared": [], "paid": None}])
        self.assertIn(("Pages with structured data", "", ["—", "—"]), t["rows"])
        self.assertEqual((t["services"], t["gaps"], t["topics"]), ([], [], []))


if __name__ == "__main__":
    unittest.main()
