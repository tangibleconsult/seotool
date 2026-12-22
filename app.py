"""
SEO & AIO Audit: the whole tool as one web app.

  python3 app.py                       -> http://localhost:8765
  APP_PASSWORD=... DATA_DIR=/data python3 app.py --host 0.0.0.0 --port $PORT   (hosted)

Enter a website, press Scan: it crawls every page and opens the full report. Each site keeps its own settings,
history, link accounts and PR list, and is re-scanned automatically every week. API keys are entered on the
Connections page and stored on the server only (never shown again, never written into reports).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sys
import threading
import time
import traceback
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOL_DIR)
import seo_audit  # noqa: E402
import seo_extras  # noqa: E402
import seo_leads  # noqa: E402
import local_app  # noqa: E402
import leads_app  # noqa: E402
import research_app  # noqa: E402
import clients  # noqa: E402
import brand  # noqa: E402

DATA = os.path.abspath(os.environ.get("DATA_DIR") or os.path.join(TOOL_DIR, "data"))
SITES = os.path.join(DATA, "sites")
REPORTS = os.path.join(DATA, "reports")
SECRETS = os.path.join(DATA, "secrets.json")
os.makedirs(SITES, exist_ok=True)
os.makedirs(REPORTS, exist_ok=True)

KEYS = [
    ("ANTHROPIC_API_KEY", "Anthropic (Claude) API key", "AI-written fixes, keyword ideas, trend research, link ideas"),
    ("SERPAPI_KEY", "SerpApi key", "Exact Google + Map Pack positions; backlink prospect searches"),
    ("DATAFORSEO_LOGIN", "DataForSEO login", "Search volume, CPC, backlinks, competitor link gap"),
    ("DATAFORSEO_PASSWORD", "DataForSEO password", ""),
    ("GOOGLE_PLACES_API_KEY", "Google Places API key", "Free local rank heatmap and the no-website business finder (Places API (New))"),
    ("PAGESPEED_API_KEY", "Google PageSpeed Insights key", "Optional; raises the free daily limit"),
    ("SPAMHAUS_DQS_KEY", "Spamhaus DQS key", "Optional, free: lets the Domain health tab check Spamhaus blacklists from cloud servers"),
    ("BING_WEBMASTER_API_KEY", "Bing Webmaster API key", "Bing positions"),
    ("GBP_CLIENT_ID", "Google Business Profile OAuth client ID", "Insights, scheduled posts and review replies (see Local > Google profile for setup)"),
    ("GBP_CLIENT_SECRET", "Google Business Profile OAuth client secret", ""),
    ("GBP_REFRESH_TOKEN", "Google Business Profile refresh token", "From the OAuth Playground, scope business.manage"),
    ("ZOHO_CLIENT_ID", "Zoho client ID", "Leads and PR outlets to Zoho CRM"),
    ("ZOHO_CLIENT_SECRET", "Zoho client secret", ""),
    ("ZOHO_REFRESH_TOKEN", "Zoho refresh token", ""),
    ("ZOHO_ACCOUNTS_URL", "Zoho accounts URL", "Only if your Zoho is not .com, e.g. https://accounts.zoho.eu"),
    ("GSC_CREDENTIALS_JSON", "Google Search Console service-account key (paste the whole JSON file)", "Real Google rankings, clicks, impressions"),
    ("SMTP_HOST", "Email server (SMTP host)", "For alerts and new-lead emails. Zoho Mail: smtp.zoho.com"),
    ("SMTP_PORT", "SMTP port", "465 (SSL) or 587 (STARTTLS)"),
    ("SMTP_USER", "SMTP username", "Usually your full email address"),
    ("SMTP_PASSWORD", "SMTP password", "Use an app-specific password (Zoho: Security > App passwords)"),
    ("ALERT_FROM", "Send alerts from", "Optional; defaults to the SMTP username"),
    ("ALERT_EMAIL", "Send alerts to", "One or more addresses, comma-separated"),
    ("APP_URL", "This app's public address", "Used for links in emails (alerts, draft-site links in intro emails), e.g. https://seo.yourcompany.com"),
    ("LEAD_WEBHOOK_URL", "Outgoing lead webhook", "Optional: an https address (Zoho Flow Webhook trigger, Zapier, Make) that receives a lead when you press Send to webhook"),
    ("LEAD_WEBHOOK_AUTO", "Send every new lead to that webhook automatically", "Type 1 to turn on, leave blank for off"),
]
PLAIN_KEYS = {"SMTP_HOST", "SMTP_PORT", "SMTP_USER", "ALERT_FROM", "ALERT_EMAIL", "APP_URL", "LEAD_WEBHOOK_URL", "LEAD_WEBHOOK_AUTO"}
KEY_NAMES = {k for k, _, _ in KEYS}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# ------------------------------------------------------------------------------------------------
# storage
# ------------------------------------------------------------------------------------------------
def _write_json(path, obj, private=False):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
    if private:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_secrets():
    try:
        with open(SECRETS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def apply_secrets():
    for k, v in load_secrets().items():
        if k in KEY_NAMES and v:
            os.environ[k] = v


def webhook_token(rotate=False):
    s = load_secrets()
    if rotate or not s.get("WEBHOOK_TOKEN"):
        s["WEBHOOK_TOKEN"] = secrets.token_urlsafe(24)
        _write_json(SECRETS, s, private=True)
    return s["WEBHOOK_TOKEN"]


def full_url(u):
    """Accepts www.site.com or site.com/page and returns https://www.site.com (http:// and https:// are kept as typed)."""
    u = (u or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    if not re.match(r"^[a-z][a-z0-9+.-]*://", u, re.I) and not u.lower().startswith(("mailto:", "tel:")):
        return "https://" + u
    return u


URL_INPUT = 'type=text inputmode=url autocapitalize=none autocorrect=off spellcheck=false'


def host_of(url):
    u = url.strip()
    if "//" not in u:
        u = "https://" + u
    return seo_audit.host_key(urllib.parse.urlsplit(u).netloc) if hasattr(seo_audit, "host_key") else urllib.parse.urlsplit(u).netloc.lower()


def site_dir(host):
    host = re.sub(r"[^\w.-]", "_", host)
    return os.path.join(SITES, host)


def list_sites():
    out = []
    for h in sorted(os.listdir(SITES)):
        p = os.path.join(SITES, h, "seo_config.json")
        if os.path.exists(p):
            out.append(h)
    return out


def get_cfg(host):
    p = os.path.join(site_dir(host), "seo_config.json")
    return seo_extras.load_config(p) if os.path.exists(p) else None


def raw_cfg(host):
    with open(os.path.join(site_dir(host), "seo_config.json"), encoding="utf-8") as f:
        return json.load(f)


def save_cfg(host, cfg):
    d = site_dir(host)
    os.makedirs(d, exist_ok=True)
    _write_json(os.path.join(d, "seo_config.json"), {k: v for k, v in cfg.items() if not k.startswith("_")})


def new_site(url):
    host = host_of(url)
    if get_cfg(host):
        return host
    tpl = json.loads(json.dumps(seo_extras.CONFIG_TEMPLATE))
    tpl["site"] = full_url(url)
    tpl["search_console"] = {"property": f"sc-domain:{host}", "credentials_file": "gsc-service-account.json"}
    tpl["schedule"] = {"weekly": True, "day": "Monday", "hour": 7}
    save_cfg(host, tpl)
    return host


def history(host):
    p = os.path.join(REPORTS, re.sub(r"[^\w.-]", "_", host), "history.json")
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return []


def report_host_dir(host):
    return os.path.join(REPORTS, re.sub(r"[^\w.-]", "_", host))


# ------------------------------------------------------------------------------------------------
# jobs: one scan at a time, in a queue
# ------------------------------------------------------------------------------------------------
JOBS, QUEUE, LOCK = {}, deque(), threading.Lock()


def enqueue(host, reason="manual"):
    with LOCK:
        for j in JOBS.values():
            if j["host"] == host and j["status"] in ("queued", "running"):
                return j["id"]
        jid = secrets.token_hex(6)
        JOBS[jid] = {"id": jid, "host": host, "status": "queued", "log": [], "crawler": [], "reason": reason, "queued_at": time.time()}
        QUEUE.append(jid)
    return jid


def worker():
    while True:
        jid = None
        with LOCK:
            if QUEUE:
                jid = QUEUE.popleft()
        if not jid:
            time.sleep(1)
            continue
        j = JOBS[jid]
        j["status"] = "running"
        try:
            apply_secrets()
            cfg = get_cfg(j["host"])
            cfg["_report_url"] = (os.environ.get("APP_URL", "").rstrip("/") + f"/site/{j['host']}/report") if os.environ.get("APP_URL") else ""
            url = cfg.get("site")
            mx = int(cfg.get("max_pages") or 500)
            report, _ = seo_audit.run_audit(url, mx, workers=int(cfg.get("workers") or 6), out_dir=REPORTS, ai=bool(cfg.get("ai")),
                                            log=j["log"].append, crawler_ref=j["crawler"], cfg=cfg)
            j["report"] = report
            j["status"] = "done"
        except Exception as e:
            j["status"] = "error"
            j["error"] = str(e)
            if "Could not load any HTML pages" in str(e):
                try:
                    import seo_alerts
                    os.makedirs(report_host_dir(j["host"]), exist_ok=True)
                    seo_alerts.site_down(report_host_dir(j["host"]), j["host"], str(e)[:300], j["log"].append)
                except Exception:
                    pass
            j["log"].append(traceback.format_exc(limit=3))
        j["finished_at"] = time.time()
        # keep the job list short
        with LOCK:
            done = sorted([x for x in JOBS.values() if x["status"] in ("done", "error")], key=lambda x: x.get("finished_at", 0))
            for x in done[:-30]:
                JOBS.pop(x["id"], None)


WEEKLY_TRIES, WEEKLY_RETRY = 3, dt.timedelta(hours=1)


def weekly_try(host, now):
    """True if a due weekly scan may start now, and counts the try. A failed scan leaves no history entry, so without this it
    would start again on every scheduler pass. Kept on disk so a restart doesn't reset the count."""
    with LOCK:
        if any(j["host"] == host and j["status"] in ("queued", "running") for j in JOBS.values()):
            return False
    p = os.path.join(report_host_dir(host), "weekly_tries.json")
    try:
        with open(p, encoding="utf-8") as f:
            t = json.load(f)
        tries, last = (int(t["tries"]), dt.datetime.fromisoformat(t["last"]))
    except (OSError, ValueError, KeyError, TypeError):
        tries, last = 0, None
    if last and last.date() == now.date():
        if tries >= WEEKLY_TRIES or now - last < WEEKLY_RETRY:
            return False
    else:
        tries = 0
    os.makedirs(report_host_dir(host), exist_ok=True)
    _write_json(p, {"tries": tries + 1, "last": now.isoformat(timespec="seconds")})
    return True


def scheduler():
    """Weekly scans: each site runs on its chosen day, at or after its hour (server local time, TZ env).
    A failed scan is tried again an hour later, up to 3 tries that day."""
    while True:
        try:
            now = dt.datetime.now()
            for host in list_sites():
                cfg = get_cfg(host) or {}
                sch = cfg.get("schedule") or {}
                if not sch.get("weekly"):
                    continue
                day = WEEKDAYS.index(sch.get("day", "Monday")) if sch.get("day", "Monday") in WEEKDAYS else 0
                if now.weekday() != day or now.hour < int(sch.get("hour", 7)):
                    continue
                h = history(host)
                last = dt.datetime.fromisoformat(h[-1]["date"]) if h else None
                if last and (now - last) < dt.timedelta(days=6):
                    continue
                if weekly_try(host, now):
                    enqueue(host, "weekly")
            for host in list_sites():  # Google posts that are due, and the daily review check
                try:
                    apply_secrets()
                    import local_gbp_app
                    local_gbp_app.daily(host)
                except Exception:
                    traceback.print_exc()
        except Exception:
            traceback.print_exc()
        time.sleep(300)


# ------------------------------------------------------------------------------------------------
# auth
# ------------------------------------------------------------------------------------------------
def _app_secret():
    p = os.path.join(DATA, ".app_secret")
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(secrets.token_hex(32))
        os.chmod(p, 0o600)
    return open(p).read().strip()


def _token():
    pw = os.environ.get("APP_PASSWORD", "")
    return hmac.new(_app_secret().encode(), ("v1:" + pw).encode(), hashlib.sha256).hexdigest()


def login_html(err=""):
    has_clients = bool(clients.load(DATA))
    return page("Sign in", f'''<div style="text-align:center;margin:40px 0 22px"><div style='display:inline-block'>{brand.logo(56)}</div><h1 style="margin:14px 0 4px">{e(brand.NAME)}</h1><p class=sub>{e(brand.TAGLINE)}</p></div>
{f'<div class="flash err" style="max-width:420px;margin:0 auto 14px">{e(err)}</div>' if err else ""}
<form method=post action="/login" class=card style="max-width:420px;margin:0 auto">{'<label for=u>Username <small>clients only; leave blank if this is your app</small></label><input id=u type=text name=username autocomplete=username autocapitalize=none>' if has_clients else ""}
<label for=p>Password</label><input id=p type=password name=password autocomplete=current-password {"" if has_clients else "autofocus"} required><div class=row><button class=primary>Sign in</button></div></form>''', authed=False)


# ------------------------------------------------------------------------------------------------
# client logins (owner manages them under Settings > Client logins; clients see only their sites' reports)
# ------------------------------------------------------------------------------------------------
def clients_html(flash="", new_pw=None):
    users = clients.load(DATA)
    sites = list_sites()
    note = "" if os.environ.get("APP_PASSWORD") else '<div class="flash err">Client logins only work when the app has a password (APP_PASSWORD), which every hosted install needs anyway. On your own computer the app is open to anyone who can reach it.</div>'
    pw = (f'<div class=flash>Password for <b>{e(new_pw[0])}</b>: <code style="font-size:16px">{e(new_pw[1])}</code><br><small>Copy it now and send it to them; it will not be shown again.</small></div>' if new_pw else "")
    rows = []
    for u, r in sorted(users.items()):
        boxes = "".join(f'<label style="font-weight:400;margin:2px 0"><input type=checkbox name=sites value="{e(h)}" {"checked" if h in r.get("sites", []) else ""}> {e(h)}</label>' for h in sites)
        rows.append(f'''<details class=card><summary><b>{e(r.get("name") or u)}</b> <span class=hint>{e(u)} · {len(r.get("sites", []))} site{"s" if len(r.get("sites", [])) != 1 else ""}{" · last signed in " + e(r["last_login"].replace("T", " ")) if r.get("last_login") else " · not signed in yet"}</span></summary>
<form method=post action="/clients" class=two><input type=hidden name=username value="{e(u)}"><div><label>Name</label><input type=text name=name value="{e(r.get("name"))}"></div>
<div><label>Sites they can see</label>{boxes or '<span class=hint>Add a site first.</span>'}</div>
<div class=row style="grid-column:1/-1"><button class=primary>Save</button><button name=reset value=1>New password</button>
<button formaction="/clients/delete" onclick="return confirm('Remove this client login?')">Remove</button></div></form></details>''')
    boxes = "".join(f'<label style="font-weight:400;margin:2px 0"><input type=checkbox name=sites value="{e(h)}"> {e(h)}</label>' for h in sites)
    body = f'''{flash}<h1>Settings</h1>{settings_nav("/clients")}<p class=sub>Give clients their own sign-in. They see only the reports of the sites you tick, read-only: no settings, keys, leads or other clients.</p>{note}{pw}
{"".join(rows) or '<div class=card><p class=hint>No client logins yet.</p></div>'}
<form method=post action="/clients" class=card><h2>Add a client</h2><div class=two><div><label>Username</label><input type=text name=username required placeholder="acme" autocapitalize=none></div>
<div><label>Name <small>shown to them</small></label><input type=text name=name placeholder="Acme Plumbing"></div>
<div><label>Password <small>blank creates a strong one</small></label><input type=text name=password autocomplete=new-password></div>
<div><label>Sites they can see</label>{boxes or '<span class=hint>Add a site first.</span>'}</div></div>
<div class=row><button class=primary>Add client</button></div></form>'''
    return page("Client logins", body, "/clients")


def client_home_html(u):
    cards = []
    for host in [h for h in u.get("sites", []) if h in list_sites()]:
        h = history(host)
        last = h[-1] if h else None
        nums = (f'<div class=nums><div><b>{last["overall"]}</b>Overall</div><div><b>{last["seo"]}</b>SEO</div><div><b>{last["aio"]}</b>AI search</div></div>'
                f'<div class=hint>Last scan {e(last["date"].replace("T", " "))}</div>' if last else '<p class=hint>Not scanned yet.</p>')
        link = f'<a class="btn primary" href="/site/{e(host)}/report">Open report</a>' if last else ""
        cards.append(f'<div class="card site"><h2>{e(host)}</h2>{nums}<div class=row>{link}</div></div>')
    body = f'<h1>Your sites</h1><p class=sub>Reports are updated every week.</p><div class=grid>{"".join(cards) or "<div class=card>No sites have been shared with you yet.</div>"}</div>'
    return page("Your sites", body, "/", client=u)


# ------------------------------------------------------------------------------------------------
# HTML
# ------------------------------------------------------------------------------------------------
CSS = (":root{color-scheme:light dark;" + brand.css_vars(brand.LIGHT) + "--good:#006c10;--bad:#b42324;--warn:#8a5a00}"
       "@media(prefers-color-scheme:dark){:root{" + brand.css_vars(brand.DARK) + "--good:#4fd364;--bad:#f07a7b;--warn:#fbb315}}") + """
*{box-sizing:border-box;min-width:0}body{margin:0;background:var(--bg);color:var(--ink);font:15.5px/1.55 Inter,"SF Pro Text",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
nav.app{display:flex;gap:6px 22px;align-items:center;flex-wrap:wrap;padding:12px max(4vw,16px);color:var(--band-ink);
background:color-mix(in srgb,var(--band) 86%,transparent);backdrop-filter:saturate(1.4) blur(10px);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:5}
nav.app .wm{font-size:16.5px;margin-right:auto;color:var(--band-ink);text-decoration:none}nav.app a{color:var(--band-2);font-weight:550}nav.app a:hover{color:var(--band-ink);text-decoration:none}
nav.app a.on{color:var(--band-ink);background:var(--surface-2);border-radius:99px;padding:4px 12px;margin:0 -12px}
main{max-width:1100px;margin:0 auto;padding:28px 16px 80px}h1{font-size:28px;line-height:1.15;margin:0 0 6px;letter-spacing:-.02em}h2{font-size:18px;margin:0 0 12px}
.sub{color:var(--muted);margin:0 0 18px}.card{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:20px;margin-bottom:14px;box-shadow:0 1px 2px rgba(14,20,17,.04),0 8px 24px rgba(14,20,17,.04)}
label{display:block;font-weight:600;font-size:14px;margin:12px 0 4px}small,.hint{color:var(--muted);font-size:13px;font-weight:400}
input[type=url],input[type=text],input[type=number],input[type=password],input[type=email],input[type=date],select,textarea{width:100%;font:16px/1.4 inherit;font-family:inherit;padding:10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
textarea{min-height:90px;font-family:ui-monospace,Menlo,monospace;font-size:14px}
button,.btn{display:inline-flex;align-items:center;gap:6px;min-height:42px;padding:8px 18px;border-radius:99px;border:1px solid var(--line);background:var(--surface);color:var(--ink);font:inherit;font-weight:600;cursor:pointer;text-decoration:none}
button.primary,.btn.primary{background:var(--primary);color:var(--on-primary);border-color:transparent;box-shadow:0 1px 2px rgba(4,20,10,.12),0 6px 18px color-mix(in srgb,var(--primary) 28%,transparent)}
button.primary:hover,.btn.primary:hover{filter:brightness(1.05)}button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.scan{display:flex;gap:10px;flex-wrap:wrap}.scan input{flex:1 1 320px}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.site h2{margin:0 0 2px;font-size:17px;overflow-wrap:anywhere}.nums{display:flex;gap:18px;margin:12px 0}.nums div{font-size:12.5px;color:var(--muted)}.nums b{display:block;font-size:26px;color:var(--ink);font-variant-numeric:tabular-nums}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0 16px}
.pill{display:inline-block;font-size:12.5px;padding:1px 9px;border-radius:99px;background:color-mix(in srgb,var(--line) 60%,transparent);white-space:nowrap}
.pill.good{color:var(--good)}.pill.bad{color:var(--bad)}.pill.warn{color:var(--warn)}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:12.5px;color:var(--muted);font-weight:600}
.tw{overflow-x:auto}pre:empty{display:none}.card:has(>pre:empty){display:none}.tw input,.tw select{padding:6px 8px;font-size:14px;min-width:120px}pre{white-space:pre-wrap;font-size:13px;max-height:420px;overflow:auto;margin:0}
.bar{height:8px;border-radius:4px;background:var(--line);overflow:hidden;margin:10px 0}.bar i{display:block;height:100%;background:var(--primary);transition:width .4s}
.flash{border-left:4px solid var(--good);background:var(--surface);padding:10px 14px;border-radius:8px;margin-bottom:14px}.flash.err{border-color:var(--bad)}
@media(max-width:600px){h1{font-size:24px}}
"""


def page(title, body, active="", authed=True, client=None):
    nav = ""
    if client:
        nav = (f"<nav class=app><a class=wm href='/'>{brand.wordmark(28)}</a><a href='/' class=on>Your sites</a>"
               f"<span class=hint>{e(client.get('name') or client.get('username'))}</span><a href='/logout'>Sign out</a></nav>")
    elif authed:
        links = [("/", "Sites"), ("/local", "Local"), ("/leads", "Leads"), ("/connections", "Settings")]
        on = "/connections" if active in ("/connections", "/clients") else active
        nav = f"<nav class=app><a class=wm href='/'>{brand.wordmark(28)}</a>" + "".join(
            f'<a href="{u}" class="{"on" if on == u else ""}">{t}</a>' for u, t in links) + \
              ('<a href="/logout">Sign out</a>' if os.environ.get("APP_PASSWORD") else "") + "</nav>"
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)} · {html.escape(brand.NAME)}</title><link rel=icon href=\"{brand.FAVICON}\"><style>{CSS}</style></head><body>{nav}<main>{body}</main></body></html>")


