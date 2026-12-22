#!/usr/bin/env python3
"""
SEO + AIO Weekly Site Audit
===========================

Crawls a website, scores traditional SEO health and AIO (AI search / answer-engine)
readiness, lists every issue per page, and generates ready-to-paste fixes.
Each run is saved so the dashboard shows week-over-week trends.

Usage
-----
  python3 seo_audit.py https://example.com              # run an audit, write the dashboard
  python3 seo_audit.py https://example.com --max-pages 1000
  python3 seo_audit.py https://example.com --ai         # also write fixes with Claude (needs `pip install anthropic` + API key)
  python3 seo_audit.py --serve                          # local web page with a URL field: http://localhost:8765

Only the Python 3.9+ standard library is needed (the optional --ai mode needs the `anthropic` package).

Important: the scores are an on-page audit of how well the site is built for search
engines and AI answer engines. They are NOT your ranking position. Real rankings,
impressions and clicks come from Google Search Console / Bing Webmaster Tools.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import html
import io
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser

VERSION = "1.0.0"
USER_AGENT = "Mozilla/5.0 (compatible; SEO-AIO-Audit/1.0; weekly site audit)"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.path.join(TOOL_DIR, "report_template.html")

# Crawlers that decide whether you can appear in AI answers / search (blocking these hurts visibility)
AI_SEARCH_BOTS = {
    "OAI-SearchBot": "ChatGPT search results",
    "ChatGPT-User": "ChatGPT browsing on a user's request",
    "PerplexityBot": "Perplexity answers",
    "Perplexity-User": "Perplexity browsing on a user's request",
    "Claude-SearchBot": "Claude search results",
    "Claude-User": "Claude browsing on a user's request",
    "Bingbot": "Bing, which also feeds Microsoft Copilot and ChatGPT search",
    "Googlebot": "Google Search and AI Overviews / AI Mode",
    "Applebot": "Apple Siri / Spotlight answers",
}
# Crawlers that collect model-training data (blocking is a business choice, not an error)
AI_TRAINING_BOTS = {
    "GPTBot": "OpenAI model training",
    "ClaudeBot": "Anthropic model training",
    "Google-Extended": "Gemini training (does not affect Google Search)",
    "Applebot-Extended": "Apple model training",
    "CCBot": "Common Crawl, used by many AI models",
    "meta-externalagent": "Meta AI training",
}

ASSET_EXT = re.compile(
    r"\.(jpe?g|png|gif|webp|svg|ico|bmp|tiff?|avif|mp4|webm|mov|avi|mp3|wav|ogg|zip|gz|rar|7z|"
    r"exe|dmg|css|js|mjs|json|xml|txt|woff2?|ttf|eot|otf|pdf|docx?|xlsx?|pptx?|csv)$",
    re.I,
)
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid|gclid|msclkid|mc_cid|mc_eid|_hs|ref$)", re.I)
QUESTION_START = re.compile(
    r"^(what|how|why|when|where|who|which|can|could|does|do|did|is|are|was|should|will|would|"
    r"may|faq|guide to|ways to)\b",
    re.I,
)

# ----------------------------------------------------------------------------------------------
# Issue catalogue: id -> (category, severity, area, title, why it matters)
# ----------------------------------------------------------------------------------------------
ISSUES = {
    # ---- SEO: technical / indexability
    "http_error": ("seo", "critical", "Technical", "Page returns an error status",
                   "Search engines drop pages that return 4xx/5xx and visitors hit a dead end."),
    "not_https": ("seo", "critical", "Technical", "Page is not served over HTTPS",
                  "HTTPS is a ranking signal and browsers mark HTTP pages as 'Not secure'."),
    "mixed_content": ("seo", "warning", "Technical", "Insecure (http://) resources on an HTTPS page",
                      "Browsers block or warn on mixed content, which breaks pages and trust."),
    "viewport_missing": ("seo", "critical", "Technical", "No mobile viewport tag",
                         "Google indexes the mobile version first; without a viewport the page fails mobile-friendliness."),
    "lang_missing": ("seo", "notice", "Technical", "No language declared on <html>",
                     "The lang attribute helps search engines and screen readers serve the right audience."),
    "url_format": ("seo", "notice", "Technical", "URL is hard to read",
                   "Short, lowercase, hyphenated URLs are clearer for people and search engines."),
    "slow_response": ("seo", "warning", "Performance", "Slow server response",
                      "Slow pages rank and convert worse, and crawlers fetch fewer of them."),
    "heavy_html": ("seo", "notice", "Performance", "Very large HTML document",
                   "Large HTML slows rendering and can be truncated by crawlers."),
    "noindex": ("seo", "warning", "Indexability", "Page is set to noindex",
                "This page is excluded from Google and AI search. Fine if intentional, harmful if not."),
    "canonical_missing": ("seo", "warning", "Indexability", "No canonical tag",
                          "Without a canonical, duplicate URL variants can split ranking signals."),
    "canonical_mismatch": ("seo", "notice", "Indexability", "Canonical points to a different URL",
                           "This page tells search engines to index another URL instead. Confirm that is intended."),
    "not_in_sitemap": ("seo", "notice", "Indexability", "Page is missing from the XML sitemap",
                       "Sitemaps help search and AI crawlers discover and recrawl pages quickly."),
    # ---- SEO: metadata
    "title_missing": ("seo", "critical", "Metadata", "Missing title tag",
                      "The title is the clickable headline in search results and a strong ranking signal."),
    "title_long": ("seo", "warning", "Metadata", "Title is too long (over 60 characters)",
                   "Long titles get cut off in search results."),
    "title_short": ("seo", "notice", "Metadata", "Title is too short (under 30 characters)",
                    "Short titles waste space that could carry keywords and a reason to click."),
    "title_duplicate": ("seo", "warning", "Metadata", "Title is duplicated on other pages",
                        "Duplicate titles make pages compete with each other and confuse search engines."),
    "meta_missing": ("seo", "warning", "Metadata", "Missing meta description",
                     "Search engines and AI tools often use the description as the summary of the page."),
    "meta_long": ("seo", "notice", "Metadata", "Meta description is too long (over 160 characters)",
                  "Long descriptions get cut off in search results."),
    "meta_short": ("seo", "notice", "Metadata", "Meta description is too short (under 70 characters)",
                   "Short descriptions don't give searchers enough reason to click."),
    "meta_duplicate": ("seo", "warning", "Metadata", "Meta description is duplicated on other pages",
                       "Each page should describe its own content."),
    "og_missing": ("seo", "notice", "Metadata", "Missing Open Graph tags",
                   "Open Graph controls how the page looks when shared on social and in many AI tools."),
    # ---- SEO: content
    "h1_missing": ("seo", "critical", "Content", "Missing H1 heading",
                   "The H1 tells search engines and AI what the page is about."),
    "h1_multiple": ("seo", "notice", "Content", "More than one H1 heading",
                    "One clear H1 gives the page a single main topic."),
    "heading_skip": ("seo", "notice", "Content", "Heading levels skip (e.g. H2 to H4)",
                     "A logical heading outline helps crawlers and AI understand the structure."),
    "thin_content": ("seo", "warning", "Content", "Thin content (under 300 words)",
                     "Pages with little text rarely rank and are rarely quoted by AI answers."),
    "img_alt_missing": ("seo", "warning", "Content", "Images missing alt text",
                        "Alt text is how search engines and AI understand images, and it's required for accessibility."),
    # ---- SEO: links
    "broken_links": ("seo", "critical", "Links", "Links to broken pages",
                     "Broken links waste crawl budget and frustrate visitors."),
    "redirect_links": ("seo", "notice", "Links", "Links point to redirecting URLs",
                       "Linking straight to the final URL is faster and passes signals cleanly."),
    "empty_anchor": ("seo", "notice", "Links", "Links with no anchor text",
                     "Anchor text tells search engines what the linked page is about."),
    "orphan_page": ("seo", "notice", "Links", "Orphan page (no internal links point here)",
                    "Pages that nothing links to are hard to find and get little authority."),
    "deep_page": ("seo", "notice", "Links", "Page is more than 3 clicks from the homepage",
                  "Deeply buried pages are crawled less often and seen as less important."),
    # ---- SEO: site-wide
    "robots_missing": ("seo", "warning", "Indexability", "No robots.txt file",
                       "robots.txt guides all crawlers and points them to your sitemap."),
    "sitemap_missing": ("seo", "warning", "Indexability", "No XML sitemap found",
                        "A sitemap is the fastest way for search and AI crawlers to find every page."),

    # ---- AIO: crawler access
    "ai_search_blocked": ("aio", "critical", "AI access", "robots.txt blocks AI search crawlers",
                          "Blocked AI search crawlers cannot cite your site in ChatGPT, Perplexity, Claude, Copilot or Google AI answers."),
    "ai_training_blocked": ("aio", "notice", "AI access", "robots.txt blocks AI training crawlers",
                            "A business choice, not an error. It does not remove you from AI search, but models may know less about your brand."),
    "llms_txt_missing": ("aio", "notice", "AI access", "No llms.txt file",
                         "llms.txt is an emerging, optional proposal that gives AI tools a curated map of your site. Low effort to add."),
    "sitemap_lastmod_missing": ("aio", "notice", "AI access", "Sitemap has no lastmod dates",
                                "lastmod tells crawlers which pages changed, so fresh content gets picked up faster."),
    "js_rendered": ("aio", "critical", "AI access", "Content only appears after JavaScript runs",
                    "Most AI crawlers do not run JavaScript, so they see an empty page."),
    # ---- AIO: structured data
    "jsonld_invalid": ("aio", "critical", "Structured data", "Structured data (JSON-LD) has syntax errors",
                       "Broken JSON-LD is ignored entirely by search engines and AI."),
    "schema_missing": ("aio", "warning", "Structured data", "No structured data on the page",
                       "Schema.org markup tells search engines and AI exactly what the page is, who wrote it and what it answers."),
    "org_schema_missing": ("aio", "warning", "Structured data", "Homepage has no Organization / WebSite schema",
                           "Organization schema defines your brand entity, which AI answers rely on to name and describe you."),
    "article_schema_missing": ("aio", "warning", "Structured data", "Article page has no Article schema",
                               "Article schema carries author, date and headline signals that AI answers use to judge trust."),
    "faq_opportunity": ("aio", "notice", "Structured data", "Question-and-answer content without FAQPage schema",
                        "Google shows FAQ rich results for few sites now, but marked-up Q&A is still easy for AI engines to extract and quote."),
    "breadcrumb_missing": ("aio", "notice", "Structured data", "No BreadcrumbList schema",
                           "Breadcrumbs show where a page sits in the site and appear in search results."),
    # ---- AIO: answerability
    "no_question_headings": ("aio", "notice", "Answerability", "No question-style headings",
                             "AI answers match user questions. Headings phrased as the questions people ask get quoted more."),
    "no_answer_first": ("aio", "notice", "Answerability", "Sections don't open with a short, direct answer",
                        "AI engines quote 40 to 60 word answers that come right after a heading."),
    "no_structure": ("aio", "notice", "Answerability", "Long content without lists or tables",
                     "Lists and tables are the formats AI answers extract most easily."),
    "long_paragraphs": ("aio", "notice", "Answerability", "Very long paragraphs",
                        "Dense paragraphs are hard for AI to lift a clean answer from. Aim for 2 to 4 sentences."),
    # ---- AIO: trust / E-E-A-T
    "author_missing": ("aio", "warning", "Trust (E-E-A-T)", "Article has no author information",
                       "Named, credible authors are a key trust signal for Google and AI answer engines."),
    "date_missing": ("aio", "warning", "Trust (E-E-A-T)", "Article has no published or updated date",
                     "AI engines prefer content they can confirm is current."),
    "stale_content": ("aio", "notice", "Trust (E-E-A-T)", "Content not updated in over a year",
                      "Fresh content is favoured in AI answers, especially for time-sensitive topics."),
    "no_citations": ("aio", "notice", "Trust (E-E-A-T)", "Long article cites no external sources",
                     "Linking to authoritative sources supports your claims and builds trust."),
    # ---- SEO: tag errors
    "title_multiple": ("seo", "warning", "Metadata", "More than one <title> tag",
                       "Search engines pick one at random or rewrite it. Keep exactly one title."),
    "meta_multiple": ("seo", "warning", "Metadata", "More than one meta description",
                      "Conflicting descriptions mean Google may ignore both."),
    "canonical_multiple": ("seo", "warning", "Indexability", "More than one canonical tag",
                           "When canonicals conflict, Google ignores them all."),
    "canonical_relative": ("seo", "notice", "Indexability", "Canonical uses a relative URL",
                           "Relative canonicals are easy to break; Google recommends absolute URLs."),
    "canonical_bad_target": ("seo", "critical", "Indexability", "Canonical points to a broken or redirecting URL",
                             "Search engines can't consolidate signals into a page that errors or redirects, so this page may drop out."),
    "meta_refresh": ("seo", "warning", "Technical", "Page uses a meta refresh redirect",
                     "Meta refresh redirects are slow, confuse crawlers and don't pass signals as reliably as a 301."),
    "charset_missing": ("seo", "notice", "Technical", "No character encoding declared",
                        "Without <meta charset>, special characters can display as garbage."),
    "robots_nofollow": ("seo", "warning", "Indexability", "Page tells search engines not to follow its links",
                        "nofollow on a whole page stops link signals flowing to the rest of your site."),
    "internal_nofollow": ("seo", "notice", "Links", "Internal links marked nofollow",
                          "Nofollow on your own links wastes link signals between your pages."),
    "hreflang_invalid": ("seo", "warning", "Indexability", "Invalid hreflang language code",
                         "Google ignores hreflang tags with invalid codes, so the wrong language version may show."),
    "hreflang_no_return": ("seo", "warning", "Indexability", "hreflang without a return link",
                           "Each language version must link back to the others, or Google ignores the pair."),
    "hreflang_no_xdefault": ("seo", "notice", "Indexability", "hreflang set without x-default",
                             "x-default tells Google which version to show visitors who match no listed language."),
    "favicon_missing": ("seo", "notice", "Metadata", "No favicon",
                        "Google shows your favicon next to your result on mobile; without one you get a generic globe."),
    # ---- Local SEO (scored in the Local tab, shown in the fix list as SEO)
    "local_schema_missing": ("seo", "warning", "Local SEO", "No LocalBusiness schema",
                             "LocalBusiness markup tells Google and AI assistants your address, phone, hours and service area."),
    "local_schema_incomplete": ("seo", "warning", "Local SEO", "LocalBusiness schema is missing key fields",
                                "Missing address, phone or hours makes the markup far less useful for local results."),
    "nap_inconsistent": ("seo", "critical", "Local SEO", "Different phone numbers across the site",
                         "Inconsistent name, address and phone (NAP) is one of the strongest negative local ranking signals."),
    "nap_mismatch_profile": ("seo", "warning", "Local SEO", "Site phone doesn't match your business profile",
                             "Your site, Google Business Profile and directories should list exactly the same phone number."),
    "nap_missing": ("seo", "warning", "Local SEO", "No phone number or address on the homepage",
                    "Local searchers and Google look for NAP on the homepage, usually in the footer."),
    "no_click_to_call": ("seo", "notice", "Local SEO", "Phone number isn't a click-to-call link",
                         "Most local searches are on phones. A tel: link turns visits into calls."),
    "no_map_link": ("seo", "notice", "Local SEO", "No link to your Google Business Profile or map",
                    "Linking your site and profile both ways helps Google tie them together."),
    "local_terms_missing": ("seo", "warning", "Local SEO", "Homepage title and H1 don't mention your city",
                            "Your service area in the title and H1 is a basic local relevance signal."),
    "location_page_missing": ("seo", "notice", "Local SEO", "No page for a service area",
                              "A useful page for each main city you serve helps you rank in that city."),
    "cwv_poor": ("seo", "warning", "Performance", "Poor Core Web Vitals / page speed",
                 "Google uses Core Web Vitals as a ranking signal, and slow mobile pages lose leads."),
    "org_sameas_missing": ("aio", "warning", "Trust (E-E-A-T)", "Organization schema has no sameAs profiles",
                           "sameAs links (LinkedIn, social profiles, Wikipedia) help AI connect your site to your brand entity."),
    "about_missing": ("aio", "warning", "Trust (E-E-A-T)", "No About page",
                      "Google's quality raters and AI answer engines look for who is behind a site. An About page with real people is the first place they check."),
    "author_no_bio": ("aio", "warning", "Trust (E-E-A-T)", "Author has no bio page",
                      "A byline with no bio page can't be verified. Google's guidance asks for real, checkable authors with real experience."),
    "author_generic": ("aio", "warning", "Trust (E-E-A-T)", "Content credited to a generic author",
                       "'Admin', 'Staff' or the company name as author gives no expertise signal."),
    "author_no_profiles": ("aio", "notice", "Trust (E-E-A-T)", "Author schema has no sameAs profile links",
                           "Linking an author to their LinkedIn or other real profiles lets Google and AI confirm the person exists."),
    "author_photo_verify": ("aio", "notice", "Trust (E-E-A-T)", "Author or team photo may be stock or AI-generated: verify",
                            "Fabricated author profiles (invented names, stock or AI faces) are treated as deceptive. Use real photos of real people."),
    # ---- Domain health (email authentication, blacklists, expiry)
    "spf_missing": ("seo", "warning", "Domain health", "No SPF record",
                    "Without SPF, anyone can send email pretending to be you, and Gmail, Yahoo and Outlook send unauthenticated mail to spam or reject it."),
    "spf_multiple": ("seo", "critical", "Domain health", "More than one SPF record",
                     "Two SPF records make SPF fail for every email you send (a permanent error)."),
    "spf_permissive": ("seo", "critical", "Domain health", "SPF lets anyone send as your domain (+all)",
                       "+all tells receivers every server in the world is allowed to send your mail, which defeats SPF and invites spoofing."),
    "spf_weak": ("seo", "notice", "Domain health", "SPF doesn't tell receivers to reject other senders",
                 "Ending with ?all or nothing leaves receivers to guess about mail from servers you didn't list."),
    "spf_too_many_lookups": ("seo", "warning", "Domain health", "SPF needs more than 10 DNS lookups",
                             "Past 10 lookups SPF fails outright, so legitimate mail can land in spam."),
    "dmarc_missing": ("seo", "warning", "Domain health", "No DMARC policy",
                      "Gmail and Yahoo require DMARC for bulk senders, and without it spoofed mail using your name gets delivered."),
    "dmarc_none": ("seo", "notice", "Domain health", "DMARC is monitor-only (p=none)",
                   "p=none collects reports but doesn't stop anyone spoofing your domain."),
    "dmarc_no_reports": ("seo", "notice", "Domain health", "DMARC sends no reports",
                         "Without rua= you never see who is sending mail as your domain or whether your own mail passes."),
    "dmarc_invalid": ("seo", "warning", "Domain health", "DMARC record is invalid",
                      "Receivers ignore a DMARC record that is duplicated or missing its p= policy."),
    "dkim_not_found": ("seo", "notice", "Domain health", "No DKIM key found",
                       "DKIM signs your mail so receivers can prove it came from you. It's needed for DMARC to pass when mail is forwarded."),
    "blacklisted": ("seo", "critical", "Domain health", "Domain or mail server is on a blacklist",
                    "Blacklisted domains and servers get mail blocked or sent to spam, and some security tools block links to them."),
    "domain_expiry_critical": ("seo", "critical", "Domain health", "Domain expires within a week",
                               "If the domain lapses the website and email go down, rankings drop, and someone else can register it."),
    "domain_expiry_warning": ("seo", "warning", "Domain health", "Domain expires within 30 days",
                              "If the domain lapses the website and email go down, rankings drop, and someone else can register it."),
    "ssl_invalid": ("seo", "critical", "Domain health", "SSL certificate is invalid or expired",
                    "Browsers block the page with a security warning, so visitors and Google can't reach it."),
    "ssl_expiry_critical": ("seo", "critical", "Domain health", "SSL certificate expires within a week",
                            "When it expires, browsers block the site with a security warning."),
    "ssl_expiry_warning": ("seo", "warning", "Domain health", "SSL certificate expires within 14 days",
                           "Certificates normally renew automatically about 30 days early, so this usually means renewal is failing."),
    "near_duplicate": ("seo", "warning", "Content", "Pages with nearly identical text",
                       "Many near-copies (for example city pages with only the town name swapped) can be treated as scaled low-value content and get filtered out."),
}
# Email-deliverability findings are reported and alerted on but don't move the SEO score
UNSCORED = {"spf_missing", "spf_multiple", "spf_permissive", "spf_weak", "spf_too_many_lookups", "dmarc_missing", "dmarc_none",
            "dmarc_no_reports", "dmarc_invalid", "dkim_not_found", "blacklisted"}
SEVERITY_WEIGHT = {"critical": 20, "warning": 8, "notice": 3}
SITE_SEVERITY_WEIGHT = {"critical": 25, "warning": 10, "notice": 4}


# ----------------------------------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------------------------------
class _RedirectRecorder(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        super().__init__()
        self.chain = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append((code, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, method="GET", timeout=20, max_bytes=6_000_000):
    """Fetch a URL. Returns dict(status, final_url, headers, body(bytes), time_ms, redirects, error)."""
    rec = _RedirectRecorder()
    opener = urllib.request.build_opener(rec)
    req = urllib.request.Request(url, method=method, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en;q=0.9,*;q=0.5",
    })
    start = time.time()
    out = {"status": 0, "final_url": url, "headers": {}, "body": b"", "time_ms": 0,
           "redirects": [], "error": None}
    try:
        resp = opener.open(req, timeout=timeout)
        out["status"] = resp.status
        out["final_url"] = resp.geturl()
        out["headers"] = {k.lower(): v for k, v in resp.headers.items()}
        if method != "HEAD":
            raw = resp.read(max_bytes)
            enc = out["headers"].get("content-encoding", "").lower()
            try:
                if enc == "gzip":
                    raw = gzip.decompress(raw)
                elif enc == "deflate":
                    raw = zlib.decompress(raw, -zlib.MAX_WBITS) if raw[:1] != b"x" else zlib.decompress(raw)
            except Exception:
                pass
            out["body"] = raw
        resp.close()
    except urllib.error.HTTPError as e:
        out["status"] = e.code
        out["final_url"] = e.geturl() or url
        out["headers"] = {k.lower(): v for k, v in (e.headers or {}).items()}
        if method == "HEAD" and e.code in (403, 405, 501):
            out["error"] = "head_not_allowed"
    except Exception as e:  # DNS, timeout, TLS, connection reset ...
        out["error"] = f"{type(e).__name__}: {e}"
    out["time_ms"] = int((time.time() - start) * 1000)
    out["redirects"] = rec.chain
    return out


def decode_body(body, headers):
    ctype = headers.get("content-type", "")
    m = re.search(r"charset=([\w-]+)", ctype, re.I)
    charset = m.group(1) if m else None
    if not charset:
        m = re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', body[:4000], re.I)
        charset = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


# ----------------------------------------------------------------------------------------------
# URL helpers
# ----------------------------------------------------------------------------------------------
def host_key(netloc):
    h = netloc.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def normalize_url(url, base=None):
    if base:
        url = urllib.parse.urljoin(base, url.strip())
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if p.scheme not in ("http", "https"):
        return None
    netloc = p.netloc.lower()
    if (p.scheme == "http" and netloc.endswith(":80")) or (p.scheme == "https" and netloc.endswith(":443")):
        netloc = netloc.rsplit(":", 1)[0]
    path = p.path or "/"
    path = re.sub(r"/{2,}", "/", path)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)]
    query = urllib.parse.urlencode(q)
    return urllib.parse.urlunsplit((p.scheme, netloc, path, query, ""))


def is_internal(url, site_host):
    try:
        return host_key(urllib.parse.urlsplit(url).netloc) == site_host
    except ValueError:
        return False


# ----------------------------------------------------------------------------------------------
# HTML parsing
# ----------------------------------------------------------------------------------------------
class PageParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}
    BOILER = {"nav", "header", "footer", "aside"}
    BLOCK_END = {"p", "li", "td", "th", "div", "section", "article", "br", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self, base_url):
        super().__init__(convert_charrefs=True)
        self.base = base_url
        self.title = None
        self._in_title = False
        self._title_buf = []
        self.meta = {}          # name/property (lowercase) -> content
        self.links_rel = []     # (rel, href, hreflang)
        self.lang = None
        self.headings = []      # (level, text)
        self._h = None          # [level, buf]
        self.paragraphs = []    # text of <p>
        self._p = None
        self.sections = []      # dicts: level, heading, paras[]
        self.images = []        # (src, alt or None)
        self.anchors = []       # (href_abs, text, rel)
        self._a = None
        self.jsonld_raw = []
        self._ld = None
        self.microdata_types = set()
        self.skip_depth = 0
        self.boiler_depth = 0
        self.words_all = 0
        self.words_main = 0
        self.list_count = 0
        self.table_count = 0
        self.script_count = 0
        self.has_article = False
        self.time_tags = []
        self.author_hint = False
        self.insecure_resources = 0
        self.iframes = 0
        self.body_seen = False
        self.root_app_div = False

    def _abs(self, u):
        try:
            return urllib.parse.urljoin(self.base, u.strip())
        except ValueError:
            return u

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "base" and a.get("href"):
            self.base = self._abs(a["href"])
        if tag == "html" and a.get("lang"):
            self.lang = a["lang"].strip()
        if tag == "body":
            self.body_seen = True
        if a.get("itemtype"):
            self.microdata_types.add(a["itemtype"].rstrip("/").split("/")[-1])
        cls = (a.get("class", "") + " " + a.get("rel", "") + " " + a.get("itemprop", "")).lower()
        if re.search(r"\b(author|byline|writer)\b", cls):
            self.author_hint = True
        if tag == "div" and a.get("id") in ("root", "app", "__next", "__nuxt") :
            self.root_app_div = True
        if tag == "script":
            self.script_count += 1
            t = a.get("type", "").lower()
            if "ld+json" in t:
                self._ld = []
            if a.get("src", "").startswith("http://"):
                self.insecure_resources += 1
        if tag in self.SKIP:
            self.skip_depth += 1
            return
        if tag in self.BOILER:
            self.boiler_depth += 1
        if tag == "title" and self.title is None:
            self._in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or a.get("http-equiv") or "").lower()
            if key and "content" in a:
                self.meta.setdefault(key, a["content"].strip())
            if a.get("charset"):
                self.meta["charset"] = a["charset"]
        elif tag == "link":
            rel = a.get("rel", "").lower()
            href = a.get("href", "")
            if rel:
                self.links_rel.append((rel, self._abs(href) if href else "", a.get("hreflang", "")))
            if href.startswith("http://") and "stylesheet" in rel:
                self.insecure_resources += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._h = [int(tag[1]), []]
        elif tag == "p":
            self._p = []
        elif tag in ("ul", "ol"):
            if not self.boiler_depth:
                self.list_count += 1
        elif tag == "table":
            self.table_count += 1
        elif tag == "article":
            self.has_article = True
        elif tag == "time":
            self.time_tags.append(a.get("datetime", ""))
        elif tag == "iframe":
            self.iframes += 1
            if a.get("src", "").startswith("http://"):
                self.insecure_resources += 1
        elif tag == "img":
            src = a.get("src") or a.get("data-src") or a.get("data-lazy-src") or ""
            if not src and a.get("srcset"):
                src = a["srcset"].split(",")[0].strip().split(" ")[0]
            alt = a["alt"] if "alt" in a else None
            role = a.get("role", "") == "presentation" or a.get("aria-hidden") == "true"
            if src and not role:
                self.images.append((self._abs(src), alt))
            if src.startswith("http://"):
                self.insecure_resources += 1
        elif tag == "a":
            href = a.get("href")
            if href is not None:
                self._a = [href, [], a.get("rel", "").lower(), a.get("aria-label", "") or a.get("title", "")]

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in self.SKIP:
            self.skip_depth = max(0, self.skip_depth - 1)

    def handle_endtag(self, tag):
        if tag == "script" and self._ld is not None:
            self.jsonld_raw.append("".join(self._ld))
            self._ld = None
        if tag in self.SKIP:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if tag in self.BOILER:
            self.boiler_depth = max(0, self.boiler_depth - 1)
        if tag == "title" and self._in_title:
            self._in_title = False
            self.title = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()
        elif self._h and tag == f"h{self._h[0]}":
            text = re.sub(r"\s+", " ", "".join(self._h[1])).strip()
            self.headings.append((self._h[0], text))
            if self._h[0] >= 2 and not self.boiler_depth:
                self.sections.append({"level": self._h[0], "heading": text, "paras": []})
            self._h = None
        elif tag == "p" and self._p is not None:
            text = re.sub(r"\s+", " ", "".join(self._p)).strip()
            if text and not self.boiler_depth:
                self.paragraphs.append(text)
                if self.sections and len(self.sections[-1]["paras"]) < 3:
                    self.sections[-1]["paras"].append(text)
            self._p = None
        elif tag == "a" and self._a is not None:
            href, buf, rel, label = self._a
            text = re.sub(r"\s+", " ", "".join(buf)).strip() or label.strip()
            self.anchors.append((href, text, rel))
            self._a = None

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
            return
        if self._in_title:
            self._title_buf.append(data)
            return
        if self.skip_depth:
            return
        if self._h:
            self._h[1].append(data)
        if self._p is not None:
            self._p.append(data)
        if self._a is not None:
            self._a[1].append(data)
        n = len(re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", data))
        self.words_all += n
        if not self.boiler_depth:
            self.words_main += n


def parse_jsonld(raw_blocks):
    objs, errors = [], []
    for raw in raw_blocks:
        txt = raw.strip()
        if not txt:
            continue
        try:
            data = json.loads(txt)
        except json.JSONDecodeError as e:
            # tolerate trailing commas / html comments which browsers also reject, so report it
            errors.append(f"{e.msg} at line {e.lineno} col {e.colno}")
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            o = stack.pop()
            if isinstance(o, dict):
                objs.append(o)
                if isinstance(o.get("@graph"), list):
                    stack.extend(o["@graph"])
            elif isinstance(o, list):
                stack.extend(o)
    return objs, errors


def schema_types(objs):
    types = set()
    for o in objs:
        t = o.get("@type")
        for x in (t if isinstance(t, list) else [t]):
            if isinstance(x, str):
                types.add(x.split("/")[-1])
    return types


def find_schema(objs, names):
    for o in objs:
        t = o.get("@type")
        ts = t if isinstance(t, list) else [t]
        if any(isinstance(x, str) and x.split("/")[-1] in names for x in ts):
            return o
    return None


# ----------------------------------------------------------------------------------------------
# Crawler
# ----------------------------------------------------------------------------------------------
class JSRenderer:
    """Renders pages in headless Chromium (Playwright) for sites built with React, Vue, Angular and similar, so the audit sees
    what a browser sees. One browser in its own thread (Playwright isn't thread-safe); crawler threads queue URLs to it.
    Optional: pip install playwright && playwright install chromium."""

    def __init__(self, timeout_ms=30000):
        import queue as _q
        self.q, self.timeout_ms, self.error = _q.Queue(), timeout_ms, None
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(90)
        if not self.ready.is_set():
            self.error = "the browser didn't start in time"

    def _run(self):
        try:
            from playwright.sync_api import sync_playwright
            exe = os.environ.get("CHROMIUM_PATH") or None
            with sync_playwright() as p:
                browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"], **({"executable_path": exe} if exe else {}))
                ctx = browser.new_context(user_agent=USER_AGENT + " (rendering)")
                self.ready.set()
                while True:
                    item = self.q.get()
                    if item is None:
                        break
                    url, box, ev = item
                    try:
                        pg = ctx.new_page()
                        try:
                            resp = pg.goto(url, wait_until="networkidle", timeout=self.timeout_ms)
                        except Exception:
                            resp = None  # networkidle can time out on chatty sites; use what has rendered
                        box["html"] = pg.content()
                        box["status"] = resp.status if resp else 200
                        pg.close()
                    except Exception as e:
                        box["error"] = str(e)[:200]
                    ev.set()
                browser.close()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"[:300]
            self.ready.set()

    def render(self, url):
        if self.error:
            return None
        box, ev = {}, threading.Event()
        self.q.put((url, box, ev))
        ev.wait(self.timeout_ms / 1000 + 30)
        return box.get("html")

    def close(self):
        self.q.put(None)


def playwright_available():
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


class Crawler:
    def __init__(self, start_url, max_pages=500, workers=6, delay=0.0, log=print, render_js="off"):
        if not re.match(r"^https?://", start_url, re.I):
            start_url = "https://" + start_url
        self.start_url = normalize_url(start_url)
        self.max_pages = max_pages
        self.workers = workers
        self.delay = delay
        self.log = log
        self.pages = {}            # url -> page dict
        self.link_status = {}      # url -> (status, final_url)
        self.robots_txt = None
        self.robots = None
        self.sitemap_urls = {}     # url -> lastmod
        self.sitemap_found = False
        self.llms_txt = False
        self.site_host = None
        self.origin = None
        self.progress = {"crawled": 0, "queued": 0, "phase": "starting"}
        self.render_mode = render_js or "off"   # off | auto | on
        self.renderer = None
        self.render_info = {"mode": self.render_mode, "used": False, "reason": ""}

    # -- site files
    def _site_files(self):
        self.progress["phase"] = "Reading robots.txt and sitemap"
        home = fetch(self.start_url)
        if home["status"] and home["final_url"]:
            self.start_url = normalize_url(home["final_url"])
        sp = urllib.parse.urlsplit(self.start_url)
        self.origin = f"{sp.scheme}://{sp.netloc}"
        self.site_host = host_key(sp.netloc)

        r = fetch(self.origin + "/robots.txt")
        ctype = r["headers"].get("content-type", "")
        if r["status"] == 200 and r["body"] and "html" not in ctype:
            self.robots_txt = decode_body(r["body"], r["headers"])
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(self.robots_txt.splitlines())
            self.robots = rp
        sitemap_candidates = []
        if self.robots_txt:
            sitemap_candidates += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", self.robots_txt)
        sitemap_candidates += [self.origin + "/sitemap.xml", self.origin + "/sitemap_index.xml",
                               self.origin + "/wp-sitemap.xml"]
        seen, queue = set(), deque(dict.fromkeys(sitemap_candidates))
        while queue and len(seen) < 40 and len(self.sitemap_urls) < self.max_pages * 3:
            sm = queue.popleft()
            if sm in seen:
                continue
            seen.add(sm)
            res = fetch(sm)
            if res["status"] != 200 or not res["body"]:
                continue
            body = res["body"]
            if sm.endswith(".gz") and body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except Exception:
                    continue
            text = body.decode("utf-8", errors="replace")
            if "<urlset" not in text and "<sitemapindex" not in text:
                continue
            self.sitemap_found = True
            if "<sitemapindex" in text:
                for loc in re.findall(r"<loc>\s*(.*?)\s*</loc>", text, re.S):
                    queue.append(html.unescape(loc))
            else:
                for block in re.findall(r"<url>(.*?)</url>", text, re.S):
                    loc = re.search(r"<loc>\s*(.*?)\s*</loc>", block, re.S)
                    if not loc:
                        continue
                    u = normalize_url(html.unescape(loc.group(1)))
                    if u and is_internal(u, self.site_host):
                        lm = re.search(r"<lastmod>\s*(.*?)\s*</lastmod>", block, re.S)
                        self.sitemap_urls[u] = lm.group(1) if lm else None
        l = fetch(self.origin + "/llms.txt")
        self.llms_txt = l["status"] == 200 and b"<html" not in l["body"][:500].lower() and len(l["body"]) > 20

    def allowed(self, url):
        return self.robots.can_fetch(USER_AGENT, url) if self.robots else True

    # -- page processing
    def _process(self, url, depth):
        if self.delay:
            time.sleep(self.delay)
        res = fetch(url)
        page = {
            "url": url, "final_url": normalize_url(res["final_url"]) or url, "status": res["status"],
            "error": res["error"], "time_ms": res["time_ms"], "bytes": len(res["body"]),
            "redirects": [(c, u) for c, u in res["redirects"]], "depth": depth,
            "content_type": res["headers"].get("content-type", ""),
            "x_robots": res["headers"].get("x-robots-tag", ""),
            "is_html": False, "links_out": [],
        }
        self.link_status[url] = (res["status"], page["final_url"])
        if res["redirects"] and page["final_url"] != url:
            # Record the redirect; the destination gets crawled as its own page.
            page["status"] = res["redirects"][0][0]
            page["redirect_to"] = page["final_url"]
            dest = page["final_url"]
            return page, [dest] if is_internal(dest, self.site_host) else []
        if res["status"] != 200 or "html" not in page["content_type"].lower():
            return page, []
        text = decode_body(res["body"], res["headers"])
        if self.renderer:
            raw = PageParser(page["final_url"])
            try:
                raw.feed(text)
                raw.close()
            except Exception:
                pass
            # what crawlers that don't run JavaScript (most AI bots) see; the js_rendered check uses these
            page.update(raw_words_all=raw.words_all, raw_scripts=raw.script_count, raw_root_app_div=raw.root_app_div)
            rendered = self.renderer.render(page["final_url"])
            if rendered:
                text = rendered
                page["rendered"] = True
        parser = PageParser(page["final_url"])
        try:
            parser.feed(text)
            parser.close()
        except Exception as e:  # malformed html shouldn't kill the run
            page["parse_error"] = str(e)
        page["is_html"] = True
        head = text[:300000]
        nocomment = re.sub(r"<!--.*?-->", "", head, flags=re.S)
        nocomment_noscript = re.sub(r"<script\b.*?</script>|<svg\b.*?</svg>", "", nocomment, flags=re.S | re.I)
        page["tag_counts"] = {
            "title": len(re.findall(r"<title[\s>]", nocomment_noscript, re.I)),
            "description": len(re.findall(r"<meta[^>]+name=[\"']?description[\"'\s>]", nocomment, re.I)),
            "canonical": len(re.findall(r"<link[^>]+rel=[\"']?canonical[\"'\s>]", nocomment, re.I)),
        }
        page["meta_refresh"] = bool(re.search(r"<meta[^>]+http-equiv=[\"']?refresh", nocomment, re.I))
        page["charset"] = bool(re.search(r"<meta[^>]+charset", nocomment[:5000], re.I)) or "charset" in res["headers"].get("content-type", "").lower()
        cr = re.search(r"<link[^>]+rel=[\"']?canonical[\"']?[^>]*>", nocomment, re.I)
        page["canonical_raw"] = (re.search(r"href=[\"']?([^\"'\s>]+)", cr.group(0)) or [None, None])[1] if cr else None
        page["favicon"] = bool(re.search(r"<link[^>]+rel=[\"'][^\"']*icon", nocomment, re.I))
        vis = re.sub(r"<(script|style|noscript|svg)\b.*?</\1>", " ", nocomment, flags=re.S | re.I)
        vis = html.unescape(re.sub(r"<[^>]+>", " ", vis))
        page["phones"] = sorted({re.sub(r"\D", "", m)[-10:] for m in re.findall(r"(?:\+?1[\s.-]?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b", vis)})
        page["tel_links"] = sorted({re.sub(r"\D", "", m)[-10:] for m in re.findall(r"href=[\"']tel:([^\"']+)", nocomment, re.I)})
        page["map_link"] = bool(re.search(r"(google\.[a-z.]+/maps|maps\.app\.goo\.gl|g\.page/|goo\.gl/maps|business\.google\.com|maps\.google\.)", nocomment, re.I))
        page["text_sample"] = re.sub(r"\s+", " ", vis)[:20000].lower()
        objs, ld_errors = parse_jsonld(parser.jsonld_raw)
        canon = next((h for r, h, _ in parser.links_rel if "canonical" in r.split()), None)
        hreflang = [(h, l) for r, h, l in parser.links_rel if "alternate" in r.split() and l]
        page.update({
            "title": parser.title, "meta": parser.meta,
            "meta_desc": parser.meta.get("description"),
            "meta_robots": (parser.meta.get("robots", "") + " " + parser.meta.get("googlebot", "")).strip(),
            "canonical": normalize_url(canon) if canon else None,
            "lang": parser.lang, "viewport": "viewport" in parser.meta,
            "headings": parser.headings, "h1s": [t for l, t in parser.headings if l == 1],
            "sections": parser.sections, "paragraphs": parser.paragraphs[:60],
            "images": parser.images, "jsonld": objs, "jsonld_errors": ld_errors,
            "schema_types": sorted(schema_types(objs) | parser.microdata_types),
            "words": parser.words_main or parser.words_all, "words_all": parser.words_all,
            "lists": parser.list_count, "tables": parser.table_count, "scripts": parser.script_count,
            "has_article": parser.has_article, "time_tags": parser.time_tags,
            "author_hint": parser.author_hint, "insecure_resources": parser.insecure_resources,
            "root_app_div": parser.root_app_div, "hreflang": hreflang,
        })
        found = []
        for href, atext, rel in parser.anchors:
            if href.strip().lower().startswith(("mailto:", "tel:", "javascript:", "#", "sms:", "data:")):
                continue
            u = normalize_url(href, page["final_url"])
            if not u:
                continue
            internal = is_internal(u, self.site_host)
            page["links_out"].append({"url": u, "text": atext, "internal": internal, "nofollow": "nofollow" in rel})
            if internal:
                found.append(u)
        return page, found

    def _start_renderer(self):
        """auto: render only when the home page's HTML is nearly empty and script-heavy (a JavaScript app)."""
        if self.render_mode not in ("auto", "on"):
            return
        if self.render_mode == "auto":
            res = fetch(self.start_url)
            pp = PageParser(self.start_url)
            try:
                pp.feed(decode_body(res["body"], res["headers"]))
            except Exception:
                pass
            if not (pp.words_all < 120 and (pp.script_count >= 3 or pp.root_app_div)):
                self.render_info["reason"] = "Not needed: the page content is in the HTML."
                return
        if not playwright_available():
            self.render_info["reason"] = "This looks like a JavaScript site, but the browser isn't installed (pip install playwright && playwright install chromium)."
            self.log("  " + self.render_info["reason"])
            return
        self.progress["phase"] = "Starting a browser to render JavaScript"
        r = JSRenderer()
        if r.error:
            self.render_info["reason"] = f"The browser couldn't start: {r.error}"
            self.log("  " + self.render_info["reason"])
            return
        self.renderer = r
        self.render_info.update(used=True, reason="Pages were rendered in a real browser, like Google does." if self.render_mode == "on" else
                                "This is a JavaScript site, so pages were rendered in a real browser, like Google does.")
        self.log("  " + self.render_info["reason"])
        if self.workers > 3:
            self.workers = 3

    def crawl(self):
        t0 = time.time()
        self._site_files()
        self.log(f"Site: {self.origin}  |  sitemap URLs: {len(self.sitemap_urls)}  |  robots.txt: {'yes' if self.robots_txt else 'no'}")
        try:
            self._start_renderer()
        except Exception as e:
            self.render_info["reason"] = f"Rendering skipped: {e}"
        self.progress["phase"] = "Crawling pages"
        queue = deque([(self.start_url, 0)])
        queued = {self.start_url}
        for u in self.sitemap_urls:
            if u not in queued:
                queue.append((u, None))
                queued.add(u)
        assets = set()
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            while queue and len(self.pages) < self.max_pages:
                batch = []
                while queue and len(batch) < self.workers * 2 and len(self.pages) + len(batch) < self.max_pages:
                    u, d = queue.popleft()
                    if ASSET_EXT.search(urllib.parse.urlsplit(u).path):
                        assets.add(u)
                        continue
                    if not self.allowed(u):
                        continue
                    batch.append((u, d))
                futs = {pool.submit(self._process, u, d): (u, d) for u, d in batch}
                for f in as_completed(futs):
                    u, d = futs[f]
                    try:
                        page, found = f.result()
                    except Exception as e:
                        page, found = {"url": u, "status": 0, "error": str(e), "is_html": False, "links_out": [], "depth": d}, []
                    self.pages[u] = page
                    nd = (d if d is not None else 3) + 1
                    for v in found:
                        if v not in queued:
                            queued.add(v)
                            queue.append((v, nd))
                self.progress.update(crawled=len(self.pages), queued=len(queue))
                self.log(f"  crawled {len(self.pages)} pages, {len(queue)} queued")
            # Check status of linked assets/documents that weren't crawled (PDFs etc.), capped
            self.progress["phase"] = "Checking linked files"
            to_check = [u for u in assets if u not in self.link_status][:300]
            futs = {pool.submit(fetch, u, "HEAD", 15): u for u in to_check}
            for f in as_completed(futs):
                u = futs[f]
                r = f.result()
                if r["error"] == "head_not_allowed":
                    r = fetch(u, "GET", 15, 1024)
                self.link_status[u] = (r["status"], normalize_url(r["final_url"]) or u)
        if self.renderer:
            self.renderer.close()
        self.truncated = bool(queue)
        self.duration = round(time.time() - t0, 1)
        self.progress["phase"] = "Analysing"
        return self.pages


# ----------------------------------------------------------------------------------------------
# Fix generation helpers
# ----------------------------------------------------------------------------------------------
def smart_trim(text, limit):
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit + 1]
    sentence = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if sentence > limit * 0.6:
        return cut[:sentence + 1]
    cut = cut[:cut.rfind(" ")] if " " in cut else cut[:limit]
    return cut.rstrip(" ,;:-–—|") + "…" if len(cut) < len(text) else cut


