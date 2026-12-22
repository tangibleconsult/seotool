"""
Local pages for Google Business Profile, reviews and citations:
  /local/profile    insights (views, calls, website clicks, directions) and posts: draft with Claude, schedule, publish
  /local/reviews    reviews with alerts for new ones, AI-drafted replies, reply from here (API) or copy, review requests by email
  /local/citations  the listings to have, a copy-and-paste submission kit, and a tracker
"""

from __future__ import annotations

import datetime as dt
import os
import re
import urllib.parse

import seo_citations
import seo_gbp

A = None
L = None  # local_app, for the shared tabs, CSS, background jobs


def init(app_module, local_module):
    global A, L
    A, L = app_module, local_module


def e(s):
    return A.e(s)


def _site(q):
    sites = A.list_sites()
    s = (q.get("site") or [""])[0]
    return s if s in sites else (sites[0] if sites else "")


def _head(on, site, flash=""):
    sites = A.list_sites()
    opts = "".join(f'<option{" selected" if s == site else ""}>{e(s)}</option>' for s in sites)
    pick = (f'<form method=get style="margin:0 0 14px" class=row><label style="margin:0;align-self:center">Site</label>'
            f'<select name=site onchange="this.form.submit()" style="max-width:320px">{opts}</select><noscript><button>Show</button></noscript></form>') if len(sites) > 1 else ""
    return (flash + '<h1>Local</h1><p class=sub>Everything that decides how you show up on Google Maps: your rank around town, your Google profile, reviews and listings.</p>'
            + L.CSS + L.tabs(on, site) + pick)


def _flash(q):
    ok, err = (q.get("ok") or [""])[0], (q.get("err") or [""])[0]
    return f'<div class="flash err">{e(err)}</div>' if err else (f'<div class=flash>{e(ok)}</div>' if ok else "")


def _setup_card():
    return '''<div class=card><h2>Connect your Google Business Profile</h2><p>Insights, posting and replying to reviews use Google's Business Profile APIs. Reviews and your rating also work with just the Google Places key.</p>
<ol class=hint><li>In <a href="https://console.cloud.google.com/" target=_blank rel=noopener>Google Cloud</a>, use the same project as your Places key. Request Business Profile API access (search "GBP API access request"); Google usually approves in a few days.</li>
<li>Once approved, enable <b>My Business Account Management API</b>, <b>My Business Business Information API</b>, <b>Business Profile Performance API</b> and <b>Google My Business API</b>.</li>
<li>APIs &amp; Services &gt; Credentials &gt; Create OAuth client ID (type <b>Web application</b>), with redirect URI <code>https://developers.google.com/oauthplayground</code>.</li>
<li>At <a href="https://developers.google.com/oauthplayground" target=_blank rel=noopener>OAuth Playground</a>, open the gear, tick "Use your own OAuth credentials" and paste the client ID and secret. Authorize the scope <code>https://www.googleapis.com/auth/business.manage</code> with the Google account that manages your profile, then "Exchange authorization code for tokens".</li>
<li>Paste the client ID, client secret and refresh token on <a href="/connections">Connections</a>.</li></ol></div>'''