e = lambda s: html.escape(str(s if s is not None else ""), quote=True)

SUBNAV_CSS = """<style>.subnav{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 18px}.subnav a{padding:6px 14px;border-radius:99px;border:1px solid var(--line);font-weight:600;color:var(--ink)}
.subnav a.on{background:var(--primary);color:var(--on-primary);border-color:transparent}.subnav a:hover{text-decoration:none}</style>"""
SITE_PAGES = [("report", "Report"), ("competitors", "Competitors"), ("content", "Content briefs"), ("settings", "Settings"),
              ("accounts", "Link accounts"), ("pr", "PR list")]


def site_nav(host, on):
    """The same row of links on every page of a site, so you can move between them without going back to Sites."""
    has_report = os.path.exists(os.path.join(report_host_dir(host), "latest.html"))
    return SUBNAV_CSS + '<div class=subnav>' + "".join(
        f'<a href="/site/{e(host)}/{k}" class="{"on" if k == on else ""}">{t}</a>' for k, t in SITE_PAGES if k != "report" or has_report) + \
        f'<a href="/local?site={e(host)}">Local</a></div>'


def settings_nav(on):
    return SUBNAV_CSS + '<div class=subnav>' + "".join(f'<a href="{u}" class="{"on" if u == on else ""}">{t}</a>' for u, t in
                                                      (("/connections", "Connections"), ("/clients", "Client logins"))) + "</div>"


