"""
Free-audit lead widget: a form you paste onto your website. A visitor enters their site and contact details, gets an
instant one-page score with the top problems, and you get the lead (leads.csv, optional Zoho CRM lead and email).
"""

from __future__ import annotations

import csv
import datetime as dt
import ipaddress
import os
import socket
import threading
import time
import urllib.parse

import seo_audit

LEAD_COLS = ["id", "date", "source", "tags", "status", "source_site", "name", "first_name", "last_name", "email", "phone", "company",
             "website", "address", "score", "seo", "aio", "top_issues", "message", "notes", "page_url", "crm", "crm_id", "webhook"]
STATUSES = ["New", "Contacted", "Talking", "Ready for CRM", "In CRM", "Not interested"]
FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "msn.com", "aol.com", "icloud.com", "me.com",
             "mac.com", "proton.me", "protonmail.com", "gmx.com", "mail.com", "zoho.com", "zohomail.com", "yandex.com", "comcast.net", "att.net",
             "verizon.net", "sbcglobal.net", "optonline.net", "cox.net", "charter.net"}
_RATE, _RLOCK = {}, threading.Lock()
_FLOCK = threading.Lock()  # leads.csv is rewritten in place when a lead is edited


def rate_ok(ip, per_ip=5, total=60, window=3600):
    now = time.time()
    with _RLOCK:
        for k in list(_RATE):
            _RATE[k] = [t for t in _RATE[k] if now - t < window]
            if not _RATE[k]:
                _RATE.pop(k)
        if len(_RATE.get(ip, [])) >= per_ip or sum(len(v) for v in _RATE.values()) >= total:
            return False
        _RATE.setdefault(ip, []).append(now)
        return True


def public_url(url):
    """Only public websites: blocks localhost and private networks so the form can't be used to probe the server's network."""
    u = url.strip()
    if "//" not in u:
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    if p.scheme not in ("http", "https") or not p.hostname or "." not in p.hostname:
        return None
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except OSError:
        return None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return None
    return u


def quick_audit(url, timeout=60):
    box = {}

    def run():
        try:
            cr = seo_audit.Crawler(url, max_pages=1, workers=1, log=lambda *a: None)
            cr.crawl()
            if not any(p.get("is_html") for p in cr.pages.values()):
                raise RuntimeError("We couldn't load that page.")
            results, site_issues, _fixes, brand = seo_audit.analyse(cr)
            scores = seo_audit.score_site(results, site_issues)
            order = {"critical": 0, "warning": 1, "notice": 2}
            issues = sorted({i["id"]: i for r in results for i in r["issues"]}.values(), key=lambda i: order[i["sev"]])
            issues += sorted(site_issues, key=lambda i: order[i["sev"]])
            seen, top = set(), []
            for i in sorted(issues, key=lambda i: order[i["sev"]]):
                if i["id"] not in seen:
                    seen.add(i["id"])
                    top.append({"title": i["title"], "sev": i["sev"], "why": seo_audit.ISSUES.get(i["id"], [""] * 5)[4]})
            box["out"] = {"score": scores["overall"], "seo": scores["seo"], "aio": scores["aio"], "grade": seo_audit.grade(scores["overall"]),
                          "issues": top[:6], "issue_count": len(seen)}
        except Exception as e:
            box["err"] = str(e)[:200]
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if "out" in box:
        return box["out"], None
    return None, box.get("err") or "The scan took too long."


def _path(data_dir):
    return os.path.join(data_dir, "leads.csv")


def _safe(v):
    """Stop spreadsheet formula injection from form input."""
    return "'" + v if isinstance(v, str) and v and v[0] in "=+-@\t\r" else v


def _new_id():
    import secrets
    return secrets.token_hex(5)


def split_name(name):
    parts = (name or "").split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return "", parts[0]
    return " ".join(parts[:-1]), parts[-1]