def slug_words(url):
    path = urllib.parse.urlsplit(url).path.strip("/")
    last = path.split("/")[-1] if path else ""
    last = re.sub(r"\.\w+$", "", last)
    words = re.split(r"[-_+\s]+", urllib.parse.unquote(last))
    words = [w for w in words if w and not re.fullmatch(r"\d+|[0-9a-f]{8,}", w, re.I)]
    return " ".join(w.capitalize() if w.islower() else w for w in words)


def strip_brand(title, brand):
    if not title:
        return ""
    if brand:
        for sep in [" | ", " - ", " – ", " — ", " :: ", " · ", " » "]:
            parts = title.split(sep)
            if len(parts) > 1:
                rest = [p for p in parts if brand.lower() not in p.lower()]
                if rest and len(rest) < len(parts):
                    return sep.join(rest).strip()
    return title.strip()


def page_topic(p, brand):
    if p.get("h1s"):
        return p["h1s"][0]
    t = strip_brand(p.get("title") or "", brand)
    return t or slug_words(p["url"]) or brand


def suggest_title(p, brand):
    base = page_topic(p, brand)
    if p.get("is_home"):
        tagline = strip_brand(p.get("title") or "", brand)
        base = tagline if tagline and tagline.lower() != brand.lower() else (p["h1s"][0] if p.get("h1s") else "Home")
        cand = f"{brand} | {base}"
    else:
        cand = f"{base} | {brand}" if brand and brand.lower() not in base.lower() else base
    if len(cand) > 60:
        cand = smart_trim(base, 60).rstrip("…")
    if len(cand) < 30 and brand and brand.lower() not in cand.lower():
        cand = f"{cand} | {brand}"
    return cand


