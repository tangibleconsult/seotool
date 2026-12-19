"""
Local tab of the web app: rank heatmap for your own business + finder for nearby businesses with no website.
Pages: /local (heatmap), /local/finder (no-website finder), /local/pages/<file> (generated home pages, sandboxed),
/local/preview/<file> (in-app viewer: the page in a frame under a bar with Back to finder).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
import traceback

import seo_local

A = None  # the app module, set by init()
JOBS = {}
LOCK = threading.Lock()


def init(app_module):
    global A
    A = app_module
    os.makedirs(pages_dir(), exist_ok=True)


def ldir():
    return os.path.join(A.DATA, "local")


def pages_dir():
    return os.path.join(A.DATA, "local", "pages")


def e(s):
    return A.e(s)


# ------------------------------------------------------------------------------------------------
# background jobs (heatmap, search, page writing can each take a minute)
# ------------------------------------------------------------------------------------------------
def start(kind, fn, **meta):
    jid = secrets.token_hex(6)
    JOBS[jid] = {"id": jid, "kind": kind, "status": "running", "log": [], "started": time.time(), **meta}

    def run():
        j = JOBS[jid]
        try:
            A.apply_secrets()
            j["result"] = fn(j["log"].append)
            j["status"] = "done"
        except Exception as ex:
            j["status"] = "error"
            j["error"] = str(ex)
            traceback.print_exc()
        j["finished"] = time.time()
        with LOCK:
            for k in [k for k, v in JOBS.items() if v.get("finished") and time.time() - v["finished"] > 3600]:
                JOBS.pop(k, None)
    threading.Thread(target=run, daemon=True).start()
    return jid


def busy(kind, key):
    return next((j for j in JOBS.values() if j["kind"] == kind and j.get("key") == key and j["status"] == "running"), None)


def job_json(jid):
    j = JOBS.get(jid)
    if not j:
        return {"status": "gone"}
    return {"status": j["status"], "error": j.get("error"), "log": j["log"][-5:], "secs": int(time.time() - j["started"])}


POLL = """<script>(()=>{const ids=[...document.querySelectorAll('[data-job]')].map(x=>x.dataset.job);if(!ids.length)return;
const t=setInterval(async()=>{let left=0;for(const id of ids){try{const d=await (await fetch('/api/local-job/'+id)).json();
const el=document.querySelector('[data-job="'+id+'"]');if(d.status==='running'){left++;if(el)el.querySelector('.msg').textContent=(d.log.slice(-1)[0]||'Working')+' · '+d.secs+'s';}
else if(d.status==='error'&&el){el.querySelector('.msg').textContent='Failed: '+d.error;el.classList.add('err');}}catch(e){left++}}
if(!left){clearInterval(t);setTimeout(()=>location.replace(location.pathname+location.search.replace(/[?&]job=[^&]*/,'')),400)}},2000)})()</script>"""


def running_html(j):
    return f'<div class="flash" data-job="{e(j["id"])}"><b>{e(j.get("label", "Working"))}</b> <span class="msg hint">Starting…</span></div>'


# ------------------------------------------------------------------------------------------------
# Heatmap page
# ------------------------------------------------------------------------------------------------
LEAFLET = ('<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" crossorigin="">'
           '<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" crossorigin=""></script>')

MAP_JS = """<script>(()=>{const H=window.__HEAT;if(!H)return;const col=v=>v==null?'#c23435':v<=3?'#0aac23':v<=7?'#7cbf2a':v<=10?'#e0a100':'#e2622b';
const n=Math.round(Math.sqrt(H.points.length)),mid=(n*n-1)/2;
if(!window.L){document.querySelectorAll('.heatmap').forEach(el=>{const g=H.grids[+el.dataset.i];el.style.height='auto';el.style.padding='14px';el.style.textAlign='center';
el.innerHTML=`<div class=dgrid style="grid-template-columns:repeat(${n},30px)">${g.cells.flat().map((v,i)=>`<span style="background:${col(v)}${i===mid?';outline:3px solid var(--ink);outline-offset:2px':''}">${v??H.depth+'+'}</span>`).join('')}</div><div class=hint style="margin-top:8px">The street map couldn't load, so this shows the grid on its own.</div>`});return;}
document.querySelectorAll('.heatmap').forEach(el=>{const g=H.grids[+el.dataset.i];const m=L.map(el,{scrollWheelZoom:false});
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(m);
const flat=g.cells.flat();const pts=H.points;const b=[];pts.forEach((p,i)=>{const v=flat[i];b.push(p);
L.marker(p,{icon:L.divIcon({className:'',html:`<span class="pin" style="background:${col(v)}">${v??(H.depth+'+')}</span>`,iconSize:[34,34],iconAnchor:[17,17]})}).addTo(m)});
L.circleMarker(H.center,{radius:24,color:'#111',weight:3,fill:false}).addTo(m);m.fitBounds(b,{padding:[24,24]});});})()</script>"""

CSS = """<style>.heatmap{height:440px;border-radius:12px;border:1px solid var(--line);margin:8px 0}.pin{display:grid;place-items:center;width:34px;height:34px;border-radius:50%;color:#fff;font:700 13px/1 system-ui;box-shadow:0 1px 4px rgba(0,0,0,.35);border:2px solid #fff}
.kp{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:8px 0 4px}.kp div{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:10px 12px}.kp b{display:block;font-size:24px;font-variant-numeric:tabular-nums}
.tabs{display:flex;gap:8px;margin:0 0 16px}.tabs a{padding:6px 14px;border-radius:99px;border:1px solid var(--line);font-weight:600;color:var(--ink)}.tabs a.on{background:var(--primary);color:var(--on-primary);border-color:transparent}
.dgrid{display:inline-grid;gap:3px}.dgrid span{width:30px;height:30px;border-radius:50%;display:grid;place-items:center;color:#fff;font:700 12px system-ui}.up{color:var(--good)}.down{color:var(--bad)}
.flash.err{border-color:var(--bad)}td form{display:inline;margin:0}td button,td .btn{min-height:34px;padding:4px 12px;font-size:13.5px}</style>"""


def tabs(on):
    return f'<div class=tabs><a href="/local" class="{"on" if on == "heat" else ""}">Rank heatmap</a><a href="/local/finder" class="{"on" if on == "find" else ""}">Businesses without a website</a></div>'


def _delta(now, was, lower_better):
    if now is None or was is None:
        return ""
    d = round(now - was, 1)
    if not d:
        return '<small class=hint>no change</small>'
    good = d < 0 if lower_better else d > 0
    return f'<small class="{"up" if good else "down"}">{"+" if d > 0 else ""}{d} since last</small>'


def heatmap_html(site="", flash="", job=""):
    sites = A.list_sites()
    site = site if site in sites else (sites[0] if sites else "")
    key_ok = bool(os.environ.get("GOOGLE_PLACES_API_KEY"))
    body = [flash, '<h1>Local</h1><p class=sub>See how you rank on Google Maps around your business, and find nearby businesses that still have no website.</p>', CSS, tabs("heat")]
    if not sites:
        body.append('<div class=card>Add your website on the Sites page first.</div>')
        return A.page("Local", "".join(body), "/local")
    if not key_ok:
        body.append('''<div class=card><h2>Turn on the free heatmap</h2><p>The heatmap uses Google's Places API. The search it needs is free with no monthly cap; competitor names use a free allowance of 5,000 a month.</p>
<ol class=hint><li>Go to <a href="https://console.cloud.google.com/" target=_blank rel=noopener>console.cloud.google.com</a>, create a project, and turn on billing (Google asks for a card even for free use).</li>
<li>Open <b>APIs &amp; Services &gt; Library</b>, search for <b>Places API (New)</b> and enable it.</li>
<li>Open <b>Credentials &gt; Create credentials &gt; API key</b>. Restrict the key to Places API (New).</li>
<li>Paste it on the <a href="/connections">Connections</a> page as "Google Places API key".</li></ol>
<p class=hint>Optional: set a daily quota in Google Cloud so a mistake can never cost money.</p></div>''')
    cfg = A.get_cfg(site) or {}
    b = cfg.get("business") or {}
    opts = "".join(f'<option{" selected" if s == site else ""}>{e(s)}</option>' for s in sites)
    j = JOBS.get(job) or busy("heat", site)
    if j and j["status"] == "running":
        body.append(running_html(j))
    elif j and j["status"] == "error":
        body.append(f'<div class="flash err">Heatmap failed: {e(j.get("error"))}</div>')
    kws = "\n".join(b.get("grid_keywords") or [])
    body.append(f'''<form class=card method=post action="/local/heatmap"><div class=two>
<div><label>Site</label><select name=site onchange="location='/local?site='+encodeURIComponent(this.value)">{opts}</select>
<small>Uses the business name and address from this site's <a href="/site/{e(site)}/settings">Settings</a>.</small></div>
<div><label>Keywords <small>one per line, up to 5</small></label><textarea name=keywords style="min-height:70px" placeholder="plumber&#10;emergency plumber">{e(kws)}</textarea></div>
<div><label>Grid</label><select name=size>{"".join(f'<option value={n}{" selected" if n == int(b.get("grid_size") or 7) else ""}>{n} x {n} ({n * n} points)</option>' for n in (3, 5, 7, 9))}</select></div>
<div><label>Miles between points</label><input type=number step=0.1 min=0.1 max=20 name=miles value="{e(b.get("grid_miles") or 1)}"></div>
</div><div class=row><button class=primary {"disabled" if not key_ok else ""}>Run heatmap now</button></div>
<small>Free with Google Places. It also runs with every weekly scan. Takes about a minute.</small></form>''')
    H = seo_local.latest_heatmap(A.site_dir(site))
    if H:
        body.append(LEAFLET)
        heat = json.dumps({k: H.get(k) for k in ("grids", "points", "center", "depth")}).replace("</", "<\\/")
        body.append(f"<script>window.__HEAT={heat};</script>")
        for i, g in enumerate(H.get("grids") or []):
            p = g.get("prev") or {}
            comps = "".join(f'<tr><td>{e(c["name"])}<div class=hint>{e(c.get("address"))}</div></td><td>{c["top3_pct"]}%</td></tr>' for c in g.get("competitors") or [])
            body.append(f'''<div class=card><h2>{e(g["keyword"])}</h2>
<div class=kp><div><span class=hint>Avg. rank where found</span><b>{g.get("arp") or "—"}</b>{_delta(g.get("arp"), p.get("arp"), True)}</div>
<div><span class=hint>Avg. total rank</span><b>{g.get("atrp") or "—"}</b>{_delta(g.get("atrp"), p.get("atrp"), True)}</div>
<div><span class=hint>Share of local voice (top 3)</span><b>{g.get("solv", 0)}%</b>{_delta(g.get("solv"), p.get("solv"), False)}</div>
<div><span class=hint>Points in top 10</span><b>{g.get("top10", 0)}%</b>{_delta(g.get("top10"), p.get("top10"), False)}</div>
<div><span class=hint>Points where you show</span><b>{g.get("found", 0)}/{len(H.get("points") or [])}</b></div></div>
<div class=heatmap data-i="{i}"><noscript>Map needs JavaScript.</noscript></div>
{f'<p class=hint>Error on some points: {e(g["error"])}</p>' if g.get("error") else ""}
{f'<h3 style="font-size:15px;margin:14px 0 4px">Who takes the top 3 most often</h3><div class=tw><table><thead><tr><th>Business</th><th>In top 3 at</th></tr></thead><tbody>{comps}</tbody></table></div>' if comps else ""}</div>''')
        body.append(f'<p class=hint>Checked {e((H.get("checked_at") or "").replace("T", " "))} with {e(H.get("engine_label", ""))}. Green = top 3, red = not in the top {H.get("depth", 20)}. Black ring = your business. {e(H.get("note", ""))}</p>')
        body.append(MAP_JS)
    elif key_ok:
        body.append('<div class=card><p class=hint>No heatmap yet for this site. Press <b>Run heatmap now</b>.</p></div>')
    body.append(POLL)
    return A.page("Local", "".join(body), "/local")


def run_heatmap(f):
    g = lambda k, d="": (f.get(k, [d])[0] or "").strip()
    site = g("site")
    if not A.get_cfg(site):
        raise ValueError("Unknown site")
    j = busy("heat", site)
    if j:
        return site, j["id"]
    kws = [x.strip() for x in g("keywords").splitlines() if x.strip()][:5]
    c = A.raw_cfg(site)
    b = c.setdefault("business", {})
    if kws:
        b["grid_keywords"] = kws
    try:
        b["grid_size"] = int(g("size") or 7)
        b["grid_miles"] = float(g("miles") or 1)
    except ValueError:
        pass
    A.save_cfg(site, c)

    def work(log):
        cfg = A.get_cfg(site)
        res = seo_local.google_grid(cfg, log)
        if not res.get("enabled"):
            raise RuntimeError(res.get("reason"))
        return seo_local.save_history(A.site_dir(site), res)
    return site, start("heat", work, key=site, label=f"Building the heatmap for {site}")


# ------------------------------------------------------------------------------------------------
# No-website finder
# ------------------------------------------------------------------------------------------------
def store_path():
    return os.path.join(ldir(), "prospects.json")


def load_store():
    try:
        return json.load(open(store_path(), encoding="utf-8"))
    except Exception:
        return {"search": None, "rows": {}}


def save_store(s):
    os.makedirs(ldir(), exist_ok=True)
    tmp = store_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(s, fh)
    os.replace(tmp, store_path())


def finder_html(flash="", job=""):
    s = load_store()
    srch = s.get("search") or {}
    key_ok = bool(os.environ.get("GOOGLE_PLACES_API_KEY"))
    body = [flash, '<h1>Local</h1><p class=sub>See how you rank on Google Maps around your business, and find nearby businesses that still have no website.</p>', CSS, tabs("find")]
    for jid, j in list(JOBS.items()):
        if j["kind"] in ("find", "page", "crm") and (j["status"] == "running" or jid == job):
            body.append(running_html(j) if j["status"] == "running" else (f'<div class="flash err">{e(j.get("label"))} failed: {e(j.get("error"))}</div>' if j["status"] == "error" else ""))
    src = srch.get("source_choice") or "auto"
    body.append(f'''<form class=card method=post action="/local/find"><div class=two>
<div><label>ZIP code or town</label><input type=text name=where required value="{e(srch.get("where", ""))}" placeholder="06484"></div>
<div><label>Radius (miles)</label><input type=number name=radius min=0.5 max=25 step=0.5 value="{e(srch.get("radius_miles", 3))}"></div>
<div><label>Type of business <small>{"required for Google" if key_ok else "optional"}</small></label><input type=text name=category value="{e(srch.get("category", ""))}" placeholder="plumber, hair salon, landscaping, restaurant…"></div>
<div><label>Search with</label><select name=source>
<option value=auto{" selected" if src == "auto" else ""}>Best available ({"Google" if key_ok else "OpenStreetMap"})</option>
<option value=osm{" selected" if src == "osm" else ""}>OpenStreetMap (free, no key)</option>
<option value=google{" selected" if src == "google" else ""}{"" if key_ok else " disabled"}>Google Places (1,000 free searches a month{"" if key_ok else "; add key on Connections"})</option></select></div>
</div><div class=row><button class=primary>Find businesses</button></div>
<small>Lists businesses in the area whose listing has no website. Then make a draft home page for any of them{" with Claude" if os.environ.get("ANTHROPIC_API_KEY") else " (add the Anthropic key on Connections for AI-written pages; a clean template is used until then)"}, and add them to Zoho CRM as a lead.</small></form>''')
    ids = srch.get("ids") or []
    rows = [s["rows"][i] for i in ids if i in s["rows"]]
    if srch:
        zoho = bool(os.environ.get("ZOHO_REFRESH_TOKEN"))
        zoho_attr = "" if zoho else 'disabled title="Connect Zoho on Connections"'
        tr = []
        for r in rows:
            rid = e(r["id"])
            pg = r.get("page")
            act = (f'<a class=btn href="/local/preview/{e(pg)}">Open page</a> <a class=btn href="/local/pages/{e(pg)}?dl=1">Download</a> '
                   f'<form method=post action="/local/page"><input type=hidden name=id value="{rid}"><button title="Write it again">Redo</button></form>') if pg else \
                  f'<form method=post action="/local/page"><input type=hidden name=id value="{rid}"><button class=primary>Make home page</button></form>'
            crm = (f'<span class="pill good">In Zoho</span>' if r.get("crm_id") else
                   f'<form method=post action="/local/crm"><input type=hidden name=id value="{rid}"><button {zoho_attr}>Add to Zoho</button></form>')
            meta = " · ".join(x for x in [e(r.get("category")), f'{r["distance_mi"]} mi' if r.get("distance_mi") is not None else "",
                                          f'{r["rating"]}★ ({r.get("reviews") or 0})' if r.get("rating") else ""] if x)
            tr.append(f'''<tr><td><b>{e(r.get("name"))}</b><div class=hint>{meta}</div></td><td>{e(r.get("address")) or '<span class=hint>—</span>'}</td>
<td>{e(r.get("phone")) or '<span class=hint>—</span>'}{f'<div class=hint>{e(r["email"])}</div>' if r.get("email") else ""}</td>
<td><a href="{e(r.get("map_url"))}" target=_blank rel=noopener>{e(r.get("source"))}</a>{f'<div class=hint>{e(r["page_how"])}</div>' if r.get("page_how") else ""}</td><td>{act} {crm}</td></tr>''')
        body.append(f'''<div class="card tw"><div class=row style="justify-content:space-between;margin:0 0 6px"><h2 style="margin:0">{len(rows)} business{"es" if len(rows) != 1 else ""} with no website</h2>
{'<a class=btn href="/local/prospects.csv">Download CSV</a>' if rows else ''}</div>
<p class=hint>{e(srch.get("label", ""))} · {e(srch.get("radius_miles"))} mi{(" · " + e(srch.get("category"))) if srch.get("category") else ""} · {e((srch.get("searched_at") or "").replace("T", " "))}. {e(srch.get("note", ""))}</p>
{('<table><thead><tr><th>Business</th><th>Address</th><th>Phone</th><th>Listing</th><th></th></tr></thead><tbody>' + "".join(tr) + '</tbody></table>') if rows else '<p class=hint>Nothing found. Try a bigger radius, a broader type, or the other source.</p>'}</div>''')
    body.append(POLL)
    return A.page("Local", "".join(body), "/local")


def run_find(f):
    g = lambda k, d="": (f.get(k, [d])[0] or "").strip()
    where, radius, cat, src = g("where"), g("radius") or "3", g("category"), g("source") or "auto"
    if not where:
        raise ValueError("Enter a ZIP code or town.")

    def work(log):
        res = seo_local.find_no_website(where, float(radius), cat, src, log)
        with LOCK:
            s = load_store()
            for r in res["rows"]:
                old = s["rows"].get(r["id"]) or {}
                s["rows"][r["id"]] = {**r, **{k: old[k] for k in ("page", "page_how", "crm_id") if k in old}}
            s["search"] = {**{k: v for k, v in res.items() if k != "rows"}, "source_choice": src, "ids": [r["id"] for r in res["rows"]]}
            save_store(s)
        return len(res["rows"])
    return start("find", work, label=f"Searching around {where}")


def run_page(f):
    rid = (f.get("id", [""])[0] or "").strip()
    s = load_store()
    r = s["rows"].get(rid)
    if not r:
        raise ValueError("That business is no longer in the list. Search again.")
    j = next((x for x in JOBS.values() if x["kind"] == "page" and x.get("key") == rid and x["status"] == "running"), None)
    if j:
        return j["id"]

    def work(log):
        log("Writing the page")
        doc, how = seo_local.generate_page(r, log)
        name = f'{seo_local.slug(r.get("name"))}-{hashlib.sha1(rid.encode()).hexdigest()[:6]}.html'
        with open(os.path.join(pages_dir(), name), "w", encoding="utf-8") as fh:
            fh.write(doc)
        with LOCK:
            s2 = load_store()
            if rid in s2["rows"]:
                s2["rows"][rid].update(page=name, page_how=f"Page by {how}")
                save_store(s2)
        return name
    return start("page", work, key=rid, label=f"Writing a home page for {r.get('name')}")


def run_crm(f):
    rid = (f.get("id", [""])[0] or "").strip()
    s = load_store()
    r = s["rows"].get(rid)
    if not r:
        raise ValueError("That business is no longer in the list.")

    def work(log):
        base = os.environ.get("APP_URL", "").rstrip("/")
        url = f"{base}/local/pages/{r['page']}" if base and r.get("page") else ""
        cid = seo_local.to_crm(r, url, log)
        with LOCK:
            s2 = load_store()
            s2["rows"][rid]["crm_id"] = cid or "added"
            save_store(s2)
        return cid
    return start("crm", work, key=rid, label=f"Adding {r.get('name')} to Zoho CRM")


def prospects_csv():
    import csv
    import io
    s = load_store()
    rows = [s["rows"][i] for i in (s.get("search") or {}).get("ids", []) if i in s["rows"]]
    out = io.StringIO()
    cols = ["name", "category", "address", "phone", "email", "distance_mi", "rating", "reviews", "source", "map_url", "page", "crm_id"]
    w = csv.DictWriter(out, cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("'" + str(v) if isinstance(v, str) and v[:1] in "=+-@" else v) for k, v in r.items() if k in cols})
    return out.getvalue()


def serve_page(name, download):
    """Generated pages are served sandboxed (no scripts, own origin) so nothing in them can touch the app."""
    if not re.fullmatch(r"[a-z0-9-]+\.html", name):
        return None
    fp = os.path.join(pages_dir(), name)
    if not os.path.isfile(fp):
        return None
    h = {"Content-Security-Policy": "sandbox allow-popups allow-popups-to-escape-sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                                    "form-action 'none'; frame-ancestors 'self'",
         "X-Frame-Options": "SAMEORIGIN", "X-Content-Type-Options": "nosniff"}
    if download:
        h["Content-Disposition"] = f'attachment; filename="{name}"'
    return open(fp, "rb").read(), h


def preview_html(name):
    """The generated page inside the app: a bar with Back to finder, Download and Open in new tab, the page framed below."""
    if not re.fullmatch(r"[a-z0-9-]+\.html", name) or not os.path.isfile(os.path.join(pages_dir(), name)):
        return None
    row = next((r for r in load_store()["rows"].values() if r.get("page") == name), {})
    title = row.get("name") or name
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Preview: {e(title)}</title><style>*{{box-sizing:border-box}}html,body{{margin:0;height:100%}}body{{display:flex;flex-direction:column;font:15px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f6f7f9;color:#14171c}}
.bar{{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:10px 16px;background:#fff;border-bottom:1px solid #e1e4e8}}.bar b{{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.bar a{{display:inline-flex;align-items:center;min-height:36px;padding:6px 14px;border-radius:99px;border:1px solid #d0d5db;color:#14171c;text-decoration:none;font-weight:600;background:#fff}}
.bar a.back{{background:#1f6feb;border-color:#1f6feb;color:#fff}}.bar a:focus-visible{{outline:3px solid #1f6feb;outline-offset:2px}}.bar small{{color:#5b6573}}
iframe{{flex:1;width:100%;border:0;background:#fff}}</style></head><body>
<div class=bar><a class=back href="/local/finder">&larr; Back to finder</a><b>{e(title)} <small>draft home page{(" · " + e(row["page_how"])) if row.get("page_how") else ""}</small></b>
<a href="/local/pages/{e(name)}?dl=1">Download</a><a href="/local/pages/{e(name)}" target=_blank rel=noopener>Open in new tab</a></div>
<iframe src="/local/pages/{e(name)}" title="Draft home page for {e(title)}" sandbox="allow-popups allow-popups-to-escape-sandbox"></iframe>
</body></html>'''


# ------------------------------------------------------------------------------------------------
# routing hooks used by app.py
# ------------------------------------------------------------------------------------------------
def get(handler, path, q):
    if path == "/local":
        return handler.send(heatmap_html((q.get("site") or [""])[0], job=(q.get("job") or [""])[0]))
    if path == "/local/finder":
        return handler.send(finder_html(job=(q.get("job") or [""])[0]))
    if path == "/local/prospects.csv":
        return handler.send(prospects_csv(), "text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=no-website-businesses.csv"})
    m = re.match(r"^/api/local-job/([0-9a-f]+)$", path)
    if m:
        return handler.send(json.dumps(job_json(m.group(1))), "application/json")
    m = re.match(r"^/local/preview/([\w.-]+)$", path)
    if m:
        doc = preview_html(m.group(1))
        if doc:
            return handler.send(doc)
    m = re.match(r"^/local/pages/([\w.-]+)$", path)
    if m:
        r = serve_page(m.group(1), (q.get("dl") or [""])[0] == "1")
        if r:
            return handler.send(r[0], "text/html; charset=utf-8", headers=r[1])
    return False


def post(handler, path, f):
    if path == "/local/heatmap":
        site, jid = run_heatmap(f)
        return handler.redirect(f"/local?site={site}&job={jid}")
    if path == "/local/find":
        return handler.redirect(f"/local/finder?job={run_find(f)}")
    if path == "/local/page":
        return handler.redirect(f"/local/finder?job={run_page(f)}")
    if path == "/local/crm":
        return handler.redirect(f"/local/finder?job={run_crm(f)}")
    return False
