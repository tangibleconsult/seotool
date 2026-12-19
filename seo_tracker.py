"""Lead tracker: a simple list of prospects you enrich during cold calls and emails, then move to Zoho CRM.

Page: /tracker. Zoho requires Last Name, so "Move to CRM" stays off until it's filled in.
"""
from __future__ import annotations

import html
import json
import os
import secrets
import threading

FIELDS = [("first", "First name"), ("last", "Last name"), ("company", "Company"), ("address", "Address"),
          ("phone", "Phone"), ("email", "Email"), ("notes", "Notes")]
LOCK = threading.Lock()


def e(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def _path(data_dir):
    return os.path.join(data_dir, "tracker.json")


def load(data_dir):
    try:
        with open(_path(data_dir), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save(data_dir, rows):
    os.makedirs(data_dir, exist_ok=True)
    tmp = _path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1)
    os.replace(tmp, _path(data_dir))


def add(data_dir, rec):
    with LOCK:
        rows = load(data_dir)
        rid = secrets.token_hex(6)
        rows[rid] = {k: (rec.get(k) or "").strip() for k, _ in FIELDS}
        _save(data_dir, rows)
    return rid


def update(data_dir, rid, rec):
    with LOCK:
        rows = load(data_dir)
        if rid in rows:
            rows[rid].update({k: (rec.get(k) or "").strip() for k, _ in FIELDS})
            _save(data_dir, rows)


def delete(data_dir, rid):
    with LOCK:
        rows = load(data_dir)
        rows.pop(rid, None)
        _save(data_dir, rows)


def to_crm(data_dir, rid):
    """Push one lead to Zoho CRM Leads. Returns the Zoho id."""
    import seo_outreach
    r = load(data_dir).get(rid)
    if not r:
        raise ValueError("That lead is no longer in the list.")
    if not r.get("last"):
        raise ValueError("Zoho CRM needs a last name. Fill it in and save first.")
    tok, err = seo_outreach._zoho_token()
    if not tok:
        raise RuntimeError(err)
    rec = {"First_Name": r.get("first"), "Last_Name": r["last"], "Company": r.get("company") or r["last"], "Street": r.get("address"),
           "Phone": r.get("phone"), "Email": r.get("email"), "Description": r.get("notes"), "Lead_Source": "Lead tracker"}
    res = seo_outreach._zreq(tok, "POST", "Leads", {"data": [{k: v for k, v in rec.items() if v}]})
    d = (res.get("data") or [{}])[0]
    if d.get("code") not in ("SUCCESS", None):
        raise RuntimeError(d.get("message") or d.get("code"))
    cid = (d.get("details") or {}).get("id", "") or "added"
    with LOCK:
        rows = load(data_dir)
        if rid in rows:
            rows[rid]["crm_id"] = cid
            _save(data_dir, rows)
    return cid


def page_body(data_dir, flash=""):
    rows = load(data_dir)
    zoho = bool(os.environ.get("ZOHO_REFRESH_TOKEN"))

    def inputs(r, form):
        return "".join(f'<td><textarea form={form} name={k} aria-label="{lbl}" style="min-height:38px">{e(r.get(k))}</textarea></td>' if k == "notes" else
                       f'<td><input form={form} name={k} aria-label="{lbl}" value="{e(r.get(k))}"></td>' for k, lbl in FIELDS)

    tr = []
    for rid, r in rows.items():
        f = "f" + rid
        if r.get("crm_id"):
            crm = '<span class="pill good">In Zoho</span>'
        elif not zoho:
            crm = '<button disabled title="Connect Zoho on Connections">Move to CRM</button>'
        elif not r.get("last"):
            crm = '<button disabled title="Zoho needs a last name">Move to CRM</button><div class=hint>Needs last name</div>'
        else:
            crm = f'<form method=post action="/tracker/crm"><input type=hidden name=id value="{rid}"><button class=primary>Move to CRM</button></form>'
        tr.append(f'<tr>{inputs(r, f)}<td><form id={f} method=post action="/tracker/save"><input type=hidden name=id value="{rid}"><button>Save</button></form> {crm} '
                  f'<form method=post action="/tracker/delete" onsubmit="return confirm(\'Delete this lead?\')"><input type=hidden name=id value="{rid}"><button>Delete</button></form></td></tr>')
    head = "".join(f"<th>{lbl}</th>" for _, lbl in FIELDS)
    return f'''<h1>Lead tracker</h1><p class=sub>Prospects you're working on. Fill in details during calls and emails, then Move to CRM. Zoho needs a last name first.</p>{flash}
<div class="card tw"><table><thead><tr>{head}<th></th></tr></thead><tbody>{"".join(tr)}
<tr>{inputs({}, "fnew")}<td><form id=fnew method=post action="/tracker/save"><button class=primary>Add lead</button></form></td></tr></tbody></table></div>'''
