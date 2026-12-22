"""
Leads section of the web app. One list for every lead, whatever brought it in:
  /leads                  all leads, filter by tag (Website form, No website, Webhook…) and status; edit, Add to CRM, Send to webhook
  /leads/finder           find nearby businesses with no website -> make a site -> email an intro -> send to Leads (local_app)
  /leads/capture          the free-audit form for your site and the incoming webhook for forms you already use

A lead moves: New -> Contacted -> Talking -> Ready for CRM -> In CRM. Zoho CRM needs a last name, so "Add to CRM" stays off
until one is filled in.
"""

from __future__ import annotations

import os
import urllib.parse

import seo_leads

A = None


def init(app_module):
    global A
    A = app_module


def e(s):
    return A.e(s)


CSS = """<style>.subnav{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 18px}.subnav a{padding:6px 14px;border-radius:99px;border:1px solid var(--line);font-weight:600;color:var(--ink)}
.subnav a.on{background:var(--primary);color:var(--on-primary);border-color:transparent}.subnav a:hover{text-decoration:none}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 12px}.chips a{font-size:13.5px;padding:3px 11px;border-radius:99px;border:1px solid var(--line);color:var(--ink)}.chips a.on{border-color:var(--accent);color:var(--accent);font-weight:650}
.lead{border-top:1px solid var(--line);padding:12px 0}.lead:first-of-type{border-top:0}.lead .top{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap}.lead .who{flex:1 1 260px}
.lead summary{cursor:pointer;color:var(--accent);font-weight:600;font-size:14px;margin-top:6px}.lead .acts{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.lead .acts form{margin:0}.lead .acts button,.lead .acts .btn{min-height:34px;padding:4px 12px;font-size:13.5px}.notes{white-space:pre-wrap;font-size:13.5px;color:var(--muted);margin-top:4px}
.tag{display:inline-block;font-size:12px;padding:1px 8px;border-radius:99px;background:color-mix(in srgb,var(--accent) 12%,transparent);color:var(--accent);margin-right:4px}</style>"""


def subnav(on):
    items = [("/leads", "Leads"), ("/leads/finder", "Find businesses without a website"), ("/leads/capture", "Get leads from your website")]
    return CSS + '<div class=subnav>' + "".join(f'<a href="{u}" class="{"on" if u == on else ""}">{t}</a>' for u, t in items) + "</div>"


def _tags(r):
    return [t.strip() for t in (r.get("tags") or "").split(",") if t.strip()]