def score_pill(v):
    if v is None:
        return "—"
    return f'<span class="pill {"good" if v >= 80 else "warn" if v >= 60 else "bad"}">{v}</span>'


def home_html(flash=""):
    cards = []
    running = {j["host"]: j for j in JOBS.values() if j["status"] in ("queued", "running")}
    for host in list_sites():
        cfg = get_cfg(host) or {}
        h = history(host)
        last = h[-1] if h else None
        prev = h[-2] if len(h) > 1 else None
        delta = ""
        if last and prev:
            d = last["overall"] - prev["overall"]
            delta = f' <span class="pill {"good" if d >= 0 else "bad"}">{"+" if d >= 0 else ""}{d}</span>'
        sch = cfg.get("schedule") or {}
        when = f"Weekly, {e(sch.get('day', 'Monday'))}s after {int(sch.get('hour', 7))}:00" if sch.get("weekly") else "Weekly scan off"
        j = running.get(host)
        status = (f'<a href="/job/{j["id"]}"><span class="pill warn">{"Scanning now" if j["status"] == "running" else "Waiting to scan"}</span></a>' if j else "")
        nums = (f'<div class=nums><div><b>{last["overall"]}</b>Overall{delta}</div><div><b>{last["seo"]}</b>SEO</div><div><b>{last["aio"]}</b>AI search</div>'
                f'<div><b>{last.get("critical", 0)}</b>Critical</div></div><div class=hint>Last scan {e(last["date"].replace("T", " "))} · {last.get("pages", 0)} pages</div>'
                if last else '<p class=hint>Not scanned yet.</p>')
        cards.append(f'''<div class="card site"><h2>{e(host)}</h2><div class=hint>{when} {status}</div>{nums}
          <div class=row>{f'<a class="btn primary" href="/site/{e(host)}/report">Open report</a>' if last else ''}
          <form method=post action="/site/{e(host)}/scan" style="margin:0"><button>Scan now</button></form>
          <a class=btn href="/site/{e(host)}/settings">Settings</a></div>
          <div class=hint style="margin-top:10px"><a href="/site/{e(host)}/competitors">Competitors</a> · <a href="/site/{e(host)}/content">Content briefs</a> · <a href="/local?site={e(host)}">Local</a> · <a href="/site/{e(host)}/accounts">Link accounts</a> · <a href="/site/{e(host)}/pr">PR list</a></div></div>''')
    steps = "" if cards else ('''<div class=card><h2>How it works</h2><ol class=hint style="margin:0;padding-left:20px">
<li><b>Scan</b> your site: every page is checked for SEO and AI-search problems, with the fix for each.</li>
<li><b>Fill in Settings</b>: services, location and keywords drive keyword research, rank tracking and the Local tools.</li>
<li><b>Work the report</b> from the top: the Fix list is sorted by impact.</li>
<li><b>Connect</b> Search Console, Google Business Profile and the others on Settings when you want real rankings and more.</li></ol></div>''')
    return page("Sites", f'''{flash}<h1>{"Your sites" if cards else "Scan a website"}</h1><p class=sub>Enter an address and press Scan. The tool finds every page on its own, checks SEO, AI-search readiness, local, trust, speed and links, and writes the fixes. Every site you add is scanned again automatically each week.</p>
      <form class="card scan" method=post action="/scan"><input {URL_INPUT} name=url placeholder="www.yoursite.com" required aria-label="Website address"><button class=primary>Scan</button></form>
      {steps}{('<div class=grid>' + "".join(cards) + "</div>") if cards else ""}''', "/")