def first_good_paragraph(p, min_words=12):
    for para in p.get("paragraphs", []):
        if len(para.split()) >= min_words and not re.search(r"cookie|javascript|©|copyright|all rights reserved", para, re.I):
            return para
    return ""


def suggest_meta(p, brand):
    para = first_good_paragraph(p)
    if para:
        desc = smart_trim(para, 155)
        if len(desc) < 70:
            nxt = [x for x in p.get("paragraphs", []) if x != para and len(x.split()) > 6]
            if nxt:
                desc = smart_trim(desc + " " + nxt[0], 155)
        return desc
    topic = page_topic(p, brand)
    subs = [t for l, t in p.get("headings", []) if l == 2][:3]
    if subs:
        return smart_trim(f"{topic}: {', '.join(subs)}. Learn more from {brand}.", 155)
    return smart_trim(f"{topic} from {brand}. [Add one sentence on what this page offers and who it is for.]", 160)


def suggest_alt(src, topic):
    name = urllib.parse.unquote(urllib.parse.urlsplit(src).path.split("/")[-1])
    name = re.sub(r"\.\w+$", "", name)
    name = re.sub(r"[-_]?\d{2,4}x\d{2,4}$", "", name)
    words = [w for w in re.split(r"[-_+.\s]+", name)
             if w and not re.fullmatch(r"\d+|[0-9a-f]{6,}|img|image|dsc|photo|pic|copy|scaled|min|final", w, re.I)]
    if len(words) >= 2:
        alt = " ".join(words)
        return alt[0].upper() + alt[1:]
    return f"[Describe this image in context of: {topic}]"