def leads_html(q, flash=""):
    rows = seo_leads.load_leads(A.DATA)
    tag = (q.get("tag") or [""])[0]
    status = (q.get("status") or [""])[0]
    find = (q.get("q") or [""])[0].strip().lower()
    all_tags = sorted({t for r in rows for t in _tags(r)})
    shown = [r for r in rows if (not tag or tag in _tags(r)) and (not status or r.get("status") == status)
             and (not find or find in " ".join(str(v) for v in r.values()).lower())]
    zoho = bool(os.environ.get("ZOHO_REFRESH_TOKEN"))
    hook = os.environ.get("LEAD_WEBHOOK_URL", "").startswith("https://")

    def link(**kw):
        p = {"tag": tag, "status": status, "q": find, **kw}
        return "/leads?" + urllib.parse.urlencode({k: v for k, v in p.items() if v})
    chips = '<div class=chips>' + f'<a href="{link(tag="")}" class="{"" if tag else "on"}">All ({len(rows)})</a>' + "".join(
        f'<a href="{link(tag=t)}" class="{"on" if t == tag else ""}">{e(t)} ({sum(t in _tags(r) for r in rows)})</a>' for t in all_tags) + "</div>"
    schips = '<div class=chips>' + f'<a href="{link(status="")}" class="{"" if status else "on"}">Any status</a>' + "".join(
        f'<a href="{link(status=s)}" class="{"on" if s == status else ""}">{e(s)}</a>' for s in seo_leads.STATUSES) + "</div>"
    items = []
    for r in shown[:500]:
        lid = e(r["id"])
        last = (r.get("last_name") or "").strip()
        in_crm = bool(r.get("crm_id"))
        crm_btn = ('<span class="pill good">In Zoho CRM</span>' if in_crm else
                   f'<form method=post action="/leads/{lid}/crm"><button class=primary {"" if (last and zoho) else "disabled"} '
                   f'title="{"Add to Zoho CRM" if last and zoho else ("Add a last name first (Zoho needs one)" if zoho else "Connect Zoho CRM on Connections")}">Add to CRM</button></form>')
        hook_attr = "" if hook else 'disabled title="Add a webhook address on Connections"'
        hook_btn = f'<form method=post action="/leads/{lid}/webhook"><button {hook_attr}>Send to webhook</button></form>'
        score = f' · score {A.score_pill(int(r["score"]))}' if (r.get("score") or "").isdigit() else ""
        site = f'<a href="{e(r["website"] if "//" in (r.get("website") or "") else "https://" + (r.get("website") or ""))}" target=_blank rel=noopener>{e(r.get("website"))}</a>' if r.get("website") else ""
        page = f' · <a href="{e(r["page_url"])}" target=_blank rel=noopener>draft site</a>' if r.get("page_url") else ""
        status_sel = "".join(f"<option{' selected' if s == r.get('status') else ''}>{s}</option>" for s in seo_leads.STATUSES)
        items.append(f'''<div class=lead id="l-{lid}"><div class=top><div class=who>
<b>{e(r.get("name") or r.get("company") or r.get("email") or "Unnamed")}</b>{f' <span class=hint>· {e(r["company"])}</span>' if r.get("company") and r.get("name") else ""}
<div>{"".join(f"<span class=tag>{e(t)}</span>" for t in _tags(r))}<span class=pill>{e(r.get("status") or "New")}</span>{score}</div>
<div class=hint>{" · ".join(x for x in [e(r.get("email")), e(r.get("phone")), site + page, e(r.get("address"))] if x)}</div>
<div class=hint>{e((r.get("date") or "").replace("T", " "))} · {e(r.get("source") or "Website form")}{f" · {e(r['top_issues'])}" if r.get("top_issues") else ""}</div>
{f'<div class=notes>{e(r["notes"])}</div>' if r.get("notes") else ""}{f'<div class=hint>{e(r["crm"])}</div>' if r.get("crm") and not in_crm else ""}</div>
<div class=acts>{crm_btn}{hook_btn}</div></div>
<details{" open" if (q.get("open") or [""])[0] == r["id"] else ""}><summary>Edit details</summary><form method=post action="/leads/{lid}/save" class=two style="margin-top:6px">
<div><label>First name</label><input type=text name=first_name value="{e(r.get("first_name"))}"></div>
<div><label>Last name <small>Zoho CRM needs this</small></label><input type=text name=last_name value="{e(last)}"></div>
<div><label>Company</label><input type=text name=company value="{e(r.get("company"))}"></div>
<div><label>Email</label><input type=email name=email value="{e(r.get("email"))}"></div>
<div><label>Phone</label><input type=text name=phone value="{e(r.get("phone"))}"></div>
<div><label>Website</label><input type=text name=website value="{e(r.get("website"))}"></div>
<div><label>Address</label><input type=text name=address value="{e(r.get("address"))}"></div>
<div><label>Status</label><select name=status>{status_sel}</select></div>
<div><label>Tags <small>comma-separated</small></label><input type=text name=tags value="{e(r.get("tags"))}"></div>
<div><label>Notes <small>calls, emails, next steps</small></label><textarea name=notes style="font-family:inherit">{e(r.get("notes"))}</textarea></div>
<div class=row><button class=primary>Save</button><button formaction="/leads/{lid}/delete" onclick="return confirm('Delete this lead?')">Delete</button></div></form></details></div>''')
    body = f'''{flash}<h1>Leads</h1><p class=sub>Everyone you might work with, in one list: people who used the free audit on your site, form and chat leads, and businesses with no website you've contacted. Fill in what you learn on calls, then add them to Zoho CRM.</p>
{subnav("/leads")}
<div class=card><form method=get action="/leads" class=scan style="margin-bottom:10px"><input type=text name=q value="{e(find)}" placeholder="Search name, company, email, notes" aria-label="Search leads">
<input type=hidden name=tag value="{e(tag)}"><input type=hidden name=status value="{e(status)}"><button>Search</button></form>{chips}{schips}
<div class=row style="justify-content:space-between;margin:6px 0 0"><h2 style="margin:0">{len(shown)} lead{"s" if len(shown) != 1 else ""}</h2>
<span class=row style="margin:0">{'<a class=btn href="/leads.csv">Download CSV</a>' if rows else ''}</span></div>
{"".join(items) if items else '<p class=hint>No leads here yet. Add the free-audit form to your website, connect a form under <a href="/leads/capture">Get leads from your website</a>, or find businesses without a website.</p>'}</div>
<details class=card><summary><b>Add a lead by hand</b></summary><form method=post action="/leads/new" class=two>
<div><label>First name</label><input type=text name=first_name></div><div><label>Last name</label><input type=text name=last_name></div>
<div><label>Company</label><input type=text name=company></div><div><label>Email</label><input type=email name=email></div>
<div><label>Phone</label><input type=text name=phone></div><div><label>Website</label><input type=text name=website></div>
<div><label>Tags</label><input type=text name=tags value="Manual"></div><div><label>Notes</label><textarea name=notes style="font-family:inherit"></textarea></div>
<div class=row><button class=primary>Add lead</button></div></form></details>
<p class=hint>Zoho Flow or another tool can also receive each lead: set an outgoing webhook address on <a href="/connections#LEAD_WEBHOOK_URL">Connections</a>, then use <b>Send to webhook</b>{" (new leads are also sent automatically)" if os.environ.get("LEAD_WEBHOOK_AUTO") == "1" else ""}. In Zoho Flow, start a flow with the <b>Webhook</b> trigger, copy its address, and map the fields to a Zoho CRM "Create lead" action.</p>'''
    return A.page("Leads", body, "/leads")