def job_html(j):
    prog = j["crawler"][0].progress if j["crawler"] else {}
    done, q = prog.get("crawled", 0), prog.get("queued", 0)
    pct = 5 if j["status"] == "queued" else min(95, int(100 * done / max(1, done + q)) if done else 8)
    head = {"queued": "Waiting for the current scan to finish", "running": prog.get("phase") or "Starting", "error": "Scan failed", "done": "Done"}[j["status"]]
    body = f'''<h1>Scanning {e(j["host"])}</h1><p class=sub id=phase>{e(head)} · {done} pages checked, {q} waiting</p>
      <div class=bar><i id=bar style="width:{pct}%"></i></div>
      {f'<div class="flash err">{e(j.get("error"))}</div><a class=btn href="/site/{e(j["host"])}/settings">Check settings</a>' if j["status"] == "error" else ""}
      <div class=card><pre id=log>{e(chr(10).join(j["log"][-60:]))}</pre></div>
      <script>{{const id={json.dumps(j["id"])};const t=setInterval(async()=>{{try{{const r=await fetch("/api/job/"+id);const d=await r.json();
      document.getElementById("phase").textContent=d.phase;document.getElementById("bar").style.width=d.pct+"%";document.getElementById("log").textContent=d.log;
      if(d.status==="done"){{clearInterval(t);location.href=d.report}}if(d.status==="error"){{clearInterval(t);location.reload()}}}}catch(e){{}}}},1500)}}</script>'''
    return page("Scanning", body)


def job_json(j):
    prog = j["crawler"][0].progress if j["crawler"] else {}
    done, q = prog.get("crawled", 0), prog.get("queued", 0)
    pct = 5 if j["status"] == "queued" else (100 if j["status"] == "done" else min(95, int(100 * done / max(1, done + q)) if done else 8))
    phase = {"queued": "Waiting for the current scan to finish", "error": "Scan failed", "done": "Done"}.get(j["status"], prog.get("phase") or "Starting")
    return {"status": j["status"], "pct": pct, "phase": f"{phase} · {done} pages checked, {q} waiting", "log": "\n".join(j["log"][-60:]),
            "report": f"/site/{j['host']}/report"}


def _lines(v):
    return "\n".join(v or [])


