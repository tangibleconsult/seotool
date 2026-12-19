"""
Local SEO, rank tracking, trending keywords, page speed and third-party data for seo_audit.py.

Every integration is optional. Each one reports "not connected" with the reason instead of failing the run.

  Integration                 Cost                      Setting / key
  Google Search Console       free                      seo_config.json "search_console" + service-account key
  Bing Webmaster Tools        free                      env BING_WEBMASTER_API_KEY
  Google PageSpeed Insights   free (key raises quota)   env PAGESPEED_API_KEY
  Google Trends               free, unofficial          pip install pytrends
  Google Places API (New)     free tiers                env GOOGLE_PLACES_API_KEY -> local rank heatmap (IDs-only search: no charge), no-website finder
  DataForSEO                  paid, pay as you go       env DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD -> Google + Map Pack positions (Standard queue),
                                                        local grid, AI answers, search volume, backlinks
  SerpApi                     paid (small free tier)    env SERPAPI_KEY   -> backlink prospect searches; rank fallback
  Anthropic (Claude)          paid per use              env ANTHROPIC_API_KEY -> all writing (rewrites, emails, replies, posts, briefs) on Opus 5.5; AI-answer fallback on Haiku 5.5
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections import Counter

UA = {"User-Agent": "Mozilla/5.0 (compatible; SEO-AIO-Audit/1.0)", "Accept": "application/json"}


def _get_json(url, headers=None, timeout=60, data=None, method=None):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})}, data=data, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _norm_phone(p):
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else d


def integrations_status(cfg):
    """What is connected, for the report's Integrations panel."""
    gsc = cfg.get("search_console") or {}
    key_file = gsc.get("credentials_file") or ""
    key_path = key_file if os.path.isabs(key_file) else os.path.join(cfg.get("_dir", "."), key_file)
    def has(mod):
        try:
            __import__(mod)
            return True
        except ImportError:
            return False
    return [
        {"name": "Google Search Console", "what": "Real Google positions, clicks, impressions, rising searches", "cost": "Free",
         "connected": bool(gsc.get("property") and "yoursite" not in gsc.get("property", "") and
                           (os.path.exists(key_path) or os.environ.get("GSC_CREDENTIALS_JSON"))),
         "setup": "Service-account key + add its email as a user in Search Console (README, section 'Connect Google Search Console')"},
        {"name": "Bing Webmaster Tools", "what": "Bing positions (Bing also feeds Copilot and ChatGPT search)", "cost": "Free",
         "connected": bool(os.environ.get((cfg.get("bing") or {}).get("api_key_env") or "BING_WEBMASTER_API_KEY")),
         "setup": "bing.com/webmasters > Settings > API access; set BING_WEBMASTER_API_KEY"},
        {"name": "Google PageSpeed Insights", "what": "Core Web Vitals and mobile speed per page", "cost": "Free",
         "connected": bool(os.environ.get("PAGESPEED_API_KEY")),
         "setup": "Google Cloud Console > enable PageSpeed Insights API > create API key; set PAGESPEED_API_KEY (runs without a key at a low limit)"},
        {"name": "Google Trends", "what": "Rising searches for your services in your area", "cost": "Free (unofficial, can break)",
         "connected": has("pytrends"), "setup": "pip install pytrends"},
        {"name": "SerpApi", "what": "Backlink prospect searches; rank tracking only if DataForSEO is not connected", "cost": "Paid, small free tier",
         "connected": bool(os.environ.get("SERPAPI_KEY")), "setup": "serpapi.com account; set SERPAPI_KEY"},
        {"name": "Google Places API", "what": "Local rank heatmap for your business (free, no monthly cap), competitor names, and the no-website business finder",
         "cost": "Free for the heatmap; 1,000 free business searches and 5,000 free name look-ups a month",
         "connected": bool(os.environ.get("GOOGLE_PLACES_API_KEY")),
         "setup": "console.cloud.google.com > new project > enable 'Places API (New)' > Credentials > API key (restrict it to Places API). Google requires billing on the project, but these calls stay inside the free allowance"},
        {"name": "OpenStreetMap", "what": "No-website business finder without any key (Overpass + Nominatim)", "cost": "Free",
         "connected": True, "setup": "Nothing to set up. Coverage depends on what volunteers have mapped in your area"},
        {"name": "DataForSEO", "what": "Weekly Google + Map Pack positions from your city, local map grid, ChatGPT / Perplexity / Gemini / AI Overview tracking, search volume, backlinks and competitor link gap",
         "cost": "Paid, pay as you go (about $0.0012 per keyword check, $0.05 per grid keyword, under a cent per AI answer)",
         "connected": dfs_ready(),
         "setup": "dataforseo.com account; set DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD"},
        {"name": "Zoho CRM", "what": "Creates and updates a CRM record for each PR outlet and shows its status in the PR tab", "cost": "Uses your Zoho CRM plan",
         "connected": bool((cfg.get("zoho_crm") or {}).get("sync") and os.environ.get("ZOHO_REFRESH_TOKEN")),
         "setup": "api-console.zoho.com > Self Client > scope ZohoCRM.modules.ALL; set ZOHO_CLIENT_ID, ZOHO_CLIENT_SECRET, ZOHO_REFRESH_TOKEN; \"zoho_crm\": {\"sync\": true}"},
        {"name": "Spamhaus DQS", "what": "Lets the Domain health tab check Spamhaus blacklists when the app runs on a cloud host (Spamhaus refuses lookups through public DNS)",
         "cost": "Free for low volume", "connected": bool(os.environ.get("SPAMHAUS_DQS_KEY")),
         "setup": "Sign up for the free Data Query Service at spamhaus.com, copy the DQS key, and add it on the Connections page as SPAMHAUS_DQS_KEY"},
        {"name": "Email (SMTP)", "what": "Alerts for rank drops, new errors, lost links, site down; new-lead emails", "cost": "Free with your mailbox (Zoho Mail works)",
         "connected": bool(os.environ.get("SMTP_HOST") and os.environ.get("ALERT_EMAIL")),
         "setup": "Connections page: SMTP host, port, username, app password, and the address to send alerts to"},
        {"name": "Anthropic (Claude)", "what": "Everything it writes (title and description rewrites, keyword and link ideas, intro emails, review replies, Google posts, content briefs) uses Opus 5.5, the best writing model; AI answer tracking uses Haiku 5.5 if DataForSEO is not connected", "cost": "Paid per use, about 2-3 cents per page rewritten",
         "connected": bool(os.environ.get("ANTHROPIC_API_KEY")) and has("anthropic"),
         "setup": "console.anthropic.com API key; set ANTHROPIC_API_KEY; pip install anthropic; \"ai\": true"},
    ]


