"""
Research tools that work from real pages, not guesses:

  compare()        competitor comparison: crawls a competitor (up to 40 pages) and compares the topics they cover with yours,
                   page types (service, location, blog), depth and schema. With DataForSEO (paid, optional) it adds their
                   estimated monthly Google traffic, how many keywords they rank for, and the keywords they rank for that you don't.
  make_brief()     content brief for a keyword: reads the pages ranking on top (found with SerpApi or DataForSEO, or URLs you
                   paste), then gives target length, headings they all cover, terms to use, questions to answer. Opus 5.5 turns
                   that into an outline when the Anthropic key is set.
  grade()          content grader: scores a draft (pasted text or a URL) 0-100 against a brief.
  internal_links() internal linking suggestions from the crawl: pages that mention another page's topic but don't link to it.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import statistics
import urllib.parse
from collections import Counter, defaultdict

import seo_audit

STOP = set("""a about above after again against all also am an and any are as at be because been before being below between both but by can
could did do does doing down during each few for from further get got had has have having he her here hers him his how i if in into is it
its itself just let me more most my no nor not now of off on once only or other our ours out over own same she should so some such than that
the their theirs them then there these they this those through to too under until up very was we were what when where which while who whom
why will with you your yours us best top new free near more most get one two three use using used via per like make
home page click read learn contact us call today now menu skip content copyright reserved privacy policy terms cookie cookies site""".split())
WORD = re.compile(r"[a-z][a-z0-9'-]{1,}")


def words(text):
    return [w.strip("'-") for w in WORD.findall((text or "").lower())]


def phrases(text, n_max=3):
    """1-3 word phrases without stopwords at the edges."""
    ws = words(text)
    out = []
    for n in range(1, n_max + 1):
        for i in range(len(ws) - n + 1):
            g = ws[i:i + n]
            if g[0] in STOP or g[-1] in STOP or any(len(x) < 3 for x in (g[0], g[-1])):
                continue
            out.append(" ".join(g))
    return out


def stem(p):
    return " ".join(re.sub(r"(ies|es|s|ing|ed)$", "", w) if len(w) > 4 else w for w in p.split())


# ------------------------------------------------------------------------------------------------
# page summaries (from a crawl, or one fetched page)
# ------------------------------------------------------------------------------------------------
def schema_place(p):
    """"City, ST" from the address in a page's structured data, or ""."""
    stack = list(p.get("jsonld") or [])
    while stack:
        o = stack.pop(0)
        if isinstance(o, list):
            stack += o
        elif isinstance(o, dict):
            if isinstance(o.get("addressLocality"), str) and o["addressLocality"].strip():
                region = o.get("addressRegion")
                return ", ".join(x.strip() for x in (o["addressLocality"], region) if isinstance(x, str) and x.strip())[:80]
            stack += [v for v in o.values() if isinstance(v, (dict, list))]
    return ""


def page_doc(p):
    return {"url": p.get("final_url") or p.get("url"), "title": p.get("title") or "", "h1": (p.get("h1s") or [""])[0],
            "h2": [t for lv, t in p.get("headings") or [] if lv in (2, 3)][:30], "words": p.get("words") or 0,
            "text": " ".join(p.get("paragraphs") or [])[:12000], "schema": p.get("schema_types") or [], "place": schema_place(p),
            "links": [x["url"] for x in p.get("links_out") or [] if x.get("internal")][:300]}


def page_kind(url, doc):
    u = urllib.parse.urlsplit(url).path.lower()
    if u in ("", "/"):
        return "Home"
    if re.search(r"/(blog|news|articles?|insights|resources|posts?)/", u + "/") or "BlogPosting" in doc["schema"] or "Article" in doc["schema"]:
        return "Blog / article"
    if re.search(r"/(locations?|areas?|service-areas?|cities)/", u + "/") or re.search(r"-(in|near)-[a-z-]+/?$", u):
        return "Location page"
    if re.search(r"/(services?|solutions?|what-we-do|practice-areas?)/", u + "/"):
        return "Service page"
    if re.search(r"/(about|team|contact|faq|careers|privacy|terms)", u):
        return "About / contact / legal"
    return "Other page"


def index_path(reports_dir, host):
    return os.path.join(reports_dir, re.sub(r"[^\w.-]", "_", host), "pages_index.json")


def save_index(reports_dir, crawler):
    docs = [page_doc(p) for p in crawler.pages.values() if p.get("is_html") and p.get("status") == 200]
    p = index_path(reports_dir, crawler.site_host)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(docs, f)