def settings_html(host, flash=""):
    c = raw_cfg(host)
    b = c.get("business") or {}
    a = b.get("address") or {}
    sch = c.get("schedule") or {}
    gsc = c.get("search_console") or {}
    z = c.get("zoho_crm") or {}
    av = c.get("ai_visibility") or {}
    al = c.get("alerts") or {}
    dh = c.get("domain_health") or {}
    hours = "\n".join(f"{', '.join(h.get('days', []))}: {h.get('opens')}-{h.get('closes')}" for h in b.get("hours") or [])
    clean = lambda v: "" if isinstance(v, str) and v.startswith("e.g.") else v
    cl = lambda lst: [x for x in (lst or []) if not str(x).startswith("e.g.")]
    sel = lambda opts, cur: "".join(f"<option{' selected' if o == cur else ''}>{o}</option>" for o in opts)
    body = f'''{flash}<h1>Settings · {e(host)}</h1><p class=sub>These drive keyword research, rank tracking, local checks and the weekly scan. Start with Business and keywords; everything else is optional.</p>
{site_nav(host, "settings")}
<form method=post>
<div class=card id=business><h2>Business and keywords</h2><div class=two>
<div><label>Industry</label><input type=text name=industry value="{e(clean(c.get('industry')))}" placeholder="business consulting"></div>
<div><label>Main location</label><input type=text name=location value="{e(clean(c.get('location')))}" placeholder="Denver, CO (or nationwide)"></div>
<div><label>Services <small>one per line</small></label><textarea name=services>{e(_lines(cl(c.get('services'))))}</textarea></div>
<div><label>Keywords to track weekly <small>one per line, up to 50</small></label><textarea name=tracked_keywords>{e(_lines(cl(c.get('tracked_keywords'))))}</textarea></div>
<div><label>Competitor websites <small>one per line</small></label><textarea name=competitors>{e(_lines(cl(c.get('competitors'))))}</textarea></div>
<div><label>Extra seed keywords <small>optional</small></label><textarea name=seed_keywords>{e(_lines(c.get('seed_keywords')))}</textarea></div>
</div></div>
<div class=card><h2>Scan</h2><div class=two>
<div><label>Website address</label><input {URL_INPUT} name=site value="{e(c.get('site'))}" required></div>
<div><label>Max pages per scan</label><input type=number name=max_pages min=1 max=20000 value="{e(c.get('max_pages', 1000))}"></div>
<div><label><input type=checkbox name=weekly value=1 {'checked' if sch.get('weekly') else ''}> Scan automatically every week</label>
<select name=day aria-label="Day">{sel(WEEKDAYS, sch.get('day', 'Monday'))}</select></div>
<div><label>Hour (server time, 0-23)</label><input type=number name=hour min=0 max=23 value="{e(sch.get('hour', 7))}"></div>
<div><label><input type=checkbox name=ai value=1 {'checked' if c.get('ai') else ''}> Use Claude for fixes, ideas and trends</label><small>Needs the Anthropic key on Connections</small></div>
<div><label>Speed-test this many top pages</label><input type=number name=pagespeed_pages min=0 max=50 value="{e(c.get('pagespeed_pages', 5))}"></div>
<div><label>Run JavaScript like a browser</label><select name=render_js>{"".join(f'<option value={v}{" selected" if (c.get("render_js") or "auto") == v else ""}>{t}</option>' for v, t in (("auto", "Automatic (only for JavaScript-built sites)"), ("on", "Always"), ("off", "Never")))}</select>
<small>For sites built with React, Vue, Wix-style builders and similar. Needs the browser add-on (see README); slower.</small></div>
</div></div>
<div class=card id=local><h2>Local business details</h2><p class=hint>Used for the Local tab: NAP consistency, LocalBusiness schema, city pages.</p><div class=two>
<div><label>Business name</label><input type=text name=b_name value="{e(b.get('name'))}"></div>
<div><label>Main phone</label><input type=text name=b_phone value="{e(b.get('phone'))}"></div>
<div><label>Street</label><input type=text name=a_street value="{e(a.get('street'))}"></div>
<div><label>City</label><input type=text name=a_city value="{e(a.get('city'))}"></div>
<div><label>State / region</label><input type=text name=a_region value="{e(a.get('region'))}"></div>
<div><label>ZIP / postal code</label><input type=text name=a_postal value="{e(a.get('postal_code'))}"></div>
<div><label>Hours <small>one line each, like "Monday, Tuesday: 09:00-17:00"</small></label><textarea name=hours>{e(hours)}</textarea></div>
<div><label>Service areas <small>one per line</small></label><textarea name=service_areas>{e(_lines(cl(b.get('service_areas'))))}</textarea></div>
<div><label>Google Business Profile link</label><input {URL_INPUT} name=gbp_url value="{e(b.get('gbp_url'))}"></div>
<div><label>Other profiles <small>LinkedIn, Facebook, Yelp; one per line</small></label><textarea name=profiles>{e(_lines(b.get('profiles')))}</textarea></div>
<div><label>Schema type</label><input type=text name=schema_type value="{e(b.get('schema_type') or 'LocalBusiness')}" placeholder="ProfessionalService, Plumber, LegalService…"></div>
<div><label>Rank-tracking city <small>blank uses Main location</small></label><input type=text name=serp_location value="{e(clean(b.get('serp_location')))}" placeholder="Denver, CO"></div>
</div></div>
<div class=card><h2>Local rank heatmap</h2><p class=hint>Checks your Google Maps position from a grid of points around your business, the way customers nearby see it. Free with a Google Places key (Connections); DataForSEO is the paid alternative. Also on the <a href="/local?site={e(host)}">Local</a> page.</p><div class=two>
<div><label>Latitude</label><input type=text name=lat value="{e(b.get('lat'))}" placeholder="39.7392"><small>In Google Maps, right-click your business and click the numbers to copy them.</small></div>
<div><label>Longitude</label><input type=text name=lng value="{e(b.get('lng'))}" placeholder="-104.9903"></div>
<div><label>Grid keywords <small>one per line, up to 5</small></label><textarea name=grid_keywords>{e(_lines(b.get('grid_keywords')))}</textarea><small>Blank uses your first 3 tracked keywords.</small></div>
<div><label>Grid size</label><select name=grid_size>{sel(["3", "5", "7", "9"], str(b.get('grid_size') or 7))}</select>
<label>Miles between points</label><input type=number step=0.1 min=0.1 max=20 name=grid_miles value="{e(b.get('grid_miles') or 1)}"></div>
<div><label>Data source</label><select name=grid_engine>{"".join(f'<option value={v}{" selected" if (b.get("grid_engine") or "auto") == v else ""}>{t}</option>' for v, t in (("auto", "Automatic (Google if its key is set)"), ("google", "Google Places (free)"), ("dataforseo", "DataForSEO (paid)")))}</select></div>
<div><label>Google place ID <small>optional</small></label><input type=text name=place_id value="{e(b.get('place_id'))}" placeholder="ChIJ…"><small>Blank finds it from your name and address. Look it up at developers.google.com/maps/documentation/places/web-service/place-id if the heatmap can't find you.</small></div>
</div></div>
<div class=card><h2>AI answer tracking</h2><p class=hint>Each week, asks ChatGPT, Perplexity and Gemini these questions (with web search on) and records whether they name or cite you and your competitors. Google AI Overviews are checked for your tracked keywords. Needs DataForSEO, or uses Claude if only the Anthropic key is set.</p><div class=two>
<div><label>Questions buyers ask AI <small>one per line, up to 25</small></label><textarea name=ai_prompts>{e(_lines(cl(av.get('prompts'))))}</textarea><small>Blank builds 10 from your services and location.</small></div>
<div><label>AI engines</label>{"".join(f'<label style="font-weight:400"><input type=checkbox name=ai_engines value={k} {"checked" if k in (av.get("engines") or ["chat_gpt", "perplexity", "gemini"]) else ""}> {n}</label>' for k, n in (("chat_gpt", "ChatGPT"), ("perplexity", "Perplexity"), ("gemini", "Gemini")))}
<label style="font-weight:400"><input type=checkbox name=ai_overview value=1 {"checked" if av.get("ai_overview", True) else ""}> Google AI Overviews (adds $0.002 per tracked keyword)</label>
<label style="font-weight:400"><input type=checkbox name=ai_vis_off value=1 {"checked" if av.get("enabled") is False else ""}> Turn AI answer tracking off</label></div>
</div></div>
<div class=card><h2>Domain health</h2><p class=hint>Checks SPF, DKIM and DMARC email records, spam blacklists, and when the domain and SSL certificate expire.</p><div class=two>
<div><label>Email domain <small>blank uses the website's domain</small></label><input type=text name=dh_domain value="{e(dh.get('domain'))}" placeholder="yourcompany.com"></div>
<div><label>DKIM selectors <small>optional, one per line</small></label><textarea name=dkim_selectors>{e(_lines(dh.get('dkim_selectors')))}</textarea><small>Common ones (google, selector1, zmail…) are checked anyway. Find yours as s= in the DKIM-Signature header of an email you sent.</small></div>
<div><label><input type=checkbox name=dh_off value=1 {"checked" if dh.get("enabled") is False else ""}> Turn domain health checks off</label></div>
</div></div>
<div class=card><h2>Email alerts</h2><p class=hint>Sent after each scan when something gets worse. Set the email server on Connections. Each alert is sent once.</p><div class=two>
<div><label>Alert when a keyword drops at least this many places</label><input type=number min=1 max=50 name=rank_drop value="{e(al.get('rank_drop', 3))}"></div>
<div><label>Alert when AI visibility drops this many points</label><input type=number min=1 max=100 name=ai_drop value="{e(al.get('ai_drop', 15))}"></div>
</div><small>Always alerts on: new critical errors, falling out of the top 10, lost backlinks, blacklist listings, domain or SSL expiry, and the site not loading.</small></div>
<div class=card><h2>Search Console and Zoho</h2><div class=two>
<div><label>Search Console property</label><input type=text name=gsc_property value="{e(gsc.get('property'))}" placeholder="sc-domain:yoursite.com"><small>Add the service account's email as a user in Search Console.</small></div>
<div><label><input type=checkbox name=zoho value=1 {'checked' if z.get('sync') else ''}> Sync PR outlets to Zoho CRM</label><small>Module</small><input type=text name=zoho_module value="{e(z.get('module', 'Leads'))}"></div>
<div><label><input type=checkbox name=zoho_leads value=1 {'checked' if z.get('leads', True) else ''}> Send free-audit widget leads to Zoho CRM</label><small>Lead source</small><input type=text name=widget_source value="{e(z.get('widget_source', 'Free SEO audit'))}"></div>
</div></div>
<div class=row><button class=primary>Save settings</button><button name=then value=scan>Save and scan now</button></div>
</form>
<form method=post action="/site/{e(host)}/delete" onsubmit="return confirm('Remove {e(host)} and all its reports?')" style="margin-top:40px"><button>Remove this site</button></form>'''
    return page("Settings", body)


def parse_hours(text):
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*(.+?)\s*:\s*(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})", line)
        if m:
            days = [d.strip().capitalize() for d in re.split(r"[,/]", m.group(1)) if d.strip()]
            out.append({"days": days, "opens": m.group(2).zfill(5), "closes": m.group(3).zfill(5)})
    return out