# ------------------------------------------------------------------------------------------------
# Local SEO
# ------------------------------------------------------------------------------------------------
CITATIONS = [
    ("Google Business Profile", "https://business.google.com", "The most important local listing. Verify it, pick the right primary category, add hours, photos and services, and post weekly."),
    ("Bing Places", "https://www.bingplaces.com", "Feeds Bing, Copilot and ChatGPT local answers. Can import from Google Business Profile."),
    ("Apple Business Connect", "https://businessconnect.apple.com", "Apple Maps and Siri."),
    ("Yelp", "https://biz.yelp.com", "Also feeds Apple Maps and several AI assistants."),
    ("Facebook Page", "https://www.facebook.com/pages/create", "Add address, phone, hours and website."),
    ("Better Business Bureau", "https://www.bbb.org/get-listed", "Trust signal for service businesses."),
    ("Nextdoor Business", "https://business.nextdoor.com", "Neighbourhood recommendations."),
    ("Foursquare", "https://foursquare.com/venue/claim", "Feeds many apps and car navigation systems."),
    ("Yellow Pages", "https://www.yellowpages.com", ""),
    ("LinkedIn Company Page", "https://www.linkedin.com/company/setup/new", "Helps AI assistants confirm your business entity."),
    ("Chamber of Commerce", "", "Your local chamber's member directory: a strong local link."),
    ("Industry directories", "", "Two or three directories specific to your trade (for example Angi, Houzz, Avvo, Clutch, Healthgrades)."),
]
LB_FIELDS = [("name", "Business name"), ("address", "Address"), ("telephone", "Phone"), ("openingHoursSpecification|openingHours", "Opening hours"),
             ("url", "Website URL"), ("geo", "Map coordinates"), ("image|logo", "Image or logo"), ("areaServed", "Service area"),
             ("priceRange", "Price range"), ("sameAs", "Profile links (sameAs)")]
LB_TYPES = ("LocalBusiness", "ProfessionalService", "HomeAndConstructionBusiness", "Store", "Restaurant", "MedicalBusiness",
            "LegalService", "FinancialService", "AutomotiveBusiness", "HealthAndBeautyBusiness", "Dentist", "Physician",
            "Plumber", "Electrician", "RoofingContractor", "HVACBusiness", "GeneralContractor", "HousePainter", "Locksmith",
            "MovingCompany", "AccountingService", "Attorney", "RealEstateAgent", "InsuranceAgency", "AutoRepair", "BeautySalon",
            "DaySpa", "HairSalon", "FoodEstablishment", "LodgingBusiness", "SportsActivityLocation", "ChildCare", "EmergencyService",
            "EmploymentAgency", "TravelAgency", "SelfStorage", "AnimalShelter", "ShoppingCenter", "EntertainmentBusiness")


def _types(o):
    return [t.split("/")[-1] for t in ([o.get("@type")] if isinstance(o.get("@type"), str) else (o.get("@type") or [])) if isinstance(t, str)]


def _is_local_type(t):
    return t in LB_TYPES or t.endswith("Business") or t.endswith("Service") or t.endswith("Contractor") or t.endswith("Store")


