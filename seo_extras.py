"""
Rankings (Google Search Console, Bing Webmaster Tools) and keyword research for seo_audit.py.

Everything here is optional. Without credentials the audit still runs; the report then shows how to connect.

Google Search Console needs:  pip install google-auth requests
  and a service-account JSON key whose email is added as a user on your Search Console property.
Bing Webmaster Tools needs:   an API key (Bing Webmaster Tools > Settings > API access), in an environment variable.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
from collections import defaultdict

STOP = set("""a an and are as at be by for from has have how i in is it its of on or our that the this to was what when where which who why will with you your
we us can do does near me my vs versus best top""".split())
LEAD_MODIFIERS = re.compile(r"\b(hire|hiring|near me|cost|costs|price|pricing|prices|rates?|fees?|quote|quotes|company|companies|agency|agencies|"
                            r"firm|firms|services?|provider|providers|best|top|affordable|cheap|local|book|appointment|free consultation|"
                            r"estimate|for small business|for business)\b", re.I)
WEAK_LEAD = re.compile(r"\b(consultants?|consulting|contractors?|experts?|specialists?|lawyers?|attorneys?|accountants?|advisors?|planners?|"
                       r"designers?|developers?|coach|coaches|cpa)\b", re.I)
INFO_MODIFIERS = re.compile(r"^(what|how|why|when|where|who|which|can|does|do|is|are|should|guide|tips|ideas|examples|vs|versus)\b|\b(meaning|definition|example|examples|template|guide|tutorial|checklist)\b", re.I)
EXPANSIONS_COMMERCIAL = ["{s}", "{s} near me", "{s} {loc}", "best {s} {loc}", "{s} cost", "{s} pricing", "{s} company", "hire {s}", "{s} for small business"]
EXPANSIONS_QUESTION = ["what is {s}", "how much does {s} cost", "how to choose {s}", "do i need {s}"]
CONFIG_TEMPLATE = {
    "site": "https://www.yoursite.com",
    "max_pages": 1000,
    "industry": "e.g. small business consulting",
    "services": ["e.g. business strategy consulting", "e.g. fractional CFO services"],
    "location": "e.g. Denver, CO (or 'nationwide')",
    "seed_keywords": [],
    "search_console": {"property": "sc-domain:yoursite.com", "credentials_file": "gsc-service-account.json"},
    "bing": {"api_key_env": "BING_WEBMASTER_API_KEY"},
    "keyword_suggestions": True,
    "ai": False,
    "tracked_keywords": ["e.g. business consultant denver", "e.g. fractional cfo denver"],
    "business": {
        "name": "", "phone": "", "schema_type": "ProfessionalService",
        "address": {"street": "", "city": "", "region": "", "postal_code": "", "country": "US"},
        "hours": [{"days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"], "opens": "09:00", "closes": "17:00"}],
        "service_areas": ["e.g. Denver, CO", "e.g. Boulder, CO"],
        "gbp_url": "", "profiles": [], "lat": None, "lng": None, "price_range": "$$",
        "serp_location": "e.g. Denver,Colorado,United States"
    },
    "competitors": ["e.g. competitor1.com", "e.g. competitor2.com"],
    "zoho_crm": {"sync": False, "module": "Leads", "lead_source": "PR Outreach", "org_url": "https://crm.zoho.com"},
    "pagespeed_pages": 5,
    "trends_geo": "US",
    "dataforseo": {"location_code": 2840},
}


# ------------------------------------------------------------------------------------------------
# Config
# ------------------------------------------------------------------------------------------------
def find_config(path=None, tool_dir="."):
    for p in [path, os.path.join(os.getcwd(), "seo_config.json"), os.path.join(tool_dir, "seo_config.json")]:
        if p and os.path.exists(p):
            return p
    return None


def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["_dir"] = os.path.dirname(os.path.abspath(path))
    # strip placeholder values so they aren't used as real data
    for k in ("industry", "location"):
        if isinstance(cfg.get(k), str) and cfg[k].startswith("e.g."):
            cfg[k] = ""
    cfg["services"] = [s for s in cfg.get("services", []) if s and not s.startswith("e.g.")]
    cfg["tracked_keywords"] = [s for s in cfg.get("tracked_keywords", []) if s and not s.startswith("e.g.")]
    cfg["competitors"] = [s for s in cfg.get("competitors", []) if s and not s.startswith("e.g.")]
    biz = cfg.get("business") or {}
    biz["service_areas"] = [s for s in biz.get("service_areas", []) if s and not s.startswith("e.g.")]
    if isinstance(biz.get("serp_location"), str) and biz["serp_location"].startswith("e.g."):
        biz["serp_location"] = ""
    biz["hours"] = biz.get("hours") if biz.get("phone") or (biz.get("address") or {}).get("city") else []
    cfg["business"] = biz
    return cfg


# ------------------------------------------------------------------------------------------------
# Google Search Console
# ------------------------------------------------------------------------------------------------
def _gsc_session(cfg):
    sc = cfg.get("search_console") or {}
    cred = sc.get("credentials_file") or ""
    prop = sc.get("property") or ""
    if not prop or "yoursite" in prop:
        return None, "Search Console property not set in seo_config.json"
    if os.environ.get("GSC_CREDENTIALS_JSON") and not os.path.exists(os.path.join(cfg["_dir"], cred or "gsc-service-account.json")):
        info = json.loads(os.environ["GSC_CREDENTIALS_JSON"])
    else:
        path = cred if os.path.isabs(cred) else os.path.join(cfg.get("_dir", "."), cred)
        if not cred or not os.path.exists(path):
            return None, f"Search Console key file not found ({cred or 'credentials_file not set'})"
        with open(path) as f:
            info = json.load(f)
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import AuthorizedSession
    except ImportError:
        return None, "Run `pip install google-auth requests` to connect Search Console"
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/webmasters.readonly"])
    return AuthorizedSession(creds), None


def _gsc_query(session, prop, start, end, dims, row_limit=25000):
    url = "https://searchconsole.googleapis.com/webmasters/v3/sites/" + urllib.parse.quote(prop, safe="") + "/searchAnalytics/query"
    rows, start_row = [], 0
    while True:
        body = {"startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": dims,
                "rowLimit": row_limit, "startRow": start_row, "dataState": "final"}
        r = session.post(url, json=body, timeout=60)
        if r.status_code == 403:
            raise PermissionError("Search Console refused access. Add the service account's email as a user on this property "
                                  "(Search Console > Settings > Users and permissions).")
        if r.status_code == 404:
            raise LookupError(f"Search Console property '{prop}' not found. Use 'sc-domain:yourdomain.com' for a Domain property "
                              "or the exact URL with trailing slash for a URL-prefix property.")
        r.raise_for_status()
        batch = r.json().get("rows", [])
        rows += batch
        if len(batch) < row_limit or start_row > 100000:
            return rows
        start_row += row_limit


def _aggregate(rows, dims):
    """rows with keys [query, page] -> per-query and per-page aggregates with impression-weighted position."""
    q = defaultdict(lambda: {"clicks": 0, "impressions": 0, "pos_w": 0.0, "pages": defaultdict(int)})
    p = defaultdict(lambda: {"clicks": 0, "impressions": 0, "pos_w": 0.0, "queries": defaultdict(int)})
    for r in rows:
        keys = dict(zip(dims, r["keys"]))
        query, page = keys.get("query"), keys.get("page")
        imp, clk, pos = r.get("impressions", 0), r.get("clicks", 0), r.get("position", 0)
        if query:
            a = q[query]
            a["clicks"] += clk; a["impressions"] += imp; a["pos_w"] += pos * imp
            if page:
                a["pages"][page] += imp
        if page:
            b = p[page]
            b["clicks"] += clk; b["impressions"] += imp; b["pos_w"] += pos * imp
            if query:
                b["queries"][query] += imp

    def fin(d, sub):
        out = {}
        for k, v in d.items():
            imp = v["impressions"]
            out[k] = {"clicks": v["clicks"], "impressions": imp, "ctr": round(v["clicks"] / imp, 4) if imp else 0,
                      "position": round(v["pos_w"] / imp, 1) if imp else None,
                      sub: [x for x, _ in sorted(v[sub].items(), key=lambda kv: -kv[1])[:3]]}
        return out
    return fin(q, "pages"), fin(p, "queries")


def fetch_gsc(cfg, log=print):
    session, err = _gsc_session(cfg)
    if not session:
        return {"connected": False, "reason": err}
    prop = cfg["search_console"]["property"]
    end = dt.date.today() - dt.timedelta(days=3)          # GSC data lags 2-3 days
    start = end - dt.timedelta(days=27)
    pstart, pend = start - dt.timedelta(days=28), start - dt.timedelta(days=1)
    log(f"Search Console: {prop}, {start} to {end}")
    dims = ["query", "page"]
    try:
        cur = _gsc_query(session, prop, start, end, dims)
        prev = _gsc_query(session, prop, pstart, pend, dims)
        totals_cur = _gsc_query(session, prop, start, end, ["date"])
        totals_prev = _gsc_query(session, prop, pstart, pend, ["date"])
    except Exception as e:
        log(f"  Search Console error: {e}")
        return {"connected": False, "reason": str(e)}
    qc, pc = _aggregate(cur, dims)
    qp, pp = _aggregate(prev, dims)

    def tot(rows):
        c = sum(r["clicks"] for r in rows); i = sum(r["impressions"] for r in rows)
        pos = sum(r["position"] * r["impressions"] for r in rows) / i if i else None
        return {"clicks": c, "impressions": i, "ctr": round(c / i, 4) if i else 0, "position": round(pos, 1) if pos else None}
    return {"connected": True, "source": "Google Search Console", "property": prop,
            "period": [start.isoformat(), end.isoformat()], "prev_period": [pstart.isoformat(), pend.isoformat()],
            "totals": tot(totals_cur), "prev_totals": tot(totals_prev),
            "queries": qc, "prev_queries": qp, "pages": pc, "prev_pages": pp,
            "daily": [{"date": r["keys"][0], "clicks": r["clicks"], "impressions": r["impressions"]} for r in totals_cur]}


# ------------------------------------------------------------------------------------------------
# Bing Webmaster Tools
# ------------------------------------------------------------------------------------------------
def fetch_bing(cfg, site, log=print):
    b = cfg.get("bing") or {}
    key = os.environ.get(b.get("api_key_env") or "BING_WEBMASTER_API_KEY") or b.get("api_key")
    if not key:
        return {"connected": False, "reason": "No Bing Webmaster API key set"}
    url = ("https://ssl.bing.com/webmaster/api.svc/json/GetQueryStats?" +
           urllib.parse.urlencode({"siteUrl": b.get("site_url") or site.rstrip("/") + "/", "apikey": key}))
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=60) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        log(f"  Bing error: {e}")
        return {"connected": False, "reason": f"Bing Webmaster API error: {e}"}
    rows = data.get("d") or []
    cutoff = dt.datetime.now() - dt.timedelta(days=28)
    agg = defaultdict(lambda: {"clicks": 0, "impressions": 0, "pos_w": 0.0})
    for r in rows:
        m = re.search(r"/Date\((\d+)", str(r.get("Date", "")))
        if m and dt.datetime.fromtimestamp(int(m.group(1)) / 1000) < cutoff:
            continue
        a = agg[r.get("Query", "")]
        imp = r.get("Impressions", 0) or 0
        a["clicks"] += r.get("Clicks", 0) or 0
        a["impressions"] += imp
        a["pos_w"] += (r.get("AvgImpressionPosition", 0) or 0) * imp
    queries = {q: {"clicks": v["clicks"], "impressions": v["impressions"],
                   "ctr": round(v["clicks"] / v["impressions"], 4) if v["impressions"] else 0,
                   "position": round(v["pos_w"] / v["impressions"], 1) if v["impressions"] else None, "pages": []}
               for q, v in agg.items() if q}
    log(f"Bing Webmaster Tools: {len(queries)} queries")
    return {"connected": True, "source": "Bing Webmaster Tools", "queries": queries}


# ------------------------------------------------------------------------------------------------
# Rankings summary
# ------------------------------------------------------------------------------------------------
EXPECTED_CTR = {1: .28, 2: .15, 3: .10, 4: .07, 5: .05, 6: .04, 7: .03, 8: .025, 9: .02, 10: .018}


def summarize_rankings(gsc, bing):
    out = {"gsc": {"connected": gsc.get("connected", False), "reason": gsc.get("reason")},
           "bing": {"connected": bing.get("connected", False), "reason": bing.get("reason")}}
    if gsc.get("connected"):
        q, qp = gsc["queries"], gsc["prev_queries"]
        rows = []
        for k, v in q.items():
            pv = qp.get(k)
            rows.append({"query": k, **{x: v[x] for x in ("clicks", "impressions", "ctr", "position")},
                         "page": (v["pages"] or [None])[0],
                         "prev_position": pv["position"] if pv else None, "prev_clicks": pv["clicks"] if pv else 0,
                         "change": round(pv["position"] - v["position"], 1) if pv and pv["position"] and v["position"] else None})
        rows.sort(key=lambda r: (-r["clicks"], -r["impressions"]))
        movers = [r for r in rows if r["change"] is not None and r["impressions"] >= 20]
        striking = sorted([r for r in rows if r["position"] and 4 <= r["position"] <= 20 and r["impressions"] >= 30],
                          key=lambda r: -r["impressions"])[:40]
        low_ctr = []
        for r in rows:
            pos = r["position"]
            if pos and pos <= 10 and r["impressions"] >= 100:
                exp = EXPECTED_CTR.get(max(1, round(pos)), .02)
                if r["ctr"] < exp * 0.5:
                    low_ctr.append({**r, "expected_ctr": exp})
        pages = sorted([{"page": k, **{x: v[x] for x in ("clicks", "impressions", "ctr", "position")}, "top_queries": v["queries"],
                         "prev_clicks": gsc["prev_pages"].get(k, {}).get("clicks", 0)} for k, v in gsc["pages"].items()],
                       key=lambda r: -r["clicks"])[:100]
        out["gsc"].update({
            "property": gsc["property"], "period": gsc["period"], "prev_period": gsc["prev_period"],
            "totals": gsc["totals"], "prev_totals": gsc["prev_totals"], "daily": gsc["daily"],
            "top_queries": rows[:100], "query_count": len(rows),
            "winners": sorted([m for m in movers if m["change"] >= 1], key=lambda r: -r["change"])[:15],
            "losers": sorted([m for m in movers if m["change"] <= -1], key=lambda r: r["change"])[:15],
            "striking_distance": striking, "low_ctr": sorted(low_ctr, key=lambda r: -r["impressions"])[:20], "pages": pages,
        })
    if bing.get("connected"):
        rows = sorted([{"query": k, **v} for k, v in bing["queries"].items()], key=lambda r: (-r["clicks"], -r["impressions"]))
        out["bing"].update({"top_queries": rows[:50], "query_count": len(rows)})
    return out


# ------------------------------------------------------------------------------------------------
# Keyword research
# ------------------------------------------------------------------------------------------------
def tokens(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP and len(w) > 1]


def stem(w):
    for suf in ("ing", "ers", "er", "es", "s", "ed"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def intent_of(kw):
    if LEAD_MODIFIERS.search(kw):
        return "lead"
    if INFO_MODIFIERS.search(kw):
        return "question"
    if WEAK_LEAD.search(kw):
        return "lead"
    return "topic"


def autocomplete(term, log=print):
    url = "https://suggestqueries.google.com/complete/search?" + urllib.parse.urlencode({"client": "firefox", "hl": "en", "q": term})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return [s for s in data[1] if isinstance(s, str)]
    except Exception:
        return None


def page_index(crawler, results):
    idx = []
    by = {r["url"]: r for r in results}
    for url, p in crawler.pages.items():
        if not p.get("is_html") or p.get("status") != 200 or "noindex" in (p.get("meta_robots", "") + p.get("x_robots", "")).lower():
            continue
        path_words = " ".join(re.split(r"[/\-_.]+", urllib.parse.urlsplit(p["final_url"]).path))
        fields = {
            "title": p.get("title") or "", "h1": " ".join(p.get("h1s", [])), "meta": p.get("meta_desc") or "",
            "heads": " ".join(t for l, t in p.get("headings", []) if l in (2, 3)), "url": path_words,
            "body": " ".join(p.get("paragraphs", [])[:25]),
        }
        idx.append({"url": p["final_url"], "title": p.get("title") or "", "h1": (p.get("h1s") or [""])[0],
                    "meta": p.get("meta_desc") or "", "is_home": p.get("is_home", False),
                    "tok": {k: set(stem(w) for w in tokens(v)) for k, v in fields.items()}, "words": p.get("words", 0)})
    return idx


FIELD_W = {"title": 3.0, "h1": 3.0, "url": 2.0, "heads": 1.5, "meta": 1.0, "body": 0.7}


def match_page(kw, idx):
    kt = [stem(w) for w in tokens(kw)]
    if not kt:
        return None, 0.0
    best, best_s = None, 0.0
    for pg in idx:
        s = 0.0
        for t in kt:
            s += max((w for f, w in FIELD_W.items() if t in pg["tok"][f]), default=0)
        s /= (len(kt) * 3.0)
        if s > best_s:
            best, best_s = pg, s
    return best, round(best_s, 2)


def where_used(kw, pg):
    kt = [stem(w) for w in tokens(kw)]
    return {f: all(t in pg["tok"][f] for t in kt) for f in ("title", "h1", "meta", "heads", "url")}


def keyword_research(cfg, crawler, results, rankings_raw, brand, log=print, ai=False):
    services = cfg.get("services") or []
    loc = (cfg.get("location") or "").strip()
    loc = "" if loc.lower() in ("nationwide", "national", "global", "worldwide", "us", "usa") else loc
    loc = re.sub(r"[,]", "", loc).lower()
    seeds = list(dict.fromkeys(services + (cfg.get("seed_keywords") or [])))
    idx = page_index(crawler, results)
    cands = {}

    def add(kw, source, **extra):
        kw = re.sub(r"\s+", " ", kw.strip().lower())
        if not kw or len(kw) > 80 or brand and brand.lower() in kw and source == "suggest":
            return
        c = cands.setdefault(kw, {"keyword": kw, "sources": set()})
        c["sources"].add(source)
        for k, v in extra.items():
            c.setdefault(k, v)

    gq = (rankings_raw.get("gsc") or {}).get("queries") or {}
    for q, v in gq.items():
        if v["impressions"] >= 5:
            add(q, "search_console", clicks=v["clicks"], impressions=v["impressions"], position=v["position"], ctr=v["ctr"],
                ranking_page=(v["pages"] or [None])[0])
    bq = (rankings_raw.get("bing") or {}).get("queries") or {}
    for q, v in bq.items():
        if v["impressions"] >= 5:
            add(q, "bing", bing_impressions=v["impressions"], bing_position=v["position"])
    for s in seeds:
        add(s, "your services")
    # Expand seeds into lead + question phrasings, and pull Google autocomplete suggestions for them
    suggest_ok = None
    for s in seeds[:12]:
        for pat in EXPANSIONS_COMMERCIAL + EXPANSIONS_QUESTION:
            if "{loc}" in pat and not loc:
                continue
            phrase = pat.format(s=s, loc=loc).strip()
            add(phrase, "pattern")
            if cfg.get("keyword_suggestions", True) and suggest_ok is not False:
                sug = autocomplete(phrase, log)
                if sug is None:
                    suggest_ok = False if suggest_ok is None else suggest_ok
                    continue
                suggest_ok = True
                for x in sug[:8]:
                    add(x, "suggest")
                time.sleep(0.15)
    if seeds:
        log(f"Keyword ideas: {len(cands)} candidates" + ("" if suggest_ok else " (Google suggestions unavailable; using patterns)"))

    ai_ideas = []
    if ai and (cfg.get("industry") or seeds):
        ai_ideas = ai_keywords(cfg, brand, idx, list(cands)[:150], log)
        for it in ai_ideas:
            add(it["keyword"], "claude", ai_intent=it.get("intent"), ai_reason=it.get("why"), ai_page=it.get("target_page"),
                ai_new_page=it.get("new_page_title"))

    rows = []
    for kw, c in cands.items():
        intent = c.get("ai_intent") or intent_of(kw)
        pg, score = match_page(kw, idx)
        rank_url = c.get("ranking_page")
        if rank_url:
            pg = next((x for x in idx if x["url"].rstrip("/") == rank_url.rstrip("/")), pg)
        if c.get("ai_page"):
            pg = next((x for x in idx if x["url"].rstrip("/") == str(c["ai_page"]).rstrip("/")), pg)
        has_page = bool(pg) and (score >= 0.45 or rank_url or c.get("ai_page"))
        imp = c.get("impressions", 0) or 0
        pos = c.get("position")
        # opportunity: demand (impressions or a nominal value for ideas) x room to grow x lead value
        demand = math.log10(imp + 10) if imp else (1.3 if "suggest" in c["sources"] or "claude" in c["sources"] else 1.0)
        room = 1.0 if not pos else (1.6 if 4 <= pos <= 20 else 0.6 if pos < 4 else 1.1)
        value = 1.6 if intent == "lead" else 1.1 if intent == "question" else 1.0
        opp = round(demand * room * value * 10, 1)
        used = where_used(kw, pg) if pg else {}
        if not has_page:
            action, detail = "Create a page", (c.get("ai_new_page") or f"New page targeting “{kw}”: put the phrase in the title, H1 and first paragraph; "
                                               f"answer the searcher's question in the first 60 words and add a clear call to action.")
        elif pos and 4 <= pos <= 20:
            action, detail = "Push to page 1", f"Ranks #{pos:.0f}. Use the exact phrase in the title and an H2, add a short FAQ answering it, and link to this page from 2–3 related pages."
        elif pos and pos <= 3 and imp >= 100 and (c.get("ctr") or 0) < EXPECTED_CTR.get(max(1, round(pos)), .1) * 0.5:
            action, detail = "Improve click-through", "Ranks well but few people click. Rewrite the title and meta description to promise a specific outcome."
        elif not used.get("title") and not used.get("h1"):
            action, detail = "Optimize page", "Add the phrase to this page's title or H1, and use it naturally in the first paragraph and one H2."
        elif not used.get("heads") and intent == "question":
            action, detail = "Add an answer section", f"Add an H2 phrased as “{kw}?” with a 40–60 word direct answer underneath."
        else:
            action, detail = "Keep / monitor", "Already targeted on this page."
        rows.append({
            "keyword": kw, "intent": intent, "sources": sorted(c["sources"]), "impressions": imp or None, "clicks": c.get("clicks"),
            "position": pos, "ctr": c.get("ctr"), "bing_position": c.get("bing_position"),
            "page": pg["url"] if pg and has_page else None, "page_title": pg["title"] if pg and has_page else None,
            "match": score, "in_title": used.get("title", False), "in_h1": used.get("h1", False),
            "action": action, "detail": detail, "why": c.get("ai_reason"), "opportunity": opp,
        })
    rows.sort(key=lambda r: (r["action"] == "Keep / monitor", -r["opportunity"]))

    # Per-page target keyword suggestions
    by_page = defaultdict(list)
    for r in rows:
        if r["page"]:
            by_page[r["page"]].append(r)
    page_targets = []
    for pg in idx:
        kws = sorted(by_page.get(pg["url"], []), key=lambda r: -r["opportunity"])
        if not kws:
            continue
        top = kws[0]
        page_targets.append({
            "page": pg["url"], "title": pg["title"], "primary": top["keyword"], "intent": top["intent"],
            "secondary": [k["keyword"] for k in kws[1:5]],
            "in_title": top["in_title"], "in_h1": top["in_h1"],
            "suggested_title": _title_with(top["keyword"], pg, brand),
        })
    page_targets.sort(key=lambda r: (r["in_title"] and r["in_h1"], r["page"]))
    gaps = [r for r in rows if r["action"] == "Create a page"][:40]
    return {"configured": bool(seeds or gq or bq), "industry": cfg.get("industry"), "location": cfg.get("location"),
            "services": services, "suggestions_live": bool(suggest_ok), "ai": bool(ai_ideas),
            "keywords": rows[:300], "page_targets": page_targets[:150], "gaps": gaps,
            "counts": {"total": len(rows), "lead": sum(r["intent"] == "lead" for r in rows),
                       "question": sum(r["intent"] == "question" for r in rows), "gaps": len([r for r in rows if r["action"] == "Create a page"])}}


def _title_with(kw, pg, brand):
    kw_t = " ".join(w if w in ("and", "or", "for", "of", "in", "the", "to", "a") else w.capitalize() for w in kw.split())
    base = kw_t
    if brand and len(f"{base} | {brand}") <= 60:
        return f"{base} | {brand}"
    return base[:60]


def ai_keywords(cfg, brand, idx, existing, log=print):
    try:
        import anthropic
    except ImportError:
        log("  AI keywords skipped: run `pip install anthropic` first.")
        return []
    pages = [{"url": p["url"], "title": p["title"], "h1": p["h1"]} for p in idx[:120]]
    schema = {"type": "object", "additionalProperties": False, "required": ["keywords"], "properties": {"keywords": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["keyword", "intent", "why", "target_page", "new_page_title"],
        "properties": {"keyword": {"type": "string"}, "intent": {"type": "string", "enum": ["lead", "question", "topic"]},
                       "why": {"type": "string"}, "target_page": {"type": "string"}, "new_page_title": {"type": "string"}}}}}}
    prompt = {
        "business": brand, "industry": cfg.get("industry"), "services": cfg.get("services"), "location": cfg.get("location"),
        "site_pages": pages, "keywords_already_found": existing,
    }
    system = ("You are an SEO strategist focused on generating qualified leads. Suggest 40 search phrases real prospects in this "
              "industry and location type into Google or AI assistants before hiring a provider: high-intent service and 'near me' "
              "phrases, cost and comparison questions, and problem-aware questions. Prefer specific, realistic long-tail phrases. "
              "Don't repeat keywords_already_found. For each, set intent (lead = ready to hire/buy, question = researching), a one-line "
              "reason, target_page (the best existing URL from site_pages, or empty string if none fits) and new_page_title "
              "(a suggested page title when target_page is empty, else empty string). Do not invent search volumes.")
    try:
        client = anthropic.Anthropic()
        import seo_ai
        resp = client.beta.messages.create(  # best writing model (seo_ai.WRITING_MODEL)
            model=seo_ai.WRITING_MODEL, max_tokens=16000, system=system, betas=[seo_ai.FALLBACK_BETA], fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}])
    except anthropic.AuthenticationError:
        log("  AI keywords skipped: no valid API key.")
        return []
    except anthropic.APIStatusError as e:
        log(f"  AI keywords error {e.status_code}: {e.message}")
        return []
    except anthropic.APIConnectionError as e:
        log(f"  AI keywords connection error: {e}")
        return []
    if resp.stop_reason == "refusal":
        return []
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        items = json.loads(text).get("keywords", [])
    except json.JSONDecodeError:
        return []
    log(f"  Claude suggested {len(items)} keywords")
    for it in items:
        it["target_page"] = it.get("target_page") or None
        it["new_page_title"] = (f"New page: “{it['new_page_title']}”" if it.get("new_page_title") else None)
    return items


# ------------------------------------------------------------------------------------------------
# Weekly review summary (the "what to do this week" box at the top of the report)
# ------------------------------------------------------------------------------------------------
def weekly_summary(scores, prev_run, counts, changes, rankings, keywords, issue_groups):
    pts = []
    if prev_run:
        d = scores["overall"] - prev_run["overall"]
        pts.append(f"Overall score {scores['overall']} ({'+' if d >= 0 else ''}{d} vs last run).")
    if changes:
        pts.append(f"{changes['fixed_count']} issue(s) fixed and {changes['new_count']} new since last run.")
    g = rankings.get("gsc", {})
    if g.get("connected"):
        t, p = g["totals"], g["prev_totals"]
        dc = t["clicks"] - p["clicks"]
        pts.append(f"Google: {t['clicks']:,} clicks ({'+' if dc >= 0 else ''}{dc:,} vs prior 28 days), {t['impressions']:,} impressions, "
                   f"average position {t['position'] or '—'}.")
    actions = []
    for gq in issue_groups[:3]:
        actions.append(f"Fix “{gq['title']}” on {gq['n']} page(s).")
    if g.get("connected") and g.get("striking_distance"):
        s = g["striking_distance"][0]
        actions.append(f"Push “{s['query']}” (position {s['position']}) onto page 1.")
    if keywords and keywords.get("gaps"):
        lead_gaps = [k for k in keywords["gaps"] if k["intent"] == "lead"] or keywords["gaps"]
        actions.append(f"Create a page for “{lead_gaps[0]['keyword']}”.")
    return {"points": pts, "actions": actions[:5]}
