"""
Per-site research pages:
  /site/<host>/competitors        compare your site with a competitor's: topics they cover that you don't, page types, depth,
                                  and (with DataForSEO) traffic and the keywords they rank for that you don't
  /site/<host>/content            content briefs for a keyword, built from the pages ranking on top
  /site/<host>/content/<id>       one brief, with the content grader (paste a draft or a page address, get a 0-100 score)
"""

from __future__ import annotations

import json
import os
import re
import secrets
import urllib.parse

import seo_research

A = None
L = None


def init(app_module, local_module):
    global A, L
    A, L = app_module, local_module


def e(s):
    return A.e(s)


def rdir(host):
    d = os.path.join(A.site_dir(host), "research")
    os.makedirs(d, exist_ok=True)
    return d


def _load(host, name, default):
    try:
        with open(os.path.join(rdir(host), name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(host, name, obj):
    p = os.path.join(rdir(host), name)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(p + ".tmp", p)


def _flash(q):
    ok, err = (q.get("ok") or [""])[0], (q.get("err") or [""])[0]
    return f'<div class="flash err">{e(err)}</div>' if err else (f'<div class=flash>{e(ok)}</div>' if ok else "")


def our_docs(host, log=print):
    docs = seo_research.load_index(A.REPORTS, host)
    if docs:
        return docs
    cfg = A.get_cfg(host) or {}
    log("Reading your site (scan it once to make this instant)")
    docs, _ = seo_research.crawl_docs(cfg.get("site") or "https://" + host, 60, log)
    return docs


# ------------------------------------------------------------------------------------------------
# competitors
# ------------------------------------------------------------------------------------------------
def competitors_html(host, q):
    cfg = A.get_cfg(host) or {}
    comps = _load(host, "competitors.json", {})
    j = L.busy("compare", host)
    listed = [c for c in cfg.get("competitors") or [] if not str(c).startswith("e.g.")]
    import seo_integrations
    paid = seo_integrations.dfs_ready()
    body = [_flash(q), f'<h1>Competitors · {e(host)}</h1><p class=sub>See what a competitor covers that you don\'t, and how their site is built. Free: the app reads up to 40 of their pages. With DataForSEO connected it adds their estimated Google traffic and the keywords they rank for that you don\'t (about 5 cents per comparison).</p>',
            A.site_nav(host, "competitors"), L.CSS]
    if j:
        body.append(L.running_html(j))
    opts = "".join(f'<option value="{e(c)}">' for c in listed)
    body.append(f'''<form method=post action="/site/{e(host)}/competitors" class="card scan"><input type=text name=url list=complist required placeholder="competitor.com" aria-label="Competitor website">
<datalist id=complist>{opts}</datalist><button class=primary>Compare</button></form>''' + (f'<p class=hint>From your Settings: {", ".join(e(c) for c in listed)}</p>' if listed else
            f'<p class=hint>Tip: list your main competitors in <a href="/site/{e(host)}/settings">Settings</a> and they\'re offered here and used for rank tracking.</p>'))
    for dom, c in sorted(comps.items(), key=lambda kv: kv[1].get("checked_at") or "", reverse=True):
        o, t = c["ours"], c["theirs"]
        kinds = sorted(set(o["kinds"]) | set(t["kinds"]))
        krows = "".join(f'<tr><td>{e(k)}</td><td class=num>{o["kinds"].get(k, 0)}</td><td class=num>{t["kinds"].get(k, 0)}</td></tr>' for k in kinds)
        p = c.get("paid") or {}
        paid_html = ""
        if p.get("error"):
            paid_html = f'<p class=hint>DataForSEO: {e(p["error"])}</p>'
        elif p:
            their = lambda k: f'<a href="{e(k["url"])}" target=_blank rel=noopener>their page</a>' if k.get("url") else ""
            gap = "".join(f'<tr><td><b>{e(k["keyword"])}</b></td><td class=num>{k.get("volume") or "—"}</td><td class=num>#{k.get("position")}</td><td>{their(k)}</td></tr>'
                          for k in p.get("keyword_gap", [])[:30])
            paid_html = (f'<h3 style="font-size:15px;margin:14px 0 6px">Google traffic estimate (DataForSEO)</h3><div class=kp><div><span class=hint>Your monthly visits</span><b>{(p["ours"].get("traffic") or 0):,}</b></div>'
                         f'<div><span class=hint>Theirs</span><b>{(p["theirs"].get("traffic") or 0):,}</b></div><div><span class=hint>Keywords you rank for</span><b>{(p["ours"].get("keywords") or 0):,}</b></div>'
                         f'<div><span class=hint>They rank for</span><b>{(p["theirs"].get("keywords") or 0):,}</b></div></div>'
                         + (f'<h3 style="font-size:15px;margin:14px 0 6px">Keywords they rank for (top 20) that you don\'t</h3><div class=tw><table><thead><tr><th>Keyword</th><th class=num>Searches/mo</th><th class=num>Their position</th><th></th></tr></thead><tbody>{gap}</tbody></table></div>' if gap else ""))
        gap_rows = "".join(f'<tr><td><b>{e(g["topic"])}</b></td><td class=num>{g["pages"]}</td><td><a href="{e(g["example"])}" target=_blank rel=noopener>{e(urllib.parse.urlsplit(g["example"]).path or "/")}</a></td>'
                           f'<td><form method=post action="/site/{e(host)}/content"><input type=hidden name=keyword value="{e(g["topic"])}"><button>Make a brief</button></form></td></tr>' for g in c["gap"][:30])
        body.append(f'''<details class=card open><summary><h2 style="display:inline">vs {e(dom)}</h2> <span class=hint>{e(c["checked_at"].replace("T", " "))}</span></summary>
<div class=kp><div><span class=hint>Pages read</span><b>{o["pages"]} / {t["pages"]}</b><small class=hint>you / them</small></div><div><span class=hint>Average words per page</span><b>{o["avg_words"]} / {t["avg_words"]}</b></div>
<div><span class=hint>Topics only they cover</span><b>{len(c["gap"])}</b></div><div><span class=hint>Topics you share</span><b>{len(c["shared"])}</b></div></div>
{paid_html}
<h3 style="font-size:15px;margin:14px 0 6px">Topics they have pages about that you don't</h3><p class=hint>From their titles and headings. Each is a page or section you could add; "Make a brief" researches what it should cover.</p>
{f'<div class=tw><table><thead><tr><th>Topic</th><th class=num>Their pages</th><th>Example</th><th></th></tr></thead><tbody>{gap_rows}</tbody></table></div>' if gap_rows else '<p class=hint>Nothing major: you cover the topics they do.</p>'}
<h3 style="font-size:15px;margin:14px 0 6px">Kinds of pages</h3><div class=tw><table><thead><tr><th>Type</th><th class=num>You</th><th class=num>Them</th></tr></thead><tbody>{krows}</tbody></table></div>
<p class=hint>Their structured data: {e(", ".join(t["schema"]) or "none")}. Yours: {e(", ".join(o["schema"]) or "none")}.</p>
<form method=post action="/site/{e(host)}/competitors/delete"><input type=hidden name=dom value="{e(dom)}"><button>Remove</button></form></details>''')
    if not comps and not j:
        body.append('<div class=card><p class=hint>No comparisons yet.</p></div>')
    if not paid:
        body.append('<p class=hint>Connect DataForSEO on <a href="/connections">Connections</a> for traffic estimates and the keyword gap.</p>')
    body.append(L.POLL)
    return A.page("Competitors", "".join(body), "/")


def run_compare(host, url):
    url = url.strip()
    if not re.match(r"^(https?://)?([\w-]+\.)+[a-z]{2,}", url, re.I):
        raise ValueError("Enter a website like competitor.com")
    if not url.startswith("http"):
        url = "https://" + url
    import seo_leads
    if not seo_leads.public_url(url):
        raise ValueError("That address isn't a public website.")
    if L.busy("compare", host):
        return

    def work(log):
        import seo_integrations as integ
        docs = our_docs(host, log)
        res = seo_research.compare(docs, url, log, integ.dfs if integ.dfs_ready() else None, host)
        comps = _load(host, "competitors.json", {})
        comps[res["competitor"]] = res
        _save(host, "competitors.json", comps)
    L.start("compare", work, key=host, label=f"Comparing with {url}")


# ------------------------------------------------------------------------------------------------
# content briefs + grader
# ------------------------------------------------------------------------------------------------
def content_html(host, q):
    briefs = _load(host, "briefs.json", {})
    j = L.busy("brief", host)
    import seo_integrations
    auto = bool(os.environ.get("SERPAPI_KEY")) or seo_integrations.dfs_ready()
    body = [_flash(q), f'<h1>Content · {e(host)}</h1><p class=sub>Plan pages that can outrank what\'s there now. A brief reads the pages ranking on top for a keyword and tells you the length, sections, terms and questions to cover; the grader scores your draft against it before you publish.</p>',
            A.site_nav(host, "content"), L.CSS]
    if j:
        body.append(L.running_html(j))
    body.append(f'''<form method=post action="/site/{e(host)}/content" class=card><div class=two>
<div><label>Keyword</label><input type=text name=keyword required placeholder="emergency plumber shelton ct"></div>
<div><label>Top-ranking pages <small>{"optional: found automatically" if auto else "paste 3-5, one per line (connect SerpApi or DataForSEO to find them automatically)"}</small></label>
<textarea name=urls placeholder="https://…" style="min-height:70px"></textarea></div></div>
<div class=row><button class=primary>Make a brief</button></div><small>{"Claude Opus 5.5 writes the outline (about 5 cents)." if os.environ.get("ANTHROPIC_API_KEY") else "Add the Anthropic key for an AI-written outline; the analysis works without it."}</small></form>''')
    rows = "".join(f'<tr><td><a href="/site/{e(host)}/content/{e(bid)}"><b>{e(b["keyword"])}</b></a></td><td class=num>{b["target_words"]}</td><td class=num>{len(b["sources"])}</td>'
                   f'<td class=num>{b.get("last_grade", {}).get("score", "—")}</td><td class=hint>{e(b["created"].replace("T", " "))}</td></tr>'
                   for bid, b in sorted(briefs.items(), key=lambda kv: kv[1]["created"], reverse=True))
    body.append(f'<div class="card tw"><h2>Briefs</h2><table><thead><tr><th>Keyword</th><th class=num>Target words</th><th class=num>Pages read</th><th class=num>Last grade</th><th>Made</th></tr></thead><tbody>{rows}</tbody></table></div>'
                if rows else '<div class=card><p class=hint>No briefs yet. Try a keyword from the Keywords tab of your report, or a topic from Competitors.</p></div>')
    body.append(L.POLL)
    return A.page("Content", "".join(body), "/")


def brief_html(host, bid, q, grade=None, draft="", url=""):
    briefs = _load(host, "briefs.json", {})
    b = briefs.get(bid)
    if not b:
        return None
    ai = b.get("ai") or {}
    terms = "".join(f'<span class=pill title="used on {t["pages"]} top pages">{e(t["term"])}</span> ' for t in b["terms"][:45])
    src = "".join(f'<tr><td><a href="{e(s["url"])}" target=_blank rel=noopener>{e(s["title"] or s["url"])}</a></td><td class=num>{s["words"]}</td><td class=num>{s["headings"]}</td></tr>' for s in b["sources"])
    outline = ""
    if ai:
        outline = (f'<div class=card><h2>Outline (Claude Opus 5.5)</h2><p><b>Title:</b> {e(ai.get("title"))}<br><b>Meta description:</b> {e(ai.get("meta_description"))}<br><b>H1:</b> {e(ai.get("h1"))}</p>'
                   f'<p><b>How to beat them:</b> {e(ai.get("angle"))}</p><ol>' + "".join(f'<li><b>{e(o["h2"])}</b><div class=hint>{e(o["note"])}</div></li>' for o in ai.get("outline") or []) + '</ol>'
                   + (f'<p><b>Internal links:</b> {", ".join(e(x) for x in ai.get("internal_links") or [])}</p>' if ai.get("internal_links") else "") + '</div>')
    g = grade or b.get("last_grade")
    gh = ""
    if g:
        col = "good" if g["score"] >= 80 else "warn" if g["score"] >= 60 else "bad"
        gh = (f'<div class=card><h2>Grade: <span class="pill {col}" style="font-size:20px">{g["score"]}/100</span></h2><div class=kp>'
              f'<div><span class=hint>Words</span><b>{g["words"]}</b><small class=hint>target {b["target_words"]}</small></div><div><span class=hint>Terms covered</span><b>{g["coverage"]}%</b></div>'
              f'<div><span class=hint>Subheadings</span><b>{g["headings"]}</b><small class=hint>target {b["target_headings"]}</small></div><div><span class=hint>Questions answered</span><b>{g["answered"]}/{g["questions"]}</b></div></div>'
              + ("<h3 style='font-size:15px'>To improve</h3><ul>" + "".join(f"<li>{e(t)}</li>" for t in g["tips"]) + "</ul>" if g["tips"] else "<p>Ready to publish.</p>")
              + (f'<p class=hint>Missing terms: {e(", ".join(g["missing"]))}</p>' if g["missing"] else "") + '</div>')
    body = f'''{_flash(q)}<p><a href="/site/{e(host)}/content">← All briefs</a></p><h1>{e(b["keyword"])}</h1><p class=sub>Brief made {e(b["created"].replace("T", " "))} from {len(b["sources"])} top-ranking pages.</p>
{A.site_nav(host, "content")}{L.CSS}
<div class=card><div class=kp><div><span class=hint>Target length</span><b>{b["target_words"]:,} words</b><small class=hint>top pages: {b["word_range"][0]:,}-{b["word_range"][1]:,}</small></div>
<div><span class=hint>Subheadings</span><b>about {b["target_headings"]}</b></div><div><span class=hint>Terms to use</span><b>{len(b["terms"])}</b></div><div><span class=hint>Questions</span><b>{len(b["questions"])}</b></div></div></div>
{outline}
<div class=card><h2>Terms the top pages use</h2><p class=hint>Use the ones that fit naturally. Hover for how many top pages use each.</p><div style="line-height:2.1">{terms}</div></div>
{f'<div class=card><h2>Sections most top pages have</h2><ul>{"".join(f"<li>{e(h)}</li>" for h in b["common_headings"])}</ul></div>' if b["common_headings"] else ""}
{f'<div class=card><h2>Questions to answer</h2><ul>{"".join(f"<li>{e(x)}</li>" for x in b["questions"])}</ul></div>' if b["questions"] else ""}
<div class="card tw"><h2>Pages read</h2><table><thead><tr><th>Page</th><th class=num>Words</th><th class=num>Subheadings</th></tr></thead><tbody>{src}</tbody></table></div>
<form method=post action="/site/{e(host)}/content/{e(bid)}/grade" class=card><h2>Grade a draft</h2><p class=hint>Paste the draft (use # and ## for headings if it's plain text) or a page address.</p>
<label>Page address <small>optional</small></label><input type=text name=url value="{e(url)}" placeholder="https://yoursite.com/new-page">
<label>Or paste the draft</label><textarea name=draft style="min-height:220px;font-family:inherit">{e(draft)}</textarea>
<div class=row><button class=primary>Grade it</button><button formaction="/site/{e(host)}/content/{e(bid)}/delete" formnovalidate onclick="return confirm('Delete this brief?')">Delete brief</button></div></form>{gh}'''
    return A.page(b["keyword"], body, "/")


def run_brief(host, keyword, urls):
    keyword = re.sub(r"\s+", " ", keyword.strip())[:120]
    if len(keyword) < 3:
        raise ValueError("Enter a keyword.")
    urls = [u.strip() for u in urls.splitlines() if re.match(r"^https?://", u.strip())][:6]
    import seo_leads
    urls = [u for u in urls if seo_leads.public_url(u)]
    cfg = A.get_cfg(host) or {}

    def work(log):
        b = seo_research.make_brief(keyword, cfg, our_docs(host, log) if seo_research.load_index(A.REPORTS, host) else [], urls, log)
        briefs = _load(host, "briefs.json", {})
        briefs[secrets.token_hex(4)] = b
        _save(host, "briefs.json", briefs)
    L.start("brief", work, key=host, label=f"Researching “{keyword}”")


# ------------------------------------------------------------------------------------------------
# routing
# ------------------------------------------------------------------------------------------------
def get(handler, host, rest, q):
    if rest == "competitors":
        return handler.send(competitors_html(host, q))
    if rest == "content":
        return handler.send(content_html(host, q))
    m = re.fullmatch(r"content/([0-9a-f]{8})", rest)
    if m:
        doc = brief_html(host, m.group(1), q)
        return handler.send(doc) if doc else handler.redirect(f"/site/{host}/content")
    return False


def post(handler, host, rest, f):
    g = lambda k: (f.get(k, [""])[0] or "").strip()
    qe = urllib.parse.quote
    A.apply_secrets()
    try:
        if rest == "competitors":
            run_compare(host, g("url"))
            return handler.redirect(f"/site/{host}/competitors")
        if rest == "competitors/delete":
            comps = _load(host, "competitors.json", {})
            comps.pop(g("dom"), None)
            _save(host, "competitors.json", comps)
            return handler.redirect(f"/site/{host}/competitors")
        if rest == "content":
            run_brief(host, g("keyword"), f.get("urls", [""])[0])
            return handler.redirect(f"/site/{host}/content")
        m = re.fullmatch(r"content/([0-9a-f]{8})/(grade|delete)", rest)
        if m:
            bid, what = m.groups()
            briefs = _load(host, "briefs.json", {})
            if bid not in briefs:
                return handler.redirect(f"/site/{host}/content")
            if what == "delete":
                briefs.pop(bid)
                _save(host, "briefs.json", briefs)
                return handler.redirect(f"/site/{host}/content?ok=" + qe("Brief deleted."))
            url, draft = g("url"), f.get("draft", [""])[0]
            if url:
                import seo_leads
                if not seo_leads.public_url(url):
                    raise ValueError("That address isn't a public website.")
            try:
                gr = seo_research.grade(briefs[bid], draft if not url else "", url)
            except Exception as ex:
                return handler.send(brief_html(host, bid, {"err": [str(ex)]}, draft=draft, url=url))
            briefs[bid]["last_grade"] = gr
            _save(host, "briefs.json", briefs)
            return handler.send(brief_html(host, bid, {}, gr, draft, url))
    except Exception as ex:
        page = "competitors" if rest.startswith("competitors") else "content"
        return handler.redirect(f"/site/{host}/{page}?err=" + qe(str(ex)[:300]))
    return False