def jsonld_block(obj):
    return '<script type="application/ld+json">\n' + json.dumps(obj, indent=2, ensure_ascii=False) + "\n</script>"


def is_question(text):
    t = text.strip()
    return t.endswith("?") or bool(QUESTION_START.match(t))


def is_article_like(p):
    path = urllib.parse.urlsplit(p["url"]).path.lower()
    og_type = (p.get("meta") or {}).get("og:type", "")
    if og_type == "article" or set(p.get("schema_types", [])) & {"Article", "BlogPosting", "NewsArticle", "TechArticle"}:
        return True
    if re.search(r"/(blog|news|articles?|posts?|insights|resources|guides?|learn|stories|journal)/.+", path):
        return True
    return p.get("has_article") and p.get("words", 0) > 500


def page_dates(p):
    meta = p.get("meta") or {}
    pub = meta.get("article:published_time") or meta.get("date") or meta.get("dc.date")
    mod = meta.get("article:modified_time") or meta.get("og:updated_time") or meta.get("last-modified")
    for o in p.get("jsonld", []):
        pub = pub or o.get("datePublished")
        mod = mod or o.get("dateModified")
    if not pub and p.get("time_tags"):
        pub = next((t for t in p["time_tags"] if t), None)
    return pub, mod


def parse_date(s):
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        pass
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def has_author(p):
    meta = p.get("meta") or {}
    if meta.get("author") or meta.get("article:author"):
        return True
    for o in p.get("jsonld", []):
        if o.get("author"):
            return True
    return p.get("author_hint", False)


# ----------------------------------------------------------------------------------------------
# Analysis
# ----------------------------------------------------------------------------------------------
def make_issue(iid, detail="", fix=None, items=None):
    cat, sev, area, title, why = ISSUES[iid]
    d = {"id": iid, "cat": cat, "sev": sev, "area": area, "title": title, "why": why, "detail": detail}
    if fix:
        d["fix"] = fix
    if items:
        d["items"] = items[:50]
        d["item_count"] = len(items)
    return d


def fix(kind, value, note="", label=""):
    """kind: 'code' (paste-ready), 'text' (suggested copy), 'steps' (instructions)."""
    return {"kind": kind, "value": value, "note": note, "label": label}


def analyse(crawler):
    pages = crawler.pages
    site_host, origin = crawler.site_host, crawler.origin
    html_pages = [p for p in pages.values() if p.get("is_html")]
    home = pages.get(crawler.start_url) or (html_pages[0] if html_pages else None)
    if home:
        home["is_home"] = True

    # Brand name
    brand = None
    if home:
        brand = (home.get("meta") or {}).get("og:site_name")
        org = find_schema(home.get("jsonld", []), {"Organization", "LocalBusiness", "Corporation", "ProfessionalService"})
        if not brand and org and isinstance(org.get("name"), str):
            brand = org["name"]
        if not brand and home.get("title"):
            segs = re.split(r"\s[|\-–—·:]\s", home["title"])
            brand = min(segs, key=len).strip() if len(segs) > 1 else home["title"].strip()
    if not brand:
        brand = site_host.split(".")[0].capitalize()

    # Link graph
    inlinks = Counter()
    for p in html_pages:
        for l in {x["url"] for x in p["links_out"] if x["internal"]}:
            if l != p["url"]:
                inlinks[l] += 1
    # map final URLs -> canonical for duplicate detection
    titles = defaultdict(list)
    descs = defaultdict(list)
    for p in html_pages:
        if p["status"] == 200 and "noindex" not in (p.get("meta_robots", "") + p.get("x_robots", "")).lower():
            if p.get("canonical") and p["canonical"] != p["url"] and p["canonical"] != p["final_url"]:
                continue  # canonicalised duplicates are fine
            if p.get("title"):
                titles[p["title"].strip().lower()].append(p["url"])
            if p.get("meta_desc"):
                descs[p["meta_desc"].strip().lower()].append(p["url"])

    # social profiles found on home (for sameAs)
    social = []
    if home:
        for l in home.get("links_out", []):
            if re.search(r"(linkedin\.com|facebook\.com|twitter\.com|x\.com|instagram\.com|youtube\.com|tiktok\.com|"
                          r"github\.com|crunchbase\.com|wikipedia\.org|yelp\.com|pinterest\.com|threads\.net)/", l["url"]):
                if l["url"] not in social:
                    social.append(l["url"])
    logo = None
    if home:
        for src, alt in home.get("images", []):
            if "logo" in src.lower() or (alt and "logo" in alt.lower()):
                logo = src
                break

    crawler._social, crawler._logo = social, logo
    titles_by_url = {p["url"]: page_topic(p, brand) for p in html_pages}
    results = []
    for url, p in pages.items():
        issues = []
        status = p.get("status", 0)
        if status == 0 or status >= 400:
            issues.append(make_issue("http_error", f"Status {status or 'no response'}{' — ' + p['error'] if p.get('error') else ''}",
                                     fix("steps", "Restore the page, or add a 301 redirect from this URL to the most relevant live page, "
                                                  "then update every internal link that points here.")))
        if p.get("is_html"):
            issues += page_checks(p, crawler, brand, inlinks, titles, descs, titles_by_url, home)
        results.append(page_summary(p, issues, inlinks))

    # broken / redirect links (needs full link_status map)
    by_url = {r["url"]: r for r in results}
    for p in html_pages:
        broken, redirected = [], []
        for l in p["links_out"]:
            if not l["internal"]:
                continue
            st = crawler.link_status.get(l["url"])
            if not st:
                continue
            if st[0] == 0 or st[0] >= 400:
                broken.append(f"{l['url']}  (status {st[0] or 'no response'}, anchor: “{l['text'][:60]}”)")
            elif st[1] and st[1] != l["url"] and st[1].rstrip("/") != l["url"].rstrip("/"):
                redirected.append(f"{l['url']}  →  {st[1]}")
        r = by_url[p["url"]]
        if broken:
            r["issues"].append(make_issue("broken_links", f"{len(set(broken))} broken link(s) on this page",
                                          fix("steps", "Update or remove each link below. If the target page moved, link to the new URL "
                                                       "and add a 301 redirect from the old one."), sorted(set(broken))))
        if redirected:
            r["issues"].append(make_issue("redirect_links", f"{len(set(redirected))} link(s) go through a redirect",
                                          fix("steps", "Change each link to point directly at the final URL shown after the arrow."),
                                          sorted(set(redirected))))

    site_issues, site_fixes = site_checks(crawler, brand, home, social, logo, html_pages)
    return results, site_issues, site_fixes, brand