# ------------------------------------------------------------------------------------------------
# Google profile: insights + posts
# ------------------------------------------------------------------------------------------------
def profile_html(q):
    site = _site(q)
    body = [_head("profile", site, _flash(q))]
    if not site:
        return A.page("Local", "".join(body) + '<div class=card>Add your website on the Sites page first.</div>', "/local")
    sd = A.site_dir(site)
    g = seo_gbp.chosen(sd)
    api = seo_gbp.api_ready()
    if not api:
        body.append(_setup_card())
    elif not g.get("location"):
        try:
            locs = seo_gbp.list_locations()
            opts = "".join(f'<option value="{e(x["account"])}|{e(x["location"])}|{e(x["place_id"])}|{e(x["title"])}">{e(x["title"])} · {e(x["address"])}</option>' for x in locs)
            body.append(f'<form method=post action="/local/profile/choose" class=card><input type=hidden name=site value="{e(site)}"><h2>Which profile is {e(site)}?</h2>'
                        f'<select name=loc>{opts}</select><div class=row><button class=primary>Use this profile</button></div></form>' if locs else
                        '<div class="flash err">Google returned no profiles for this account. Sign in to the OAuth Playground with the account that manages your profile.</div>')
        except Exception as ex:
            body.append(f'<div class="flash err">{e(ex)}</div>')
    if api and g.get("location"):
        ins = g.get("insights")
        if ins:
            def pct(n, b):
                if not b:
                    return ""
                d = round(100 * (n - b) / b)
                return f'<small class="{"up" if d >= 0 else "down"}">{"+" if d >= 0 else ""}{d}% vs previous {ins["days"]} days</small>'
            tiles = "".join(f'<div><span class=hint>{e(m["label"])}</span><b>{m["now"]:,}</b>{pct(m["now"], m["before"])}</div>' for m in ins["metrics"] if m["now"] or m["before"])
            body.append(f'<div class=card><h2>Last {ins["days"]} days on Google · {e(g.get("title"))}</h2><div class=kp>{tiles or "<div>No activity recorded yet.</div>"}</div>'
                        f'<p class=hint>{e(ins["from"])} to {e(ins["to"])} (Google reports with a 2-day delay). Checked {e(ins["checked_at"].replace("T", " "))}.</p>'
                        f'<form method=post action="/local/profile/insights"><input type=hidden name=site value="{e(site)}"><button>Refresh</button></form></div>')
        else:
            body.append(f'<div class=card><h2>{e(g.get("title"))}</h2><form method=post action="/local/profile/insights"><input type=hidden name=site value="{e(site)}">'
                        f'<button class=primary>Get insights</button></form></div>')
    # posts (drafting works without the API: copy them into Google by hand)
    ps = sorted(seo_gbp.posts(sd), key=lambda p: (p.get("status") != "Draft", p.get("when") or p.get("created")), reverse=False)
    rows = []
    for p in ps:
        pid = e(p["id"])
        when = (p.get("when") or "").replace("T", " ")
        st = p.get("status") or "Draft"
        pill = {"Published": "good", "Scheduled": "warn", "Failed": "bad"}.get(st, "")
        rows.append(f'''<details class=card><summary><b>{e(p.get("title") or p["text"][:60])}</b> <span class="pill {pill}">{e(st)}{(" · " + e(when)) if st == "Scheduled" else ""}{(" · " + e(p.get("published_at", "").replace("T", " "))) if st == "Published" else ""}</span></summary>
<form method=post action="/local/profile/post" class=two><input type=hidden name=site value="{e(site)}"><input type=hidden name=id value="{pid}">
<div><label>Title <small>used for events and offers</small></label><input type=text name=title value="{e(p.get("title"))}" maxlength=58></div>
<div><label>Type</label><select name=type>{"".join(f'<option value={k}{" selected" if k == p.get("type") else ""}>{v}</option>' for k, v in seo_gbp.POST_TYPES.items())}</select></div>
<div style="grid-column:1/-1"><label>Text <small>up to 1,500 characters</small></label><textarea name=text maxlength=1500 style="font-family:inherit;min-height:140px">{e(p["text"])}</textarea></div>
<div><label>Button</label><select name=cta>{"".join(f'<option value="{c}"{" selected" if c == p.get("cta") else ""}>{c.replace("_", " ").title() or "None"}</option>' for c in seo_gbp.CTAS)}</select></div>
<div><label>Button link</label><input type=text name=url value="{e(p.get("url") or "")}" placeholder="www.yoursite.com/page"></div>
<div><label>Photo URL <small>optional, a public image link</small></label><input type=text name=image_url value="{e(p.get("image_url"))}"></div>
<div><label>Publish at <small>blank = keep as draft</small></label><input type=datetime-local name=when value="{e((p.get("when") or "")[:16])}"></div>
{f'<div class="flash err" style="grid-column:1/-1">{e(p["error"])}</div>' if p.get("error") else ""}
<div class=row style="grid-column:1/-1"><button class=primary>Save</button>{f'<button name=now value=1 title="Publish to Google now">Publish now</button>' if api and g.get("location") and st != "Published" else ""}
<button formaction="/local/profile/delete" onclick="return confirm('Delete this post?')">Delete</button>{f'<a class=btn href="{e(p["search_url"])}" target=_blank rel=noopener>View on Google</a>' if p.get("search_url") else ""}</div></form></details>''')
    j = L.busy("posts", site)
    body.append(f'''<div class=card><h2>Posts</h2><p class=hint>Regular posts keep your profile active and give Google fresh text about your services. Draft them here, set a time, and the app publishes them{"" if api else " once the Business Profile API is connected (until then, copy them into Google)"}.</p>
{L.running_html(j) if j else ""}<form method=post action="/local/profile/draft" class=scan><input type=hidden name=site value="{e(site)}">
<input type=text name=topic placeholder="Optional topic, e.g. winter furnace check, new service, holiday hours"><button class=primary>Write 3 posts with Claude</button></form>
<form method=post action="/local/profile/post" style="margin-top:8px"><input type=hidden name=site value="{e(site)}"><input type=hidden name=text value="[Write your post]"><button>Blank post</button></form></div>''')
    body.append("".join(rows) or "")
    body.append(L.POLL)
    return A.page("Local", "".join(body), "/local")