def capture_html():
    """The free-audit widget and the incoming webhook (moved here from the old Leads page)."""
    import seo_leads as L
    base = os.environ.get("APP_URL", "").rstrip("/") or "https://YOUR-APP-ADDRESS"
    sites = A.list_sites()
    snippet = (f'<div id="seo-audit-widget"></div>\n<script src="{base}/widget.js" data-site="{sites[0] if sites else "yoursite.com"}" '
               f'data-title="Free SEO &amp; AI search audit" data-color="#23B729" data-text-color="#04140A" async></script>')
    token = A.webhook_token()
    hook = f"{base}/hooks/lead?token={token}" + (f"&site={sites[0]}" if sites else "")
    gs = L.GOOGLE_APPS_SCRIPT.replace("__HOOK_URL__", hook)
    need_url = "" if os.environ.get("APP_URL") else "<small>Set \"This app's public address\" on Connections so the code points to your app.</small>"
    body = f'''<h1>Leads</h1><p class=sub>Bring leads in from your own website and the forms you already use. Each one lands in Leads, is emailed to you, and can go to Zoho CRM.</p>
{subnav("/leads/capture")}
<div class=card><h2>1. Add the free-audit form to your website</h2><p class=hint>Paste this where the form should appear (a page builder's "HTML" or "Embed code" block works). Visitors enter their site and contact details and get a score with their top problems in about 30 seconds.</p>
<textarea readonly onclick="this.select()" style="min-height:70px">{e(snippet)}</textarea>{need_url}
<small>Limits: 5 audits per visitor per hour, 60 per hour in total. Only public websites can be scanned.</small></div>
<div class=card><h2>2. Connect forms you already use</h2><p class=hint>Send submissions from Zoho Forms, Zoho Flow, Zoho SalesIQ, Google Forms or any tool that can call a webhook. Field names don't need to match: the app finds name, email, phone, website, company and message on its own.</p>
<label for=hookurl>Your webhook address <small>keep it private: anyone with it can add leads</small></label>
<input id=hookurl type=text readonly value="{e(hook)}" onclick="this.select()">
<div class=row><form method=post action="/leads/rotate" onsubmit="return confirm('Make a new address? Forms using the old one will stop sending leads until you update them.')"><button>Make a new address</button></form></div>
<details style="margin-top:14px"><summary><b>Zoho Forms</b> (direct, no Flow needed)</summary><ol class=hint>
<li>Open the form, then <b>Integrations</b> under Developer &amp; Automation, then <b>Webhooks</b> and <b>Configure Webhook</b>.</li>
<li>Paste the address above as the Webhook URL. Content Type: <b>application/json</b>. Authorization: General.</li>
<li>Under Payload Parameters, add <code>name</code>, <code>email</code>, <code>phone</code> and <code>website</code> and pick the matching form fields.</li>
<li>Save and submit a test entry. It appears in Leads within a minute.</li></ol></details>
<details><summary><b>Zoho Flow</b> (for SalesIQ, Bookings, CRM web forms and anything else in Flow)</summary><ol class=hint>
<li>Create a flow with your app's trigger, for example a new Zoho Forms entry or a SalesIQ visitor or chat event.</li>
<li>Add <b>Logic &gt; Webhooks &gt; Send Webhook</b>. Choose No Authentication, Request <b>POST</b>, and paste the address above as the HTTP URL. Add <code>&amp;source=zoho-flow</code> to the end.</li>
<li>Content-Type <b>JSON</b>. Add body parameters <code>name</code>, <code>email</code>, <code>phone</code>, <code>website</code>, <code>company</code> and <code>message</code>.</li>
<li>Save, click Test, then turn the flow on.</li></ol></details>
<details><summary><b>Zoho SalesIQ</b></summary><p class=hint>Easiest through Zoho Flow (above) with the SalesIQ trigger that fires when a visitor leaves their details. SalesIQ Workflows can also send a webhook (Data Workflow, Visitor module, <i>visitor.updated</i>): paste the address above with <code>&amp;source=salesiq</code>.</p></details>
<details><summary><b>Google Forms</b></summary><ol class=hint><li>In the form, open the three-dot menu, then <b>Apps Script</b>. Replace everything with the script below and Save.</li>
<li>Click Triggers (clock icon), then <b>Add trigger</b>: function <code>onFormSubmit</code>, event source <b>From form</b>, event type <b>On form submit</b>.</li>
<li>Ask for email in the form. A website question is optional: without one, the app uses the domain of a business email.</li></ol>
<textarea readonly onclick="this.select()" style="min-height:190px">{e(gs)}</textarea></details>
<details><summary><b>Anything else</b> (Zapier, Make, Typeform, HubSpot, your developer)</summary><p class=hint>POST JSON or form data to the address, or send the key in an <code>X-Webhook-Token</code> header. Optional: <code>&amp;source=</code> a label, <code>&amp;site=</code> which of your sites the lead belongs to, and <code>&amp;map_website=Your field name</code> (also map_email, map_name, map_phone, map_company, map_message). The reply is 202, or 422 listing the fields it saw when no email was found.</p></details></div>
<div class=card><h2>3. Send leads on to Zoho CRM or Zoho Flow</h2><p class=hint>Each lead has an <b>Add to CRM</b> button (Zoho needs a last name) and a <b>Send to webhook</b> button. Set the Zoho keys and the outgoing webhook address on <a href="/connections">Connections</a>. To send form leads to Zoho CRM automatically, turn it on in a site's Settings.</p></div>'''
    return A.page("Leads", body, "/leads")


