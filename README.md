# seotool

One web app. Type a website address, press **Scan**, and it finds and checks every page by itself (sitemap plus every internal link). Each site you add is scanned again automatically every week, and its history builds up so you can see what improved.

Each report has these tabs:

| Tab | What's in it |
|---|---|
| Fix list, Pages, Site-wide | Every error on every page, including missing or duplicate titles and meta descriptions, canonical, hreflang, charset and nofollow errors, each with a ready-to-paste fix |
| Rankings | Google positions, clicks and impressions (Search Console), tracked keywords with live Google and Map Pack rank (SerpApi), and a weekly trend |
| Keywords | Lead-intent keywords mapped to your pages, trending searches to work in, and pages you're missing |
| Trust | About and team pages, real authors with bios, stock or AI faces to verify, near-copy pages |
| Domain health | SPF, DKIM and DMARC email records with paste-ready fixes, spam blacklists for the domain and its mail servers, and how long until the domain registration and SSL certificate expire |
| Local | NAP (name, address and phone) consistency, LocalBusiness schema, city pages and the listings to claim |
| Backlinks | Link prospects, the competitor link gap and outreach email drafts |
| Link accounts | Logins and status for every listing and backlink site, plus a weekly check that each link is still live |
| PR | Free press-release sites, journalist-request services and local outlets, with Zoho CRM sync |
| Speed, Connections, Since last run | Core Web Vitals, which services are connected, and new versus fixed issues |

The scores measure how well the site is built. They are not rankings; real positions are on the Rankings tab.

## Put it online for about $4 a month (Fly.io, cheapest always-on option)

You don't need GitHub for this; you deploy straight from this folder.

1. Sign up at fly.io (a card is required) and install `flyctl`.
2. In this folder, run these four commands:
   `fly launch --copy-config --no-deploy`
   `fly volumes create seo_data --size 1`
   `fly secrets set APP_PASSWORD="your-password"`
   `fly deploy`
