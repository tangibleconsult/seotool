"""
Link accounts tracker, PR outlets list and Zoho CRM sync for seo_audit.py.

Files (created next to seo_config.json on the first run, then edited by you in Excel / Sheets / any editor):
  link_accounts.csv   every listing / directory / backlink site: status, login email, username, where the password lives,
                      the URL of your live link. Each run checks that the live link still exists and points to your site.
                      Passwords are never stored here: put them in a password manager and write the entry name in password_in.
  pr_outlets.csv      free press release sites, journalist-request services and local outlets, with status and last pitch.

Zoho CRM (optional): set ZOHO_CLIENT_ID, ZOHO_CLIENT_SECRET, ZOHO_REFRESH_TOKEN (Self Client, scope ZohoCRM.modules.ALL)
and "zoho_crm": {"sync": true} in seo_config.json. Each run creates or updates one CRM record per PR outlet and reads
its status back into the report.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import urllib.parse
import urllib.request

from seo_integrations import CITATIONS

ACCOUNT_COLS = ["site", "url", "type", "status", "login_email", "username", "password_in", "date_submitted", "live_link_url", "notes"]
PR_COLS = ["outlet", "url", "type", "cost", "link_value", "status", "contact", "contact_email", "last_pitched", "notes"]
STATUSES = "To do / Submitted / Pending review / Live / Rejected / Skip"

# Checked December 2026. Free tiers change; confirm terms when you sign up.
# Bryan's free PR outlet list ("Free PR Outlets for Bryan", Dec 2026). These come first in the PR tab.
MY_OUTLETS = [
    # Connecticut (Shelton)
    ("Shelton Patch", "https://patch.com/connecticut/shelton", "Local news", "Free posts; ads paid", "Local audience", "Post a story (patch.com/connecticut/shelton/compose) or list your business (/compose/bizpost): a new client, a free AI workshop, a hire. Easiest local win."),
    ("Westfair / Fairfield County Business Journal 40 Under 40", "https://westfaironline.com/fairfield/nominations-accepted-for-40-under-40/", "Award", "No fee mentioned", "Editorial", "Online nomination form. Past cycles closed mid-April; watch for the 2027 call in early spring. Only if under 40."),
    ("Hartford Business Journal awards", "https://hartfordbusiness.com/hbj-nominations/", "Award", "No fee mentioned", "Editorial", "40 Under Forty, CT Business Excellence Awards. 2026 cycles done; watch for 2027 calls next spring."),
    ("CT Mirror CT Viewpoints", "https://ctmirror.org/yourviewpoint/", "Op-ed", "Free", "Editorial byline", "Submit commentary through the form. High fit: AI and Connecticut small business or jobs."),
    ("CT Mirror \"This Could Work\"", "https://ctmirror.org/events/this-could-work/", "Interview series", "Free", "Editorial", "Editor picks guests; build the relationship through a Viewpoints piece first. Long shot for now."),
    # Voyage-style interview sites (self-nominate; skip paid promo add-ons; space them 2-3 weeks apart with different angles)
    ("CanvasRebel", "https://canvasinterviews.com/recommendations", "Interview feature", "Free", "Feature with link", "National. Self-nominate. Entrepreneur and founder stories."),
    ("Bold Journey", "https://hiddengeminterviews.com/boldjourney/recommendations", "Interview feature", "Free", "Feature with link", "National founder-journey interviews. Self-nominate."),
    ("VoyageLA", "https://voyageinterviewinvites.com/la/recommendations", "Interview feature", "Free", "Feature with link", "Use if you have LA clients or ties."),
    ("VoyageATL", "https://voyageinterviewinvites.com/atl/recommendations", "Interview feature", "Free", "Feature with link", "Use if Atlanta ties."),
    ("VoyageMIA", "https://voyagemia.com", "Interview feature", "Free", "Feature with link", "Same form pattern; use if Miami ties."),
    ("VoyageDallas", "https://voyagedallas.com", "Interview feature", "Free", "Feature with link", "Use if Dallas ties."),
    ("VoyageHouston", "https://voyagehouston.com", "Interview feature", "Free", "Feature with link", "Use if Houston ties."),
    ("VoyageChicago", "https://voyagechicago.com", "Interview feature", "Free", "Feature with link", "Use if Chicago ties."),
    ("BostonVoyager", "https://bostonvoyager.com", "Interview feature", "Free", "Feature with link", "Nearest Voyage site to CT; use if Boston client or story."),
    ("SDVoyager", "https://sdvoyager.com", "Interview feature", "Free", "Feature with link", "Use if San Diego ties."),
    ("VoyagePhoenix", "https://voyagephoenix.com", "Interview feature", "Free", "Feature with link", "Use if Phoenix ties."),
    ("ShoutoutLA", "https://shoutoutla.com", "Interview feature", "Free", "Feature with link", "Sister outlet of Bold Journey; good second LA feature."),
    # journalist request platforms
    ("Source of Sources", "https://www.sourceofsources.com", "Journalist requests", "Free (3 query emails a day)", "Editorial links when quoted", "Run by HARO's founder. Reply only when you have something useful."),
    ("HARO", "https://www.helpareporter.com", "Journalist requests", "Free", "Editorial links when quoted", "Relaunched free by Featured in 2025. Large volume; reply fast."),
    ("Featured", "https://featured.com/signup", "Journalist requests", "Free forever (paid from $29/mo)", "Editorial links when quoted", "Answer Q&A prompts pitched to publishers."),
    ("Qwoted", "https://app.qwoted.com/users/sign_up", "Journalist requests", "Free (2 pitches a month)", "Editorial links when quoted", "Complete your expert profile so reporters find you."),
    ("SourceBottle", "https://www.sourcebottle.com", "Journalist requests", "Free", "Editorial links when quoted", "Strongest in Australia, UK and small business."),
    ("MentionMatch (formerly Help a B2B Writer)", "https://mentionmatch.com", "Journalist requests", "Free", "Editorial links when quoted", "B2B and SaaS writers, often with backlinks."),
    ("#JournoRequest on X and Bluesky", "https://x.com/search?q=%23journorequest", "Journalist requests", "Free", "Editorial links when quoted", "Save a search for #JournoRequest plus \"AI\"; reply or DM fast."),
    # contributor programs
    ("HackerNoon", "https://hackernoon.com/p/publish/people/founders", "Contributor article", "Free", "Byline, good SEO", "Write at app.hackernoon.com/new, then Submit Story for Review. Needs featured image, TL;DR, meta description."),
    ("Towards Data Science", "https://towardsdatascience.com/submissions/", "Contributor article", "Free (pays authors)", "Byline", "Original, 1,000-5,000 words, cited sources. Best for technical AI pieces."),
    ("Unite.AI Thought Leaders", "https://www.unite.ai/guidelines/", "Contributor article", "No fee stated", "Byline", "1,000+ words, 5+ sources, no self-promotion; only for people working in AI."),
    ("Just AI News", "https://justainews.com/write-for-us/", "Contributor article", "Free for C-level founders only", "Byline", "Pitch editor@justainews.com from your business email as the founder, not as an agency."),
    ("LinkedIn Articles and Newsletter", "https://www.linkedin.com", "Owned channel", "Free", "Entity signal for AI search", "Where your buyers are. Republish every piece here."),
    ("Medium and DEV Community", "https://medium.com", "Owned channel", "Free", "Syndication", "Syndicate HackerNoon or TDS pieces later."),
    # podcasts
    ("Talks.co", "https://talks.co/", "Podcast guesting", "Free profile (paid from $19/mo)", "Show notes link", "Create a guest profile and apply to shows."),
    ("Talks Connect Facebook group", "https://www.facebook.com/groups/1607688686178548", "Podcast guesting", "Free", "Show notes link", "Post a guest pitch with #BeaGuest; answer hosts posting #FindaGuest."),
    ("Matchmaker.fm", "https://www.matchmaker.fm", "Podcast guesting", "Free tier disputed (paid from $15/mo)", "Show notes link", "Check at signup whether a free tier is offered."),
    ("Listen Notes (direct pitching)", "https://www.listennotes.com", "Podcast guesting", "Free search", "Show notes link", "Search 'AI for business'; email hosts a 3-line pitch with 3 episode ideas. Best free return."),
]
MY_NAMES = {n.lower() for n, *_ in MY_OUTLETS}

# Added by the tool: free press-release sites and other channels not in the list above
PR_OUTLETS = [
    # free press release sites (links are usually nofollow: value is visibility, indexing and AI-search citations)
    ("PRLog", "https://www.prlog.org", "Press release site", "Free (paid upgrades)", "Nofollow, indexed fast", "Long-running free distribution. One release per week is plenty."),
    ("openPR", "https://www.openpr.com", "Press release site", "Free", "Nofollow", "Business and tech news focus."),
    ("PR.com", "https://www.pr.com", "Press release site", "Free company profile; releases paid", "Profile link", "Free business profile page is worth claiming."),
    ("1888PressRelease", "https://www.1888pressrelease.com", "Press release site", "Free basic", "Nofollow", ""),
    ("IssueWire", "https://www.issuewire.com", "Press release site", "Free basic", "Nofollow", ""),
    ("PRFree.org", "https://prfree.org", "Press release site", "Free", "Nofollow", ""),
    ("EIN Presswire", "https://www.einpresswire.com", "Press release site", "Free trial release; then paid", "Nofollow, wide syndication", "Use the free release for your biggest news."),
    # journalist request services (the free way to earn real editorial links and quotes)
    ("Muck Rack (find reporters)", "https://muckrack.com", "Reporter search", "Free to search", "", "Look up which local reporters cover your industry, then pitch them directly."),
    ("Google Business Profile posts", "https://business.google.com", "Owned channel", "Free", "Local visibility", "Post every news item here too."),
]


def _local_outlets(cfg):
    city = ((cfg.get("business") or {}).get("address") or {}).get("city") or (cfg.get("location") or "").split(",")[0].strip()
    if not city or city.lower() in ("nationwide", "national"):
        return []
    q = lambda s: "https://www.google.com/search?q=" + urllib.parse.quote_plus(s)
    return [
        (f"{city} Business Journal", q(f"{city} business journal submit news people on the move"), "Local news", "Free submissions", "Editorial, often followed",
         "Submit new hires, awards, moves and milestones to the 'People on the Move' / company news forms."),
        (f"{city} newspaper and TV news desks", q(f"{city} news submit a story tip"), "Local news", "Free", "Editorial", "Pitch local angles: hiring, community work, local survey data."),
        (f"{city} Chamber of Commerce newsletter", q(f"{city} chamber of commerce member news submit"), "Local news", "Free for members", "Member link", ""),
        (f"{city} community event calendars", q(f"{city} community events calendar submit event"), "Local news", "Free", "Often a link", "List workshops, webinars and open houses."),
    ]


def _load_csv(path, cols):
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    return rows


def _write_csv(path, cols, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


def _strip_secrets(rows, log):
    bad = [k for k in (rows[0].keys() if rows else []) if k and re.search(r"pass(word)?$|pwd|secret", k, re.I) and k != "password_in"]
    if bad:
        log(f"  WARNING: removed column(s) {bad} from the report. Keep passwords in a password manager, not in this file.")
    return [{k: v for k, v in r.items() if k not in bad} for r in rows]


def _check_live(url, domain):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; SEO-AIO-Audit/1.0)"})
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read(2_000_000).decode("utf-8", "replace").lower()
    except Exception as e:
        return "Page not reachable", str(e)[:80]
    m = re.findall(r'<a\b[^>]*href=["\']([^"\']*' + re.escape(domain) + r'[^"\']*)["\'][^>]*>', body)
    if not m:
        return "Link missing", "The page loads but no longer links to your site"
    tag = re.search(r'<a\b[^>]*href=["\'][^"\']*' + re.escape(domain) + r'[^>]*>', body).group(0)
    return "Verified", ("nofollow" if re.search(r'rel=["\'][^"\']*(nofollow|sponsored|ugc)', tag) else "followed")


def accounts(cfg, crawler, backlinks_data, log=print):
    path = os.path.join(cfg.get("_dir", "."), "link_accounts.csv")
    rows = _load_csv(path, ACCOUNT_COLS)
    created = rows is None
    if created:
        seed = [(n, u, "Local listing", t) for n, u, t in CITATIONS if u]
        seed += [(x["name"], x["url"], x["type"], x["note"]) for x in (backlinks_data or {}).get("listings", []) if x["type"] != "Local listing"]
        seed += [(n, u, "PR / journalist requests", t) for n, u, ty, _c, _l, t in PR_OUTLETS if ty in ("Press release site", "Journalist requests")]
        rows = [{"site": n, "url": u, "type": ty, "status": "To do", "notes": note} for n, u, ty, note in seed]
        try:
            _write_csv(path, ACCOUNT_COLS, rows)
            log(f"Created {path}: fill in status, login email and username as you claim each site.")
        except OSError as e:
            log(f"  Could not write {path}: {e}")
    rows = _strip_secrets(rows, log)
    dom = crawler.site_host.replace("www.", "")
    checked = 0
    for r in rows:
        if (r.get("live_link_url") or "").startswith("http") and checked < 60:
            r["check"], r["check_detail"] = _check_live(r["live_link_url"], dom)
            checked += 1
    if checked:
        log(f"Link check: {sum(r.get('check') == 'Verified' for r in rows)} of {checked} live links verified")
    by = lambda s: sum((r.get("status") or "").strip().lower() == s for r in rows)
    return {"file": path, "created": created, "rows": rows, "statuses": STATUSES,
            "counts": {"total": len(rows), "live": by("live"), "submitted": by("submitted") + by("pending review"), "todo": by("to do") + by(""),
                       "lost": sum(r.get("check") in ("Link missing", "Page not reachable") for r in rows)}}


# ------------------------------------------------------------------------------------------------
# Zoho CRM
# ------------------------------------------------------------------------------------------------
def _zoho_token():
    cid, sec, rt = (os.environ.get(k) for k in ("ZOHO_CLIENT_ID", "ZOHO_CLIENT_SECRET", "ZOHO_REFRESH_TOKEN"))
    if not (cid and sec and rt):
        return None, "Set ZOHO_CLIENT_ID, ZOHO_CLIENT_SECRET and ZOHO_REFRESH_TOKEN"
    acc = os.environ.get("ZOHO_ACCOUNTS_URL", "https://accounts.zoho.com")
    body = urllib.parse.urlencode({"refresh_token": rt, "client_id": cid, "client_secret": sec, "grant_type": "refresh_token"}).encode()
    with urllib.request.urlopen(urllib.request.Request(acc + "/oauth/v2/token", data=body, method="POST"), timeout=30) as r:
        d = json.loads(r.read())
    if not d.get("access_token"):
        return None, d.get("error") or "Zoho token refresh failed"
    return (d["access_token"], d.get("api_domain") or os.environ.get("ZOHO_API_DOMAIN", "https://www.zohoapis.com")), None


def _zreq(tok, method, path, body=None):
    token, api = tok
    req = urllib.request.Request(api + "/crm/v8/" + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Zoho-oauthtoken " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def zoho_sync(cfg, outlets, log=print):
    z = cfg.get("zoho_crm") or {}
    if not z.get("sync"):
        return {"connected": False, "reason": 'Turn on with "zoho_crm": {"sync": true} in seo_config.json'}
    try:
        tok, err = _zoho_token()
    except Exception as e:
        tok, err = None, str(e)
    if not tok:
        return {"connected": False, "reason": err}
    module = z.get("module", "Leads")
    source = z.get("lead_source", "PR Outreach")
    created = updated = 0
    status = {}
    try:
        for o in outlets:
            rec = {"Company": o["outlet"], "Last_Name": (o.get("contact") or "Editor").split()[-1], "Website": o["url"],
                   "Lead_Source": source, "Description": f"{o['type']} · {o['cost']} · {o.get('notes') or ''}".strip(" ·")}
            if o.get("contact") and len(o["contact"].split()) > 1:
                rec["First_Name"] = o["contact"].split()[0]
            if o.get("contact_email"):
                rec["Email"] = o["contact_email"]
            crit = urllib.parse.quote(f"(Company:equals:{o['outlet'].replace('(', '').replace(')', '').replace(',', ' ')})")
            found = _zreq(tok, "GET", f"{module}/search?criteria={crit}&fields=id,Lead_Status,Owner")
            ex = (found.get("data") or [None])[0] if found else None
            if ex:
                _zreq(tok, "PUT", module, {"data": [{"id": ex["id"], **{k: v for k, v in rec.items() if k != "Last_Name"}}]})
                updated += 1
                status[o["outlet"]] = {"crm_status": ex.get("Lead_Status") or "", "crm_id": ex["id"]}
            else:
                res = _zreq(tok, "POST", module, {"data": [rec]})
                rid = ((res.get("data") or [{}])[0].get("details") or {}).get("id")
                created += 1
                status[o["outlet"]] = {"crm_status": "New", "crm_id": rid}
    except Exception as e:
        log(f"  Zoho CRM sync stopped: {e}")
        return {"connected": bool(status), "reason": str(e), "created": created, "updated": updated, "status": status, "module": module}
    log(f"Zoho CRM: {created} created, {updated} updated in {module}")
    return {"connected": True, "created": created, "updated": updated, "status": status, "module": module,
            "org_url": z.get("org_url") or "https://crm.zoho.com"}


def pr(cfg, log=print):
    path = os.path.join(cfg.get("_dir", "."), "pr_outlets.csv")
    rows = _load_csv(path, PR_COLS)
    created = rows is None
    if created:
        rows = [{"outlet": n, "url": u, "type": t, "cost": c, "link_value": lv, "status": "To do", "notes": nt}
                for n, u, t, c, lv, nt in MY_OUTLETS + _local_outlets(cfg) + PR_OUTLETS]
        try:
            _write_csv(path, PR_COLS, rows)
            log(f"Created {path}: your PR outlet list. Add outlets and update status as you pitch.")
        except OSError as e:
            log(f"  Could not write {path}: {e}")
    elif not os.path.exists(path + ".v2"):
        # one-time upgrade: put Bryan's outlet list first, keep every row already in the file
        have = {(r.get("outlet") or "").lower() for r in rows}
        add = [{"outlet": n, "url": u, "type": t, "cost": c, "link_value": lv, "status": "To do", "notes": nt}
               for n, u, t, c, lv, nt in MY_OUTLETS if n.lower() not in have]
        rows = add + rows
        try:
            _write_csv(path, PR_COLS, rows)
            open(path + ".v2", "w").close()
            log(f"Added {len(add)} outlets from your free PR list to {path}")
        except OSError as e:
            log(f"  Could not update {path}: {e}")
    crm = zoho_sync(cfg, rows, log)
    for r in rows:
        r.update((crm.get("status") or {}).get(r["outlet"], {}))
    return {"file": path, "created": created, "rows": rows, "crm": {k: v for k, v in crm.items() if k != "status"}}