def load_index(reports_dir, host):
    try:
        with open(index_path(reports_dir, host), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def crawl_docs(url, max_pages=40, log=print):
    cr = seo_audit.Crawler(url, max_pages=max_pages, workers=4, log=lambda *a: None)
    cr.crawl()
    docs = [page_doc(p) for p in cr.pages.values() if p.get("is_html") and p.get("status") == 200]
    if not docs:
        raise RuntimeError(f"Couldn't load any pages from {url}.")
    return docs, cr.site_host


def topics(docs):
    """phrase -> {urls}, from titles, H1s and H2/H3s (what a site says its pages are about)."""
    t = defaultdict(set)
    for d in docs:
        for line in [d["title"], d["h1"]] + d["h2"]:
            for ph in set(phrases(line)):
                if len(ph) > 3:
                    t[stem(ph)].add(d["url"])
    return t


# ------------------------------------------------------------------------------------------------
# competitor comparison
# ------------------------------------------------------------------------------------------------
COMPETITOR_PAGES = 40


def compare(our_docs, competitor_url, log=print, dfs=None, our_host="", services=()):
    log(f"Reading {competitor_url}")
    their_docs, their_host = crawl_docs(competitor_url, COMPETITOR_PAGES, log)
    ours_t, theirs_t = topics(our_docs), topics(their_docs)
    our_text = " ".join(stem(" ".join(words(d["title"] + " " + d["h1"] + " " + " ".join(d["h2"]) + " " + d["text"][:3000]))) for d in our_docs)

    def label(st, urls_docs, ts):
        return next((ph for d in urls_docs for line in [d["title"], d["h1"]] + d["h2"] for ph in phrases(line) if stem(ph) == st), st)
    gap = []
    for st, urls in theirs_t.items():
        n_words = len(st.split())
        if st in ours_t or n_words == 1 or (f" {st} " in f" {our_text} "):
            continue
        docs = [d for d in their_docs if d["url"] in urls]
        gap.append({"topic": label(st, docs, theirs_t), "pages": len(urls), "example": sorted(urls)[0], "words": n_words})
    gap.sort(key=lambda g: (-g["pages"], -g["words"]))
    gap_all = {stem(g["topic"]): g["topic"] for g in gap[:400]}  # for topics several competitors share
    # drop phrases contained in a longer gap phrase from the same page
    seen, gap2 = [], []
    for g in gap:
        if any(g["topic"] in s for s in seen):
            continue
        seen.append(g["topic"])
        gap2.append(g)
    shared = sorted((label(st, their_docs, theirs_t) for st in set(ours_t) & set(theirs_t) if len(st.split()) > 1), key=len)[:40]

    def profile(docs):
        kinds = Counter(page_kind(d["url"], d) for d in docs)
        return {"pages": len(docs), "avg_words": round(statistics.mean(d["words"] for d in docs)) if docs else 0,
                "kinds": dict(kinds), "schema": sorted({s for d in docs for s in d["schema"]})[:15],
                "question_pages": sum(any(h.strip().endswith("?") for h in [d["h1"]] + d["h2"]) for d in docs),
                "schema_pages": sum(bool(d["schema"]) for d in docs)}
    import seo_scout
    out = {"competitor": their_host, "url": competitor_url, "checked_at": dt.datetime.now().isoformat(timespec="minutes"),
           "ours": profile(our_docs), "theirs": profile(their_docs), "gap": gap2[:60], "gap_all": gap_all, "shared": shared, "paid": None,
           "services": {s: [seo_scout.coverage(our_docs, s), seo_scout.coverage(their_docs, s)] for s in services}}
    if dfs:
        try:
            out["paid"] = paid_compare(dfs, our_host, their_host, log)
        except Exception as ex:
            out["paid"] = {"error": str(ex)[:200]}
    return out


def paid_compare(dfs, our_host, their_host, log=print):
    """DataForSEO Labs: traffic estimate and keyword gap. About $0.02-0.05 per comparison."""
    loc = {"location_code": 2840, "language_code": "en"}

    def overview(dom):
        r = dfs("dataforseo_labs/google/domain_rank_overview/live", [{"target": dom, **loc}])
        it = (((r.get("tasks") or [{}])[0].get("result") or [{}])[0].get("items") or [{}])[0]
        org = (it.get("metrics") or {}).get("organic") or {}
        return {"keywords": org.get("count"), "traffic": round(org.get("etv") or 0), "top3": (org.get("pos_1") or 0) + (org.get("pos_2_3") or 0)}

    def ranked(dom, limit=300):
        r = dfs("dataforseo_labs/google/ranked_keywords/live", [{"target": dom, **loc, "limit": limit, "order_by": ["keyword_data.keyword_info.search_volume,desc"]}])
        items = (((r.get("tasks") or [{}])[0].get("result") or [{}])[0].get("items") or [])
        out = {}
        for it in items:
            kd = it.get("keyword_data") or {}
            se = (it.get("ranked_serp_element") or {}).get("serp_item") or {}
            out[kd.get("keyword")] = {"volume": (kd.get("keyword_info") or {}).get("search_volume"), "position": se.get("rank_group"), "url": se.get("url")}
        return out
    o, t = overview(our_host.replace("www.", "")), overview(their_host.replace("www.", ""))
    ours, theirs = ranked(our_host.replace("www.", "")), ranked(their_host.replace("www.", ""))
    gap = [{"keyword": k, **v} for k, v in theirs.items() if k and k not in ours and (v.get("position") or 99) <= 20]
    gap.sort(key=lambda x: -(x.get("volume") or 0))
    both = [{"keyword": k, "ours": ours[k]["position"], "theirs": v["position"], "volume": v.get("volume")} for k, v in theirs.items() if k in ours]
    both.sort(key=lambda x: -(x.get("volume") or 0))
    return {"ours": o, "theirs": t, "keyword_gap": gap[:50], "both": both[:30]}


# ------------------------------------------------------------------------------------------------
# content briefs + grader
# ------------------------------------------------------------------------------------------------
def top_urls(keyword, cfg, log=print):
    """Top organic results and People-also-ask questions for a keyword, from SerpApi or DataForSEO. ([], []) if neither is set."""
    import seo_integrations as integ
    skip = ("youtube.com", "facebook.com", "reddit.com", "yelp.com", "wikipedia.org", "amazon.com", "linkedin.com", "instagram.com", "pinterest.com")
    loc = ((cfg.get("business") or {}).get("serp_location") or cfg.get("location") or "")
    if os.environ.get("SERPAPI_KEY"):
        q = {"engine": "google", "q": keyword, "num": 10, "api_key": os.environ["SERPAPI_KEY"], "hl": "en", "gl": "us", **({"location": loc} if loc else {})}
        d = integ._get_json("https://serpapi.com/search.json?" + urllib.parse.urlencode(q), timeout=90)
        urls = [r["link"] for r in d.get("organic_results") or [] if r.get("link")]
        paa = [r.get("question") for r in d.get("related_questions") or [] if r.get("question")]
    elif integ.dfs_ready():
        where, _ = integ.dfs_location(cfg, log)
        d = integ.dfs("serp/google/organic/live/advanced", [{"keyword": keyword, "language_code": "en", "depth": 10, **where}])
        items = (((d.get("tasks") or [{}])[0].get("result") or [{}])[0].get("items") or [])
        urls = [i["url"] for i in items if i.get("type") == "organic" and i.get("url")]
        paa = [q.get("title") for i in items if i.get("type") == "people_also_ask" for q in i.get("items") or [] if q.get("title")]
    else:
        return [], []
    return [u for u in urls if not any(s in u for s in skip)][:6], paa[:10]


def fetch_doc(url):
    res = seo_audit.fetch(url)
    if res["status"] != 200:
        raise RuntimeError(f"{url} returned {res['status'] or res['error']}")
    parser = seo_audit.PageParser(res["final_url"])
    parser.feed(seo_audit.decode_body(res["body"], res["headers"]))
    p = {"url": url, "final_url": res["final_url"], "title": parser.title, "headings": parser.headings, "h1s": [t for lv, t in parser.headings if lv == 1],
         "paragraphs": parser.paragraphs, "words": parser.words_main or parser.words_all, "schema_types": [], "links_out": [],
         "jsonld": seo_audit.parse_jsonld(parser.jsonld_raw)[0]}
    return page_doc(p)


def _terms(docs, keyword):
    """Terms most top pages use: 2-3 word phrases in at least 2 pages (or half of them), ranked by how many pages use them."""
    kw = set(words(keyword))
    df, tf = Counter(), Counter()
    for d in docs:
        ps = phrases(d["title"] + ". " + d["h1"] + ". " + ". ".join(d["h2"]) + ". " + d["text"])
        c = Counter(stem(p) for p in ps)
        tf.update(c)
        df.update(set(c))
    need = max(2, math.ceil(len(docs) / 2)) if len(docs) > 2 else 1
    label = {}
    for d in docs:
        for p in phrases(d["text"] + " " + " ".join(d["h2"])):
            label.setdefault(stem(p), p)
    out = []
    for st, n in df.most_common(400):
        if n < need or st in {stem(w) for w in kw}:
            continue
        lab = label.get(st, st)
        if len(lab.split()) == 1 and (lab in STOP or len(lab) < 5):
            continue
        out.append({"term": lab, "pages": n, "uses": round(tf[st] / n, 1)})
    multi = [t for t in out if " " in t["term"]][:30]
    single = [t for t in out if " " not in t["term"]][:15]
    return multi + single


BRIEF_SYSTEM = """You are a senior SEO content strategist. From the analysis of the pages ranking on top for a keyword, write a content brief
for a page that would deserve to outrank them for this business. Use the business facts given and never invent prices, statistics, credentials
or claims (write [placeholders] where the writer must add facts). Return JSON: title (50-60 characters), meta_description (140-155 characters),
h1, outline (6-10 H2 sections, each with a one-line note on what to cover), questions (5-8 questions to answer directly), angle (one sentence on
how to beat the current results), and internal_links (pages from the site list that should link to or from this page)."""


def make_brief(keyword, cfg, our_docs=None, urls=None, log=print):
    paa = []
    if not urls:
        urls, paa = top_urls(keyword, cfg, log)
    if not urls:
        raise RuntimeError("Paste 3 to 5 top-ranking URLs for this keyword, or connect SerpApi or DataForSEO to find them automatically.")
    docs = []
    for u in urls[:6]:
        try:
            log(f"Reading {u}")
            docs.append(fetch_doc(u))
        except Exception as ex:
            log(f"  skipped {u}: {ex}")
    if not docs:
        raise RuntimeError("Couldn't read any of those pages.")
    wc = sorted(d["words"] for d in docs)
    h2 = Counter(stem(" ".join(words(h))) for d in docs for h in d["h2"])
    h2_label = {}
    for d in docs:
        for h in d["h2"]:
            h2_label.setdefault(stem(" ".join(words(h))), h)
    common_h = [h2_label[k] for k, n in h2.most_common(60) if n >= 2][:15]
    questions = list(dict.fromkeys(paa + [h for d in docs for h in d["h2"] if h.strip().endswith("?")]))[:15]
    brief = {"keyword": keyword, "created": dt.datetime.now().isoformat(timespec="minutes"),
             "sources": [{"url": d["url"], "title": d["title"], "words": d["words"], "headings": len(d["h2"])} for d in docs],
             "target_words": int(statistics.median(wc) * 1.1) if wc else 1000, "word_range": [wc[0], wc[-1]] if wc else [0, 0],
             "target_headings": int(statistics.median([len(d["h2"]) for d in docs]) or 5),
             "terms": _terms(docs, keyword), "common_headings": common_h, "questions": questions, "ai": None}
    try:
        import seo_ai
        if seo_ai.ready():
            log("Claude is writing the outline")
            site_pages = [{"url": d["url"], "title": d["title"]} for d in (our_docs or [])[:80]]
            facts = {"business": (cfg.get("business") or {}).get("name"), "industry": cfg.get("industry"), "services": cfg.get("services"),
                     "location": cfg.get("location")}
            schema = seo_ai.strict({"title": {"type": "string"}, "meta_description": {"type": "string"}, "h1": {"type": "string"},
                                    "outline": {"type": "array", "items": seo_ai.strict({"h2": {"type": "string"}, "note": {"type": "string"}})},
                                    "questions": {"type": "array", "items": {"type": "string"}}, "angle": {"type": "string"},
                                    "internal_links": {"type": "array", "items": {"type": "string"}}})
            brief["ai"] = seo_ai.write_json(BRIEF_SYSTEM, json.dumps({"keyword": keyword, "facts": facts, "site_pages": site_pages,
                                                                      "analysis": {k: brief[k] for k in ("target_words", "terms", "common_headings", "questions", "sources")}}),
                                            schema, log, effort="medium")
    except Exception as ex:
        log(f"  Outline skipped: {ex}")
    return brief


def grade(brief, text="", url="", title=""):
    """Score 0-100 with what to fix. Pass pasted text, or a URL to read."""
    if url:
        d = fetch_doc(url)
        title, h1, h2s, body = d["title"], d["h1"], d["h2"], d["text"]
        n_words = d["words"]
    else:
        lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
        md_h = [re.sub(r"^#+\s*", "", x) for x in lines if x.startswith("#") or re.match(r"^<h[1-3]", x, re.I)]
        h1 = next((re.sub(r"^#\s*", "", x) for x in lines if x.startswith("# ")), md_h[0] if md_h else "")
        h2s = [re.sub(r"<[^>]+>", "", h) for h in md_h if h != h1]
        body = re.sub(r"<[^>]+>", " ", text or "")
        n_words = len(words(body))
    if n_words < 30:
        raise ValueError("Paste at least a few paragraphs (or a page address) to grade.")
    have = " ".join(stem(w) for w in words(title + " " + h1 + " " + " ".join(h2s) + " " + body))
    terms = brief.get("terms") or []
    used = [t for t in terms if f" {stem(t['term'])} " in f" {have} "]
    missing = [t["term"] for t in terms if t not in used]
    cov = len(used) / max(1, len(terms))
    tw = brief.get("target_words") or 1000
    length = min(1.0, n_words / tw) if n_words < tw else (1.0 if n_words <= tw * 1.8 else 0.85)
    heads = min(1.0, len(h2s) / max(1, brief.get("target_headings") or 5))
    kw = brief["keyword"].lower()
    first = " ".join(words(body)[:120])
    kw_places = {"title": kw in (title or "").lower(), "h1": kw in (h1 or "").lower(), "intro": kw in first}
    kwscore = sum(kw_places.values()) / 3 if (title or h1) else (1.0 if kw_places["intro"] else 0.0)
    sents = [s for s in re.split(r"[.!?]+\s", body) if len(s.split()) > 2]
    avg_sent = statistics.mean(len(s.split()) for s in sents) if sents else 20
    read = 1.0 if avg_sent <= 20 else max(0.4, 1 - (avg_sent - 20) / 25)
    qs = brief.get("questions") or (brief.get("ai") or {}).get("questions") or []
    answered = [q for q in qs if len(set(words(q)) - STOP) and len((set(words(q)) - STOP) & set(words(body))) / len(set(words(q)) - STOP) >= 0.6]
    qscore = len(answered) / len(qs) if qs else 1.0
    score = round(100 * (0.40 * cov + 0.20 * length + 0.10 * heads + 0.10 * kwscore + 0.10 * read + 0.10 * qscore))
    tips = []
    if cov < 0.7:
        tips.append(f"Cover more of what top pages discuss: {', '.join(missing[:10])}.")
    if n_words < tw * 0.8:
        tips.append(f"It's {n_words} words; top pages are around {tw}. Add depth, not filler.")
    if heads < 0.8:
        tips.append(f"Break it into more sections: top pages use about {brief.get('target_headings')} subheadings.")
    for k, ok in kw_places.items():
        if not ok and (k == "intro" or title or h1):
            tips.append(f"Use “{brief['keyword']}” in the {'first paragraph' if k == 'intro' else k.upper() if k == 'h1' else k}.")
    if avg_sent > 22:
        tips.append(f"Shorter sentences: they average {round(avg_sent)} words.")
    if qs and qscore < 0.6:
        tips.append("Answer these questions directly: " + "; ".join(q for q in qs if q not in answered)[:400])
    return {"score": score, "words": n_words, "coverage": round(cov * 100), "used": [t["term"] for t in used], "missing": missing[:25],
            "headings": len(h2s), "keyword": kw_places, "avg_sentence": round(avg_sent, 1), "answered": len(answered), "questions": len(qs), "tips": tips}


# ------------------------------------------------------------------------------------------------
# internal linking suggestions
# ------------------------------------------------------------------------------------------------
def internal_links(docs, brand="", max_out=60):
    """For each target page, find pages that mention its main phrase in their text but don't link to it."""
    brand_w = set(words(brand))
    by_url = {d["url"]: d for d in docs}
    inlinks = Counter(u for d in docs for u in set(d["links"]))
    texts = {d["url"]: " " + " ".join(words(d["text"])) + " " for d in docs}
    out = []
    for t in docs:
        if page_kind(t["url"], t) in ("Home", "About / contact / legal"):
            continue
        cands = [p for p in phrases(t["h1"] or t["title"], 4) if 2 <= len(p.split()) <= 4 and not (set(p.split()) & brand_w)]
        cands.sort(key=lambda p: -len(p))
        for anchor in cands[:3]:
            sources = []
            for u, txt in texts.items():
                if u == t["url"] or t["url"] in by_url[u]["links"]:
                    continue
                if f" {anchor} " in txt:
                    sources.append(u)
            if sources:
                out.append({"target": t["url"], "target_title": t["title"], "anchor": anchor, "inlinks": inlinks.get(t["url"], 0),
                            "sources": sources[:5], "more": max(0, len(sources) - 5)})
                break
    out.sort(key=lambda x: (x["inlinks"], -len(x["sources"])))
    return out[:max_out]
