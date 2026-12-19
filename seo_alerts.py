"""
Email alerts after each scan: rank drops, new critical errors, lost links, AI visibility drops, blacklist listings,
domain and SSL expiry, and site down.

Settings (Connections page, or environment): SMTP_HOST, SMTP_PORT (465 = SSL, 587 = STARTTLS), SMTP_USER, SMTP_PASSWORD,
ALERT_FROM (defaults to SMTP_USER), ALERT_EMAIL (comma-separated). Zoho Mail: smtp.zoho.com, port 465, an app-specific password.
Each alert is sent once; it is sent again only if it clears and comes back.
"""

from __future__ import annotations

import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate


def smtp_ready():
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("ALERT_EMAIL"))


def mail_ready():
    """Enough to send any email (intro emails, review requests); alerts also need ALERT_EMAIL."""
    return bool(os.environ.get("SMTP_HOST") and (os.environ.get("ALERT_FROM") or os.environ.get("SMTP_USER")))


def send_email(subject, body, to=None, log=print, reply_to=None, attachments=None, html_body=None, raise_errors=False):
    """attachments: [(filename, bytes, "text/html")]. With raise_errors the SMTP error is raised so the caller can show it."""
    if not (mail_ready() if to else smtp_ready()):
        if raise_errors:
            raise RuntimeError("Set the email server (SMTP) on Connections first.")
        return False
    host, port = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT") or 465)
    user, pw = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    msg = EmailMessage()
    msg["Subject"], msg["From"] = subject, os.environ.get("ALERT_FROM") or user
    msg["To"] = to or os.environ["ALERT_EMAIL"]
    msg["Date"] = formatdate(localtime=True)
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    for name, data, mime in attachments or []:
        main, _, sub = mime.partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub or "octet-stream", filename=name)
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
                if user:
                    s.login(user, pw or "")
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=30) as s:
                s.starttls(context=ctx)
                if user:
                    s.login(user, pw or "")
                s.send_message(msg)
        return True
    except Exception as e:
        log(f"  Email failed: {e}")
        if raise_errors:
            raise RuntimeError(f"The email server said: {e}")
        return False


def find_alerts(prev, run, changes, extras, cfg):
    """Returns {key: line}. Keys identify the problem so the same problem is not emailed twice."""
    a = cfg.get("alerts") or {}
    drop = int(a.get("rank_drop", 3))
    out = {}
    pr, cr = (prev or {}).get("ranks") or {}, run.get("ranks") or {}
    for kw, now in cr.items():
        before = pr.get(kw) or {}
        for k, label in (("s", "Google"), ("m", "Map Pack"), ("g", "Search Console avg")):
            b, n = before.get(k), now.get(k)
            if b and b <= 10 and not n:
                out[f"rank|{kw}|{k}|out"] = f"'{kw}' fell out of the {label} results (was #{round(b)})"
            elif b and n and n - b >= drop:
                out[f"rank|{kw}|{k}|{round(n)}"] = f"'{kw}' dropped on {label}: #{round(b)} to #{round(n)}"
            elif b and n and b <= 10 < n:
                out[f"rank|{kw}|{k}|top10"] = f"'{kw}' left the {label} top 10: #{round(b)} to #{round(n)}"
    if changes:
        dom_alerted = {"blacklisted", "ssl_invalid", "ssl_expiry_critical", "domain_expiry_critical"} if extras.get("domain") else set()
        crit = [c for c in changes.get("new", []) if (extras.get("_sev") or {}).get(c["id"]) == "critical" and c["id"] not in dom_alerted]
        for c in crit[:15]:
            out[f"issue|{c['id']}|{c['url']}"] = f"New critical error: {c['title']} on {c['url']}"
        if len(crit) > 15:
            out[f"issue|more|{len(crit)}"] = f"...and {len(crit) - 15} more new critical errors"
    for r in ((extras.get("accounts") or {}).get("rows") or []):
        if r.get("check") in ("Link missing", "Page not reachable"):
            out[f"link|{r.get('live_link_url')}"] = f"Lost backlink: {r.get('site') or r.get('live_link_url')} ({r['check']})"
    if prev and prev.get("ref_domains") and run.get("ref_domains") is not None:
        lost = prev["ref_domains"] - run["ref_domains"]
        if lost >= max(3, prev["ref_domains"] * 0.05):
            out[f"refdomains|{run['ref_domains']}"] = f"Referring domains fell from {prev['ref_domains']} to {run['ref_domains']}"
    for k, v in ((extras.get("domain") or {}).get("alerts") or {}).items():
        out[k] = v
    if prev and prev.get("ai_vis") is not None and run.get("ai_vis") is not None and prev["ai_vis"] - run["ai_vis"] >= int(a.get("ai_drop", 15)):
        out[f"aivis|{run['ai_vis']}"] = f"AI visibility dropped from {prev['ai_vis']}% to {run['ai_vis']}% of AI answers"
    if prev and run.get("overall") is not None and prev.get("overall") and prev["overall"] - run["overall"] >= int(a.get("score_drop", 8)):
        out[f"score|{run['overall']}"] = f"Overall audit score fell from {prev['overall']} to {run['overall']}"
    return out


def notify(site_dir, host, alerts, report_url="", log=print, merge=False):
    """Send only alerts that were not already sent. Remembers what is active in alerts_state.json."""
    path = os.path.join(site_dir, "alerts_state.json")
    try:
        with open(path) as f:
            state = json.load(f)
    except Exception:
        state = {}
    fresh = {k: v for k, v in alerts.items() if k not in state}
    sent = False
    if fresh and smtp_ready():
        try:
            import brand
            name = brand.NAME
        except ImportError:
            name = "SEO & AIO Audit"
        body = f"{name} alerts for {host}\n\n" + "\n".join(f"- {v}" for v in fresh.values())
        if report_url:
            body += f"\n\nFull report: {report_url}"
        sent = send_email(f"[SEO alert] {host}: {len(fresh)} new issue{'s' if len(fresh) != 1 else ''}", body, log=log)
        if sent:
            log(f"Emailed {len(fresh)} alert(s)")
    # keep alerts that are still active; drop cleared ones so they can fire again later
    new_state = {k: state.get(k, v) for k, v in alerts.items() if k in state or sent}
    if merge:
        new_state = {**state, **new_state}
    with open(path, "w") as f:
        json.dump(new_state, f, indent=1)
    return {"active": list(alerts.values()), "new": list(fresh.values()), "emailed": sent, "email_ready": smtp_ready()}


def site_down(site_dir, host, error, log=print):
    return notify(site_dir, host, {"down": f"Site could not be loaded during the scan: {error}"}, log=log, merge=True)


def site_up(site_dir):
    path = os.path.join(site_dir, "alerts_state.json")
    try:
        with open(path) as f:
            state = json.load(f)
        if state.pop("down", None) is not None:
            with open(path, "w") as f:
                json.dump(state, f)
    except Exception:
        pass