def _form_val(f, k):
    return (f.get(k, [""])[0] or "").strip()


def get(handler, path, q):
    if path == "/leads":
        return handler.send(leads_html(q, flash=_flash(q)))
    if path == "/leads/capture":
        return handler.send(capture_html())
    return False


def _flash(q):
    msg, err = (q.get("ok") or [""])[0], (q.get("err") or [""])[0]
    if err:
        return f'<div class="flash err">{e(err)}</div>'
    return f'<div class=flash>{e(msg)}</div>' if msg else ""


def _back(handler, lid="", ok="", err=""):
    qs = urllib.parse.urlencode({k: v for k, v in (("ok", ok), ("err", err), ("open", lid if err else "")) if v})
    handler.redirect("/leads" + ("?" + qs if qs else "") + (f"#l-{lid}" if lid else ""))


EDITABLE = ("first_name", "last_name", "company", "email", "phone", "website", "address", "status", "tags", "notes")


def after_new(lead):
    seo_leads.auto_webhook(A.DATA, lead)


def post(handler, path, f):
    if path == "/leads/new":
        row = {k: _form_val(f, k) for k in EDITABLE}
        row["website"] = A.full_url(row["website"])
        if not (row["last_name"] or row["first_name"] or row["company"] or row["email"]):
            return _back(handler, err="Give the lead at least a name, company or email.")
        import datetime as dt
        lead = seo_leads.save_lead(A.DATA, {**row, "name": " ".join(x for x in (row["first_name"], row["last_name"]) if x),
                                            "date": dt.datetime.now().isoformat(timespec="minutes"), "source": "Added by hand",
                                            "status": "New", "tags": row["tags"] or "Manual"})
        after_new(lead)
        return _back(handler, lead["id"], ok="Lead added.")
    import re
    m = re.match(r"^/leads/([0-9a-f]+)/(save|delete|crm|webhook)$", path)
    if not m:
        return False
    lid, what = m.groups()
    lead = seo_leads.get_lead(A.DATA, lid)
    if not lead:
        return _back(handler, err="That lead no longer exists.")
    if what == "save":
        row = {k: _form_val(f, k) for k in EDITABLE}
        row["website"] = A.full_url(row["website"])
        seo_leads.update_lead(A.DATA, lid, row)
        return _back(handler, lid, ok="Saved.")
    if what == "delete":
        seo_leads.delete_lead(A.DATA, lid)
        return _back(handler, ok="Lead deleted.")
    if what == "crm":
        A.apply_secrets()
        try:
            cid = seo_leads.push_to_crm(lead, lead.get("source") or "Website")
        except Exception as ex:
            seo_leads.update_lead(A.DATA, lid, {"crm": f"Zoho: {str(ex)[:150]}"})
            return _back(handler, lid, err=f"Not added to Zoho CRM: {ex}")
        seo_leads.update_lead(A.DATA, lid, {"crm": "Zoho: SUCCESS", "crm_id": cid, "status": "In CRM"})
        seo_leads.add_note(A.DATA, lid, "Added to Zoho CRM")
        return _back(handler, lid, ok=f"{lead.get('name') or lead.get('company')} is now in Zoho CRM.")
    if what == "webhook":
        A.apply_secrets()
        try:
            code = seo_leads.send_webhook(lead)
        except Exception as ex:
            return _back(handler, lid, err=f"Webhook failed: {ex}")
        seo_leads.update_lead(A.DATA, lid, {"webhook": f"Sent ({code})"})
        seo_leads.add_note(A.DATA, lid, "Sent to webhook")
        return _back(handler, lid, ok="Sent to your webhook.")
    return False