def _read(data_dir):
    p = _path(data_dir)
    if not os.path.exists(p):
        return []
    with open(p, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows


def _write(data_dir, rows):
    p = _path(data_dir)
    tmp = p + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as g:
        w = csv.DictWriter(g, fieldnames=LEAD_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows({k: _safe(r.get(k, "")) for k in LEAD_COLS} for r in rows)
    os.replace(tmp, p)


def _upgrade(rows):
    """Older files: give every lead an id, a status and split names."""
    changed = False
    for r in rows:
        if not r.get("id"):
            r["id"] = _new_id()
            changed = True
        if not r.get("status"):
            r["status"] = "In CRM" if (r.get("crm") or "").startswith("Zoho: SUCCESS") else "New"
            changed = True
        if r.get("name") and not (r.get("first_name") or r.get("last_name")):
            r["first_name"], r["last_name"] = split_name(r["name"])
            changed = True
        if not r.get("tags"):
            r["tags"] = "No website" if r.get("source") == "No-website finder" else "Website form" if r.get("source") in ("Website form", "", None) else r.get("source", "")
            changed = True
    return changed


def save_lead(data_dir, row):
    """Adds a lead and returns it (with its new id)."""
    row = {**row}
    row.setdefault("id", _new_id())
    row.setdefault("status", "New")
    if row.get("name") and not (row.get("first_name") or row.get("last_name")):
        row["first_name"], row["last_name"] = split_name(row["name"])
    with _FLOCK:
        rows = _read(data_dir)
        _upgrade(rows)
        rows.append(row)
        _write(data_dir, rows)
    return row


def load_leads(data_dir):
    """Newest first."""
    with _FLOCK:
        rows = _read(data_dir)
        if rows and (_upgrade(rows) or list(rows[0].keys()) != LEAD_COLS):
            _write(data_dir, rows)
    return rows[::-1]


def get_lead(data_dir, lead_id):
    return next((r for r in load_leads(data_dir) if r.get("id") == lead_id), None)


def update_lead(data_dir, lead_id, changes):
    with _FLOCK:
        rows = _read(data_dir)
        _upgrade(rows)
        hit = None
        for r in rows:
            if r.get("id") == lead_id:
                r.update({k: ("" if v is None else str(v)) for k, v in changes.items() if k in LEAD_COLS and k != "id"})
                if "first_name" in changes or "last_name" in changes:
                    r["name"] = " ".join(x for x in (r.get("first_name"), r.get("last_name")) if x)
                hit = r
        if hit:
            _write(data_dir, rows)
    return hit


def delete_lead(data_dir, lead_id):
    with _FLOCK:
        rows = _read(data_dir)
        keep = [r for r in rows if r.get("id") != lead_id]
        if len(keep) != len(rows):
            _write(data_dir, keep)


def add_note(data_dir, lead_id, text):
    r = get_lead(data_dir, lead_id)
    if r:
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        update_lead(data_dir, lead_id, {"notes": ((r.get("notes") or "") + f"\n[{stamp}] {text}").strip()})


def crm_record(lead, lead_source):
    """The Zoho CRM Leads record. Zoho requires Last_Name."""
    first, last = (lead.get("first_name") or "").strip(), (lead.get("last_name") or "").strip()
    if not last and not first:
        first, last = split_name(lead.get("name"))
    rec = {"First_Name": first, "Last_Name": last, "Email": lead.get("email"), "Phone": lead.get("phone"),
           "Website": lead.get("website"), "Company": lead.get("company") or urllib.parse.urlsplit(lead.get("website") or "").netloc or None,
           "Street": lead.get("address"), "Lead_Source": lead_source,
           "Description": "\n".join(x for x in [
               f"Free audit score {lead['score']}/100. Top issues: {lead.get('top_issues')}" if lead.get("score") else "",
               f"Tags: {lead.get('tags')}" if lead.get("tags") else "",
               f"Draft website: {lead.get('page_url')}" if lead.get("page_url") else "",
               lead.get("message") or "", lead.get("notes") or ""] if x)}
    return {k: v for k, v in rec.items() if v}


def push_to_crm(lead, lead_source="", module="Leads"):
    """Manual 'Add to CRM' from the Leads page. Raises with a readable message. Returns the Zoho record id."""
    import seo_outreach
    rec = crm_record(lead, lead_source or lead.get("source") or "Website")
    if not rec.get("Last_Name"):
        raise ValueError("Zoho CRM needs a last name. Add it first.")
    if not os.environ.get("ZOHO_REFRESH_TOKEN"):
        raise ValueError("Connect Zoho CRM on Connections first.")
    tok, err = seo_outreach._zoho_token()
    if not tok:
        raise RuntimeError(err)
    res = seo_outreach._zreq(tok, "POST", module, {"data": [rec]})
    d = (res.get("data") or [{}])[0]
    if d.get("code") not in ("SUCCESS", None):
        raise RuntimeError(d.get("message") or d.get("code") or "Zoho didn't accept the lead")
    return (d.get("details") or {}).get("id", "") or "added"


def webhook_payload(lead):
    keep = ("id", "date", "source", "tags", "status", "first_name", "last_name", "name", "email", "phone", "company", "website", "address",
            "score", "top_issues", "message", "notes", "page_url")
    return {k: lead.get(k, "") for k in keep}


def send_webhook(lead, url=None, timeout=20):
    """Outgoing webhook (Zoho Flow 'Webhook' trigger, Zapier, Make…). Returns the HTTP status. Raises on failure."""
    import json as _json
    import urllib.request
    url = url or os.environ.get("LEAD_WEBHOOK_URL", "")
    if not url.startswith("https://"):
        raise ValueError("Add an https webhook address on Connections first.")
    req = urllib.request.Request(url, data=_json.dumps(webhook_payload(lead)).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "seotool-leads/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status


def auto_webhook(data_dir, lead):
    """When turned on (Connections), every new lead also goes to the outgoing webhook."""
    if os.environ.get("LEAD_WEBHOOK_AUTO") == "1" and os.environ.get("LEAD_WEBHOOK_URL", "").startswith("https://"):
        try:
            code = send_webhook(lead)
            update_lead(data_dir, lead["id"], {"webhook": f"Sent automatically ({code})"})
        except Exception as ex:
            update_lead(data_dir, lead["id"], {"webhook": f"Automatic send failed: {str(ex)[:120]}"})


def to_crm(cfg, lead, log=print):
    """Automatic CRM push for widget and webhook leads, when turned on in a site's Settings."""
    z = cfg.get("zoho_crm") or {}
    if not z.get("leads", True) or not os.environ.get("ZOHO_REFRESH_TOKEN"):
        return ""
    named = {**lead, "last_name": lead.get("last_name") or split_name(lead.get("name"))[1] or "Website visitor"}
    try:
        cid = push_to_crm(named, z.get("widget_source", "Free SEO audit"), z.get("widget_module", "Leads"))
        lead["crm_id"] = cid
        return "Zoho: SUCCESS"
    except Exception as e:
        log(f"  Zoho lead failed: {e}")
        return "Zoho: failed"


# ---- field mapping for outside forms (Zoho Forms, Zoho Flow, SalesIQ, Google Forms, anything that can POST)
ALIASES = {
    "email": ("email", "emailaddress", "email1", "workemail", "businessemail", "visitoremail", "youremail", "contactemail", "mail"),
    "name": ("name", "fullname", "yourname", "contactname", "visitorname", "customername", "clientname"),
    "first": ("firstname", "first", "fname", "givenname", "namefirst"),
    "last": ("lastname", "last", "lname", "surname", "familyname", "namelast"),
    "phone": ("phone", "phonenumber", "mobile", "mobilephone", "cell", "telephone", "tel", "contactnumber", "visitorphone", "yourphone"),
    "website": ("website", "websiteurl", "url", "site", "siteurl", "companywebsite", "yourwebsite", "web", "domain", "homepage", "businesswebsite"),
    "company": ("company", "companyname", "business", "businessname", "organization", "organisation", "account", "accountname"),
    "message": ("message", "comments", "comment", "notes", "note", "question", "description", "details", "howcanwehelp", "inquiry", "enquiry"),
    "site": ("site_key", "sitekey", "audit_site", "auditsite", "source_site", "sourcesite"),
}


def _flat(obj, out, prefix=""):
    """Flattens nested form data. Keys become lower-case letters and digits only, both with and without the parent prefix."""
    import re as _re
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = _re.sub(r"[^a-z0-9]", "", str(k).lower())
            if isinstance(v, (dict, list)):
                _flat(v, out, key)
            elif v not in (None, ""):
                out.setdefault(key, str(v))
                if prefix:
                    out.setdefault(prefix + key, str(v))
    elif isinstance(obj, list):
        if all(not isinstance(x, (dict, list)) for x in obj):
            if prefix and obj:
                out.setdefault(prefix, ", ".join(str(x) for x in obj if x not in (None, "")))
        else:
            for x in obj:
                _flat(x, out, prefix)
    return out


def normalize(payload, mapping=None):
    """Pull name, email, phone, website, company and message out of any form's fields.
    mapping (optional) maps our field to the form's field name, e.g. {"website": "Company URL"}."""
    import re as _re
    flat = _flat(payload if isinstance(payload, (dict, list)) else {}, {})
    key = lambda k: _re.sub(r"[^a-z0-9]", "", k.lower())
    pick = lambda field: next((flat[a] for a in ALIASES[field] if flat.get(a)), "")
    out = {f: pick(f) for f in ("email", "name", "phone", "website", "company", "message", "site")}
    fuzzy = {"email": ("email",), "phone": ("phone", "mobile"), "website": ("website", "url", "domain"), "company": ("company", "business"),
             "name": ("fullname", "yourname", "name"), "message": ("message", "comment", "help")}
    for f, words in fuzzy.items():  # "What is your full name?" -> whatisyourfullname
        if not out[f]:
            for k, v in flat.items():
                if any(w in k for w in words) and not (f == "name" and any(x in k for x in ("company", "business", "first", "last", "user"))):
                    out[f] = v
                    break
    for f, src in (mapping or {}).items():
        if f in out and flat.get(key(src)):
            out[f] = flat[key(src)]
    if not out["email"]:  # any value that looks like an email
        out["email"] = next((v for v in flat.values() if _re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v.strip(), _re.I)), "")
    if not out["name"]:
        out["name"] = " ".join(x for x in (pick("first"), pick("last")) if x)
    if not out["website"]:  # a URL-looking value, else the business email's domain
        out["website"] = next((v for v in flat.values() if _re.match(r"^(https?://|www\.)[^\s]+$", v.strip(), _re.I)), "")
        dom = out["email"].split("@")[-1].lower().strip() if "@" in out["email"] else ""
        if not out["website"] and dom and dom not in FREE_MAIL:
            out["website"] = dom
    return {k: v.strip()[:2000 if k == "message" else 200] for k, v in out.items()}


def process_lead(data_dir, cfg, source_site, f, report_url="", source="Website form", need_website=True):
    """Shared by the widget and the webhook: audit the site (if any), save the lead, add it to Zoho CRM, email you."""
    name, email, phone = f.get("name", "")[:120], f.get("email", "")[:200], f.get("phone", "")[:40]
    if "@" not in email or "." not in email.split("@")[-1]:
        return {"ok": False, "error": "Please enter a valid email."}, 400
    url = public_url(f.get("website") or "") if f.get("website") else None
    if need_website and not url:
        return {"ok": False, "error": "Please enter a public website address, like yourcompany.com"}, 400
    out, err = quick_audit(url) if url else (None, "couldn't reach that website" if f.get("website") else "no website given")
    lead = {"date": dt.datetime.now().isoformat(timespec="minutes"), "source": source, "source_site": source_site, "name": name, "email": email,
            "phone": phone, "company": f.get("company", ""), "website": url or f.get("website", ""), "message": f.get("message", ""),
            "score": out["score"] if out else "", "seo": out["seo"] if out else "", "aio": out["aio"] if out else "",
            "top_issues": "; ".join(i["title"] for i in (out or {}).get("issues", [])[:4]) or (err or "")}
    lead["tags"] = "Website form" if source == "Website form" else source
    lead["crm"] = to_crm(cfg or {}, lead)
    if lead.get("crm_id"):
        lead["status"] = "In CRM"
    lead = save_lead(data_dir, lead)
    auto_webhook(data_dir, lead)
    try:
        import seo_alerts
        seo_alerts.send_email(f"New lead ({source}): {name or email}",
                              f"Name: {name}\nEmail: {email}\nPhone: {phone}\nCompany: {lead['company']}\nWebsite: {lead['website']}\n"
                              f"Score: {lead['score']}\nTop issues: {lead['top_issues']}\nMessage: {lead['message']}\n\n"
                              f"{('All leads: ' + report_url) if report_url else ''}")
    except Exception:
        pass
    return {"ok": True, "out": out, "err": err, "lead": lead}, 200


def handle(data_dir, cfg, source_site, body, report_url=""):
    if body.get("company_fax"):  # honeypot field: bots fill it
        return {"ok": False, "error": "Please try again."}, 400
    f = {k: (body.get(k) or "").strip() for k in ("name", "email", "phone", "website")}
    res, code = process_lead(data_dir, cfg, source_site, f, report_url)
    if not res.get("ok"):
        return res, code
    out, err = res["out"], res["err"]
    if not out:
        return {"ok": True, "score": None, "message": f"Thanks! We couldn't scan that page automatically ({err}). We'll review it and email you."}, 200
    return {"ok": True, **out, "message": "Thanks! Your full report is on its way. We'll be in touch shortly."}, 200


def webhook(data_dir, get_cfg, payload, source, site_hint, mapping=None, report_url=""):
    """Incoming webhook: answers at once and runs the audit in the background so form tools don't time out."""
    f = normalize(payload, mapping)
    if "@" not in f["email"]:
        return {"ok": False, "error": "No email address found in the submission.", "fields_seen": sorted(_flat(payload, {}))[:40]}, 422
    site = (site_hint or f.get("site") or "").strip()
    cfg = get_cfg(site) if site else None

    def run():
        try:
            process_lead(data_dir, cfg or {}, site if cfg else "", f, report_url, source=source, need_website=False)
        except Exception as e:
            print("webhook lead failed:", e)
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "received": {k: v for k, v in f.items() if k in ("name", "email", "website")},
            "audit": bool(f.get("website"))}, 202


GOOGLE_APPS_SCRIPT = """// Google Forms -> free audit + lead. In your form: More (three dots) > Apps Script, paste this, set HOOK_URL, Save.
// Then Triggers (clock icon) > Add trigger > onFormSubmit, event source "From form", event type "On form submit".
const HOOK_URL = "__HOOK_URL__";
function onFormSubmit(e) {
  const data = {};
  e.response.getItemResponses().forEach(r => data[r.getItem().getTitle()] = r.getResponse());
  const email = e.response.getRespondentEmail();
  if (email) data["email"] = email;
  UrlFetchApp.fetch(HOOK_URL + "&source=google-forms", {method: "post", contentType: "application/json", payload: JSON.stringify(data), muteHttpExceptions: true});
}"""


WIDGET_JS = r"""(function(){
var S=document.currentScript,API=(S&&S.src?new URL(S.src).origin:'')+'/api/free-audit',K=(S&&S.dataset.site)||'__SITE__';
var C=(S&&S.dataset.color)||'#23B729',CT=(S&&S.dataset.textColor)||'#04140A',N=(S&&S.dataset.ink)||'#0E1411',T=(S&&S.dataset.title)||'Free SEO & AI search audit';
var box=document.getElementById('seo-audit-widget');if(!box){box=document.createElement('div');S.parentNode.insertBefore(box,S);}
var r=box.attachShadow?box.attachShadow({mode:'open'}):box;
r.innerHTML='<style>*{box-sizing:border-box}.w{font:15px/1.55 Inter,system-ui,-apple-system,Segoe UI,sans-serif;max-width:460px;border:1px solid #E4E8E5;border-top:4px solid '+C+';border-radius:16px;padding:22px;background:#fff;color:#0E1411;box-shadow:0 1px 2px rgba(14,20,17,.04),0 12px 32px rgba(14,20,17,.08)}h3{margin:0 0 4px;font-size:19px}p{margin:0 0 14px;color:#555}label{display:block;font-weight:600;font-size:13px;margin:10px 0 4px}input{width:100%;padding:10px;border:1px solid #DDE2DE;border-radius:10px;font:inherit;background:#F7F8F7}input:focus{outline:2px solid '+N+';outline-offset:1px}button{margin-top:14px;width:100%;padding:12px;border:0;border-radius:8px;background:'+C+';color:'+CT+';font:inherit;font-weight:700;cursor:pointer;border-radius:99px;box-shadow:0 6px 18px rgba(35,183,41,.28)}button[disabled]{opacity:.6}.s{font-size:44px;font-weight:750;color:'+N+';letter-spacing:-.02em}.i{margin:6px 0;padding-left:10px;border-left:3px solid #c0392b}.i.warning{border-color:#d68910}.i.notice{border-color:#888}.e{color:#c0392b}.h{position:absolute;left:-9999px}small{color:#777;display:block;margin-top:10px}</style>'+
'<form class="w"><h3></h3><p>See how your site scores for Google and AI search (ChatGPT, Gemini, Perplexity) in about 30 seconds.</p>'+
'<label>Your website</label><input name="website" required placeholder="yourcompany.com">'+
'<label>Name</label><input name="name" required autocomplete="name"><label>Email</label><input name="email" type="email" required autocomplete="email">'+
'<label>Phone (optional)</label><input name="phone" type="tel" autocomplete="tel"><input class="h" name="company_fax" tabindex="-1" autocomplete="off">'+
'<button>Get my free score</button><small>We’ll use your details to send your report and follow up. No spam.</small><div class="o" aria-live="polite"></div></form>';
r.querySelector('h3').textContent=T;
var f=r.querySelector('form'),o=r.querySelector('.o'),b=r.querySelector('button');
function esc(s){var d=document.createElement('div');d.textContent=s==null?'':String(s);return d.innerHTML}
f.addEventListener('submit',function(ev){ev.preventDefault();b.disabled=true;b.textContent='Scanning your site…';o.innerHTML='';
var d={site:K};new FormData(f).forEach(function(v,k){d[k]=v});
fetch(API,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)}).then(function(x){return x.json()}).then(function(j){
b.disabled=false;b.textContent='Get my free score';
if(!j.ok){o.innerHTML='<p class="e">'+esc(j.error)+'</p>';return}
var h=j.score!=null?'<div class="s">'+esc(j.score)+'<span style="font-size:18px">/100</span></div><p>SEO '+esc(j.seo)+' · AI search '+esc(j.aio)+' · '+esc(j.issue_count)+' issue types found</p>':'';
(j.issues||[]).forEach(function(i){h+='<div class="i '+esc(i.sev)+'"><b>'+esc(i.title)+'</b></div>'});
o.innerHTML=h+'<p>'+esc(j.message)+'</p>';f.querySelectorAll('input').forEach(function(i){i.disabled=true});b.style.display='none';
}).catch(function(){b.disabled=false;b.textContent='Get my free score';o.innerHTML='<p class="e">Something went wrong. Please try again.</p>'})});
})();"""
