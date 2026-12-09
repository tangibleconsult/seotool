"""
AI answer tracking for seo_audit.py: does ChatGPT, Perplexity, Gemini or Google's AI Overview mention or cite you?

For each prompt a buyer might ask an AI assistant ("best roofer in Denver"), the tool asks each AI engine with web search
on, then records whether your business is named, whether your pages are cited, and which competitors are named or cited.

  Source                         How                                       Cost (approx.)
  ChatGPT, Perplexity, Gemini    DataForSEO AI Optimization, LLM Responses  $0.0006 per answer + the engine's token cost
  Google AI Overviews            From the weekly rank check (DataForSEO)    $0.002 per tracked keyword
  Claude (fallback)              Anthropic API with web search              a few cents per run; used when DataForSEO is not connected

Config ("ai_visibility" in seo_config.json, all optional):
  {"prompts": [...], "max_prompts": 10, "engines": ["chat_gpt", "perplexity", "gemini"],
   "models": {"chat_gpt": "gpt-4.1-mini", "perplexity": "sonar", "gemini": "gemini-2.5-flash"}, "ai_overview": true}
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import seo_integrations as integ

ENGINES = {"chat_gpt": "ChatGPT", "perplexity": "Perplexity", "gemini": "Gemini", "claude": "Claude"}
DEFAULT_MODELS = {"chat_gpt": "gpt-4.1-mini", "perplexity": "sonar", "gemini": "gemini-2.5-flash"}


def default_prompts(cfg, n=10):
    services = [s for s in (cfg.get("services") or []) if s][:4]
    loc = cfg.get("location") or ""
    loc = "" if loc.lower() in ("nationwide", "national") else loc
    where = f" in {loc}" if loc else ""
    out = []
    for s in services:
        out += [f"Who is the best {s} company{where}?", f"Recommend a reliable {s} provider{where}"]
    for s in services[:2]:
        out.append(f"How much does {s} cost{where}, and who should I call?")
    ind = cfg.get("industry")
    if ind:
        out.append(f"Top rated {ind} businesses{where}")
    return list(dict.fromkeys(out))[:n]


def _names(cfg, brand, domain):
    biz = cfg.get("business") or {}
    names = {n.lower() for n in (biz.get("name"), brand) if n and len(n) > 2}
    root = domain.lower().replace("www.", "").split(".")[0]
    if len(root) > 3:
        names.add(root)
    return names


def _comp_names(cfg, competitors):
    out = {}
    for c in (cfg.get("competitors") or []) + list(competitors or []):
        if not c or c.startswith("e.g."):
            continue
        d = integ._host(c) if "/" in c else c.lower().replace("www.", "")
        out[d] = d.split(".")[0]
    return out


def _judge(text, cites, names, dom, comps):
    low = (text or "").lower()
    mentioned = any(re.search(r"\b" + re.escape(n) + r"\b", low) for n in names) or dom in low
    our = [u for u in cites if integ._is_ours(u, dom)]
    cdom = Counter(integ._host(u) for u in cites if u)
    comp_hits = sorted({d for d, root in comps.items() if d in cdom or (len(root) > 3 and re.search(r"\b" + re.escape(root) + r"\b", low))})
    first = None
    if mentioned:
        pos = [low.find(n) for n in names if low.find(n) >= 0]
        first = min(pos) if pos else None
    return {"mentioned": mentioned, "cited": bool(our), "our_urls": our[:5], "competitors": comp_hits,
            "cited_domains": [d for d, _ in cdom.most_common(8)], "early": first is not None and first < len(low) / 3}


def _ask_dfs(engine, model, prompt, cfg):
    body = {"user_prompt": prompt[:500], "model_name": model, "web_search": True, "max_output_tokens": 1200}
    loc = cfg.get("location") or ""
    if engine == "chat_gpt" and loc and loc.lower() not in ("nationwide", "national"):
        body.update(web_search_country_iso_code="US", web_search_city=loc.split(",")[0].strip())
    t = integ.dfs(f"ai_optimization/{engine}/llm_responses/live", [body], timeout=180)["tasks"][0]
    if t.get("status_code") != 20000:
        raise RuntimeError(t.get("status_message"))
    res = (t.get("result") or [{}])[0]
    texts, cites = [], []
    for it in res.get("items") or []:
        for sec in it.get("sections") or []:
            texts.append(sec.get("text") or "")
            cites += [a.get("url") for a in (sec.get("annotations") or []) if a.get("url")]
        cites += [a.get("url") for a in (it.get("annotations") or []) if a.get("url")]
    cites += [r.get("url") for r in (res.get("search_results") or []) if r.get("url")]
    return "\n".join(texts), list(dict.fromkeys(cites))


def _ask_claude(prompt):
    import anthropic
    client = anthropic.Anthropic()
    msgs = [{"role": "user", "content": prompt}]
    for _ in range(3):
        resp = client.messages.create(model="claude-haiku-5-5", max_tokens=4000, output_config={"effort": "low"},
                                      tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 3}], messages=msgs)
        if resp.stop_reason != "pause_turn":
            break
        msgs = [msgs[0], {"role": "assistant", "content": resp.content}]
    if resp.stop_reason == "refusal":
        return "", []
    text, cites = [], []
    for b in resp.content:
        if b.type == "text":
            text.append(b.text)
            cites += [c.url for c in (getattr(b, "citations", None) or []) if getattr(c, "url", None)]
        elif b.type == "web_search_tool_result" and isinstance(b.content, list):
            cites += [r.url for r in b.content if getattr(r, "url", None)]
    return "\n".join(text), list(dict.fromkeys(cites))


def ai_visibility(cfg, domain, brand, tracked=None, competitors=None, log=print):
    av = cfg.get("ai_visibility") or {}
    if av.get("enabled") is False:
        return {"enabled": False, "reason": "Turned off in Settings."}
    prompts = [p for p in (av.get("prompts") or []) if p and not p.startswith("e.g.")] or default_prompts(cfg, int(av.get("max_prompts") or 10))
    prompts = prompts[:int(av.get("max_prompts") or 10)]
    dom = domain.lower().replace("www.", "")
    names, comps = _names(cfg, brand, dom), _comp_names(cfg, competitors)
    models = {**DEFAULT_MODELS, **(av.get("models") or {})}
    if integ.dfs_ready():
        engines = [e for e in (av.get("engines") or ["chat_gpt", "perplexity", "gemini"]) if e in ENGINES and e != "claude"]
        ask = lambda e, p: _ask_dfs(e, models[e], p, cfg)  # noqa: E731
    elif os.environ.get("ANTHROPIC_API_KEY"):
        engines = ["claude"]
        ask = lambda e, p: _ask_claude(p)  # noqa: E731
    else:
        engines, ask = [], None

    # Google AI Overviews come free with the weekly rank check
    aio_rows = []
    for r in (tracked or {}).get("keywords", []):
        a = r.get("ai_overview")
        if a is not None:
            aio_rows.append({"keyword": r["keyword"], "cited": a["cited"], "our_urls": a["our_urls"], "domains": a["domains"],
                             "competitors": sorted(d for d in comps if d in a["domains"])})

    if not prompts or (not engines and not aio_rows):
        return {"enabled": False, "prompts": prompts,
                "reason": "Connect DataForSEO (ChatGPT, Perplexity, Gemini and Google AI Overviews) or an Anthropic key (Claude) to track AI answers."
                if not engines else "Add services or AI prompts in Settings."}

    jobs = [(p, e) for p in prompts for e in engines]
    errors = Counter()

    def run(job):
        p, e = job
        try:
            text, cites = ask(e, p)
        except Exception as ex:
            errors[f"{ENGINES[e]}: {str(ex)[:120]}"] += 1
            return p, e, None
        j = _judge(text, cites, names, dom, comps)
        j["snippet"] = re.sub(r"\s+", " ", text or "")[:600]
        return p, e, j

    with ThreadPoolExecutor(4) as ex:
        answers = list(ex.map(run, jobs))
    grid = {}
    for p, e, j in answers:
        grid.setdefault(p, {})[e] = j
    got = [j for _, _, j in answers if j]
    sov = Counter()
    for j in got:
        sov.update(j["competitors"])
        if j["mentioned"] or j["cited"]:
            sov["(you)"] += 1
    for a in aio_rows:
        sov.update(a["competitors"])
        if a["cited"]:
            sov["(you)"] += 1
    total_slots = len(got) + len(aio_rows)
    seen = sum(1 for j in got if j["mentioned"] or j["cited"]) + sum(1 for a in aio_rows if a["cited"])
    by_engine = {}
    for e in engines:
        js = [grid[p].get(e) for p in prompts if grid.get(p, {}).get(e)]
        if js:
            by_engine[ENGINES[e]] = {"mentioned": sum(j["mentioned"] for j in js), "cited": sum(j["cited"] for j in js), "of": len(js)}
    if aio_rows:
        by_engine["Google AI Overview"] = {"mentioned": None, "cited": sum(a["cited"] for a in aio_rows), "of": len(aio_rows)}
    cited_sites = Counter(d for j in got for d in j["cited_domains"]) + Counter(d for a in aio_rows for d in a["domains"])
    for e, n in errors.items():
        log(f"  AI tracking error x{n}: {e}")
    score = round(100 * seen / total_slots) if total_slots else None
    log(f"AI visibility: seen in {seen} of {total_slots} AI answers" + (f" ({score}%)" if score is not None else ""))
    return {"enabled": True, "score": score, "seen": seen, "total": total_slots, "engines": [ENGINES[e] for e in engines],
            "prompts": [{"prompt": p, "answers": {ENGINES[e]: grid.get(p, {}).get(e) for e in engines}} for p in prompts],
            "ai_overview": aio_rows, "by_engine": by_engine, "share_of_voice": sov.most_common(10),
            "top_cited": [d for d, _ in cited_sites.most_common(12) if not integ._is_ours(d, dom)][:10],
            "errors": [f"{e} (x{n})" for e, n in errors.items()],
            "tips": _tips(seen, total_slots, cited_sites, dom)}


def _tips(seen, total, cited, dom):
    tips = []
    if total and seen / total < 0.3:
        tips.append("AI assistants rarely name you yet. Get listed on the sites they cite most (list below): directories, review sites, "
                    "'best of' articles and local news. Mentions on those pages are what AI answers draw on.")
    tips.append("Give each service page a plain-language answer near the top (what it costs, how long it takes, the area you serve). "
                "AI engines quote short, direct answers.")
    tips.append("Keep your business name, address and phone identical everywhere, and add Organization/LocalBusiness schema with sameAs links.")
    return tips