# ------------------------------------------------------------------------------------------------
# Reviews
# ------------------------------------------------------------------------------------------------
def reviews_html(q):
    site = _site(q)
    body = [_head("reviews", site, _flash(q))]
    if not site:
        return A.page("Local", "".join(body) + '<div class=card>Add your website on the Sites page first.</div>', "/local")
    sd = A.site_dir(site)
    cfg = A.get_cfg(site) or {}
    st = seo_gbp.reviews_store(sd)
    api = seo_gbp.api_ready() and seo_gbp.chosen(sd).get("location")
    can = api or bool(os.environ.get("GOOGLE_PLACES_API_KEY"))
    j = L.busy("reviews", site)
    revs = sorted(st["reviews"].values(), key=lambda r: r.get("date") or "", reverse=True)
    unanswered = [r for r in revs if not r.get("reply")]
    low = [r for r in revs if r.get("rating") and r["rating"] <= 3 and not r.get("reply")]
    body.append(f'''<div class=card><div class=kp><div><span class=hint>Google rating</span><b>{st.get("rating") or "—"}</b></div><div><span class=hint>Reviews</span><b>{st.get("count") if st.get("count") is not None else "—"}</b></div>
<div><span class=hint>Waiting for a reply</span><b>{len(unanswered)}</b></div><div><span class=hint>1-3 stars, no reply</span><b>{len(low)}</b></div></div>
<p class=hint>{e(st.get("source") or "Not checked yet.")}{" · checked " + e(st["checked_at"].replace("T", " ")) if st.get("checked_at") else ""}. Reviews are checked every day; new ones are emailed to you (low ratings first) when email alerts are set up.</p>
{L.running_html(j) if j else ""}<form method=post action="/local/reviews/fetch"><input type=hidden name=site value="{e(site)}"><button class=primary {"" if can else "disabled title='Add the Google Places key or connect the Business Profile API'"}>Check reviews now</button></form></div>''')
    if not can:
        body.append(_setup_card())
    for r in revs[:200]:
        rid = e(r["id"])
        stars = "★" * int(r.get("rating") or 0) + "☆" * (5 - int(r.get("rating") or 0))
        if r.get("reply"):
            reply = f'<div class=hint style="margin-top:8px"><b>Your reply:</b> {e(r["reply"])}</div>'
        else:
            reply = f'''<form method=post action="/local/reviews/reply" style="margin-top:8px"><input type=hidden name=site value="{e(site)}"><input type=hidden name=id value="{rid}">
<textarea name=text style="font-family:inherit;min-height:90px" placeholder="Write a reply, or let Claude draft one">{e(r.get("draft"))}</textarea>
<div class=row><button formaction="/local/reviews/draft">{"Redraft" if r.get("draft") else "Draft a reply"} with Claude</button>
{'<button class=primary>Post reply to Google</button>' if api else '<span class=hint>Copy the reply, then answer the review in Google Maps or your Business Profile.</span>'}</div></form>'''
        body.append(f'''<div class=card><div class=row style="justify-content:space-between;margin:0"><b>{e(r.get("author"))}</b><span class=hint>{e(r.get("date"))}</span></div>
<div style="color:{"var(--bad)" if (r.get("rating") or 5) <= 3 else "var(--warn)"};letter-spacing:2px" aria-label="{r.get("rating")} stars">{stars}</div><p style="margin:6px 0">{e(r.get("text")) or '<span class=hint>(rating only, no text)</span>'}</p>{reply}</div>''')
    # review requests
    link = seo_gbp.review_link(sd, cfg)
    subj, msg = seo_gbp.default_request(cfg)
    lg = seo_gbp.requests_log(sd)
    sent30 = sum(1 for x in lg if x.get("status") == "Sent" and x["date"] >= (dt.datetime.now() - dt.timedelta(days=30)).isoformat())
    body.append(f'''<div class=card><h2>Ask customers for reviews</h2><p class=hint>Send your review link to recent customers. Google doesn't allow asking only happy customers or offering anything for a review, so this goes to everyone you list. Nobody is asked twice within 90 days.</p>
<label>Your review link</label><input type=text readonly value="{e(link) or "Check reviews once (or set your Google place ID in Settings) to get the link"}" onclick="this.select()">
<form method=post action="/local/reviews/request"><input type=hidden name=site value="{e(site)}">
<label>Customers <small>one per line: name, email</small></label><textarea name=people placeholder="Jane Smith, jane@example.com&#10;Tom Lee, tom@example.com"></textarea>
<label>Subject</label><input type=text name=subject value="{e(subj)}"><label>Message <small>{{first_name}} and {{link}} are filled in for each person</small></label>
<textarea name=body style="font-family:inherit;min-height:170px">{e(msg)}</textarea>
<div class=row><button class=primary {"" if os.environ.get("SMTP_HOST") and link else "disabled"}>Send requests</button><span class=hint>{sent30} sent in the last 30 days{"" if os.environ.get("SMTP_HOST") else " · set the email server on Connections to send"}</span></div></form></div>''')
    body.append(L.POLL)
    return A.page("Local", "".join(body), "/local")