def local_seo(cfg, crawler, results, brand, make_issue, fix, log=print):
    biz = cfg.get("business") or {}
    loc = (cfg.get("location") or "").strip()
    areas = [a for a in (biz.get("service_areas") or []) if a and not a.startswith("e.g.")]
    city = (biz.get("address") or {}).get("city") or (loc.split(",")[0].strip() if loc and loc.lower() not in ("nationwide", "national") else "")
    is_local = bool(city or areas or biz.get("phone") or biz.get("address"))
    pages = [p for p in crawler.pages.values() if p.get("is_html") and p.get("status") == 200]
    home = next((p for p in pages if p.get("is_home")), pages[0] if pages else None)
    issues, checks = [], []

    def check(label, ok, detail=""):
        checks.append({"label": label, "ok": bool(ok), "detail": detail})

    # NAP
    all_phones = {}
    for p in pages:
        for ph in p.get("phones", []) + p.get("tel_links", []):
            all_phones.setdefault(ph, []).append(p["final_url"])
    main_phones = {ph: us for ph, us in all_phones.items() if len(us) >= max(2, len(pages) // 5) or (home and ph in (home.get("phones", []) + home.get("tel_links", [])))}
    cfg_phone = _norm_phone(biz.get("phone"))
    home_phones = set(home.get("phones", []) + home.get("tel_links", [])) if home else set()
    check("Phone number on the homepage", home_phones, ", ".join(_fmt_phone(x) for x in sorted(home_phones)) or "None found")
    if home and not home_phones and is_local:
        issues.append(make_issue("nap_missing", "No phone number found on the homepage",
                                 fix("steps", "Put your business name, full address and phone number in the site footer so it shows on every page.")))
    if len(main_phones) > 1:
        items = [f"{_fmt_phone(ph)} on {len(us)} page(s), e.g. {us[0]}" for ph, us in sorted(main_phones.items(), key=lambda kv: -len(kv[1]))]
        issues.append(make_issue("nap_inconsistent", f"{len(main_phones)} different main phone numbers",
                                 fix("steps", "Pick one main number and use it everywhere: site, Google Business Profile and directories. "
                                              "Use call-tracking numbers only through dynamic number insertion, not hard-coded."), items))
    check("One consistent phone number site-wide", len(main_phones) <= 1, f"{len(main_phones)} main number(s) found")
    if cfg_phone and home_phones and cfg_phone not in home_phones:
        issues.append(make_issue("nap_mismatch_profile", f"Settings say {_fmt_phone(cfg_phone)}, homepage shows {', '.join(_fmt_phone(x) for x in sorted(home_phones))}",
                                 fix("steps", "Make the phone on your site, Google Business Profile and every directory identical.")))
    if cfg_phone:
        check("Phone matches your business settings", cfg_phone in home_phones, _fmt_phone(cfg_phone))
    has_tel = any(p.get("tel_links") for p in pages)
    check("Click-to-call (tel:) link", has_tel)
    if (home_phones or cfg_phone) and not has_tel:
        ph = cfg_phone or sorted(home_phones)[0]
        issues.append(make_issue("no_click_to_call", "", fix("code", f'<a href="tel:+1{ph}">{_fmt_phone(ph)}</a>', "Wrap every displayed phone number like this.")))
    addr = biz.get("address") or {}
    if addr.get("postal_code") or addr.get("city"):
        token = (addr.get("postal_code") or addr.get("city") or "").lower()
        found = bool(home and token in home.get("text_sample", ""))
        check("Address shown on the homepage", found, token)
    has_map = any(p.get("map_link") for p in pages)
    check("Link to Google Business Profile / map", has_map)
    if is_local and not has_map:
        issues.append(make_issue("no_map_link", "", fix("code", f'<a href="{biz.get("gbp_url") or "https://maps.google.com/?cid=YOUR_CID"}">Find us on Google</a>',
                                                         "Link to your Google Business Profile from the footer or contact page. Use the share link from your profile.")))
    # LocalBusiness schema
    lb, lb_page = None, None
    for p in sorted(pages, key=lambda x: (not x.get("is_home"), "contact" not in x["final_url"])):
        for o in p.get("jsonld", []):
            if any(_is_local_type(t) for t in _types(o)):
                lb, lb_page = o, p["final_url"]
                break
        if lb:
            break
    check("LocalBusiness schema", lb, f"on {lb_page}" if lb else "Not found")
    gen = local_business_schema(cfg, crawler, brand, home, lb)
    if is_local and not lb:
        issues.append(make_issue("local_schema_missing", "", fix("code", gen, "Add to the homepage (and contact page) <head>. Replace any [placeholder].")))
    elif lb:
        missing = [label for keys, label in LB_FIELDS if not any(lb.get(k) for k in keys.split("|"))]
        if [m for m in missing if m in ("Address", "Phone", "Opening hours")]:
            issues.append(make_issue("local_schema_incomplete", "Missing: " + ", ".join(missing), fix("code", gen, f"Found on {lb_page}. Replace it with this complete version.")))
        check("LocalBusiness schema complete", not missing, ("Missing: " + ", ".join(missing)) if missing else "All key fields present")
    # local relevance on homepage
    if city and home:
        hay = ((home.get("title") or "") + " " + " ".join(home.get("h1s", []))).lower()
        ok = city.lower() in hay
        check(f"“{city}” in homepage title or H1", ok)
        if not ok:
            svc = (cfg.get("services") or [cfg.get("industry") or "Your service"])[0]
            issues.append(make_issue("local_terms_missing", f"Title: “{home.get('title') or ''}”",
                                     fix("text", f"{svc.title()} in {city} | {brand}"[:60], "Put the city in the title and H1, for example the line above.", "Suggested title")))
    # location pages
    loc_pages = []
    for a in areas or ([city] if city else []):
        a_l = a.lower().split(",")[0].strip()
        slug = re.sub(r"[^a-z0-9]+", "-", a_l).strip("-")
        hit = next((p for p in pages if not p.get("is_home") and (a_l in (p.get("title") or "").lower() or a_l in " ".join(p.get("h1s", [])).lower()
                                                                  or slug in p["final_url"].lower())), None)
        loc_pages.append({"area": a, "page": hit["final_url"] if hit else None})
        if not hit and areas:
            svc = (cfg.get("services") or [cfg.get("industry") or "services"])[0]
            issues.append(make_issue("location_page_missing", a, fix("text",
                f"URL: /{slug}/\nTitle: {svc.title()} in {a} | {brand}\nH1: {svc.title()} in {a}\n\nInclude: who you serve in {a}, neighbourhoods and landmarks, "
                f"projects or clients there, local reviews, the address or service-area note, a map, and a clear call to action. "
                f"Write it for that city; copy-pasted city pages get ignored.", "", "Location page brief")))
    if areas:
        check("A page for each service area", all(x["page"] for x in loc_pages), f"{sum(1 for x in loc_pages if x['page'])} of {len(loc_pages)}")
    contact = next((p for p in pages if re.search(r"contact", p["final_url"], re.I)), None)
    check("Contact page", contact, contact["final_url"] if contact else "No URL containing 'contact'")
    score = round(100 * sum(c["ok"] for c in checks) / len(checks)) if checks else None
    nap = {"name": biz.get("name") or brand, "address": ", ".join(x for x in [addr.get("street"), addr.get("city"), addr.get("region"), addr.get("postal_code")] if x),
           "phone": _fmt_phone(cfg_phone) if cfg_phone else (", ".join(_fmt_phone(x) for x in sorted(home_phones)) or ""), "website": crawler.origin + "/"}
    return {"is_local": is_local, "score": score, "checks": checks, "issues": issues, "schema": gen, "location_pages": loc_pages,
            "nap": nap, "citations": [{"name": n, "url": u, "note": t} for n, u, t in CITATIONS], "gbp_url": biz.get("gbp_url")}


def _fmt_phone(d):
    d = _norm_phone(d)
    return f"({d[:3]}) {d[3:6]}-{d[6:]}" if len(d) == 10 else d


def local_business_schema(cfg, crawler, brand, home, existing=None):
    biz = cfg.get("business") or {}
    addr = biz.get("address") or {}
    ex = existing or {}
    hours = biz.get("hours") or []
    o = {
        "@context": "https://schema.org", "@type": biz.get("schema_type") or (_types(ex)[0] if ex else "LocalBusiness"),
        "@id": crawler.origin + "/#localbusiness", "name": biz.get("name") or ex.get("name") or brand, "url": crawler.origin + "/",
        "telephone": ("+1" + _norm_phone(biz["phone"])) if biz.get("phone") else ex.get("telephone") or "[+1-555-555-5555]",
        "image": ex.get("image") or ex.get("logo") or crawler.origin + "/[logo-or-storefront].jpg",
        "address": ex.get("address") or {"@type": "PostalAddress", "streetAddress": addr.get("street") or "[Street]", "addressLocality": addr.get("city") or "[City]",
                                         "addressRegion": addr.get("region") or "[State]", "postalCode": addr.get("postal_code") or "[ZIP]",
                                         "addressCountry": addr.get("country") or "US"},
        "openingHoursSpecification": ex.get("openingHoursSpecification") or [
            {"@type": "OpeningHoursSpecification", "dayOfWeek": h.get("days"), "opens": h.get("opens"), "closes": h.get("closes")} for h in hours
        ] or [{"@type": "OpeningHoursSpecification", "dayOfWeek": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"], "opens": "[09:00]", "closes": "[17:00]"}],
        "areaServed": biz.get("service_areas") or ex.get("areaServed") or cfg.get("location") or "[City or region]",
        "priceRange": biz.get("price_range") or ex.get("priceRange") or "$$",
        "sameAs": [u for u in ([biz.get("gbp_url")] + (biz.get("profiles") or [])) if u] or ex.get("sameAs") or ["[Google Business Profile link]", "[Facebook / LinkedIn / Yelp]"],
    }
    if biz.get("lat") and biz.get("lng"):
        o["geo"] = {"@type": "GeoCoordinates", "latitude": biz["lat"], "longitude": biz["lng"]}
    elif ex.get("geo"):
        o["geo"] = ex["geo"]
    return '<script type="application/ld+json">\n' + json.dumps(o, indent=2, ensure_ascii=False) + "\n</script>"


# ------------------------------------------------------------------------------------------------
# Rank tracking (Search Console always; SerpApi for exact + Map Pack when a key is set)
# ------------------------------------------------------------------------------------------------
def serp_rank(keyword, domain, location, key):
    params = {"engine": "google", "q": keyword, "num": 100, "api_key": key, "hl": "en", "gl": "us"}
    if location:
        params["location"] = location
    data = _get_json("https://serpapi.com/search.json?" + urllib.parse.urlencode(params), timeout=90)
    if data.get("error"):
        raise RuntimeError(data["error"])
    dom = domain.lower().replace("www.", "")
    organic, url = None, None
    for r in data.get("organic_results", []):
        h = urllib.parse.urlsplit(r.get("link", "")).netloc.lower().replace("www.", "")
        if h == dom or h.endswith("." + dom):
            organic, url = r.get("position"), r.get("link")
            break
    local = None
    places = (data.get("local_results") or {}).get("places") if isinstance(data.get("local_results"), dict) else data.get("local_results")
    for i, pl in enumerate(places or []):
        site = (pl.get("links") or {}).get("website", "") or pl.get("website", "")
        if dom in site.lower():
            local = i + 1
            break
    feats = [k for k in ("ai_overview", "answer_box", "related_questions", "local_results", "knowledge_graph") if data.get(k)]
    competitors = [urllib.parse.urlsplit(r.get("link", "")).netloc.replace("www.", "") for r in data.get("organic_results", [])[:5]]
    ours = lambda link: bool(link) and (urllib.parse.urlsplit(link).netloc.lower().replace("www.", "") in (dom,) or
                                         urllib.parse.urlsplit(link).netloc.lower().endswith("." + dom))
    serp = {}
    ab = data.get("answer_box")
    if isinstance(ab, dict) and (ab.get("link") or ab.get("snippet")):
        serp["featured_snippet"] = {"ours": ours(ab.get("link")), "domain": urllib.parse.urlsplit(ab.get("link") or "").netloc.replace("www.", ""), "url": ab.get("link")}
    if data.get("related_questions"):
        qs = [{"q": q.get("question"), "ours": ours(q.get("link"))} for q in data["related_questions"] if q.get("question")]
        serp["people_also_ask"] = {"ours": any(q["ours"] for q in qs), "questions": qs[:8]}
    if places:
        serp["local_pack"] = {"ours": bool(local)}
    if data.get("ai_overview"):
        refs = (data["ai_overview"] or {}).get("references") or []
        serp["ai_overview"] = {"ours": any(ours(r.get("link")) for r in refs)}
    for k in ("inline_videos", "knowledge_graph", "top_stories"):
        if data.get(k):
            serp[{"inline_videos": "video"}.get(k, k)] = {"ours": False}
    return {"position": organic, "url": url, "map_pack": local, "features": feats, "top_competitors": competitors, "serp": serp}


# ---- DataForSEO helpers ------------------------------------------------------------------------
DFS = "https://api.dataforseo.com/v3/"
US_STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut",
             "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
             "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
             "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
             "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
             "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
             "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
             "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming"}


def dfs_ready():
    return bool(os.environ.get("DATAFORSEO_LOGIN") and os.environ.get("DATAFORSEO_PASSWORD"))


def dfs(path, body=None, timeout=120):
    """Call DataForSEO. body=None sends GET. Raises on account-level errors."""
    auth = base64.b64encode(f"{os.environ['DATAFORSEO_LOGIN']}:{os.environ['DATAFORSEO_PASSWORD']}".encode()).decode()
    data = _get_json(DFS + path, headers={"Authorization": "Basic " + auth, "Content-Type": "application/json"},
                     data=json.dumps(body).encode() if body is not None else None, method="POST" if body is not None else "GET", timeout=timeout)
    if data.get("status_code") and data["status_code"] >= 40000:
        raise RuntimeError(f"DataForSEO {data['status_code']}: {data.get('status_message')}")
    return data


_LOC_CACHE = {}


def dfs_location(cfg, log=print):
    """Turn 'Denver, CO' into DataForSEO's 'Denver,Colorado,United States'. Falls back to the country code."""
    raw = ((cfg.get("business") or {}).get("serp_location") or cfg.get("location") or "").strip()
    fallback = {"location_code": (cfg.get("dataforseo") or {}).get("location_code", 2840)}
    if not raw or raw.lower() in ("nationwide", "national", "united states", "usa", "us"):
        return fallback, ""
    if raw in _LOC_CACHE:
        return _LOC_CACHE[raw]
    parts = [x.strip() for x in raw.split(",") if x.strip()]
    city = parts[0]
    state = US_STATES.get(parts[1].upper(), parts[1]) if len(parts) > 1 else ""
    want = f"{city},{state},United States".lower() if state else None
    try:
        locs = dfs("serp/google/locations/us").get("tasks", [{}])[0].get("result") or []
        hit = next((l for l in locs if want and l.get("location_name", "").lower() == want), None) or \
            next((l for l in locs if l.get("location_type") == "City" and l.get("location_name", "").lower().startswith(city.lower() + ",")), None)
        if hit:
            _LOC_CACHE[raw] = ({"location_name": hit["location_name"]}, hit["location_name"])
            return _LOC_CACHE[raw]
        log(f"  DataForSEO has no city called '{raw}'; using national results")
    except Exception as e:
        log(f"  DataForSEO location lookup failed: {e}")
    _LOC_CACHE[raw] = (fallback, "")
    return _LOC_CACHE[raw]


def _host(u):
    return (urllib.parse.urlsplit(u or "").hostname or "").lower().replace("www.", "")


def _is_ours(u_or_domain, dom):
    h = _host(u_or_domain) if "/" in (u_or_domain or "") else (u_or_domain or "").lower().replace("www.", "")
    return bool(h) and (h == dom or h.endswith("." + dom))


def _ai_refs(item):
    """Every cited link inside a Google AI Overview item, wherever DataForSEO nests it."""
    out, stack = [], [item]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            if o.get("url") and (o.get("type") in (None, "ai_overview_reference") or "source" in o or "domain" in o):
                out.append({"url": o["url"], "domain": o.get("domain") or _host(o["url"]), "title": o.get("title") or o.get("source")})
            stack.extend(v for v in o.values() if isinstance(v, (dict, list)))
        elif isinstance(o, list):
            stack.extend(o)
    seen, uniq = set(), []
    for r in out:
        if r["url"] not in seen:
            seen.add(r["url"]); uniq.append(r)
    return uniq


def parse_dfs_serp(res, dom, brand=""):
    items = res.get("items") or []
    organic, url, local, aio = None, None, None, None
    comps = []
    for it in items:
        t = it.get("type")
        if t == "organic":
            if organic is None and _is_ours(it.get("url") or it.get("domain"), dom):
                organic, url = it.get("rank_group"), it.get("url")
            if len(comps) < 5 and not _is_ours(it.get("domain") or "", dom) and it.get("domain"):
                comps.append(it["domain"].replace("www.", ""))
        elif t == "local_pack" and local is None:
            if _is_ours(it.get("url") or it.get("domain") or "", dom) or (brand and brand.lower() in (it.get("title") or "").lower()):
                local = it.get("rank_group")
        elif t == "ai_overview" and aio is None:
            refs = _ai_refs(it)
            aio = {"cited": any(_is_ours(r["url"], dom) for r in refs), "our_urls": [r["url"] for r in refs if _is_ours(r["url"], dom)],
                   "domains": list(dict.fromkeys(r["domain"].replace("www.", "") for r in refs if r.get("domain")))[:10]}
    feats = sorted({it.get("type") for it in items if it.get("type") in ("ai_overview", "featured_snippet", "people_also_ask", "local_pack", "knowledge_graph", "video")})
    serp = {}
    for it in items:
        t = it.get("type")
        if t == "featured_snippet" and "featured_snippet" not in serp:
            serp["featured_snippet"] = {"ours": _is_ours(it.get("url") or it.get("domain") or "", dom), "domain": (it.get("domain") or "").replace("www.", ""),
                                        "url": it.get("url")}
        elif t == "people_also_ask":
            qs = [{"q": q.get("title"), "ours": any(_is_ours(x.get("url") or x.get("domain") or "", dom) for x in q.get("expanded_element") or [])}
                  for q in it.get("items") or [] if q.get("title")]
            serp["people_also_ask"] = {"ours": any(q["ours"] for q in qs), "questions": qs[:8]}
        elif t == "local_pack":
            serp.setdefault("local_pack", {"ours": bool(local)})
        elif t in ("video", "images", "top_stories", "knowledge_graph"):
            serp.setdefault(t, {"ours": _is_ours(it.get("url") or it.get("domain") or "", dom)})
    if aio:
        serp["ai_overview"] = {"ours": aio["cited"]}
    return {"position": organic, "url": url, "map_pack": local, "features": feats, "top_competitors": comps, "ai_overview": aio, "serp": serp}


def dfs_serp_batch(keywords, cfg, dom, brand="", log=print, max_wait=900):
    """Google positions through DataForSEO's Standard queue (about $0.0012 per keyword at depth 20, plus $0.002 when
    Google AI Overview loading is on). Tasks are posted together, then collected when ready."""
    loc, loc_name = dfs_location(cfg, log)
    aio = (cfg.get("ai_visibility") or {}).get("ai_overview", True)
    tasks = [{"keyword": k[:700], **loc, "language_code": "en", "depth": 20, "tag": k[:255], "load_async_ai_overview": bool(aio)} for k in keywords]
    ids = {}
    for i in range(0, len(tasks), 100):
        for t in dfs("serp/google/organic/task_post", tasks[i:i + 100]).get("tasks", []):
            if t.get("status_code") == 20100:
                ids[t["id"]] = t["data"]["tag"]
            else:
                log(f"  DataForSEO task refused: {t.get('status_message')}")
    log(f"  Queued {len(ids)} keyword checks with DataForSEO; waiting for results")
    out, waited = {}, 0
    while ids and waited <= max_wait:
        time.sleep(15 if waited else 5)
        waited += 15
        ready = [r["id"] for t in dfs("serp/google/organic/tasks_ready").get("tasks", []) for r in (t.get("result") or []) if r.get("id") in ids]
        for tid in ready:
            try:
                t = dfs(f"serp/google/organic/task_get/advanced/{tid}")["tasks"][0]
                res = (t.get("result") or [{}])[0]
                out[ids[tid].lower()] = parse_dfs_serp(res, dom, brand)
            except Exception as e:
                log(f"  DataForSEO result error: {e}")
            ids.pop(tid, None)
    if ids:
        log(f"  {len(ids)} keyword checks were not ready after {max_wait // 60} minutes; they will show next run")
    return out, loc_name


def track_rankings(cfg, domain, gsc_raw, log=print, brand=""):
    kws = [k.strip() for k in (cfg.get("tracked_keywords") or []) if k and not k.startswith("e.g.")]
    if not kws:
        kws = list(dict.fromkeys([s.lower() for s in (cfg.get("services") or [])][:10]))
    if not kws:
        return {"keywords": [], "serp": False}
    kws = kws[:100]
    gq = (gsc_raw or {}).get("queries") or {}
    dom = domain.lower().replace("www.", "")
    key = os.environ.get("SERPAPI_KEY")
    biz_loc = (cfg.get("business") or {}).get("serp_location") or cfg.get("location") or ""
    biz_loc = "" if biz_loc.lower() in ("nationwide", "national", "") else biz_loc
    serp, serp_err, source = {}, None, None
    if dfs_ready():
        try:
            serp, loc_name = dfs_serp_batch(kws, cfg, dom, brand, log)
            source, biz_loc = "DataForSEO", loc_name or biz_loc
        except Exception as e:
            serp_err = str(e)
            log(f"  DataForSEO rank check failed: {e}")
    elif key:
        source = "SerpApi"
        for k in kws[:50]:
            try:
                serp[k.lower()] = serp_rank(k, domain, biz_loc, key)
            except Exception as e:
                serp_err = str(e)
                log(f"  SerpApi error: {e}")
                break
    rows = []
    for k in kws:
        g = gq.get(k.lower())
        row = {"keyword": k, "gsc_position": g["position"] if g else None, "impressions": g["impressions"] if g else None,
               "clicks": g["clicks"] if g else None, "gsc_page": (g["pages"] or [None])[0] if g else None}
        row.update(serp.get(k.lower()) or {})
        rows.append(row)
    if source:
        log(f"Rank tracking: {len(serp)} of {len(rows)} keywords via {source}" + (f" (error: {serp_err})" if serp_err else ""))
    return {"keywords": rows, "serp": bool(serp), "source": source, "serp_error": serp_err, "location": biz_loc}


# ------------------------------------------------------------------------------------------------
# Local grid rank tracking (Google Maps from points around the business)
# ------------------------------------------------------------------------------------------------
def local_grid(cfg, domain, brand, log=print):
    biz = cfg.get("business") or {}
    engine = biz.get("grid_engine") or "auto"
    if engine == "google" or (engine == "auto" and os.environ.get("GOOGLE_PLACES_API_KEY")):
        import seo_local
        return seo_local.save_history(cfg.get("_dir"), seo_local.google_grid(cfg, log))
    try:
        lat, lng = float(biz.get("lat")), float(biz.get("lng"))
    except (TypeError, ValueError):
        return {"enabled": False, "reason": "Add the business map coordinates (latitude, longitude) in Settings to turn on the local grid."}
    if not dfs_ready():
        return {"enabled": False, "reason": "Add a free Google Places API key on the Connections page to turn on the local rank heatmap "
                                            "(or connect DataForSEO, the paid option)."}
    kws = [k for k in (biz.get("grid_keywords") or []) if k][:5] or \
        [k for k in (cfg.get("tracked_keywords") or []) if k and not k.startswith("e.g.")][:3] or (cfg.get("services") or [])[:2]
    if not kws:
        return {"enabled": False, "reason": "Add grid keywords in Settings."}
    size = max(3, min(7, int(biz.get("grid_size") or 5)))
    size += (size + 1) % 2  # odd, so the business sits in the middle
    miles = float(biz.get("grid_miles") or 1.0)
    import math
    dlat = miles / 69.0
    dlng = miles / (69.0 * max(0.2, math.cos(math.radians(lat))))
    half = size // 2
    points = [(r, c, round(lat + (half - r) * dlat, 7), round(lng + (c - half) * dlng, 7)) for r in range(size) for c in range(size)]
    dom = domain.lower().replace("www.", "")
    name = (biz.get("name") or brand or "").lower()
    from concurrent.futures import ThreadPoolExecutor

    def check(kw, pt):
        r, c, la, lo = pt
        try:
            t = dfs("serp/google/maps/live/advanced", [{"keyword": kw, "location_coordinate": f"{la},{lo},15z", "language_code": "en", "depth": 20}])["tasks"][0]
            items = ((t.get("result") or [{}])[0].get("items")) or []
        except Exception as e:
            return r, c, None, str(e), []
        rank = None
        for it in items:
            if _is_ours(it.get("url") or it.get("domain") or "", dom) or (name and name in (it.get("title") or "").lower()):
                rank = it.get("rank_group")
                break
        return r, c, rank, None, [it.get("title") for it in items[:3]]

    grids = []
    with ThreadPoolExecutor(5) as ex:
        for kw in kws:
            res = list(ex.map(lambda p: check(kw, p), points))
            err = next((e for *_, e, _t in res if e), None)
            cells = [[None] * size for _ in range(size)]
            leaders = Counter()
            for r, c, rank, e, top in res:
                cells[r][c] = rank
                leaders.update(top)
            found = [x for row in cells for x in row if x]
            grids.append({"keyword": kw, "cells": cells, "avg": round(sum(found) / len(found), 1) if found else None,
                          "top3": round(100 * sum(1 for x in found if x <= 3) / len(points)), "found": len(found),
                          "leaders": [n for n, _ in leaders.most_common(4) if n and name not in n.lower()][:3], "error": err})
            log(f"  Local grid '{kw}': in top 3 at {grids[-1]['top3']}% of {len(points)} points")
    import seo_local
    for g in grids:
        g.update(seo_local.summarize(g["cells"], 20, len(points)))
    return seo_local.save_history(cfg.get("_dir"), {"enabled": True, "engine": "dataforseo", "engine_label": "DataForSEO (paid)", "size": size,
                                  "miles": miles, "depth": 20, "center": [lat, lng], "points": [[p[2], p[3]] for p in points], "grids": grids,
                                  "checked_at": dt.datetime.now().isoformat(timespec="minutes")})


# ------------------------------------------------------------------------------------------------
# Search volume (DataForSEO)
# ------------------------------------------------------------------------------------------------
def search_volumes(keywords, cfg, log=print):
    login, pw = os.environ.get("DATAFORSEO_LOGIN"), os.environ.get("DATAFORSEO_PASSWORD")
    if not (login and pw) or not keywords:
        return {}
    auth = base64.b64encode(f"{login}:{pw}".encode()).decode()
    out = {}
    loc = (cfg.get("dataforseo") or {}).get("location_code", 2840)  # 2840 = United States
    for i in range(0, min(len(keywords), 1000), 700):
        body = json.dumps([{"keywords": [k[:80] for k in keywords[i:i + 700]], "location_code": loc, "language_code": "en"}]).encode()
        try:
            data = _get_json("https://api.dataforseo.com/v3/keywords_data/google_ads/search_volume/live",
                             headers={"Authorization": "Basic " + auth, "Content-Type": "application/json"}, data=body, method="POST", timeout=120)
        except Exception as e:
            log(f"  DataForSEO error: {e}")
            break
        for t in data.get("tasks", []):
            for r in t.get("result") or []:
                out[r["keyword"].lower()] = {"volume": r.get("search_volume"), "cpc": r.get("cpc"), "competition": r.get("competition"),
                                             "trend": [m.get("search_volume") for m in (r.get("monthly_searches") or [])[:12]][::-1]}
    if out:
        log(f"Search volumes: {len(out)} keywords from DataForSEO")
    return out


# ------------------------------------------------------------------------------------------------
# Trending keywords
# ------------------------------------------------------------------------------------------------
def trending(cfg, gsc_raw, idx_match, brand, log=print, ai=False):
    """idx_match(keyword) -> (page_url or None, page_title or None)"""
    out = []
    q, qp = (gsc_raw or {}).get("queries") or {}, (gsc_raw or {}).get("prev_queries") or {}
    for k, v in q.items():
        pv = qp.get(k)
        if brand and brand.lower() in k:
            continue
        if not pv and v["impressions"] >= 15:
            out.append({"keyword": k, "source": "Your Google data", "signal": f"New: {v['impressions']} impressions, wasn't showing last period",
                        "growth": 999, "impressions": v["impressions"], "position": v["position"]})
        elif pv and pv["impressions"] >= 5 and v["impressions"] >= 20 and v["impressions"] >= 1.5 * pv["impressions"]:
            g = round(100 * (v["impressions"] - pv["impressions"]) / pv["impressions"])
            out.append({"keyword": k, "source": "Your Google data", "signal": f"Impressions up {g}% ({pv['impressions']} → {v['impressions']})",
                        "growth": g, "impressions": v["impressions"], "position": v["position"]})
    # Google Trends (unofficial)
    try:
        from pytrends.request import TrendReq
        geo = (cfg.get("trends_geo") or "US")
        tr = TrendReq(hl="en-US", tz=360)
        seeds = [s for s in (cfg.get("services") or [])][:5]
        if seeds:
            tr.build_payload(seeds, timeframe="today 3-m", geo=geo)
            rq = tr.related_queries()
            for s in seeds:
                df = (rq.get(s) or {}).get("rising")
                if df is None:
                    continue
                for _, r in df.head(8).iterrows():
                    val = r["value"]
                    out.append({"keyword": str(r["query"]), "source": "Google Trends", "signal": "Breakout" if val >= 5000 else f"Rising +{int(val)}%",
                                "growth": int(val), "impressions": None, "position": None, "related_to": s})
            log("Google Trends: rising queries loaded")
    except ImportError:
        pass
    except Exception as e:
        log(f"  Google Trends unavailable: {e}")
    if ai:
        out += ai_trends(cfg, brand, log)
    seen, rows = set(), []
    for t in sorted(out, key=lambda r: -(r["growth"] or 0)):
        if t["keyword"].lower() in seen:
            continue
        seen.add(t["keyword"].lower())
        page, title = idx_match(t["keyword"])
        t["page"] = page
        t["where"] = (f"Add a section with an H2 phrased as this search on {title or page}, plus a 40–60 word answer." if page else
                      "Write a new blog post or FAQ answer targeting this phrase, and link to it from your main service page.")
        if t.get("idea"):
            t["where"] = t["idea"]
        rows.append(t)
    return rows[:60]


def ai_trends(cfg, brand, log=print):
    try:
        import anthropic
    except ImportError:
        return []
    if not (cfg.get("industry") or cfg.get("services")):
        return []
    month = dt.date.today().strftime("%B %Y")
    prompt = (f"Business: {brand}. Industry: {cfg.get('industry')}. Services: {', '.join(cfg.get('services') or [])}. "
              f"Location: {cfg.get('location') or 'not set'}. Today is {month}.\n"
              "Search the web for what people in this industry and area are searching for and talking about right now: new regulations, "
              "seasonal demand, price changes, new products or techniques, common questions. Then give 10-15 search phrases this business "
              "could work into its site this month. Reply with only a JSON array of objects with keys keyword, why (one sentence, cite the trend), "
              "idea (where and how to use it on the site).")
    try:
        client = anthropic.Anthropic()
        msgs = [{"role": "user", "content": prompt}]
        for _ in range(3):
            resp = client.beta.messages.create(
                model="claude-opus-5-5", max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                output_config={"effort": "medium"}, tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 6}], messages=msgs)
            if resp.stop_reason != "pause_turn":
                break
            msgs = [msgs[0], {"role": "assistant", "content": resp.content}]
    except Exception as e:
        log(f"  Claude trends skipped: {e}")
        return []
    if resp.stop_reason == "refusal":
        return []
    text = "".join(b.text for b in resp.content if b.type == "text")
    m = re.search(r"\[.*\]", text, re.S)
    try:
        items = json.loads(m.group(0)) if m else []
    except json.JSONDecodeError:
        return []
    log(f"  Claude found {len(items)} current trends")
    return [{"keyword": i.get("keyword", ""), "source": "Claude web research", "signal": i.get("why", ""), "growth": 50,
             "impressions": None, "position": None, "idea": i.get("idea")} for i in items if i.get("keyword")]


# ------------------------------------------------------------------------------------------------
# Page speed (PageSpeed Insights)
# ------------------------------------------------------------------------------------------------
def pagespeed(urls, log=print):
    key = os.environ.get("PAGESPEED_API_KEY")
    rows = []
    for u in urls:
        params = {"url": u, "strategy": "mobile", "category": "performance"}
        if key:
            params["key"] = key
        try:
            d = _get_json("https://www.googleapis.com/pagespeedonline/v5/runPagespeed?" + urllib.parse.urlencode(params), timeout=120)
        except Exception as e:
            log(f"  PageSpeed error for {u}: {e}")
            if not rows:
                return {"connected": False, "reason": str(e), "pages": []}
            continue
        lr = d.get("lighthouseResult", {})
        audits = lr.get("audits", {})
        field = (d.get("loadingExperience") or {}).get("metrics", {})
        def fm(k):
            m = field.get(k) or {}
            return {"value": m.get("percentile"), "rating": m.get("category")}
        opps = sorted([{"title": a.get("title"), "savings_ms": (a.get("details") or {}).get("overallSavingsMs") or 0}
                       for a in audits.values() if (a.get("details") or {}).get("type") == "opportunity" and ((a.get("details") or {}).get("overallSavingsMs") or 0) > 200],
                      key=lambda x: -x["savings_ms"])[:5]
        rows.append({"url": u, "score": round(100 * (lr.get("categories", {}).get("performance", {}).get("score") or 0)),
                     "lcp": (audits.get("largest-contentful-paint") or {}).get("displayValue"),
                     "cls": (audits.get("cumulative-layout-shift") or {}).get("displayValue"),
                     "tbt": (audits.get("total-blocking-time") or {}).get("displayValue"),
                     "field_lcp": fm("LARGEST_CONTENTFUL_PAINT_MS"), "field_inp": fm("INTERACTION_TO_NEXT_PAINT"), "field_cls": fm("CUMULATIVE_LAYOUT_SHIFT_SCORE"),
                     "opportunities": opps})
        time.sleep(0.5)
    if rows:
        log(f"PageSpeed: {len(rows)} page(s) tested")
    return {"connected": bool(rows), "pages": rows, "keyed": bool(key)}