def page_checks(p, crawler, brand, inlinks, titles, descs, titles_by_url, home):
    I = []
    url = p["url"]
    final = p["final_url"]
    topic = page_topic(p, brand)
    robots_meta = (p.get("meta_robots", "") + " " + p.get("x_robots", "")).lower()
    noindex = "noindex" in robots_meta
    is_home = p.get("is_home")

    # ---- Technical
    if final.startswith("http://"):
        I.append(make_issue("not_https", "", fix("steps", "Install a TLS certificate (most hosts offer free Let's Encrypt), "
                                                         "301-redirect all http:// URLs to https://, and update internal links.")))
    if final.startswith("https://") and p.get("insecure_resources"):
        I.append(make_issue("mixed_content", f"{p['insecure_resources']} resource(s) loaded over http://",
                            fix("steps", "Change the src/href of these images, scripts, styles and iframes to https:// "
                                         "(or protocol-relative), and confirm each loads over HTTPS.")))
    if not p.get("viewport"):
        I.append(make_issue("viewport_missing", "", fix("code", '<meta name="viewport" content="width=device-width, initial-scale=1">',
                                                          "Add inside <head>.")))
    if not p.get("lang"):
        I.append(make_issue("lang_missing", "", fix("code", '<html lang="en">', "Use your content's language code (en, en-US, es…).")))
    path = urllib.parse.urlsplit(url).path
    url_probs = []
    if re.search(r"[A-Z]", path):
        url_probs.append("uppercase letters")
    if "_" in path:
        url_probs.append("underscores")
    if len(url) > 115:
        url_probs.append(f"{len(url)} characters long")
    if url_probs:
        clean = re.sub(r"_", "-", path.lower())
        I.append(make_issue("url_format", ", ".join(url_probs),
                            fix("text", crawler.origin + clean, "Only change live URLs together with a 301 redirect from the old URL.",
                                "Suggested URL")))
    if p.get("time_ms", 0) > 1500:
        I.append(make_issue("slow_response", f"Server took {p['time_ms']/1000:.1f}s to respond",
                            fix("steps", "Enable page caching / a CDN, compress HTML (gzip/brotli), and check slow plugins or "
                                         "database queries. Test with PageSpeed Insights for detail.")))
    if p.get("bytes", 0) > 1_000_000:
        I.append(make_issue("heavy_html", f"{p['bytes']/1_000_000:.1f} MB of HTML",
                            fix("steps", "Move inline scripts, styles, SVGs and base64 images into external cached files; paginate very long lists.")))

    # ---- Indexability
    if noindex:
        I.append(make_issue("noindex", f"robots directive: {robots_meta.strip()}",
                            fix("code", '<meta name="robots" content="index, follow">',
                                "Only if this page SHOULD appear in search: replace the noindex tag (and remove any X-Robots-Tag: noindex header).")))
    canon = p.get("canonical")
    if not canon:
        I.append(make_issue("canonical_missing", "", fix("code", f'<link rel="canonical" href="{html.escape(final)}">', "Add inside <head>.")))
    elif canon not in (url, final) and canon.rstrip("/") not in (url.rstrip("/"), final.rstrip("/")):
        I.append(make_issue("canonical_mismatch", f"Canonical → {canon}",
                            fix("code", f'<link rel="canonical" href="{html.escape(final)}">',
                                "If this page is the original version, point the canonical at itself.")))
    if crawler.sitemap_found and not noindex and url not in crawler.sitemap_urls and final not in crawler.sitemap_urls and p["status"] == 200:
        I.append(make_issue("not_in_sitemap", "", fix("code", f"<url>\n  <loc>{html.escape(final)}</loc>\n  <lastmod>{dt.date.today().isoformat()}</lastmod>\n</url>",
                                                       "Add to your XML sitemap (most CMS/SEO plugins do this automatically).")))

    # ---- Metadata
    title = (p.get("title") or "").strip()
    new_title = suggest_title(p, brand)
    if not title:
        I.append(make_issue("title_missing", "", fix("text", new_title, "Write it as <title>…</title> in <head>.", "Suggested title")))
    else:
        if len(title) > 60:
            I.append(make_issue("title_long", f"{len(title)} characters: “{title}”", fix("text", new_title, f"{len(new_title)} characters", "Suggested title")))
        elif len(title) < 30 and not is_home:
            I.append(make_issue("title_short", f"{len(title)} characters: “{title}”", fix("text", new_title, f"{len(new_title)} characters", "Suggested title")))
        dups = titles.get(title.lower(), [])
        if len(dups) > 1:
            I.append(make_issue("title_duplicate", f"Same title on {len(dups)} pages: “{title}”",
                                fix("text", new_title, "Make each page's title unique to its topic.", "Suggested title"),
                                [u for u in dups if u != url]))
    desc = (p.get("meta_desc") or "").strip()
    new_desc = suggest_meta(p, brand)
    desc_fix = fix("code", f'<meta name="description" content="{html.escape(new_desc, quote=True)}">',
                   f"{len(new_desc)} characters. Drafted from the page's own copy; adjust wording to include a reason to click.",
                   "Suggested meta description")
    if not desc:
        I.append(make_issue("meta_missing", "", desc_fix))
    else:
        if len(desc) > 160:
            I.append(make_issue("meta_long", f"{len(desc)} characters", desc_fix))
        elif len(desc) < 70:
            I.append(make_issue("meta_short", f"{len(desc)} characters: “{desc}”", desc_fix))
        dups = descs.get(desc.lower(), [])
        if len(dups) > 1:
            I.append(make_issue("meta_duplicate", f"Same description on {len(dups)} pages", desc_fix, [u for u in dups if u != url]))
    meta = p.get("meta") or {}
    if not meta.get("og:title") or not meta.get("og:description") or not meta.get("og:image"):
        img = meta.get("og:image") or (p["images"][0][0] if p.get("images") else "https://YOUR-DOMAIN/og-image.jpg")
        og = "\n".join([
            f'<meta property="og:type" content="{"article" if is_article_like(p) else "website"}">',
            f'<meta property="og:title" content="{html.escape(title or new_title, quote=True)}">',
            f'<meta property="og:description" content="{html.escape(desc or new_desc, quote=True)}">',
            f'<meta property="og:url" content="{html.escape(final)}">',
            f'<meta property="og:image" content="{html.escape(img)}">',
            f'<meta property="og:site_name" content="{html.escape(brand, quote=True)}">',
            '<meta name="twitter:card" content="summary_large_image">',
        ])
        missing = [k for k in ("og:title", "og:description", "og:image") if not meta.get(k)]
        I.append(make_issue("og_missing", "Missing: " + ", ".join(missing), fix("code", og, "Add inside <head>. Use a 1200×630 image for og:image.")))

    # ---- Content
    h1s = p.get("h1s", [])
    if not h1s:
        I.append(make_issue("h1_missing", "", fix("code", f"<h1>{html.escape(strip_brand(title, brand) or topic)}</h1>",
                                                  "Make the main page heading an <h1> (often it's styled text or an <h2>).")))
    elif len(h1s) > 1:
        I.append(make_issue("h1_multiple", f"{len(h1s)} H1s: " + " / ".join(f"“{h[:50]}”" for h in h1s[:4]),
                            fix("steps", f"Keep “{h1s[0][:80]}” as the only H1 and change the others to <h2>.")))
    levels = [l for l, _ in p.get("headings", [])]
    skips = []
    for a, b in zip(levels, levels[1:]):
        if b > a + 1:
            skips.append(f"H{a} → H{b}")
    if skips:
        I.append(make_issue("heading_skip", ", ".join(sorted(set(skips))),
                            fix("steps", "Use headings in order (H1 → H2 → H3). Change the level of the skipped heading, and use CSS for size instead.")))
    words = p.get("words", 0)
    if words < 300 and not is_home and p["status"] == 200 and not noindex:
        I.append(make_issue("thin_content", f"{words} words of main content",
                            fix("steps", f"Expand to 500+ words that fully answer what someone searching for “{topic}” wants: "
                                         "a direct 2-sentence answer at the top, key details, a short FAQ, and a clear next step. "
                                         "Or merge it into a stronger related page with a 301 redirect.")))
    missing_alt = [(src, alt) for src, alt in p.get("images", []) if alt is None or (alt.strip() == "" and not re.search(r"(spacer|pixel|blank|tracking)", src, re.I))]
    missing_alt = [(s, a) for s, a in missing_alt if a is None]  # alt="" is valid for decorative images
    if missing_alt:
        lines = [f'<img src="{html.escape(s)}" alt="{html.escape(suggest_alt(s, topic), quote=True)}">' for s, _ in missing_alt[:50]]
        I.append(make_issue("img_alt_missing", f"{len(missing_alt)} image(s) without an alt attribute",
                            fix("code", "\n".join(lines), "Drafted from file names: check each describes the image. "
                                "Use alt=\"\" for purely decorative images."), [s for s, _ in missing_alt]))

    # ---- Links
    empties = [l["url"] for l in p["links_out"] if not l["text"]]
    if empties:
        I.append(make_issue("empty_anchor", f"{len(empties)} link(s) have no text or aria-label",
                            fix("steps", "Add descriptive link text, or an aria-label for icon links (e.g. aria-label=\"Contact us\")."), empties))
    if not crawler.truncated and not is_home and inlinks.get(url, 0) == 0 and inlinks.get(final, 0) == 0 and p["status"] == 200:
        I.append(make_issue("orphan_page", "Found only via the sitemap",
                            fix("steps", "Link to this page from at least 2 related pages and from a relevant menu or hub page.")))
    if p.get("depth") and p["depth"] > 3:
        I.append(make_issue("deep_page", f"{p['depth']} clicks from the homepage",
                            fix("steps", "Link to it from the homepage, a category hub, or the main navigation.")))

    # ---- Tag errors
    tc = p.get("tag_counts") or {}
    if tc.get("title", 0) > 1:
        I.append(make_issue("title_multiple", f"{tc['title']} <title> tags", fix("steps", "Remove the extra <title> tags. This usually comes from a theme and an SEO plugin both adding one; switch off the theme's title output.")))
    if tc.get("description", 0) > 1:
        I.append(make_issue("meta_multiple", f"{tc['description']} meta descriptions", fix("steps", "Keep one <meta name=\"description\">. Check for a theme and an SEO plugin both writing one.")))
    if tc.get("canonical", 0) > 1:
        I.append(make_issue("canonical_multiple", f"{tc['canonical']} canonical tags", fix("code", f'<link rel="canonical" href="{html.escape(final)}">', "Keep only this one.")))
    if p.get("canonical_raw") and not re.match(r"^https?://", p["canonical_raw"]):
        I.append(make_issue("canonical_relative", f"href=\"{p['canonical_raw']}\"", fix("code", f'<link rel="canonical" href="{html.escape(canon or final)}">', "Use the full absolute URL.")))
    if canon and canon not in (url, final):
        st = crawler.link_status.get(canon)
        if st and (st[0] == 0 or st[0] >= 400 or (st[1] and st[1].rstrip("/") != canon.rstrip("/"))):
            I.append(make_issue("canonical_bad_target", f"Canonical → {canon} (status {st[0] or 'no response'}{', redirects to ' + st[1] if st[1] and st[1].rstrip('/') != canon.rstrip('/') else ''})",
                                fix("code", f'<link rel="canonical" href="{html.escape(final)}">', "Point the canonical at a live, final URL (usually this page itself).")))
    if p.get("meta_refresh"):
        I.append(make_issue("meta_refresh", "", fix("steps", "Replace the meta refresh with a server-side 301 redirect (in your host, CMS redirect plugin or .htaccess).")))
    if not p.get("charset", True):
        I.append(make_issue("charset_missing", "", fix("code", '<meta charset="utf-8">', "Make it the first tag inside <head>.")))
    if "nofollow" in robots_meta and not noindex:
        I.append(make_issue("robots_nofollow", f"robots directive: {robots_meta.strip()}", fix("code", '<meta name="robots" content="index, follow">', "Unless you deliberately want links ignored.")))
    nf = sorted({l["url"] for l in p["links_out"] if l["internal"] and l.get("nofollow")})
    if nf:
        I.append(make_issue("internal_nofollow", f"{len(nf)} internal link(s) with rel=nofollow", fix("steps", "Remove rel=\"nofollow\" from links to your own pages."), nf))
    hl = p.get("hreflang") or []
    if hl:
        bad = [l for h, l in hl if l.lower() != "x-default" and not re.fullmatch(r"[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|\d{3}))?", l.lower())]
        if bad:
            I.append(make_issue("hreflang_invalid", ", ".join(sorted(set(bad))), fix("steps", "Use ISO 639-1 language codes, optionally with an ISO 3166-1 region: en, en-us, es-mx. Note 'en-uk' is wrong; use 'en-gb'.")))
        if not any(l.lower() == "x-default" for h, l in hl):
            I.append(make_issue("hreflang_no_xdefault", "", fix("code", f'<link rel="alternate" hreflang="x-default" href="{html.escape(final)}">', "Point x-default at your default or language-picker page.")))
        no_ret = []
        for h, l in hl:
            hn = normalize_url(h)
            other = crawler.pages.get(hn)
            if other and other.get("is_html") and hn != url and not any(normalize_url(x) in (url, final) for x, _ in other.get("hreflang") or []):
                no_ret.append(f"{hn} ({l})")
        if no_ret:
            I.append(make_issue("hreflang_no_return", f"{len(no_ret)} alternate(s) don't link back", fix("steps", "Add matching hreflang tags on each alternate page that point back to this page."), no_ret))

    # ---- AIO: crawlability
    raw_w, raw_s = p.get("raw_words_all", p.get("words_all", 0)), p.get("raw_scripts", p.get("scripts", 0))
    if raw_w < 60 and (raw_s >= 3 or p.get("raw_root_app_div", p.get("root_app_div"))):
        I.append(make_issue("js_rendered", f"Only {raw_w} words in the raw HTML; {raw_s} scripts" +
                            (" (Google renders it; most AI crawlers don't)" if p.get("rendered") else ""),
                            fix("steps", "Serve the main content in the initial HTML using server-side rendering or static pre-rendering "
                                         "(e.g. Next.js SSR/SSG, Nuxt SSR, prerender.io). Check by viewing the page source, not the inspector.")))

    # ---- AIO: structured data
    if p.get("jsonld_errors"):
        I.append(make_issue("jsonld_invalid", "; ".join(p["jsonld_errors"]),
                            fix("steps", "Fix the JSON syntax (often a trailing comma, unescaped quote or stray HTML comment), "
                                         "then validate at validator.schema.org and Google's Rich Results Test.")))
    types = set(p.get("schema_types", []))
    article = is_article_like(p)
    pub, mod = page_dates(p)
    desc_text = desc or new_desc
    if is_home:
        if not types & {"Organization", "LocalBusiness", "Corporation", "ProfessionalService", "WebSite"} and not any(
                t.endswith("Business") or t.endswith("Organization") for t in types):
            I.append(make_issue("org_schema_missing", "", fix("code", jsonld_block(org_schema(crawler, brand, home, desc_text)),
                                                                "Add to the homepage <head>. Fill in logo/sameAs and contact details if left as placeholders.")))
    elif article and not types & {"Article", "BlogPosting", "NewsArticle", "TechArticle", "Report", "ScholarlyArticle"}:
        I.append(make_issue("article_schema_missing", "", fix("code", jsonld_block(article_schema(p, brand, crawler, desc_text, pub, mod)),
                                                               "Add to this page's <head>. Replace any [placeholder] values.")))
    elif not types:
        I.append(make_issue("schema_missing", "", fix("code", jsonld_block(webpage_schema(p, brand, crawler, desc_text)),
                                                       "Baseline WebPage schema. Use a more specific type if it fits (Service, Product, FAQPage, ContactPage, AboutPage).")))
    qa = [(s["heading"], s["paras"][0]) for s in p.get("sections", []) if is_question(s["heading"]) and s["paras"]]
    if len(qa) >= 2 and "FAQPage" not in types:
        I.append(make_issue("faq_opportunity", f"{len(qa)} question headings with answers",
                            fix("code", jsonld_block(faq_schema(qa)), "Only mark up questions and answers that are visible on the page.")))
    if not is_home and "BreadcrumbList" not in types and urllib.parse.urlsplit(final).path.strip("/"):
        I.append(make_issue("breadcrumb_missing", "", fix("code", jsonld_block(breadcrumb_schema(final, crawler, titles_by_url, topic, brand)),
                                                           "Ideally also show visible breadcrumbs on the page.")))

    # ---- AIO: answerability (content pages only)
    if words >= 400 and not is_home:
        heads = [t for l, t in p.get("headings", []) if l in (2, 3)]
        if heads and not any(is_question(h) for h in heads):
            examples = [f"{h} → " + rephrase_question(h, topic) for h in heads[:4]]
            I.append(make_issue("no_question_headings", f"{len(heads)} H2/H3 headings, none phrased as a question",
                                fix("text", "\n".join(examples), "Rephrase a few headings as the questions your customers actually ask.",
                                    "Example rewrites"), heads))
        long_first = [s for s in p.get("sections", []) if s["paras"] and len(s["paras"][0].split()) > 90]
        if p.get("sections") and len(long_first) >= max(2, len(p["sections"]) // 2):
            ex = long_first[0]
            short = smart_trim(ex["paras"][0], 320)
            I.append(make_issue("no_answer_first", f"{len(long_first)} of {len(p['sections'])} sections open with 90+ word paragraphs",
                                fix("text", f"Under “{ex['heading']}”, start with a 40–60 word answer, e.g.:\n\n{short}",
                                    "Put the direct answer first, then the detail. Run with --ai for fully rewritten answers.",
                                    "Answer-first pattern"), [s["heading"] for s in long_first]))
        if words >= 600 and p.get("lists", 0) == 0 and p.get("tables", 0) == 0:
            I.append(make_issue("no_structure", f"{words} words, no lists or tables",
                                fix("steps", "Turn steps, features, comparisons or key facts into a bulleted list, numbered steps or a table.")))
        longp = [x for x in p.get("paragraphs", []) if len(x.split()) > 150]
        if len(longp) >= 2:
            I.append(make_issue("long_paragraphs", f"{len(longp)} paragraphs over 150 words",
                                fix("steps", "Split each into 2 to 4 sentence paragraphs, each making one point.")))

    # ---- AIO: trust
    if article:
        if not has_author(p):
            I.append(make_issue("author_missing", "", fix("steps", "Show a visible byline linked to an author bio page (credentials, experience), "
                                                                   "and add \"author\": {\"@type\": \"Person\", \"name\": …, \"url\": …} to the Article schema.")))
        if not pub and not mod:
            I.append(make_issue("date_missing", "", fix("code", f'<meta property="article:published_time" content="{dt.date.today().isoformat()}">\n'
                                                                 f'<meta property="article:modified_time" content="{dt.date.today().isoformat()}">',
                                                         "Use the real dates. Also show “Updated <date>” visibly and add datePublished/dateModified to the schema.")))
        last = parse_date(mod) or parse_date(pub)
        if last and (dt.datetime.now() - last).days > 365:
            I.append(make_issue("stale_content", f"Last dated {last.date().isoformat()}",
                                fix("steps", "Review facts, stats and links; add what's new; then update dateModified and the visible date.")))
        ext = [l for l in p["links_out"] if not l["internal"] and not re.search(r"facebook|twitter|x\.com|linkedin|instagram|youtube|pinterest|tiktok", l["url"])]
        if words >= 800 and not ext:
            I.append(make_issue("no_citations", "", fix("steps", "Cite 2 to 4 authoritative sources (studies, official stats, standards bodies) "
                                                                 "inline where you make claims.")))
    return I


def rephrase_question(h, topic):
    h0 = h.strip().rstrip(":.")
    low = h0.lower()
    if re.match(r"^(benefits?|advantages?) of ", low):
        return f"What are the benefits of {h0.split(' of ', 1)[1]}?"
    if re.match(r"^(types|kinds) of ", low):
        return f"What types of {h0.split(' of ', 1)[1]} are there?"
    if low.startswith(("pricing", "cost", "price")):
        return f"How much does {topic} cost?"
    if low.startswith(("process", "our process", "steps")):
        return f"How does the {topic} process work?"
    if low.startswith(("why choose", "why us")):
        return f"Why choose us for {topic}?"
    if low.startswith("about"):
        return f"Who is {h0[5:].strip() or 'behind this'}?"
    if len(h0.split()) <= 4:
        return f"What is {h0[0].lower() + h0[1:] if not h0[:2].isupper() else h0}?"
    return f"How does {h0[0].lower() + h0[1:]} work?"


def org_schema(crawler, brand, home, desc):
    return {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "Organization", "@id": crawler.origin + "/#organization", "name": brand, "url": crawler.origin + "/",
             "logo": crawler._logo or crawler.origin + "/[path-to-logo].png", "description": desc,
             "sameAs": crawler._social or ["https://www.linkedin.com/company/[your-company]"]},
            {"@type": "WebSite", "@id": crawler.origin + "/#website", "url": crawler.origin + "/", "name": brand,
             "publisher": {"@id": crawler.origin + "/#organization"}},
        ],
    }