3. Open the address it prints (https://your-app.fly.dev), sign in, and scan.

## Or on Render (about $7–10 a month)

When the app is hosted, it is always on: weekly scans run without your computer, and you can open it from any device.

1. Put this folder in a **private** GitHub repository.
2. At render.com, sign up and go to **New > Blueprint**. Pick the repository. Render reads `render.yaml`, which sets up an always-on Docker service with a 1 GB disk for your data.
3. When Render asks for **APP_PASSWORD**, choose the password you'll use to sign in. Optionally, change `TZ` in `render.yaml` to your time zone; weekly scans follow that clock.
4. Open the address Render gives you, sign in, and scan your site.

Any Docker host with a persistent disk works too. Mount the disk at `/data` and set `APP_PASSWORD`.

## Or run it on your computer

Install Python 3.10 or newer. Then run `start_app.sh` (Mac or Linux) or `start_app.bat` (Windows), and open http://localhost:8765. Data is kept in the `data/` folder. Weekly scans only run while the app is open.

To switch on the optional connections, run `pip install -r requirements.txt`. The Docker image already includes them.

## Using it

- **Sites:** scan a new address, or open, rescan or change any site you've added.
- **Settings (per site):**
  - Industry, services, location, keywords to track and competitors. These drive keyword research and rank tracking.
  - Your business name, phone, address, hours, service areas and Google Business Profile link. These drive the Local tab.
  - The Search Console property, the weekly day and hour, the page limit, Claude on or off, and Zoho sync on or off.
  - Local rank heatmap: up to 5 keywords, grid size and spacing, data source (Google Places free, or DataForSEO paid), and optionally your Google place ID and map coordinates.
  - AI answer tracking: the questions buyers ask AI (blank builds 10 from your services and city), and which AI engines to check.
  - Alert thresholds for rank drops and AI visibility drops.
- **Link accounts / PR list (per site):** these are editable tables.
  - Never type a password: keep passwords in a password manager and write the entry's name under "Password saved in".
  - Paste the page where your link appears, and every scan checks that it's still there.
- **Competitors (per site):**
  - **Companies like yours:** the first time you open the page it makes the list by itself. It takes what you do and where from Settings, or works them out from your site, then searches Google Maps (or OpenStreetMap without a Places key), plus Google results and Claude's web search when those are connected. Each site is opened to check it loads and which of your services it mentions. The list is kept, so nothing is searched again until you press **Search again**, where you can also correct what it looks for. Hide the ones that aren't competitors.
  - **Side by side:** press Compare (the best three start ticked; pick up to 5). One table shows your company next to them: pages, words per page, service, location and blog pages, structured data, Google rating, and which of your services each has a page for. Below it is where they're ahead and the topics several of them cover that you don't.
  - **Details for each:** topics they cover that you don't, kinds of pages and schema. With DataForSEO connected you also see their ranking keywords and traffic estimate.
- **Content briefs (per site):** enter a search. The app reads the pages that rank for it and writes a brief (outline, questions to answer, terms to use, length). Paste your draft or a page address to grade it against the brief.
- **Report:** four groups. **Fix** (fix list, site-wide fixes, pages, internal link suggestions, speed, since last scan), **Rankings** (positions, search features such as snippets, People Also Ask and AI Overviews, AI answers, trends, keywords), **Local & trust** and **Backlinks**. Score trend sits below.
- **Local:** four tabs.
  - **Rank heatmap:** your Google Maps position from a grid of points (3×3 up to 9×9) around your business, with ARP, ATRP, share of local voice, change since the last run, and the competitors who take the top 3 most often.
  - **Google profile:** views, searches, calls, direction requests and website clicks from your Business Profile, compared with the previous 28 days, and Google posts you can write (or have Claude draft) and schedule. Due posts publish on their own.
  - **Reviews:** new reviews are checked daily and emailed to you. Claude drafts a reply you can edit before posting. Review requests send your Google review link to customers by email (nobody is asked twice within 90 days).
  - **Listings:** the directories worth being on for your business, a copy-ready kit (name, address, phone, descriptions in several lengths), and a tracker for each listing's status.
- **Leads:** one page for every lead, from the website form, your form webhooks, people you add by hand, and the no-website finder. Filter by tag or status, edit names and notes as you learn them, then **Add to CRM** (Zoho needs a last name) or **Send to webhook** (for Zoho Flow, Zapier or Make).
  - **Finder (Leads > Find businesses):** enter a town, radius and type of business to list nearby businesses with no website. For each one: **Make site** (a one-page draft from their listing), **Email intro** (sent from your mailbox with a link to the draft), **Send to Leads** (tagged "no website").
  - **Capture:** the free-audit widget code and webhook guides.
- **Client logins (Settings > Client logins):** give a client a username and password and pick their sites. They see only those reports and can't change anything.
- **Branding:** the app name, tagline, logo and colours live in `brand.py`. Change `NAME` there (or set the `APP_NAME` environment variable) to rename the whole app.
- **Connections:** paste API keys once. They're stored on the server only, never shown again, and never written into reports.

## Connections

All of these are optional; the audit always runs without them.

| Service | Adds | Cost |
|---|---|---|
| Google Search Console | Real Google positions, clicks, impressions, rising searches | Free |
| Bing Webmaster Tools | Bing positions (Bing feeds Copilot and ChatGPT search) | Free |
| Google PageSpeed Insights | Mobile speed and Core Web Vitals | Free; a key raises the limit |
| Google Trends | Rising searches (unofficial) | Free |
| Google Places API (New) | Local rank heatmap, competitor names, the competitor scout, and Google results in the no-website finder | Heatmap search is free with no cap (IDs-only Text Search). 5,000 free name look-ups and 1,000 free business searches a month. Google needs billing on the project even for free use |
| OpenStreetMap | No-website finder and competitor scout without any key | Free; only covers businesses volunteers have mapped |
| DataForSEO | Weekly Google and Map Pack positions from your city, the paid version of the local grid, ChatGPT / Perplexity / Gemini / Google AI Overview tracking, search volume, backlinks, competitor link gap | Pay as you go: about $0.0012 per keyword check, $0.05 per grid keyword, under a cent per AI answer |
| SerpApi | Backlink prospect searches; rank tracking only if DataForSEO isn't connected | Paid, small free tier |
| Anthropic (Claude) | Everything it writes: fixes, keyword and link ideas, intro emails, review replies, Google posts, content briefs, and the competitor scout's web search (all Opus 5.5, the best writing model); AI answer tracking if DataForSEO isn't connected (Haiku 5.5) | Paid per use |
| Email (SMTP) | Alerts for rank drops, new critical errors, lost links, AI visibility drops, blacklist listings, domain or SSL expiry, and site down; new-lead emails | Free with your mailbox |
| Spamhaus DQS | Spamhaus blacklist checks when the app runs on a cloud host | Free for low volume |
| Zoho CRM | Leads sent with Add to CRM, and one CRM record per PR outlet | Your Zoho plan |
| Google Business Profile | Profile statistics, scheduled posts, reviews and replies | Free; Google must approve API access first |
| Outgoing lead webhook | Sends leads to Zoho Flow, Zapier or Make, by button or automatically | Free |
| Playwright (Chromium) | Reads sites built with JavaScript (React, Wix, some AI site builders) the way a browser sees them | Free |

**Search Console:**
1. Verify your site at search.google.com/search-console. A Domain property works best.
2. In console.cloud.google.com, enable the **Google Search Console API**, then create a service account with a JSON key.
3. In Search Console, go to Settings > Users and permissions and add the service account's email with Restricted access.
4. Paste the whole JSON file on the app's Connections page, and enter the property (for example `sc-domain:yoursite.com`) in the site's Settings.

**Zoho CRM:**
1. At api-console.zoho.com, create a **Self Client**.
2. Generate a code with the scope `ZohoCRM.modules.ALL`.
3. Exchange the code for a refresh token:
   `curl -X POST "https://accounts.zoho.com/oauth/v2/token?grant_type=authorization_code&client_id=ID&client_secret=SECRET&code=CODE"`
   If your Zoho account isn't on .com, use your region's accounts address instead.
4. Paste the client ID, client secret and refresh token on Connections, then turn on Zoho sync in the site's Settings.

**Email alerts (Zoho Mail):** on Connections, set the host to `smtp.zoho.com`, the port to `465`, the username to your full address, and the password to an app-specific password from Zoho Mail (My Account > Security > App passwords). Add the address to send alerts to, and the app's public address so emails link to the report. Each alert is sent once, and again only if it clears and comes back.

**Free-audit widget:** open Leads, copy the code and paste it into an HTML or embed block on your website. Visitors enter their website, name, email and phone and get a score with their top problems in about 30 seconds. You get the lead in the Leads page, by email, and in Zoho CRM if that's turned on. It scans only public websites and allows 5 audits per visitor and 60 in total per hour.

**Forms you already use (webhook):** the Leads page shows a private webhook address. Point Zoho Forms (Integrations > Webhooks), Zoho Flow (Logic > Webhooks > Send Webhook), Zoho SalesIQ (through Flow, or a Workflow webhook), Google Forms (the Apps Script shown on the Leads page) or Zapier/Make at it. Each submission is audited if it includes a website (or a business email the app can take the domain from), saved to Leads, sent to Zoho CRM if that's on, and emailed to you. Field names are matched automatically; add `&map_website=Your field` (or map_email, map_name, map_phone, map_company, map_message) if one isn't picked up. "Make a new address" on the Leads page replaces the key if it ever leaks.

**Google Places (free heatmap and finder):**
1. At console.cloud.google.com, create a project and turn on billing (Google asks for a card, but these calls stay inside the free allowance).
2. APIs & Services > Library: enable **Places API (New)**.
3. Credentials > Create credentials > API key. Restrict it to Places API (New). Optional: set a daily quota so it can never cost money.
4. Paste it on Connections as "Google Places API key".

How accurate the free heatmap is: it uses Google's own Places search centred on each grid point. That follows the same local ranking as Google Maps, but it is not a capture of the Maps app, so a spot can be off by a place or two. DataForSEO (paid) captures the Maps results themselves; pick it under Settings > Local rank heatmap > Data source if you want that.

**Domain health:** runs with every scan and needs nothing set up. It checks the website's domain; if your email uses a different domain, enter it under Settings > Domain health. Common DKIM selectors (Google, Microsoft 365, Zoho, Mailchimp and others) are found automatically. If you use a custom one, add it there (it's the `s=` value in the DKIM-Signature header of an email you sent). Spamhaus refuses lookups that come through public DNS servers, which is what most cloud hosts use, so on Fly.io or Render get a free Spamhaus DQS key (spamhaus.com, Data Query Service) and paste it on Connections. Until then the Spamhaus rows say "couldn't check" instead of pretending to be clean. Email findings show in the tab and in alerts, but they don't lower the SEO score; an invalid or expiring SSL certificate and an expiring domain do. Installing `dnspython` is optional; the app has its own DNS lookups.

