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
- **Local:** two tools.
  - **Rank heatmap:** your Google Maps position from a grid of points (3×3 up to 9×9) around your business, on a street map, with average rank where found (ARP), average total rank (ATRP), share of local voice (% of points in the top 3), change since the last run, and the competitors who take the top 3 most often. Runs on demand and with every weekly scan.
  - **Businesses without a website:** enter a ZIP code or town, a radius and a type of business. It lists nearby businesses whose listing has no website. **Make home page** writes a one-file draft home page from their listing (Claude if the Anthropic key is set, a clean template otherwise; real reviews only, unknown facts left as [placeholders]). Open or download it, and **Add to Zoho** creates a CRM lead with source "No-website finder" and a link to the draft. CSV download included.
- **Leads:** people who used the free-audit form on your website, with a CSV download and the code to paste on your site.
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
| Google Places API (New) | Local rank heatmap, competitor names, and Google results in the no-website finder | Heatmap search is free with no cap (IDs-only Text Search). 5,000 free name look-ups and 1,000 free business searches a month. Google needs billing on the project even for free use |
| OpenStreetMap | No-website finder without any key | Free; only covers businesses volunteers have mapped |
| DataForSEO | Weekly Google and Map Pack positions from your city, the paid version of the local grid, ChatGPT / Perplexity / Gemini / Google AI Overview tracking, search volume, backlinks, competitor link gap | Pay as you go: about $0.0012 per keyword check, $0.05 per grid keyword, under a cent per AI answer |
| SerpApi | Backlink prospect searches; rank tracking only if DataForSEO isn't connected | Paid, small free tier |
| Anthropic (Claude) | Everything it writes: fixes, keyword and link ideas, intro emails, review replies, Google posts, content briefs (all Opus 5.5, the best writing model); AI answer tracking if DataForSEO isn't connected (Haiku 5.5) | Paid per use |
| Email (SMTP) | Alerts for rank drops, new critical errors, lost links, AI visibility drops, blacklist listings, domain or SSL expiry, and site down; new-lead emails | Free with your mailbox |
| Spamhaus DQS | Spamhaus blacklist checks when the app runs on a cloud host | Free for low volume |
| Zoho CRM | One CRM record per PR outlet, with its status shown in the PR tab | Your Zoho plan |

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

**Bing:** at bing.com/webmasters, go to Settings > API access and copy your API key.

## Good to know

- **No auto-posted links.** Auto-posted, bought or networked links break Google's spam policies and can get a site demoted, so the Backlinks tab finds real prospects and drafts the request instead.
- **AI-written content is fine** with Google when it's accurate, helpful and reviewed by a real expert. The Trust tab flags what does get demoted: invented authors, stock or AI faces presented as real people, and mass near-copy pages.
- **Press-release links are usually nofollow.** Their value is visibility and AI-search citations. Real editorial links come from journalist requests and local news.
- **Not included:** Google Business Profile statistics, because Google requires an approved application for that API.

## Command line (optional)

`python3 seo_audit.py https://www.yoursite.com` runs a single scan and writes the report to `reports/`. Run `python3 seo_audit.py --help` for the options.