def article_schema(p, brand, crawler, desc, pub, mod):
    img = (p.get("meta") or {}).get("og:image") or (p["images"][0][0] if p.get("images") else crawler.origin + "/[image].jpg")
    author = (p.get("meta") or {}).get("author") or "[Author name]"
    return {
        "@context": "https://schema.org", "@type": "Article",
        "headline": smart_trim(page_topic(p, brand), 110), "description": desc, "image": img,
        "author": {"@type": "Person", "name": author, "url": crawler.origin + "/[author-bio-page]"},
        "publisher": {"@type": "Organization", "name": brand, "@id": crawler.origin + "/#organization"},
        "datePublished": pub or "[YYYY-MM-DD]", "dateModified": mod or pub or "[YYYY-MM-DD]",
        "mainEntityOfPage": p["final_url"],
    }


def webpage_schema(p, brand, crawler, desc):
    return {
        "@context": "https://schema.org", "@type": "WebPage", "name": page_topic(p, brand), "description": desc,
        "url": p["final_url"], "isPartOf": {"@type": "WebSite", "name": brand, "url": crawler.origin + "/"},
        "publisher": {"@type": "Organization", "name": brand, "@id": crawler.origin + "/#organization"},
    }


def faq_schema(qa):
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in qa[:10]]}


def breadcrumb_schema(url, crawler, titles_by_url, topic, brand):
    parts = urllib.parse.urlsplit(url).path.strip("/").split("/")
    items = [{"@type": "ListItem", "position": 1, "name": "Home", "item": crawler.origin + "/"}]
    acc = ""
    for i, seg in enumerate(parts):
        acc += "/" + seg
        u = crawler.origin + acc + ("/" if url.endswith("/") or i < len(parts) - 1 else "")
        name = topic if i == len(parts) - 1 else (titles_by_url.get(normalize_url(u)) or titles_by_url.get(normalize_url(u.rstrip("/")))
                                                  or slug_words(u) or seg)
        items.append({"@type": "ListItem", "position": i + 2, "name": name, "item": u})
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items}


def site_checks(crawler, brand, home, social, logo, html_pages):
    crawler._social, crawler._logo = social, logo
    issues, fixes = [], []
    home_url = crawler.origin + "/"
    if not crawler.robots_txt:
        issues.append(make_issue("robots_missing", "No robots.txt at " + home_url + "robots.txt"))
    if not crawler.sitemap_found:
        issues.append(make_issue("sitemap_missing", "Checked robots.txt, /sitemap.xml, /sitemap_index.xml and /wp-sitemap.xml"))
    elif crawler.sitemap_urls and not any(crawler.sitemap_urls.values()):
        issues.append(make_issue("sitemap_lastmod_missing", f"{len(crawler.sitemap_urls)} URLs, none with <lastmod>"))

    blocked_search, blocked_train = [], []
    if crawler.robots:
        for bot, use in AI_SEARCH_BOTS.items():
            if not crawler.robots.can_fetch(bot, home_url):
                blocked_search.append(f"{bot} — {use}")
        for bot, use in AI_TRAINING_BOTS.items():
            if not crawler.robots.can_fetch(bot, home_url):
                blocked_train.append(f"{bot} — {use}")
    if blocked_search:
        allow = "".join(f"User-agent: {b.split(' — ')[0]}\nAllow: /\n\n" for b in blocked_search)
        issues.append(make_issue("ai_search_blocked", f"{len(blocked_search)} crawler(s) blocked",
                                 fix("code", allow.strip(), "In robots.txt, replace the Disallow rules for these crawlers with the lines above. "
                                     "Also check your CDN/firewall (e.g. Cloudflare 'Block AI bots') isn't blocking them."), blocked_search))
    if blocked_train:
        issues.append(make_issue("ai_training_blocked", f"{len(blocked_train)} crawler(s) blocked", None, blocked_train))
    if not crawler.llms_txt:
        issues.append(make_issue("llms_txt_missing", "No /llms.txt found"))
    org = find_schema(home.get("jsonld", []) if home else [], {"Organization", "LocalBusiness", "Corporation", "ProfessionalService"})
    if org is not None and not org.get("sameAs"):
        issues.append(make_issue("org_sameas_missing", "Organization schema found, but no sameAs",
                                 fix("code", json.dumps({"sameAs": social or ["https://www.linkedin.com/company/[your-company]"]}, indent=2),
                                     "Add this property to your existing Organization schema.")))

    # Site-wide fix files
    sm_line = "".join(f"Sitemap: {s}\n" for s in (re.findall(r"(?im)^\s*sitemap:\s*(\S+)", crawler.robots_txt or "") or [home_url + "sitemap.xml"]))
    ai_block = "# --- AI search & answer engines: allow ---\n" + "".join(
        f"User-agent: {b}\nAllow: /\n\n" for b in AI_SEARCH_BOTS if b not in ("Googlebot", "Bingbot", "Applebot"))
    robots_fix = ("User-agent: *\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\n\n" if not crawler.robots_txt else
                  "# Keep your existing rules, and make sure nothing below is disallowed.\n\n") + ai_block + \
        "# --- AI training crawlers: your choice. Delete this block to allow, keep to opt out ---\n" + \
        "# User-agent: GPTBot\n# Disallow: /\n\n" + sm_line
    fixes.append({"id": "robots", "title": "robots.txt" + (" (new file)" if not crawler.robots_txt else " — AI crawler rules"),
                  "note": "Upload to the site root as /robots.txt. Adjust the Disallow lines to your CMS." if not crawler.robots_txt else
                  "Merge into your current robots.txt. Make sure no rule disallows the AI search crawlers.",
                  "lang": "text", "value": robots_fix, "show": bool(blocked_search or not crawler.robots_txt)})
    # llms.txt
    groups = defaultdict(list)
    for p in sorted(html_pages, key=lambda x: (x.get("depth") or 9, x["url"])):
        if p["status"] != 200 or "noindex" in (p.get("meta_robots", "") + p.get("x_robots", "")).lower():
            continue
        seg = urllib.parse.urlsplit(p["final_url"]).path.strip("/").split("/")[0]
        groups[seg.replace("-", " ").title() if seg and "/" in urllib.parse.urlsplit(p["final_url"]).path.strip("/") else "Main pages"].append(p)
    lines = [f"# {brand}", "", f"> {(home.get('meta_desc') if home else '') or suggest_meta(home, brand) if home else brand}", ""]
    for g, ps in sorted(groups.items(), key=lambda kv: (kv[0] != "Main pages", kv[0])):
        lines.append(f"## {g}")
        for p in ps[:40]:
            d = p.get("meta_desc") or first_good_paragraph(p)
            lines.append(f"- [{page_topic(p, brand)}]({p['final_url']})" + (f": {smart_trim(d, 140)}" if d else ""))
        lines.append("")
    fixes.append({"id": "llms", "title": "llms.txt (draft)", "lang": "markdown", "value": "\n".join(lines),
                  "note": "Upload to the site root as /llms.txt. Optional and still an emerging convention; trim to your most useful pages.",
                  "show": not crawler.llms_txt})
    if home:
        fixes.append({"id": "org", "title": "Organization + WebSite schema (homepage)", "lang": "html",
                      "value": jsonld_block(org_schema(crawler, brand, home, home.get("meta_desc") or suggest_meta(home, brand))),
                      "note": "Paste into the homepage <head>. Check the logo URL and add every official profile to sameAs.",
                      "show": True})
    if not crawler.sitemap_found:
        urls = [p["final_url"] for p in html_pages if p["status"] == 200][:500]
        sm = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "".join(
            f"  <url><loc>{html.escape(u)}</loc><lastmod>{dt.date.today().isoformat()}</lastmod></url>\n" for u in urls) + "</urlset>"
        fixes.append({"id": "sitemap", "title": "sitemap.xml (generated from this crawl)", "lang": "xml", "value": sm,
                      "note": "Better: turn on your CMS's automatic sitemap (Yoast, Rank Math, Squarespace, Wix and Webflow all have one). "
                              "Then submit it in Google Search Console and Bing Webmaster Tools.", "show": True})
    if home and not home.get("favicon"):
        fav = fetch(crawler.origin + "/favicon.ico", "GET", 10, 4096)
        if fav["status"] != 200 or not fav["body"]:
            issues.append(make_issue("favicon_missing", "No <link rel=icon> and no /favicon.ico",
                                     fix("code", '<link rel="icon" href="/favicon.png" sizes="48x48">', "Use a square image at least 48×48 px.")))
    return issues, fixes


def page_summary(p, issues, inlinks):
    def score(cat):
        s = 100
        for i in {i["id"]: i for i in issues if i["cat"] == cat}.values():
            s -= SEVERITY_WEIGHT[i["sev"]]
        return max(0, s)
    return {
        "url": p["url"], "final_url": p.get("final_url", p["url"]), "status": p.get("status", 0),
        "title": p.get("title"), "words": p.get("words", 0), "time_ms": p.get("time_ms", 0),
        "depth": p.get("depth"), "inlinks": inlinks.get(p["url"], 0), "schema": p.get("schema_types", []),
        "is_html": p.get("is_html", False), "issues": issues, "redirect_to": p.get("redirect_to"),
        "seo": score("seo"), "aio": score("aio"),
    } if p.get("is_html") or not (p.get("status", 0) == 0 or p.get("status", 0) >= 400) else {
        "url": p["url"], "final_url": p.get("final_url", p["url"]), "status": p.get("status", 0), "title": None,
        "words": 0, "time_ms": p.get("time_ms", 0), "depth": p.get("depth"), "inlinks": inlinks.get(p["url"], 0),
        "schema": [], "is_html": False, "issues": issues, "redirect_to": None, "seo": 0, "aio": None,
    }


# ----------------------------------------------------------------------------------------------
# Optional: Claude-written fixes
# ----------------------------------------------------------------------------------------------
AI_ISSUES = {"title_missing", "title_long", "title_short", "title_duplicate", "meta_missing", "meta_long", "meta_short",
             "meta_duplicate", "no_answer_first", "no_question_headings", "thin_content"}