**Google Business Profile:**
1. In console.cloud.google.com, request access to the Business Profile APIs (Google's form asks for your project number; approval takes a few days).
2. Once approved, enable **My Business Account Management API**, **My Business Business Information API** and **Business Profile Performance API**.
3. Create an OAuth client (Desktop app) and get a refresh token with the scope `https://www.googleapis.com/auth/business.manage` (the OAuth Playground works).
4. Paste the client ID, secret and refresh token on Connections, then pick your location on Local > Google profile.
Until it's approved, Reviews still works read-only through the Google Places key (the 5 newest reviews).

**Sites built with JavaScript:** run `pip install playwright` and then `playwright install chromium`. The crawler switches to a real browser on its own when a page looks empty without JavaScript (Settings > JavaScript rendering: Auto, Always or Off). Without it, those pages are read as they arrive and flagged.

**Bing:** at bing.com/webmasters, go to Settings > API access and copy your API key.

## Good to know

- **No auto-posted links.** Auto-posted, bought or networked links break Google's spam policies and can get a site demoted, so the Backlinks tab finds real prospects and drafts the request instead.
- **AI-written content is fine** with Google when it's accurate, helpful and reviewed by a real expert. The Trust tab flags what does get demoted: invented authors, stock or AI faces presented as real people, and mass near-copy pages.
- **Press-release links are usually nofollow.** Their value is visibility and AI-search citations. Real editorial links come from journalist requests and local news.
- **Nothing is published to your site.** Optimize page and the content tools only write recommendations and copy for you to paste. Google posts and review replies go to your Business Profile only when you press the button or schedule them.
- **Claude costs:** Claude runs on your own Anthropic API key (console.anthropic.com credits, billed separately from a Claude.ai plan). A weekly scan of a 25-page site with Claude on costs roughly $0.50 to $1; the scan itself is free. Turn Claude off per site in Settings to scan for $0.

## Command line (optional)

`python3 seo_audit.py https://www.yoursite.com` runs a single scan and writes the report to `reports/`. Run `python3 seo_audit.py --help` for the options.