# ------------------------------------------------------------------------------------------------
# Citations
# ------------------------------------------------------------------------------------------------
def citations_html(q):
    site = _site(q)
    body = [_head("citations", site, _flash(q))]
    if not site:
        return A.page("Local", "".join(body) + '<div class=card>Add your website on the Sites page first.</div>', "/local")
    cfg = A.get_cfg(site) or {}
    sd = A.site_dir(site)
    path = A.csv_path(site, "accounts")

    def load():
        import csv
        if not os.path.exists(path):
            return []
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    items = seo_citations.tracker(cfg, sd, load)
    k = seo_citations.kit(cfg, sd)
    missing = [n for n, v in k[:7] if not v]
    done = sum(i["status"] == "Live" for i in items)
    sub = sum(i["status"] in ("Submitted", "Pending review") for i in items)
    copy = ('<button type=button onclick="navigator.clipboard.writeText(document.getElementById(\'k{i}\').innerText);'
            'this.textContent=\'Copied\'">Copy</button>')
    kit_rows = "".join(f'<tr><th style="width:170px">{e(n)}</th><td><span id="k{i}">{e(v) or "<span class=hint>not set</span>"}</span></td>'
                       f'<td>{copy.replace("{i}", str(i)) if v else ""}</td></tr>' for i, (n, v) in enumerate(k))
    body.append(f'''<div class=card><div class=kp><div><span class=hint>Listings for this business</span><b>{len(items)}</b></div><div><span class=hint>Live</span><b>{done}</b></div>
<div><span class=hint>Submitted, waiting</span><b>{sub}</b></div><div><span class=hint>To do</span><b>{len(items) - done - sub}</b></div></div></div>
<div class="card tw"><h2>Submission kit</h2><p class=hint>Paste exactly the same details everywhere: matching name, address and phone is what makes listings count.{f' Fill in {", ".join(missing)} in <a href="/site/{e(site)}/settings#local">Settings</a> first.' if missing else ""}</p>
<table><tbody>{kit_rows}</tbody></table><form method=post action="/local/citations/kit" style="margin-top:10px"><input type=hidden name=site value="{e(site)}"><button>Rewrite descriptions{" with Claude" if os.environ.get("ANTHROPIC_API_KEY") else ""}</button></form></div>''')
    trs = []
    for i in items:
        stc = {"Live": "good", "Submitted": "warn", "Pending review": "warn"}.get(i["status"], "")
        trs.append(f'''<tr><td><b>{e(i["name"])}</b><div class=hint>{e(i["tier"])} · {e(i["cost"])}{(" · " + e(i["note"])) if i["note"] else ""}</div></td>
<td>{f'<a class=btn href="{e(i["url"])}" target=_blank rel=noopener>Open</a>' if i["url"] else ""}</td>
<td><form method=post action="/local/citations/status" class=row style="margin:0;flex-wrap:nowrap"><input type=hidden name=site value="{e(site)}"><input type=hidden name=name value="{e(i["name"])}"><input type=hidden name=url value="{e(i["url"])}">
<select name=status aria-label="Status">{"".join(f"<option{' selected' if s == i['status'] else ''}>{s}</option>" for s in ("To do", "Submitted", "Pending review", "Live", "Skip"))}</select>
<input type=text name=listing value="{e(i["live_link_url"])}" placeholder="Your listing's URL" aria-label="Listing URL"><button>Save</button></form><span class="pill {stc}">{e(i["status"])}</span>{(" " + e(i["date"])) if i["date"] else ""}</td></tr>''')
    body.append(f'''<div class="card tw"><h2>Where to list {e((cfg.get("business") or {}).get("name") or site)}</h2><p class=hint>Core listings first, then data aggregators (they feed hundreds of smaller sites), then general and industry directories. Paste your listing's URL once it's live and the weekly scan checks it still links to you.</p>
<table><thead><tr><th>Directory</th><th></th><th>Status</th></tr></thead><tbody>{"".join(trs)}</tbody></table>
<p class=hint>Rather have it done for you? Paid services: {"; ".join(f'<a href="{u}" target=_blank rel=noopener>{n}</a> ({c})' for n, u, c in seo_citations.SERVICES)}.</p></div>''')
    return A.page("Local", "".join(body), "/local")