def ai_rewrite(results, crawler, brand, max_pages=60, log=print):
    try:
        import anthropic
    except ImportError:
        log("  --ai skipped: run `pip install anthropic` first.")
        return 0
    targets = [r for r in results if any(i["id"] in AI_ISSUES for i in r["issues"])][:max_pages]
    if not targets:
        return 0
    client = anthropic.Anthropic()
    schema = {
        "type": "object", "additionalProperties": False, "required": ["pages"],
        "properties": {"pages": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["url", "title", "meta_description", "question_headings", "answer_first", "content_outline"],
            "properties": {
                "url": {"type": "string"},
                "title": {"type": "string"},
                "meta_description": {"type": "string"},
                "question_headings": {"type": "array", "items": {"type": "string"}},
                "answer_first": {"type": "string"},
                "content_outline": {"type": "array", "items": {"type": "string"}},
            }}}}}
    system = (
        "You are a senior SEO and AI-search (answer engine) copywriter. For each page, write: "
        "a title of 50-60 characters with the main topic first and the brand last after ' | '; "
        "a meta description of 140-155 characters with a concrete benefit and a soft call to action; "
        "3-5 H2 headings phrased as questions real customers ask; "
        "a 40-60 word direct answer paragraph for the page's main question, factual and self-contained; "
        "and, for pages with under 300 words, a 4-6 item outline of sections to add (otherwise an empty list). "
        "Use only facts present in the page content; never invent prices, statistics, credentials or claims. "
        "Match the site's tone. Return the url exactly as given.")
    page_map = {r["url"]: r for r in targets}
    done = 0
    for i in range(0, len(targets), 8):
        chunk = targets[i:i + 8]
        payload = []
        for r in chunk:
            p = crawler.pages[r["url"]]
            payload.append({"url": r["url"], "brand": brand, "current_title": p.get("title"), "current_meta": p.get("meta_desc"),
                            "h1": (p.get("h1s") or [None])[0], "headings": [t for l, t in p.get("headings", []) if l in (2, 3)][:15],
                            "content": smart_trim(" ".join(p.get("paragraphs", [])), 2500), "word_count": p.get("words", 0)})
        log(f"  Claude is writing fixes for pages {i + 1}-{i + len(chunk)} of {len(targets)}")
        try:
            # The best writing model (Opus 5.5, see seo_ai.py) so suggested copy is never weaker than what's on the page.
            import seo_ai
            resp = client.beta.messages.create(
                model=seo_ai.WRITING_MODEL, max_tokens=16000, system=system, betas=[seo_ai.FALLBACK_BETA], fallbacks="default",
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": "Pages:\n" + json.dumps(payload, ensure_ascii=False)}],
            )
        except anthropic.AuthenticationError:
            log("  --ai stopped: no valid API key. Set ANTHROPIC_API_KEY (or run `ant auth login`).")
            return done
        except anthropic.RateLimitError:
            log("  --ai paused by rate limit; waiting 30s")
            time.sleep(30)
            continue
        except anthropic.APIStatusError as e:
            log(f"  --ai error {e.status_code}: {e.message}")
            continue
        except anthropic.APIConnectionError as e:
            log(f"  --ai connection error: {e}")
            continue
        if resp.stop_reason == "refusal":
            continue
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        for item in data.get("pages", []):
            r = page_map.get(item.get("url"))
            if not r:
                continue
            done += 1
            for iss in r["issues"]:
                if iss["id"].startswith("title_") and item.get("title"):
                    iss["fix"] = fix("text", item["title"], f"{len(item['title'])} characters · written by Claude", "Suggested title")
                elif iss["id"].startswith("meta_") and item.get("meta_description"):
                    md = item["meta_description"]
                    iss["fix"] = fix("code", f'<meta name="description" content="{html.escape(md, quote=True)}">',
                                     f"{len(md)} characters · written by Claude", "Suggested meta description")
                elif iss["id"] == "no_question_headings" and item.get("question_headings"):
                    iss["fix"] = fix("text", "\n".join(f"<h2>{h}</h2>" for h in item["question_headings"]),
                                     "Written by Claude from your page content", "Question-style headings")
                elif iss["id"] == "no_answer_first" and item.get("answer_first"):
                    iss["fix"] = fix("text", item["answer_first"], "Place right under the H1 or the main H2 · written by Claude",
                                     "Direct answer paragraph")
                elif iss["id"] == "thin_content" and item.get("content_outline"):
                    iss["fix"] = fix("text", (item.get("answer_first", "") + "\n\nSections to add:\n" +
                                              "\n".join(f"• {x}" for x in item["content_outline"])).strip(),
                                     "Written by Claude from your page content", "Content plan")
    return done


# ----------------------------------------------------------------------------------------------
# Scoring, history, output
# ----------------------------------------------------------------------------------------------
def grade(s):
    return "A" if s >= 90 else "B" if s >= 80 else "C" if s >= 70 else "D" if s >= 60 else "F"


def score_site(results, site_issues):
    html_res = [r for r in results if r["is_html"] or r["status"] == 0 or r["status"] >= 400]
    out = {}
    for cat in ("seo", "aio"):
        scored = [r for r in html_res if r[cat] is not None]  # error pages count as 0 for SEO and are skipped for AIO
        page_avg = sum(r[cat] for r in scored) / len(scored) if scored else 0
        site = 100 - sum(SITE_SEVERITY_WEIGHT[i["sev"]] for i in site_issues if i["cat"] == cat and i["id"] not in UNSCORED)
        out[cat] = round(0.75 * page_avg + 0.25 * max(0, site))
    out["overall"] = round((out["seo"] + out["aio"]) / 2)
    # area pass rates
    areas = {}
    for iid, (cat, sev, area, *_rest) in ISSUES.items():
        areas.setdefault(area, cat)
    area_rates = []
    for area, cat in areas.items():
        failing = sum(1 for r in html_res if any(i["area"] == area for i in r["issues"]))
        site_fail = any(i["area"] == area for i in site_issues)
        rate = 100 * (1 - failing / len(html_res)) if html_res else 0
        if site_fail and rate > 0:
            rate = rate * 0.85
        area_rates.append({"area": area, "cat": cat, "pass": round(rate), "failing": failing, "site": site_fail})
    out["areas"] = area_rates
    return out


def issue_key(i, url):
    return f"{i['id']}|{url}"


def render_template(tpl, blob, host):
    try:
        import brand
    except ImportError:
        brand = None
    name = brand.NAME if brand else "SEO & AIO Audit"
    if brand:
        tpl = (tpl.replace("__BRAND_LIGHT__", brand.css_vars(brand.LIGHT)).replace("__BRAND_DARK__", brand.css_vars(brand.DARK))
               .replace("__BRAND_WORDMARK__", brand.wordmark(28)).replace("__BRAND_TAGLINE__", html.escape(brand.TAGLINE))
               .replace("__BRAND_FAVICON__", brand.FAVICON))
    return tpl.replace("__REPORT_DATA__", blob).replace("__REPORT_TITLE__", html.escape(f"{host} · {name}"))


