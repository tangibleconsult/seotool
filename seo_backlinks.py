"""
Backlink generator for seo_audit.py: finds real sites that could link to you, and drafts the outreach.

It does not create links automatically. Auto-posted links (comment spam, link networks, bought links,
mass directory submissions) break Google's spam policies and can get a site demoted. Every opportunity
here is one a person claims or asks for, which is what actually moves rankings.

Sources, all optional:
  always            listings to claim, local partner ideas, prospect searches you can click, linkable-asset ideas, email drafts
  SERPAPI_KEY       runs the prospect searches and the unlinked-mention search for you, so the report lists actual sites
  DATAFORSEO_*      your backlink totals, and sites linking to 2+ competitors but not you (link gap)
  ANTHROPIC_API_KEY tailored partner and content ideas (with "ai": true)
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.parse

from seo_integrations import CITATIONS, _get_json

SKIP_DOMAINS = ("facebook.com", "linkedin.com", "twitter.com", "x.com", "instagram.com", "youtube.com", "pinterest.com",
                "tiktok.com", "reddit.com", "quora.com", "wikipedia.org", "google.com", "amazon.com", "yelp.com")

INDUSTRY_DIRS = [
    (r"law|attorney|legal", ["Avvo", "Justia", "FindLaw", "Martindale-Hubbell", "your state bar directory"]),
    (r"dent|medical|clinic|doctor|health|chiro|therap", ["Healthgrades", "Zocdoc", "WebMD Care", "Vitals", "Psychology Today (therapists)"]),
    (r"roof|plumb|hvac|electric|contract|remodel|landscap|clean|pest|paint|construct|home", ["Angi", "HomeAdvisor", "Houzz", "Thumbtack", "Porch", "BuildZoom"]),
    (r"consult|agency|marketing|software|it |tech|develop|design|account|cfo|bookkeep|financ", ["Clutch", "UpCity", "DesignRush", "GoodFirms", "Expertise.com", "Sortlist"]),
    (r"real estate|realtor|mortgage|property", ["Zillow agent profile", "Realtor.com", "Homes.com", "FastExpert"]),
    (r"restaurant|cafe|bakery|food|catering", ["TripAdvisor", "OpenTable", "Zomato", "local food blogs"]),
    (r"auto|car|mechanic|tire", ["RepairPal", "CarFax service directory", "Mechanic Advisor"]),
    (r"insur", ["Trusted Choice", "Independent agent directories"]),
]


def _dfs(path, body):
    login, pw = os.environ.get("DATAFORSEO_LOGIN"), os.environ.get("DATAFORSEO_PASSWORD")
    auth = base64.b64encode(f"{login}:{pw}".encode()).decode()
    d = _get_json("https://api.dataforseo.com/v3/" + path, headers={"Authorization": "Basic " + auth, "Content-Type": "application/json"},
                  data=json.dumps(body).encode(), method="POST", timeout=120)
    t = (d.get("tasks") or [{}])[0]
    if t.get("status_code") not in (20000, None):
        raise RuntimeError(t.get("status_message") or "DataForSEO error")
    return (t.get("result") or [{}])[0] or {}


def _host(u):
    return urllib.parse.urlsplit(u if "//" in u else "//" + u).netloc.lower().replace("www.", "")


def _serp(q, key, location=""):
    params = {"engine": "google", "q": q, "num": 20, "api_key": key, "hl": "en", "gl": "us"}
    if location:
        params["location"] = location
    d = _get_json("https://serpapi.com/search.json?" + urllib.parse.urlencode(params), timeout=90)
    if d.get("error"):
        raise RuntimeError(d["error"])
    return [{"title": r.get("title"), "url": r.get("link"), "snippet": r.get("snippet")} for r in d.get("organic_results", [])]


def _gsearch(q):
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(q)


def emails(brand, site, city, industry, contact_name="[Your name]"):
    sig = f"{contact_name}\n{brand}\n{site}"
    where = f" in {city}" if city else ""
    return {
        "mention": ("Thanks for mentioning {brand}", f"Hi [Name],\n\nThanks for mentioning {brand} in your article \"[Article title]\". "
                    f"We appreciated it.\n\nWould you be open to linking our name to {site} so readers can find us easily? "
                    f"Happy to return the favor by sharing the piece with our audience.\n\nThanks,\n{sig}"),
        "resource": (f"A resource for your {industry or 'business'} page", f"Hi [Name],\n\nI came across your page \"[Page title]\" while looking for "
                     f"{industry or 'local'} resources{where}. It's a useful list.\n\nWe published [your guide/tool title] at [URL], which covers "
                     f"[one-line benefit]. If it fits, it might be a helpful addition for your readers.\n\nEither way, thanks for putting the list together.\n\n{sig}"),
        "guest": (f"Article idea for [Site name]: [topic]", f"Hi [Name],\n\nI run {brand}, a {industry or 'local business'}{where}. "
                  f"I'd like to write an original article for [Site name] on [specific topic tied to their readers], with practical examples from our client work.\n\n"
                  f"Three possible angles:\n1. [Angle 1]\n2. [Angle 2]\n3. [Angle 3]\n\nNo promotional content; a short author bio link is all I'd ask.\n\n{sig}"),
        "partner": ("Referral partnership?", f"Hi [Name],\n\nI'm with {brand}{where}. A lot of our clients also need [their service], and we'd like a trusted "
                    f"business to refer them to.\n\nWould you be open to listing each other on our partner or resources pages, and swapping referrals when it fits? "
                    f"Happy to grab coffee and talk it through.\n\n{sig}"),
        "gap": ("[Topic] resource for [Site name]", f"Hi [Name],\n\nI noticed you link to [Competitor] on [Page title]. We cover the same topic"
                f"{where} at [your page URL], with [what's better or newer: updated 2026 data, local examples, a free tool].\n\n"
                f"If you ever update that page, it might be worth a look.\n\n{sig}"),
        "sponsor": ("Sponsoring [Event or team]", f"Hi [Name],\n\n{brand} would like to support [event/team/charity]{where} this year. "
                    f"What sponsorship levels do you offer? We'd be glad to be listed on your sponsors page.\n\n{sig}"),
    }


def backlinks(cfg, crawler, brand, competitors=None, log=print, ai=False):
    site = crawler.origin
    dom = crawler.site_host.replace("www.", "")
    industry = (cfg.get("industry") or "").strip()
    services = cfg.get("services") or []
    biz = cfg.get("business") or {}
    city = (biz.get("address") or {}).get("city") or (cfg.get("location") or "").split(",")[0].strip()
    city = "" if city.lower() in ("nationwide", "national", "") else city
    area = (cfg.get("location") or city or "").strip()
    topic = (services[0] if services else industry) or "your service"
    serp_key = os.environ.get("SERPAPI_KEY")
    dfs_on = bool(os.environ.get("DATAFORSEO_LOGIN") and os.environ.get("DATAFORSEO_PASSWORD"))
    out = {"dataforseo": dfs_on, "serpapi": bool(serp_key), "profile": None, "gap": [], "mentions": [], "prospects": [],
           "listings": [], "partners": [], "assets": [], "errors": []}

    # 1. Listings: general + industry directories
    hay = (industry + " " + " ".join(services)).lower()
    ind = [n for pat, names in INDUSTRY_DIRS if re.search(pat, hay) for n in names]
    out["listings"] = ([{"name": n, "url": u, "note": t, "type": "Local listing"} for n, u, t in CITATIONS if u] +
                       [{"name": n, "url": _gsearch(n + " business listing"), "note": f"Directory for {industry or 'your industry'}", "type": "Industry directory"}
                        for n in dict.fromkeys(ind)])

    # 2. Backlink profile + competitor link gap (DataForSEO)
    comps = [c for c in dict.fromkeys([_host(c) for c in (cfg.get("competitors") or []) + (competitors or [])])
             if c and c != dom and not any(c.endswith(s) for s in SKIP_DOMAINS)][:5]
    out["competitors"] = comps
    if dfs_on:
        try:
            s = _dfs("backlinks/summary/live", [{"target": dom, "include_subdomains": True}])
            out["profile"] = {k: s.get(k) for k in ("backlinks", "referring_domains", "rank", "broken_backlinks", "referring_domains_nofollow")}
            log(f"Backlinks: {s.get('referring_domains')} referring domains")
        except Exception as e:
            out["errors"].append(f"DataForSEO summary: {e}")
        if len(comps) >= 2:
            try:
                r = _dfs("backlinks/domain_intersection/live", [{"targets": {str(i + 1): c for i, c in enumerate(comps[:3])},
                                                                   "exclude_targets": [dom], "limit": 60, "order_by": ["1.rank,desc"]}])
                for it in r.get("items") or []:
                    di = it.get("domain_intersection") or {}
                    first = next(iter(di.values()), {}) if isinstance(di, dict) else {}
                    ref = first.get("domain") or it.get("domain") or first.get("target")
                    if not ref or any(ref.endswith(s) for s in SKIP_DOMAINS):
                        continue
                    out["gap"].append({"domain": ref, "rank": first.get("rank"), "links_to": [v.get("target") for v in di.values() if isinstance(v, dict)] or comps,
                                       "email": "gap"})
                log(f"Link gap: {len(out['gap'])} sites link to your competitors but not you")
            except Exception as e:
                out["errors"].append(f"DataForSEO link gap: {e}")

    # 3. Prospect searches (run via SerpApi, or clickable)
    queries = [
        ("mention", "Unlinked mentions of your business", f'"{brand}" -site:{dom}'),
        ("resource", "Resource pages", f'{topic} {city} "resources" OR "useful links"'.strip()),
        ("guest", "Sites that take guest articles", f'{industry or topic} "write for us" OR "guest post"'),
        ("partner", "Local business associations", f'{city} business association members' if city else f'{industry} association members directory'),
        ("sponsor", "Local sponsorships", f'{city} sponsors 2026 "become a sponsor"' if city else f'{industry} conference "become a sponsor"'),
        ("resource", "Best-of lists in your area", f'best {topic} {city}' if city else f'best {topic}'),
        ("guest", "Podcasts in your field", f'{industry or topic} podcast "be a guest"'),
    ]
    stop = None
    for kind, label, q in queries:
        row = {"kind": kind, "label": label, "query": q, "search_url": _gsearch(q), "results": []}
        if serp_key and not stop:
            try:
                res = [r for r in _serp(q, serp_key) if r["url"] and _host(r["url"]) != dom and not any(_host(r["url"]).endswith(s) for s in SKIP_DOMAINS)]
                row["results"] = res[:10]
            except Exception as e:
                stop = str(e)
                out["errors"].append(f"SerpApi: {e}")
        (out["mentions"] if kind == "mention" else out["prospects"]).append(row)

    # 4. Local partner ideas
    if city or industry:
        base = [("Suppliers and vendors you buy from", "Ask to be listed as a customer or case study on their site.", "partner"),
                ("Businesses that serve the same clients", f"Firms that sell to your buyers but don't compete (for {topic}: think accountants, lawyers, IT, banks, insurance). Swap partner-page links.", "partner"),
                ("Chamber of Commerce and business groups", f"Member directories in {city or 'your area'} link to members' sites.", "partner"),
                ("Local news and business journals", "Pitch a story: a milestone, a local survey, expert comment on a trend in your field.", "resource"),
                ("Schools, nonprofits and events", "Sponsor or volunteer; most list sponsors with a link.", "sponsor"),
                ("Clients you've worked with", "Ask happy clients for a testimonial on their site, or a 'vendors we trust' link.", "partner"),
                ("Your college or alumni network", "Alumni business directories and spotlights link out.", "partner")]
        out["partners"] = [{"who": w, "how": h, "email": e} for w, h, e in base]

    # 5. Linkable asset ideas (content others want to link to)
    yr = "2026"
    out["assets"] = [
        {"idea": f"{topic.title()} cost guide{(' for ' + city) if city else ''} ({yr})", "why": "Price pages earn links from blogs, forums and news because few businesses publish real ranges."},
        {"idea": f"{city + ' ' if city else ''}{industry or topic} statistics {yr}".strip(), "why": "Journalists and bloggers link to a stats page every time they quote a number."},
        {"idea": f"Free checklist or template for {topic}", "why": "Tools and templates get linked from resource pages and how-to posts."},
        {"idea": f"Annual survey of {city or 'local'} businesses on a question your clients care about", "why": "Original data is the most reliable way to get news coverage and links."},
    ]
    if ai and (industry or services):
        out["assets"] += _ai_ideas(brand, industry, services, area, log)
    out["emails"] = {k: {"subject": s, "body": b} for k, (s, b) in emails(brand, site, city, industry).items()}
    found = sum(len(r["results"]) for r in out["prospects"] + out["mentions"]) + len(out["gap"])
    out["count"] = found + len(out["listings"]) + len(out["partners"])
    return out


def _ai_ideas(brand, industry, services, area, log):
    try:
        import anthropic
        client = anthropic.Anthropic()
        import seo_ai
        resp = client.beta.messages.create(
            model=seo_ai.WRITING_MODEL, max_tokens=8000, betas=[seo_ai.FALLBACK_BETA], fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": {
                "type": "object", "additionalProperties": False, "required": ["ideas"],
                "properties": {"ideas": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["idea", "why"],
                                                                     "properties": {"idea": {"type": "string"}, "why": {"type": "string"}}}}}}}},
            messages=[{"role": "user", "content": f"Business: {brand}. Industry: {industry}. Services: {', '.join(services)}. Area: {area or 'not set'}.\n"
                       "Suggest 6 specific, white-hat ways this business could earn backlinks this quarter: content others would cite, "
                       "local partnerships, PR angles. One line each with why it earns links. No paid links or link schemes."}])
        if resp.stop_reason == "refusal":
            return []
        data = json.loads("".join(b.text for b in resp.content if b.type == "text"))
        return [{"idea": i["idea"], "why": i["why"], "src": "Claude"} for i in data.get("ideas", [])]
    except Exception as e:
        log(f"  Claude link ideas skipped: {e}")
        return []