def save_settings(host, f):
    c = raw_cfg(host)
    g = lambda k, d="": (f.get(k, [d])[0] or "").strip()
    ls = lambda k: [x.strip() for x in g(k).splitlines() if x.strip()]
    c["site"] = full_url(g("site")) or c.get("site")
    c["max_pages"] = int(g("max_pages") or 1000)
    c["schedule"] = {"weekly": g("weekly") == "1", "day": g("day", "Monday"), "hour": int(g("hour") or 7)}
    c["ai"] = g("ai") == "1"
    c["pagespeed_pages"] = int(g("pagespeed_pages") or 0)
    c["render_js"] = g("render_js") if g("render_js") in ("auto", "on", "off") else "auto"
    for k in ("industry", "location"):
        c[k] = g(k)
    for k in ("services", "tracked_keywords", "competitors", "seed_keywords"):
        c[k] = ls(k)
    b = c.get("business") or {}
    b.update(name=g("b_name"), phone=g("b_phone"), gbp_url=full_url(g("gbp_url")), schema_type=g("schema_type") or "LocalBusiness",
             serp_location=g("serp_location"), service_areas=ls("service_areas"), profiles=ls("profiles"), hours=parse_hours(g("hours")))
    b["address"] = {**(b.get("address") or {}), "street": g("a_street"), "city": g("a_city"), "region": g("a_region"), "postal_code": g("a_postal")}
    c["business"] = b
    c["search_console"] = {**(c.get("search_console") or {}), "property": g("gsc_property")}
    c["zoho_crm"] = {**(c.get("zoho_crm") or {}), "sync": g("zoho") == "1", "module": g("zoho_module") or "Leads",
                     "leads": g("zoho_leads") == "1", "widget_source": g("widget_source") or "Free SEO audit"}
    def num(k, cast=float):
        try:
            return cast(g(k))
        except ValueError:
            return None
    b.update(lat=num("lat"), lng=num("lng"), grid_keywords=ls("grid_keywords")[:5], grid_size=num("grid_size", int) or 7,
             grid_miles=num("grid_miles") or 1.0, grid_engine=g("grid_engine") or "auto", place_id=g("place_id"))
    c["ai_visibility"] = {**(c.get("ai_visibility") or {}), "prompts": ls("ai_prompts")[:25], "engines": f.get("ai_engines", []),
                          "ai_overview": g("ai_overview") == "1", "enabled": g("ai_vis_off") != "1"}
    c["domain_health"] = {**(c.get("domain_health") or {}), "enabled": g("dh_off") != "1",
                          "domain": re.sub(r"^https?://|/.*$", "", g("dh_domain").lower()), "dkim_selectors": ls("dkim_selectors")[:20]}
    c["alerts"] = {"rank_drop": num("rank_drop", int) or 3, "ai_drop": num("ai_drop", int) or 15}
    save_cfg(host, c)


def connections_html(flash=""):
    s = load_secrets()
    import seo_integrations
    apply_secrets()
    st = seo_integrations.integrations_status({"_dir": DATA, "search_console": {"property": "x", "credentials_file": "none"}})
    on, off = '<span class="pill good">Connected</span>', '<span class=pill>Not set</span>'
    rows = "".join(f'<tr><td><b>{e(x["name"])}</b><div class=hint>{e(x["what"])}</div></td><td>{e(x["cost"])}</td>'
                   f'<td>{on if x["connected"] else off}</td><td class=hint>{e(x["setup"])}</td></tr>' for x in st)
    fields = "".join(f'''<div id="{k}"><label for="{k}_in">{e(label)} {'<span class="pill good">saved</span>' if s.get(k) else ''}</label>
      {'<textarea' if k == "GSC_CREDENTIALS_JSON" else '<input type=text value="' + e(s.get(k, "")) + '"' if k in PLAIN_KEYS else '<input type=password'} id="{k}_in" name="{k}" autocomplete="off" placeholder="{'Saved. Leave blank to keep it.' if s.get(k) else 'Paste here'}">{'</textarea>' if k == "GSC_CREDENTIALS_JSON" else ''}
      <small>{e(hint)}</small>{f'<label style="font-weight:400"><input type=checkbox name="clear_{k}" value=1> Remove saved value</label>' if s.get(k) else ''}</div>''' for k, label, hint in KEYS)
    body = f'''{flash}<h1>Settings</h1>{settings_nav("/connections")}<p class=sub>Every connection is optional. Keys are stored only on this server, are never shown again, and never appear in reports. Search Console's property is set per site in its Settings.</p>
      <div class="card tw"><table><thead><tr><th>Service</th><th>Cost</th><th>Status</th><th>How to get it</th></tr></thead><tbody>{rows}</tbody></table></div>
      <form method=post class=card><h2>Keys</h2><div class=two>{fields}</div><div class=row><button class=primary>Save keys</button></div></form>'''
    return page("Connections", body, "/connections")


def save_connections(f):
    s = load_secrets()
    for k in KEY_NAMES:
        v = (f.get(k, [""])[0] or "").strip()
        if k in PLAIN_KEYS and k in f and not v:
            s.pop(k, None)
            os.environ.pop(k, None)
        elif f.get("clear_" + k, [""])[0] == "1":
            s.pop(k, None)
            os.environ.pop(k, None)
        elif v:
            if k == "GSC_CREDENTIALS_JSON":
                json.loads(v)  # validate
            s[k] = full_url(v) if k in ("APP_URL", "LEAD_WEBHOOK_URL") else v
    _write_json(SECRETS, s, private=True)
    apply_secrets()


# ---- CSV editors (link accounts, PR list)
def csv_path(host, kind):
    return os.path.join(site_dir(host), "link_accounts.csv" if kind == "accounts" else "pr_outlets.csv")


def csv_cols(kind):
    import seo_outreach
    return seo_outreach.ACCOUNT_COLS if kind == "accounts" else seo_outreach.PR_COLS


def seed_csv(host, kind):
    """Create the list if the first scan hasn't yet."""
    import seo_outreach
    cfg = get_cfg(host)
    if kind == "pr":
        seo_outreach.pr({**cfg, "zoho_crm": {"sync": False}}, log=lambda *_: None)
    else:
        class _C:  # minimal crawler stand-in
            site_host = host
        seo_outreach.accounts(cfg, _C(), None, log=lambda *_: None)


