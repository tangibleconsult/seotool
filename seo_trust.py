"""
Authorship and trust (E-E-A-T) checks, plus near-duplicate pages (the usual sign of mass-produced AI or template content).

Google's position: AI-assisted content is fine when it is helpful and accurate. What gets demoted is
mass-produced low-value pages ("scaled content abuse") and deception, such as invented authors or stock/AI faces
presented as real experts. These checks flag the risks; a person has to confirm them.
"""

from __future__ import annotations

import re
import urllib.parse

GENERIC = re.compile(r"^(admin(istrator)?|staff|editor(ial)?( team)?|team|webmaster|author|guest|marketing( team)?|content team|seo|user\d*|wordpress)$", re.I)
STOCK = re.compile(r"(shutterstock|istock|gettyimages|getty-|adobestock|stock-photo|stockphoto|depositphotos|dreamstime|123rf|pexels|unsplash|freepik|"
                   r"pixabay|generated|midjourney|dall-?e|stable-?diffusion|ai-?headshot|thispersondoesnotexist|placeholder|avatar-default|gravatar\.com/avatar/0)", re.I)
PERSON_IMG = re.compile(r"(author|team|staff|headshot|portrait|founder|ceo|owner|profile|bio|about|attorney|doctor|dr-|agent)", re.I)


def _names(v):
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [v.get("name")] if v.get("name") else []
    if isinstance(v, list):
        return [n for x in v for n in _names(x)]
    return []


def _shingles(t, k=5):
    w = re.findall(r"[a-z0-9']+", t.lower())
    return {" ".join(w[i:i + k]) for i in range(max(0, len(w) - k + 1))}