def write_outputs(crawler, results, site_issues, site_fixes, brand, scores, out_dir, ai_used, extras=None):
    extras = extras or {}
    host = crawler.site_host
    site_dir = os.path.join(out_dir, re.sub(r"[^\w.-]", "_", host))
    os.makedirs(site_dir, exist_ok=True)
    now = dt.datetime.now()
    stamp = now.strftime("%Y-%m-%d_%H%M%S")
    hist_path = os.path.join(site_dir, "history.json")
    history = []
    if os.path.exists(hist_path):
        try:
            with open(hist_path) as f:
                history = json.load(f)
        except Exception:
            history = []
    counts = Counter(i["sev"] for r in results for i in r["issues"]) + Counter(i["sev"] for i in site_issues)
    keys = sorted({issue_key(i, r["url"]) for r in results for i in r["issues"]} | {issue_key(i, "site") for i in site_issues})
    prev = history[-1] if history else None
    changes = None
    if prev:
        pk = set(prev.get("issue_keys", []))
        ck = set(keys)
        crawled_now = {r["url"] for r in results} | {"site"}
        fixed = sorted(k for k in pk - ck if k.split("|", 1)[1] in crawled_now)
        new = sorted(ck - pk)
        title_of = {iid: v[3] for iid, v in ISSUES.items()}
        changes = {"since": prev["date"],
                   "new": [{"id": k.split("|")[0], "title": title_of.get(k.split("|")[0], k), "url": k.split("|", 1)[1]} for k in new][:500],
                   "fixed": [{"id": k.split("|")[0], "title": title_of.get(k.split("|")[0], k), "url": k.split("|", 1)[1]} for k in fixed][:500],
                   "new_count": len(new), "fixed_count": len(fixed)}
    run = {"date": now.isoformat(timespec="minutes"), "seo": scores["seo"], "aio": scores["aio"], "overall": scores["overall"],
           "pages": len(results), "critical": counts.get("critical", 0), "warning": counts.get("warning", 0),
           "notice": counts.get("notice", 0), "issue_keys": keys, "report": f"report_{stamp}.html"}
    g = (extras.get("rankings") or {}).get("gsc") or {}
    if g.get("connected"):
        run.update(clicks=g["totals"]["clicks"], impressions=g["totals"]["impressions"], position=g["totals"]["position"])
    tr = (extras.get("rankings") or {}).get("tracked") or {}
    if tr.get("keywords"):
        run["ranks"] = {r["keyword"]: {"g": r.get("gsc_position"), "s": r.get("position"), "m": r.get("map_pack")} for r in tr["keywords"]}
    prof = (extras.get("backlinks") or {}).get("profile") or {}
    if prof.get("referring_domains") is not None:
        run["ref_domains"] = prof["referring_domains"]
        run["backlinks"] = prof.get("backlinks")
    if (extras.get("local") or {}).get("score") is not None:
        run["local"] = extras["local"]["score"]
    av = extras.get("ai_visibility") or {}
    if av.get("score") is not None:
        run["ai_vis"] = av["score"]
    for gr in ((extras.get("local") or {}).get("grid") or {}).get("grids", []):
        run.setdefault("grid", {})[gr["keyword"]] = gr["top3"]
    # issue groups ranked by impact, for the weekly summary
    grp = defaultdict(lambda: {"n": 0})
    for r in results:
        for i in {x["id"]: x for x in r["issues"]}.values():
            grp[i["id"]].update(title=i["title"], sev=i["sev"]); grp[i["id"]]["n"] += 1
    groups = sorted(grp.values(), key=lambda g_: -SEVERITY_WEIGHT[g_["sev"]] * g_["n"])
    try:
        import seo_extras
        summary = seo_extras.weekly_summary(scores, prev, counts, changes, extras.get("rankings") or {}, extras.get("keywords"), groups)
    except Exception:
        summary = None
    history.append(run)
    with open(hist_path, "w") as f:
        json.dump(history, f, indent=1)
    # email alerts (rank drops, new critical errors, lost links, AI visibility drops)
    alerts = None
    try:
        import seo_alerts
        extras["_sev"] = {k: v[1] for k, v in ISSUES.items()}
        found = seo_alerts.find_alerts(prev, run, changes, extras, extras.get("_cfg") or {})
        alerts = seo_alerts.notify(site_dir, host, found, (extras.get("_cfg") or {}).get("_report_url", ""), print)
        seo_alerts.site_up(site_dir)
    except ImportError:
        pass
    except Exception as e:
        alerts = {"error": str(e)}

    data = {
        "version": VERSION, "brand_name": __import__("brand").NAME if os.path.exists(os.path.join(TOOL_DIR, "brand.py")) else None, "site": crawler.origin, "host": host, "brand": brand, "date": run["date"],
        "duration": crawler.duration, "max_pages": crawler.max_pages, "truncated": crawler.truncated,
        "sitemap_count": len(crawler.sitemap_urls), "robots": bool(crawler.robots_txt), "llms": crawler.llms_txt,
        "ai_used": ai_used, "scores": scores, "counts": dict(counts),
        "history": [{k: v for k, v in h.items() if k != "issue_keys"} for h in history[-26:]],
        "changes": changes, "site_issues": site_issues, "site_fixes": site_fixes,
        "catalog": {k: {"cat": v[0], "sev": v[1], "area": v[2], "title": v[3], "why": v[4]} for k, v in ISSUES.items()},
        "pages": results, "summary": summary,
        "rankings": extras.get("rankings"), "keywords": extras.get("keywords"), "config": extras.get("config"),
        "local": extras.get("local"), "speed": extras.get("speed"), "backlinks": extras.get("backlinks"), "accounts": extras.get("accounts"), "pr": extras.get("pr"), "trust": extras.get("trust"), "domain": extras.get("domain"), "integrations": extras.get("integrations"),
        "ai_visibility": extras.get("ai_visibility"), "alerts": alerts, "internal_links": extras.get("internal_links"),
        "render": extras.get("render"),
        "rank_history": [{"date": h["date"], "ranks": h["ranks"]} for h in history[-12:] if h.get("ranks")],
        "ai_history": [{"date": h["date"], "v": h["ai_vis"]} for h in history[-12:] if h.get("ai_vis") is not None],
    }
    with open(TEMPLATE_PATH, encoding="utf-8") as f:
        tpl = f.read()
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    page = render_template(tpl, blob, host)
    report_path = os.path.join(site_dir, run["report"])
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(page)
    with open(os.path.join(site_dir, "latest.html"), "w", encoding="utf-8") as f:
        f.write(page)

    csv_path = os.path.join(site_dir, f"issues_{stamp}.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["page", "category", "severity", "area", "issue", "detail", "fix", "fix_note"])
        for i in site_issues:
            w.writerow(["(site-wide)", i["cat"].upper(), i["sev"], i["area"], i["title"], i["detail"],
                        (i.get("fix") or {}).get("value", ""), (i.get("fix") or {}).get("note", "")])
        sev_order = {"critical": 0, "warning": 1, "notice": 2}
        for r in results:
            for i in sorted(r["issues"], key=lambda x: sev_order[x["sev"]]):
                w.writerow([r["url"], i["cat"].upper(), i["sev"], i["area"], i["title"], i["detail"],
                            (i.get("fix") or {}).get("value", ""), (i.get("fix") or {}).get("note", "")])
    return report_path, csv_path


def run_audit(url, max_pages=500, workers=6, out_dir=None, ai=False, ai_max=60, delay=0.0, log=print, crawler_ref=None, cfg=None):
    out_dir = out_dir or os.path.join(TOOL_DIR, "reports")
    crawler = Crawler(url, max_pages=max_pages, workers=workers, delay=delay, log=log, render_js=(cfg or {}).get("render_js", "auto"))
    if crawler_ref is not None:
        crawler_ref.append(crawler)
    log(f"Auditing {crawler.start_url} (up to {max_pages} pages)")
    crawler.crawl()
    if not any(p.get("is_html") for p in crawler.pages.values()):
        raise RuntimeError(f"Could not load any HTML pages from {crawler.start_url}. "
                           f"First response: {next(iter(crawler.pages.values()), {}).get('error') or 'none'}")
    log("Analysing pages and writing fixes…")
    results, site_issues, site_fixes, brand = analyse(crawler)
    ai_used = 0
    if ai:
        crawler.progress["phase"] = "Writing fixes with Claude"
        ai_used = ai_rewrite(results, crawler, brand, ai_max, log)
    extras = {"render": crawler.render_info}
    cfg = cfg or {"_dir": TOOL_DIR}
    try:
        import seo_research
        crawler.progress["phase"] = "Finding internal link opportunities"
        seo_research.save_index(out_dir, crawler)  # also used by competitor comparison and content briefs
        docs = [seo_research.page_doc(p) for p in crawler.pages.values() if p.get("is_html") and p.get("status") == 200]
        extras["internal_links"] = seo_research.internal_links(docs, brand)
        log(f"Internal links: {len(extras['internal_links'])} suggestions")
    except ImportError:
        pass
    except Exception as e:
        log(f"  Internal link suggestions failed: {e}")
    try:
        import seo_integrations as integ
    except ImportError:
        integ = None
    if integ:
        # Local SEO and page speed add issues, so they run before scoring
        crawler.progress["phase"] = "Checking local SEO"
        try:
            local = integ.local_seo(cfg, crawler, results, brand, make_issue, fix, log)
            site_issues.extend(local.pop("issues"))
            extras["local"] = local
        except Exception as e:
            log(f"  Local SEO check failed: {e}")
        try:
            import seo_trust
            crawler.progress["phase"] = "Checking authors and trust"
            trust = seo_trust.trust(cfg, crawler, results, brand, make_issue, fix, log)
            site_issues.extend(trust.pop("issues"))
            extras["trust"] = trust
        except ImportError:
            pass
        except Exception as e:
            log(f"  Trust check failed: {e}")
        if (cfg.get("domain_health") or {}).get("enabled", True):
            try:
                import seo_domain
                crawler.progress["phase"] = "Checking domain health (email, blacklists, expiry)"
                dom = seo_domain.domain_health(cfg, crawler.site_host, make_issue, fix, log)
                site_issues.extend(dom.pop("issues"))
                extras["domain"] = dom
            except ImportError:
                pass
            except Exception as e:
                log(f"  Domain health check failed: {e}")
        n_speed = int(cfg.get("pagespeed_pages", 5) or 0)
        if n_speed > 0 and cfg.get("pagespeed", True):
            crawler.progress["phase"] = "Testing page speed"
            ok_pages = [r for r in results if r["is_html"] and r["status"] == 200]
            ok_pages.sort(key=lambda r: (not crawler.pages.get(r["url"], {}).get("is_home"), -(r.get("inlinks") or 0)))
            speed = integ.pagespeed([r["url"] for r in ok_pages[:n_speed]], log)
            extras["speed"] = speed
            slow = [f"{x['url']}: mobile score {x['score']}, LCP {x['lcp']}" for x in speed.get("pages", []) if x["score"] < 50]
            if slow:
                top = sorted({o["title"] for x in speed["pages"] for o in x["opportunities"]})[:6]
                site_issues.append(make_issue("cwv_poor", f"{len(slow)} of {len(speed['pages'])} tested pages score under 50 on mobile",
                                              fix("steps", "Biggest savings Google found: " + ("; ".join(top) if top else "compress and resize images, defer scripts") +
                                                  ". Serve images as WebP/AVIF with width and height set, lazy-load below-the-fold images, and remove unused plugins/scripts."), slow))
    scores = score_site(results, site_issues)
    try:
        import seo_extras
        crawler.progress["phase"] = "Getting rankings"
        gsc = seo_extras.fetch_gsc(cfg, log)
        if not gsc.get("connected"):
            log(f"Search Console not connected: {gsc.get('reason')}")
        bing = seo_extras.fetch_bing(cfg, crawler.origin, log)
        extras["rankings"] = seo_extras.summarize_rankings(gsc, bing)
        if integ:
            crawler.progress["phase"] = "Tracking keyword positions"
            extras["rankings"]["tracked"] = integ.track_rankings(cfg, crawler.site_host, gsc if gsc.get("connected") else None, log, brand)
            if extras.get("local") is not None:
                crawler.progress["phase"] = "Checking the local map grid"
                try:
                    extras["local"]["grid"] = integ.local_grid(cfg, crawler.site_host, brand, log)
                except Exception as e:
                    log(f"  Local grid failed: {e}")
            try:
                import seo_aivis
                crawler.progress["phase"] = "Checking AI answers (ChatGPT, Perplexity, Gemini, AI Overviews)"
                comps = [c for r in extras["rankings"]["tracked"].get("keywords", []) for c in (r.get("top_competitors") or [])[:2]]
                extras["ai_visibility"] = seo_aivis.ai_visibility(cfg, crawler.site_host, brand, extras["rankings"]["tracked"],
                                                                  list(dict.fromkeys(comps))[:8], log)
            except ImportError:
                pass
            except Exception as e:
                log(f"  AI answer tracking failed: {e}")
        crawler.progress["phase"] = "Researching keywords"
        kw = seo_extras.keyword_research(cfg, crawler, results, {"gsc": gsc, "bing": bing}, brand, log, ai)
        if integ:
            vols = integ.search_volumes([r["keyword"] for r in kw.get("keywords", [])] +
                                        [t["keyword"] for t in extras["rankings"]["tracked"].get("keywords", [])], cfg, log)
            idx = seo_extras.page_index(crawler, results)

            def idx_match(k):
                pg, s = seo_extras.match_page(k, idx)
                return (pg["url"], pg["title"]) if pg and s >= 0.34 else (None, None)
            crawler.progress["phase"] = "Finding trending searches"
            kw["trending"] = integ.trending(cfg, gsc if gsc.get("connected") else None, idx_match, brand, log, ai)
            for lst in (kw.get("keywords", []), kw.get("trending", []), extras["rankings"]["tracked"].get("keywords", [])):
                for r in lst:
                    v = vols.get(r["keyword"].lower())
                    if v:
                        r.update(volume=v["volume"], cpc=v["cpc"], competition=v["competition"])
            kw["volumes"] = bool(vols)
        extras["keywords"] = kw
        extras["config"] = {k: cfg.get(k) for k in ("industry", "services", "location")}
    except ImportError:
        pass
    try:
        import seo_backlinks
        crawler.progress["phase"] = "Finding backlink opportunities"
        comps = [c for r in ((extras.get("rankings") or {}).get("tracked") or {}).get("keywords", []) for c in (r.get("top_competitors") or [])]
        extras["backlinks"] = seo_backlinks.backlinks(cfg, crawler, brand, comps, log, ai)
    except ImportError:
        pass
    except Exception as e:
        log(f"  Backlink finder failed: {e}")
    try:
        import seo_outreach
        crawler.progress["phase"] = "Checking link accounts and PR list"
        extras["accounts"] = seo_outreach.accounts(cfg, crawler, extras.get("backlinks"), log)
        extras["pr"] = seo_outreach.pr(cfg, log)
    except ImportError:
        pass
    except Exception as e:
        log(f"  Accounts / PR step failed: {e}")
    if integ:
        extras["integrations"] = integ.integrations_status(cfg)
    extras["_cfg"] = cfg
    report, csv_path = write_outputs(crawler, results, site_issues, site_fixes, brand, scores, out_dir, ai_used, extras)
    log(f"\nOverall {scores['overall']} ({grade(scores['overall'])})  ·  SEO {scores['seo']}  ·  AIO {scores['aio']}  ·  "
        f"{len(results)} pages in {crawler.duration}s")
    log(f"Dashboard: {report}\nIssues CSV: {csv_path}")
    crawler.progress["phase"] = "Done"
    return report, scores


# ----------------------------------------------------------------------------------------------
# Local web UI (--serve)
# ----------------------------------------------------------------------------------------------
SERVE_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SEO & AIO Audit</title><style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1a1a1a;--muted:#666;--line:#e3e3df;--accent:#2370cd}
@media (prefers-color-scheme:dark){:root{--bg:#141414;--card:#1e1e1e;--ink:#eee;--muted:#9c9c9c;--line:#333;--accent:#519ced}}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:720px;margin:48px auto;padding:0 16px}h1{font-size:26px;margin:0 0 4px}p{color:var(--muted);margin:0 0 24px}
form,.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px;margin-bottom:20px}
label{display:block;font-weight:600;margin:0 0 6px}input[type=url],input[type=text],input[type=number]{width:100%;box-sizing:border-box;padding:10px 12px;font:inherit;
border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}.row{display:flex;gap:16px;margin-top:14px;align-items:center;flex-wrap:wrap}
.row>div{flex:1;min-width:140px}button{margin-top:16px;background:var(--accent);color:#fff;border:0;border-radius:8px;padding:11px 20px;font:inherit;font-weight:600;cursor:pointer}
a{color:var(--accent)}li{margin:4px 0}pre{white-space:pre-wrap;font:12px/1.5 ui-monospace,monospace;color:var(--muted);max-height:300px;overflow:auto}
</style></head><body><main>__BODY__</main></body></html>"""


def serve(port, out_dir, default_max, cfg=None):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    jobs = {}

    def reports_list():
        items = []
        if os.path.isdir(out_dir):
            for host in sorted(os.listdir(out_dir)):
                hp = os.path.join(out_dir, host, "history.json")
                if os.path.exists(hp):
                    try:
                        h = json.load(open(hp))[-1]
                        items.append(f'<li><a href="/reports/{host}/latest.html">{html.escape(host)}</a> · last run {h["date"][:10]} · '
                                     f'SEO {h["seo"]} · AIO {h["aio"]}</li>')
                    except Exception:
                        pass
        return "<div class=card><label>Past audits</label><ul>" + "".join(items) + "</ul></div>" if items else ""

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="text/html; charset=utf-8", code=200, extra=None):
            b = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/":
                body = (f"<h1>SEO & AIO Audit</h1><p>Enter your site's address. The tool crawls every page it can find, scores SEO and "
                        f"AI-search readiness, and writes fixes for each issue.</p>"
                        f"<form method=post action=/run><label for=u>Website URL</label>"
                        f"<input id=u type=text inputmode=url autocapitalize=none spellcheck=false name=url placeholder='www.yoursite.com' value='{html.escape((cfg or {}).get('site', '') if 'yoursite' not in (cfg or {}).get('site', '') else '', quote=True)}' required>"
                        f"<div class=row><div><label for=m>Max pages</label><input id=m type=number name=max value={default_max} min=1 max=20000></div>"
                        f"<div><label><input type=checkbox name=ai value=1> Write fixes with Claude</label>"
                        f"<small style='color:var(--muted)'>Needs the anthropic package and an API key</small></div></div>"
                        f"<button>Run audit</button></form>" + reports_list())
                return self._send(SERVE_PAGE.replace("__BODY__", body))
            if path.startswith("/job/"):
                j = jobs.get(path[5:])
                if not j:
                    return self._send("Not found", code=404)
                if j.get("report"):
                    rel = os.path.relpath(j["report"], out_dir)
                    return self._send("", code=303, extra={"Location": "/reports/" + rel.replace(os.sep, "/")})
                prog = j["crawler"][0].progress if j["crawler"] else {}
                status = (f"<h1>Auditing {html.escape(j['url'])}</h1><p>{html.escape(prog.get('phase', 'Starting'))} · "
                          f"{prog.get('crawled', 0)} pages crawled, {prog.get('queued', 0)} queued. This page refreshes itself.</p>")
                if j.get("error"):
                    status = f"<h1>Audit failed</h1><p>{html.escape(j['error'])}</p><a href='/'>Back</a>"
                body = status + "<div class=card><pre>" + html.escape("\n".join(j["log"][-40:])) + "</pre></div>"
                page = SERVE_PAGE.replace("__BODY__", body)
                if not j.get("error"):
                    page = page.replace("<head>", "<head><meta http-equiv=refresh content=2>")
                return self._send(page)
            if path.startswith("/reports/"):
                fp = os.path.realpath(os.path.join(out_dir, urllib.parse.unquote(path[9:])))
                if fp.startswith(os.path.realpath(out_dir)) and os.path.isfile(fp):
                    ctype = "text/csv" if fp.endswith(".csv") else "application/json" if fp.endswith(".json") else "text/html; charset=utf-8"
                    return self._send(open(fp, "rb").read(), ctype)
            self._send("Not found", code=404)

        def do_POST(self):
            if self.path != "/run":
                return self._send("Not found", code=404)
            n = int(self.headers.get("Content-Length", 0))
            form = urllib.parse.parse_qs(self.rfile.read(n).decode())
            url = form.get("url", [""])[0].strip()
            if url and "://" not in url:
                url = "https://" + url.lstrip("/")
            mx = int(form.get("max", [default_max])[0] or default_max)
            ai = form.get("ai", [""])[0] == "1"
            jid = str(int(time.time() * 1000))
            job = {"url": url, "log": [], "crawler": []}
            jobs[jid] = job

            def work():
                try:
                    job["report"], _ = run_audit(url, mx, out_dir=out_dir, ai=ai, log=job["log"].append, crawler_ref=job["crawler"], cfg=cfg)
                except Exception as e:
                    job["error"] = str(e)
            threading.Thread(target=work, daemon=True).start()
            self._send("", code=303, extra={"Location": f"/job/{jid}"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"SEO & AIO Audit running at http://localhost:{port}  (Ctrl+C to stop)")
    try:
        import webbrowser
        webbrowser.open(f"http://localhost:{port}")
    except Exception:
        pass
    srv.serve_forever()


def main():
    ap = argparse.ArgumentParser(description="Weekly SEO + AIO (AI search) site audit with dashboard and fixes.")
    ap.add_argument("url", nargs="?", help="Website to audit, e.g. https://www.example.com")
    ap.add_argument("--max-pages", type=int, default=500, help="Maximum pages to crawl (default 500)")
    ap.add_argument("--workers", type=int, default=6, help="Parallel requests (default 6; lower it for small servers)")
    ap.add_argument("--delay", type=float, default=0.0, help="Seconds to wait before each request, per worker")
    ap.add_argument("--out", default=os.path.join(TOOL_DIR, "reports"), help="Folder for reports and history")
    ap.add_argument("--ai", action="store_true", help="Write titles, descriptions, headings and answers with Claude (needs anthropic + API key)")
    ap.add_argument("--ai-max-pages", type=int, default=60, help="Max pages sent to Claude per run (default 60)")
    ap.add_argument("--serve", action="store_true", help="Open a local page with a URL field instead of using the command line")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--fail-under", type=int, default=0, help="Exit with code 1 if the overall score is below this (for CI)")
    ap.add_argument("--config", help="Settings file (default: seo_config.json next to this script or in the current folder)")
    ap.add_argument("--init", action="store_true", help="Create a seo_config.json to fill in, then exit")
    a = ap.parse_args()
    import seo_extras
    if a.init:
        path = a.config or os.path.join(TOOL_DIR, "seo_config.json")
        if os.path.exists(path):
            print(f"{path} already exists"); return
        tpl = dict(seo_extras.CONFIG_TEMPLATE)
        if a.url:
            tpl["site"] = a.url
            host = host_key(urllib.parse.urlsplit(a.url if "//" in a.url else "https://" + a.url).netloc)
            tpl["search_console"] = {"property": f"sc-domain:{host}", "credentials_file": "gsc-service-account.json"}
        with open(path, "w") as f:
            json.dump(tpl, f, indent=2)
        print(f"Created {path}. Fill it in, then run: python3 seo_audit.py"); return
    cfg_path = seo_extras.find_config(a.config, TOOL_DIR)
    cfg = seo_extras.load_config(cfg_path) if cfg_path else None
    if cfg:
        print(f"Settings: {cfg_path}")
    if a.serve:
        return serve(a.port, a.out, (cfg or {}).get("max_pages", a.max_pages), cfg)
    url = a.url or (cfg or {}).get("site")
    if not url or "yoursite" in url:
        ap.error("give a URL, set \"site\" in seo_config.json (create it with --init), or use --serve")
    max_pages = a.max_pages if "--max-pages" in sys.argv else (cfg or {}).get("max_pages", a.max_pages)
    ai = a.ai or bool((cfg or {}).get("ai"))
    try:
        _, scores = run_audit(url, max_pages, a.workers, a.out, ai, a.ai_max_pages, a.delay, cfg=cfg)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    if a.fail_under and scores["overall"] < a.fail_under:
        sys.exit(1)


if __name__ == "__main__":
    main()