def csv_html(host, kind, flash=""):
    p = csv_path(host, kind)
    if not os.path.exists(p):
        seed_csv(host, kind)
    cols = csv_cols(kind)
    with open(p, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    rows += [{} for _ in range(3)]
    label = {"site": "Site", "url": "URL", "type": "Type", "status": "Status", "login_email": "Login email", "username": "Username",
             "password_in": "Password saved in", "date_submitted": "Date", "live_link_url": "Page with your link", "notes": "Notes",
             "outlet": "Outlet", "cost": "Cost", "link_value": "Link value", "contact": "Contact", "contact_email": "Contact email", "last_pitched": "Last pitched"}
    statuses = ["To do", "Submitted", "Pending review", "Live", "Rejected", "Skip"] if kind == "accounts" else ["To do", "Pitched", "Follow up", "Published", "No reply", "Skip"]

    def cell(i, ccol, v):
        n = f"r{i}_{ccol}"
        if ccol == "status":
            opts = "".join(f"<option{' selected' if o == (v or 'To do') else ''}>{o}</option>" for o in statuses + ([v] if v and v not in statuses else []))
            return f"<select name='{n}' aria-label='{e(label.get(ccol, ccol))}'>{opts}</select>"
        t = "date" if ccol in ("date_submitted", "last_pitched") and re.match(r"^\d{4}-\d{2}-\d{2}$|^$", v or "") else "email" if ccol in ("login_email", "contact_email") else "text"
        return f"<input type={t} name='{n}' value='{e(v)}' aria-label='{e(label.get(ccol, ccol))}'>"
    head = "".join(f"<th>{e(label.get(ccol, ccol))}</th>" for ccol in cols) + "<th>Delete</th>"
    body_rows = "".join("<tr>" + "".join(f"<td>{cell(i, ccol, r.get(ccol, ''))}</td>" for ccol in cols) +
                        f"<td><input type=checkbox name='del_{i}' value=1 aria-label='Delete row'></td></tr>" for i, r in enumerate(rows))
    title = "Link accounts" if kind == "accounts" else "PR outlets"
    intro = ("Every listing, directory and backlink site, with its login details. <b>Don't type passwords here</b>: keep them in a password manager (1Password, Bitwarden, Zoho Vault) and write the entry name under “Password saved in”. Paste the page where your link appears and every scan checks it's still there."
             if kind == "accounts" else "Free press-release sites, journalist-request services and local outlets. With Zoho CRM sync on (Settings), each outlet becomes a CRM record on the next scan.")
    body = f'''{flash}<h1>{title} · {e(host)}</h1><p class=sub>{intro}</p>{site_nav(host, kind)}
      <form method=post><input type=hidden name=n value="{len(rows)}"><div class="card tw"><table><thead><tr>{head}</tr></thead><tbody>{body_rows}</tbody></table></div>
      <div class=row><button class=primary>Save</button><span class=hint>Three blank rows at the bottom add new entries. Save to get more.</span></div></form>'''
    return page(title, body)


def save_csv(host, kind, f):
    cols = csv_cols(kind)
    n = int(f.get("n", ["0"])[0])
    out = []
    for i in range(n):
        if f.get(f"del_{i}", [""])[0] == "1":
            continue
        r = {c: (f.get(f"r{i}_{c}", [""])[0] or "").strip() for c in cols}
        for c in cols:
            if c in ("url", "live_link_url", "submit_url", "website") and r[c]:
                r[c] = full_url(r[c])
        key = r.get("site") or r.get("outlet") or r.get("url")
        if key:
            out.append(r)
    p = csv_path(host, kind)
    tmp = p + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(out)
    os.replace(tmp, p)


APPBAR = '''<nav class="bb-nav"><a href="/">All sites</a><a href="/site/__H__/competitors">Competitors</a><a href="/site/__H__/content">Content briefs</a><a href="/local?site=__H__">Local</a>
<a href="/site/__H__/settings">Settings</a><a href="/site/__H__/accounts">Link accounts</a><a href="/site/__H__/pr">PR list</a>
<form method=post action="/site/__H__/scan"><button class="bb-scan">Scan again</button></form></nav>'''
CLIENT_APPBAR = '''<nav class="bb-nav"><a href="/">Your sites</a><a href="/logout">Sign out</a></nav>'''


# ------------------------------------------------------------------------------------------------
# HTTP
# ------------------------------------------------------------------------------------------------
class H(BaseHTTPRequestHandler):
    server_version = "SEOAudit/1.0"

    def log_message(self, *a):
        pass

    def send(self, body, ctype="text/html; charset=utf-8", code=200, headers=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        headers = headers or {}
        if "X-Frame-Options" not in headers:
            self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def redirect(self, to, headers=None):
        self.send("", code=303, headers={"Location": to, **(headers or {})})

    def user(self):
        """{"role": "owner"} for you, {"role": "client", ...} for a client login, None if not signed in."""
        ck = self.headers.get("Cookie", "")
        m = re.search(r"(?:^|;\s*)seo_auth=([\w.@-]+)", ck)
        val = m.group(1) if m else ""
        if not os.environ.get("APP_PASSWORD"):
            return {"role": "owner"}
        if val and hmac.compare_digest(val.encode(), _token().encode()):
            return {"role": "owner"}
        c = clients.from_cookie(DATA, _app_secret(), val) if val.startswith("c.") else None
        return {"role": "client", **c} if c else None

    def authed(self):
        u = self.user()
        return bool(u and u["role"] == "owner")

    def client_get(self, path, u):
        """Everything a client can open: their sites list, their sites' reports and report files, sign out."""
        if path == "/logout":
            return self.redirect("/login", {"Set-Cookie": "seo_auth=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"})
        if path == "/":
            return self.send(client_home_html(u))
        allowed = set(u.get("sites", []))
        m = re.match(r"^/site/([\w.-]+)/report$", path)
        if m and m.group(1) in allowed:
            fp = os.path.join(report_host_dir(m.group(1)), "latest.html")
            if os.path.exists(fp):
                return self.send(open(fp, encoding="utf-8").read().replace("<!--APPNAV-->", CLIENT_APPBAR, 1))
        m = re.match(r"^/reports/([\w.-]+)/([\w.-]+\.(?:html|csv))$", path)
        if m and m.group(1) in allowed:
            fp = os.path.join(report_host_dir(m.group(1)), m.group(2))
            if os.path.isfile(fp):
                return self.send(open(fp, "rb").read(), "text/csv" if fp.endswith(".csv") else "text/html; charset=utf-8")
        return self.send(page("Not available", "<h1>Not available</h1><p>This page isn't part of your account.</p><a href='/'>Your sites</a>", client=u), code=404)

    def form(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n > 5_000_000:
            raise ValueError("too large")
        return urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"), keep_blank_values=True)

    def same_origin(self):
        o = self.headers.get("Origin") or self.headers.get("Referer") or ""
        return not o or urllib.parse.urlsplit(o).netloc == self.headers.get("Host")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/healthz":
            return self.send("ok", "text/plain")
        if path == "/widget.js":
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            site = re.sub(r"[^\w.-]", "", (q.get("site") or [""])[0])
            return self.send(seo_leads.WIDGET_JS.replace("__SITE__", site), "application/javascript; charset=utf-8",
                             headers={"Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*"})
        m = re.match(r"^/p/([\w-]+)$", path)
        if m:  # public draft-site link from an intro email (no sign-in; only pages with a share token)
            r = local_app.public_page(m.group(1))
            if r:
                return self.send(r[0], "text/html; charset=utf-8", headers={**r[1], "X-Robots-Tag": "noindex"})
            return self.send("Not found", "text/plain", 404)
        if path == "/login":
            return self.send(login_html())
        u = self.user()
        if not u:
            return self.redirect("/login")
        if u["role"] == "client":
            return self.client_get(path, u)
        if path == "/logout":
            return self.redirect("/login", {"Set-Cookie": "seo_auth=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax"})
        if path == "/":
            return self.send(home_html())
        if path == "/connections":
            return self.send(connections_html())
        if path == "/clients":
            return self.send(clients_html())
        if path in ("/leads", "/leads/capture"):
            return leads_app.get(self, path, urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
        if path.startswith(("/local", "/api/local-job/", "/leads/finder")):
            if local_app.get(self, path, urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)) is not False:
                return
        if path == "/leads.csv":
            fp = os.path.join(DATA, "leads.csv")
            return self.send(open(fp, "rb").read() if os.path.exists(fp) else b"", "text/csv",
                             headers={"Content-Disposition": "attachment; filename=leads.csv"})
        m = re.match(r"^/(job|api/job)/([0-9a-f]+)$", path)
        if m:
            j = JOBS.get(m.group(2))
            if not j:
                return self.redirect("/")
            return self.send(json.dumps(job_json(j)), "application/json") if m.group(1) == "api/job" else self.send(job_html(j))
        m = re.match(r"^/site/([\w.-]+)/((?:competitors|content)(?:/[\w/]*)?)$", path)
        if m and get_cfg(m.group(1)):
            if research_app.get(self, m.group(1), m.group(2), urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)) is not False:
                return
        m = re.match(r"^/site/([\w.-]+)/(report|settings|accounts|pr)$", path)
        if m and get_cfg(m.group(1)):
            host, what = m.groups()
            if what == "report":
                fp = os.path.join(report_host_dir(host), "latest.html")
                if not os.path.exists(fp):
                    return self.redirect("/")
                doc = open(fp, encoding="utf-8").read()
                doc = doc.replace("<!--APPNAV-->", APPBAR.replace("__H__", e(host)), 1)
                return self.send(doc)
            if what == "settings":
                return self.send(settings_html(host))
            return self.send(csv_html(host, what))
        m = re.match(r"^/reports/([\w.-]+)/([\w.-]+\.(?:html|csv|json))$", path)
        if m:
            fp = os.path.join(report_host_dir(m.group(1)), m.group(2))
            if os.path.isfile(fp):
                ct = "text/csv" if fp.endswith(".csv") else "application/json" if fp.endswith(".json") else "text/html; charset=utf-8"
                return self.send(open(fp, "rb").read(), ct)
        self.send(page("Not found", "<h1>Not found</h1><a href='/'>Back to sites</a>"), code=404)

    CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "86400"}

    def do_OPTIONS(self):
        if urllib.parse.urlsplit(self.path).path == "/api/free-audit":
            return self.send("", "text/plain", 204, self.CORS)
        self.send("", "text/plain", 405)

    def client_ip(self):
        fwd = self.headers.get("Fly-Client-IP") or (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return fwd or self.client_address[0]

    def free_audit(self):
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
            body = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.send(json.dumps({"ok": False, "error": "Bad request"}), "application/json", 400, self.CORS)
        if not seo_leads.rate_ok(self.client_ip()):
            return self.send(json.dumps({"ok": False, "error": "Too many requests. Please try again in an hour."}), "application/json", 429, self.CORS)
        apply_secrets()
        site = re.sub(r"[^\w.-]", "", str(body.get("site") or ""))
        cfg = get_cfg(site) if site else None
        leads_url = (os.environ.get("APP_URL", "").rstrip("/") + "/leads") if os.environ.get("APP_URL") else ""
        out, code = seo_leads.handle(DATA, cfg or {}, site if cfg else "", {k: str(v) for k, v in body.items()}, leads_url)
        return self.send(json.dumps(out), "application/json", code, self.CORS)

    HOOK_HITS = deque()

    def lead_hook(self):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        tok = (q.get("token") or [""])[0] or self.headers.get("X-Webhook-Token", "")
        real = load_secrets().get("WEBHOOK_TOKEN", "")
        if not real or not hmac.compare_digest(tok.encode(), real.encode()):
            time.sleep(0.5)
            return self.send(json.dumps({"ok": False, "error": "Unknown webhook address."}), "application/json", 403)
        now = time.time()
        while self.HOOK_HITS and now - self.HOOK_HITS[0] > 3600:
            self.HOOK_HITS.popleft()
        if len(self.HOOK_HITS) >= 300:
            return self.send(json.dumps({"ok": False, "error": "Too many submissions this hour."}), "application/json", 429)
        self.HOOK_HITS.append(now)
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(min(n, 1_000_000))
        ctype = (self.headers.get("Content-Type") or "").lower()
        try:
            if "json" in ctype or raw[:1] in (b"{", b"["):
                payload = json.loads(raw or b"{}")
            elif "multipart/form-data" in ctype:
                import email
                import email.policy
                msg = email.message_from_bytes(b"MIME-Version: 1.0\r\nContent-Type: " + self.headers.get("Content-Type", "").encode() + b"\r\n\r\n" + raw,
                                               policy=email.policy.HTTP)
                payload = {p.get_param("name", header="content-disposition"): p.get_content() if p.get_content_maintype() == "text" else ""
                           for p in msg.iter_parts() if not p.get_filename()}
            else:
                payload = {k: v[0] if len(v) == 1 else v for k, v in urllib.parse.parse_qs(raw.decode("utf-8", "replace")).items()}
        except Exception:
            return self.send(json.dumps({"ok": False, "error": "Couldn't read the submission. Send JSON or form data."}), "application/json", 400)
        mapping = {k[4:]: v[0] for k, v in q.items() if k.startswith("map_")}
        source = re.sub(r"[^\w .-]", "", (q.get("source") or ["webhook"])[0])[:40] or "webhook"
        site = re.sub(r"[^\w.-]", "", (q.get("site") or [""])[0])
        apply_secrets()
        leads_url = (os.environ.get("APP_URL", "").rstrip("/") + "/leads") if os.environ.get("APP_URL") else ""
        out, code = seo_leads.webhook(DATA, get_cfg, payload, source.replace("-", " ").title(), site, mapping, leads_url)
        return self.send(json.dumps(out), "application/json", code)

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/free-audit":
            return self.free_audit()
        if path == "/hooks/lead":
            return self.lead_hook()
        if path == "/login":
            f = self.form()
            pw = os.environ.get("APP_PASSWORD", "")
            given, user = f.get("password", [""])[0], (f.get("username", [""])[0] or "").strip().lower()
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            if pw and user in ("", "admin", "owner") and hmac.compare_digest(given.encode(), pw.encode()):
                return self.redirect("/", {"Set-Cookie": f"seo_auth={_token()}; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax{secure}"})
            if pw and user and user not in ("admin", "owner") and clients.check_password(DATA, user, given):
                clients.touch(DATA, user)
                return self.redirect("/", {"Set-Cookie": f"seo_auth={clients.make_cookie(DATA, _app_secret(), user)}; Max-Age={clients.COOKIE_DAYS * 86400}; Path=/; HttpOnly; SameSite=Lax{secure}"})
            time.sleep(1)
            return self.send(login_html("Wrong username or password." if clients.load(DATA) else "Wrong password."), code=401)
        if not self.authed():
            return self.redirect("/login") if not self.user() else self.send("Not allowed", "text/plain", 403)
        if not self.same_origin():
            return self.send("Bad origin", "text/plain", 403)
        try:
            f = self.form()
            if path == "/scan":
                url = f.get("url", [""])[0].strip()
                if not re.match(r"^(https?://)?([\w-]+\.)+[a-z]{2,}|^(https?://)?localhost(:\d+)?(/|$)", url, re.I):
                    return self.send(home_html('<div class="flash err">Enter a website address like https://www.yoursite.com</div>'))
                host = new_site(url)
                return self.redirect(f"/job/{enqueue(host)}")
            if path.startswith(("/local/", "/leads/finder")):
                if local_app.post(self, path, f) is not False:
                    return
            if path == "/leads/rotate":
                webhook_token(rotate=True)
                return self.redirect("/leads/capture")
            if path.startswith("/leads/"):
                if leads_app.post(self, path, f) is not False:
                    return
            if path in ("/clients", "/clients/delete"):
                g = lambda k: (f.get(k, [""])[0] or "").strip()
                if path == "/clients/delete":
                    clients.delete(DATA, g("username"))
                    return self.send(clients_html('<div class=flash>Client login removed.</div>'))
                exists = g("username").lower() in clients.load(DATA)
                try:
                    pw = clients.upsert(DATA, g("username"), g("name"), [h for h in f.get("sites", []) if h in list_sites()],
                                        password=(g("password") if not exists else ("" if g("reset") == "1" else None)))
                except ValueError as ex:
                    return self.send(clients_html(f'<div class="flash err">{e(ex)}</div>'))
                return self.send(clients_html('<div class=flash>Saved.</div>', (g("username").lower(), pw) if pw else None))
            if path == "/connections":
                try:
                    save_connections(f)
                except json.JSONDecodeError:
                    return self.send(connections_html('<div class="flash err">The Search Console key must be the whole JSON file. Nothing was saved.</div>'))
                return self.send(connections_html('<div class=flash>Saved.</div>'))
            m = re.match(r"^/site/([\w.-]+)/((?:competitors|content)(?:/[\w/]*)?)$", path)
            if m and get_cfg(m.group(1)):
                if research_app.post(self, m.group(1), m.group(2), f) is not False:
                    return
            m = re.match(r"^/site/([\w.-]+)/(scan|settings|accounts|pr|delete)$", path)
            if m and get_cfg(m.group(1)):
                host, what = m.groups()
                if what == "scan":
                    return self.redirect(f"/job/{enqueue(host)}")
                if what == "settings":
                    save_settings(host, f)
                    if f.get("then", [""])[0] == "scan":
                        return self.redirect(f"/job/{enqueue(host)}")
                    return self.send(settings_html(host, '<div class=flash>Saved. The next scan uses these settings.</div>'))
                if what in ("accounts", "pr"):
                    save_csv(host, what, f)
                    return self.send(csv_html(host, what, '<div class=flash>Saved.</div>'))
                if what == "delete":
                    import shutil
                    shutil.rmtree(site_dir(host), ignore_errors=True)
                    shutil.rmtree(report_host_dir(host), ignore_errors=True)
                    return self.redirect("/")
        except Exception as ex:
            traceback.print_exc()
            return self.send(page("Error", f"<h1>Something went wrong</h1><div class='flash err'>{e(ex)}</div><a href='/'>Back</a>"), code=500)
        self.send(page("Not found", "<h1>Not found</h1>"), code=404)


def main():
    ap = argparse.ArgumentParser(description=f"{brand.NAME} web app")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost") and not os.environ.get("APP_PASSWORD"):
        sys.exit("Set APP_PASSWORD before running the app on a public address.")
    apply_secrets()
    local_app.init(sys.modules[__name__])
    leads_app.init(sys.modules[__name__])
    research_app.init(sys.modules[__name__], local_app)
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), H)
    print(f"{brand.NAME} running on http://{a.host}:{a.port}  · data in {DATA}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