def trust(cfg, crawler, results, brand, make_issue, fix, log=print):
    pages = [p for p in crawler.pages.values() if p.get("is_html") and p.get("status") == 200]
    issues, checks = [], []
    check = lambda label, ok, detail="": checks.append({"label": label, "ok": bool(ok), "detail": detail})
    url_of = lambda p: p["final_url"]
    path = lambda p: urllib.parse.urlsplit(p["final_url"]).path.lower()

    about = next((p for p in pages if re.search(r"/(about|about-us|who-we-are|our-story|company)(/|\.|$)", path(p))), None)
    team = next((p for p in pages if re.search(r"/(team|our-team|people|staff|leadership|attorneys|doctors|agents|experts)(/|\.|$)", path(p))), None)
    check("About page", about, url_of(about) if about else "None found")
    check("Team / people page", team, url_of(team) if team else "None found")
    if not about:
        issues.append(make_issue("about_missing", "", fix("steps",
            f"Create /about/ with who runs {brand}, real names and photos, years of experience, credentials and licences, where you're based, "
            "and links to your LinkedIn profiles. Link it from the main menu and footer.")))

    # authors
    authors = {}
    for p in pages:
        found = []
        m = (p.get("meta") or {})
        found += _names(m.get("author")) + _names(m.get("article:author"))
        for o in p.get("jsonld", []):
            found += _names(o.get("author"))
            for g in o.get("@graph", []) if isinstance(o.get("@graph"), list) else []:
                found += _names(g.get("author"))
        for n in {x.strip() for x in found if x and isinstance(x, str) and not x.startswith("http")}:
            authors.setdefault(n, []).append(url_of(p))
    persons = {}
    for p in pages:
        for o in p.get("jsonld", []):
            objs = [o] + (o.get("@graph") if isinstance(o.get("@graph"), list) else [])
            for x in objs:
                for cand in [x] + ([x["author"]] if isinstance(x.get("author"), dict) else []):
                    if isinstance(cand, dict) and cand.get("@type") == "Person" and cand.get("name"):
                        persons.setdefault(cand["name"].strip(), set()).update([s for s in (cand.get("sameAs") or []) if isinstance(s, str)] if isinstance(cand.get("sameAs"), list)
                                                                              else [cand["sameAs"]] if isinstance(cand.get("sameAs"), str) else [])
    rows = []
    for name, urls in sorted(authors.items(), key=lambda kv: -len(kv[1])):
        low = name.lower()
        bio = next((p for p in pages if p["final_url"] not in urls[:1] and
                    (low in (p.get("title") or "").lower() or any(low in h.lower() for h in p.get("h1s", [])) or
                     re.sub(r"[^a-z0-9]+", "-", low).strip("-") in path(p))), None)
        generic = bool(GENERIC.match(name)) or (brand and low == brand.lower())
        same = sorted(persons.get(name, set()))
        rows.append({"name": name, "pages": len(urls), "example": urls[0], "bio": url_of(bio) if bio else None, "generic": generic, "profiles": same})
        if generic:
            issues.append(make_issue("author_generic", f"“{name}” on {len(urls)} page(s)", fix("steps",
                "Credit each article to the real person who wrote or reviewed it, with a short bio line and a link to their bio page. "
                "If AI drafted it, have a qualified person review and edit it and credit them as author or reviewer."), urls))
        elif not bio:
            issues.append(make_issue("author_no_bio", f"“{name}” on {len(urls)} page(s)", fix("steps",
                f"Create a bio page for {name}: real photo, role, years of experience, credentials, and links to LinkedIn. Link every byline to it."), urls))
        if not generic and name in persons and not same:
            issues.append(make_issue("author_no_profiles", f"“{name}”", fix("code",
                '"author": {"@type": "Person", "name": "' + name + '", "url": "' + (url_of(bio) if bio else crawler.origin + "/about/") +
                '", "jobTitle": "[Role]", "sameAs": ["https://www.linkedin.com/in/[profile]"]}', "Use this as the author in your Article schema.")))
    check("Every author has a bio page", authors and all(r["bio"] or r["generic"] for r in rows) and not any(r["generic"] for r in rows),
          f"{len(rows)} author name(s) found" if rows else "No author names found")

    # people photos that look like stock / AI
    flagged = []
    for p in pages:
        for src, alt in p.get("images", []):
            if PERSON_IMG.search(src + " " + (alt or "")) and STOCK.search(src):
                flagged.append(f"{src} on {url_of(p)}")
    flagged = list(dict.fromkeys(flagged))
    check("Team and author photos look original", not flagged, f"{len(flagged)} to verify" if flagged else "")
    if flagged:
        issues.append(make_issue("author_photo_verify", f"{len(flagged)} image(s) with stock or AI-generator names in people/author slots",
                                 fix("steps", "If these show people presented as your staff or authors, replace them with real photos of real team members. "
                                              "Stock images are fine for decoration, not as a person's face."), flagged))

    # near-duplicate pages
    sh = [(p, _shingles(p.get("text_sample", ""))) for p in pages if len(p.get("text_sample", "")) > 600]
    pairs = []
    for i in range(len(sh)):
        for j in range(i + 1, len(sh)):
            a, b = sh[i][1], sh[j][1]
            if not a or not b:
                continue
            sim = len(a & b) / len(a | b)
            if sim >= 0.7:
                pairs.append((sim, url_of(sh[i][0]), url_of(sh[j][0])))
        if len(pairs) > 200:
            break
    pairs.sort(reverse=True)
    check("No near-duplicate pages", not pairs, f"{len(pairs)} pair(s) over 70% identical" if pairs else "")
    if pairs:
        issues.append(make_issue("near_duplicate", f"{len(pairs)} pair(s) of pages share over 70% of their text",
                                 fix("steps", "Merge pages that serve the same purpose (301 the weaker one), or rewrite each so it has its own substance: "
                                              "local projects, team members, reviews, prices, photos and FAQs specific to that page."),
                                 [f"{round(s * 100)}%: {a} and {b}" for s, a, b in pairs]))
    score = round(100 * sum(c["ok"] for c in checks) / len(checks)) if checks else None
    return {"score": score, "checks": checks, "authors": rows, "about": url_of(about) if about else None, "team": url_of(team) if team else None,
            "duplicates": [{"similarity": round(s * 100), "a": a, "b": b} for s, a, b in pairs[:50]], "photos": flagged[:50], "issues": issues}