# ------------------------------------------------------------------------------------------------
# routing
# ------------------------------------------------------------------------------------------------
def get(handler, path, q):
    if path == "/local/profile":
        return handler.send(profile_html(q))
    if path == "/local/reviews":
        return handler.send(reviews_html(q))
    if path == "/local/citations":
        return handler.send(citations_html(q))
    return False


def post(handler, path, f):
    g = lambda k: (f.get(k, [""])[0] or "").strip()
    site = g("site")
    if not A.get_cfg(site):
        return False
    sd = A.site_dir(site)
    cfg = A.get_cfg(site)
    page = {"profile": "/local/profile", "reviews": "/local/reviews", "citations": "/local/citations"}.get(path.split("/")[2], "/local")

    def back(ok="", err="", job=""):
        qs = urllib.parse.urlencode({k: v for k, v in (("site", site), ("ok", ok), ("err", err), ("job", job)) if v})
        return handler.redirect(f"{page}?{qs}")
    A.apply_secrets()
    try:
        if path == "/local/profile/choose":
            acc, loc, pid, title = (g("loc").split("|", 3) + ["", "", "", ""])[:4]
            seo_gbp.choose(sd, acc, loc, title, pid)
            return back("Profile linked.")
        if path == "/local/profile/insights":
            seo_gbp.fetch_insights(sd)
            return back("Insights updated.")
        if path == "/local/profile/draft":
            topic = g("topic")

            def work(log):
                n = 0
                for p in seo_gbp.draft_posts(cfg, topic, 3, log):
                    seo_gbp.save_post(sd, {"title": p["title"], "text": p["text"], "type": p["type"], "status": "Draft", "cta": "LEARN_MORE", "url": cfg.get("site")})
                    n += 1
                if not n:
                    raise RuntimeError("Claude isn't available (add the Anthropic key on Connections).")
            return back(job=L.start("posts", work, key=site, label="Claude is writing posts"))
        if path == "/local/profile/post":
            p = next((x for x in seo_gbp.posts(sd) if x["id"] == g("id")), {}) if g("id") else {}
            when = g("when")
            p.update(title=g("title") or p.get("title", ""), text=(f.get("text", [""])[0] or "").strip() or p.get("text", ""), type=g("type") or p.get("type") or "STANDARD",
                     cta=g("cta") if "cta" in f else p.get("cta", ""), url=A.full_url(g("url")) if "url" in f else p.get("url", ""), image_url=A.full_url(g("image_url")) if "image_url" in f else p.get("image_url", ""))
            if p.get("url") and not p["url"].startswith("https://"):
                return back(err="The button link must start with https://")
            if p.get("status") != "Published":
                p["status"], p["when"] = ("Scheduled", when) if when else ("Draft", "")
            p = seo_gbp.save_post(sd, p)
            if g("now") == "1":
                seo_gbp.publish(sd, p["id"])
                return back("Published to Google.")
            return back("Scheduled for " + when.replace("T", " ") if when else "Saved as a draft.")
        if path == "/local/profile/delete":
            seo_gbp.delete_post(sd, g("id"))
            return back("Post deleted.")
        if path == "/local/reviews/fetch":
            def work(log):
                new = seo_gbp.fetch_reviews(sd, cfg, log)
                log(f"{len(new)} new reviews")
            return back(job=L.start("reviews", work, key=site, label="Checking reviews"))
        if path == "/local/reviews/draft":
            seo_gbp.draft_reply(sd, cfg, g("id"))
            return back("Reply drafted. Read it, edit it, then post or copy it.")
        if path == "/local/reviews/reply":
            if not g("text"):
                return back(err="Write a reply first.")
            seo_gbp.post_reply(sd, g("id"), g("text"))
            return back("Reply posted on Google.")
        if path == "/local/reviews/request":
            people = []
            for line in f.get("people", [""])[0].splitlines():
                m = re.search(r"[^@\s,;<>]+@[^@\s,;<>]+\.[a-z]{2,}", line, re.I)
                if m:
                    people.append((line[:m.start()].strip(" ,;<\t"), m.group(0)))
            if not people:
                return back(err="Add at least one line like: Jane Smith, jane@example.com")
            sent, failed = seo_gbp.send_requests(sd, cfg, people, g("subject"), f.get("body", [""])[0], print)
            return back(f"Sent {sent} request{'s' if sent != 1 else ''}." + (f" Not sent: {'; '.join(failed[:5])}" if failed else ""))
        if path == "/local/citations/kit":
            seo_citations.kit(cfg, sd, rewrite=True)
            return back("Descriptions rewritten.")
        if path == "/local/citations/status":
            import seo_outreach
            p = A.csv_path(site, "accounts")
            if not os.path.exists(p):
                A.seed_csv(site, "accounts")
            seo_citations.set_status(p, seo_outreach.ACCOUNT_COLS, g("name"), g("url"), g("status") or "To do", A.full_url(g("listing")))
            return back(f"{g('name')}: {g('status')}.")
    except Exception as ex:
        return back(err=str(ex)[:300])
    return False


def daily(host, log=print):
    """Called by the app's scheduler: publish due posts, check reviews once a day, email new ones."""
    sd = A.site_dir(host)
    seo_gbp.publish_due(sd, log=log)
    st = seo_gbp.reviews_store(sd)
    last = st.get("checked_at")
    if not st.get("checked_at") and not os.path.exists(os.path.join(sd, "gbp.json")):
        return  # never set up for this site
    if last and dt.datetime.fromisoformat(last) > dt.datetime.now() - dt.timedelta(hours=22):
        return
    try:
        new = seo_gbp.fetch_reviews(sd, A.get_cfg(host) or {}, log)
    except Exception as ex:
        log(f"  Review check failed for {host}: {ex}")
        return
    if new:
        import seo_alerts
        new.sort(key=lambda r: r.get("rating") or 5)
        lines = "\n\n".join(f"{'★' * int(r.get('rating') or 0)} {r.get('author')}: {r.get('text') or '(no text)'}" for r in new)
        base = os.environ.get("APP_URL", "").rstrip("/")
        seo_alerts.send_email(f"{len(new)} new Google review{'s' if len(new) != 1 else ''} for {host}",
                              lines + (f"\n\nReply here: {base}/local/reviews?site={host}" if base else ""), log=log)
