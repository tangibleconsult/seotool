"""
Domain health: email authentication (SPF, DKIM, DMARC), DNS blacklists, domain registration expiry (RDAP) and SSL certificate expiry.

Everything here is free and needs only Python. DNS lookups use dnspython when it is installed, otherwise a small built-in
DNS client (your system's DNS servers, then 1.1.1.1 / 8.8.8.8), then DNS-over-HTTPS as a last resort.

Spamhaus refuses lookups that arrive through big public or cloud DNS resolvers (Cloudflare, Google, AWS and most hosts).
Their free Data Query Service fixes that: set SPAMHAUS_DQS_KEY on the Connections page (free sign-up at spamhaus.com).
Without it, Spamhaus rows show "couldn't check" when the lookup is refused, rather than a false "clean".

Config (optional), per site:  "domain_health": {"enabled": true, "domain": "example.com", "dkim_selectors": ["zoho"]}
"""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import socket
import ssl
import struct
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

TIMEOUT = 6
DNS_PORT = 53
UA = "Mozilla/5.0 (compatible; seotool-domain-health/1.0)"
QTYPES = {"A": 1, "CNAME": 5, "MX": 15, "TXT": 16}

# Selectors used by common mail providers and senders. Custom selectors go in settings.
DKIM_SELECTORS = ["default", "google", "selector1", "selector2", "k1", "k2", "k3", "s1", "s2", "mail", "dkim", "zoho", "zmail",
                  "smtp", "mandrill", "mxvault", "fm1", "fm2", "fm3", "protonmail", "protonmail2", "protonmail3", "sig1",
                  "everlytickey1", "everlytickey2", "mailjet", "key1", "pm", "mte1", "cm"]

# (name, zone, kind, url, codes that mean "lookup refused" rather than "listed")
IP_LISTS = [
    ("Spamhaus ZEN", "zen.spamhaus.org", "https://check.spamhaus.org/"),
    ("SpamCop", "bl.spamcop.net", "https://www.spamcop.net/bl.shtml"),
    ("Barracuda", "b.barracudacentral.org", "https://www.barracudacentral.org/lookups"),
    ("Mailspike", "bl.mailspike.net", "https://mailspike.org/"),
    ("PSBL", "psbl.surriel.com", "https://psbl.org/"),
]
DOMAIN_LISTS = [
    ("Spamhaus DBL", "dbl.spamhaus.org", "https://check.spamhaus.org/"),
    ("URIBL", "multi.uribl.com", "https://admin.uribl.com/"),
    ("SURBL", "multi.surbl.org", "https://www.surbl.org/surbl-analysis"),
]

# SPF include to suggest for the mail provider found in the MX records
SPF_PROVIDERS = [
    (r"google\.com\.?$|googlemail\.com\.?$", "Google Workspace", "include:_spf.google.com"),
    (r"outlook\.com\.?$|protection\.outlook", "Microsoft 365", "include:spf.protection.outlook.com"),
    (r"zoho\.eu\.?$", "Zoho Mail (EU)", "include:zohomail.eu"),
    (r"zoho\.(com|in)\.?$|zohomail\.com\.?$", "Zoho Mail", "include:zohomail.com"),
    (r"secureserver\.net\.?$", "GoDaddy email", "include:secureserver.net"),
    (r"protonmail\.ch\.?$", "Proton Mail", "include:_spf.protonmail.ch"),
    (r"messagingengine\.com\.?$", "Fastmail", "include:spf.messagingengine.com"),
]


# ------------------------------------------------------------------------------------------------
# DNS
# ------------------------------------------------------------------------------------------------
def _nameservers():
    ns = []
    try:
        with open("/etc/resolv.conf") as f:
            for line in f:
                p = line.split()
                if len(p) >= 2 and p[0] == "nameserver" and ":" not in p[1]:
                    ns.append(p[1])
    except OSError:
        pass
    return ns + [x for x in ("1.1.1.1", "8.8.8.8") if x not in ns]


def _qname(name):
    out = b""
    for label in name.rstrip(".").split("."):
        b = label.encode("idna") if label else b""
        out += bytes([len(b)]) + b
    return out + b"\0"


def _read_name(msg, off):
    labels, jumped, end = [], False, off
    for _ in range(128):
        n = msg[off]
        if n == 0:
            off += 1
            break
        if n & 0xC0 == 0xC0:
            ptr = ((n & 0x3F) << 8) | msg[off + 1]
            if not jumped:
                end = off + 2
            jumped, off = True, ptr
            continue
        labels.append(msg[off + 1:off + 1 + n].decode("ascii", "replace"))
        off += 1 + n
    return ".".join(labels), (end if jumped else off)


def _parse(msg, qid, qtype):
    """Returns list of records, [] for no records / NXDOMAIN, or raises on a server failure."""
    rid, flags, qd, an = struct.unpack(">HHHH", msg[:8])
    if rid != qid:
        raise ValueError("DNS id mismatch")
    rcode = flags & 0xF
    if rcode == 3:
        return []
    if rcode != 0:
        raise OSError(f"DNS server error (rcode {rcode})")
    off = 12
    for _ in range(qd):
        _, off = _read_name(msg, off)
        off += 4
    out = []
    for _ in range(an):
        _, off = _read_name(msg, off)
        t, _c, _ttl, ln = struct.unpack(">HHIH", msg[off:off + 10])
        off += 10
        rd = msg[off:off + ln]
        if t == qtype:
            if t == 1:
                out.append(socket.inet_ntoa(rd))
            elif t == 16:
                parts, i = [], 0
                while i < len(rd):
                    parts.append(rd[i + 1:i + 1 + rd[i]].decode("utf-8", "replace"))
                    i += 1 + rd[i]
                out.append("".join(parts))
            elif t == 15:
                pref = struct.unpack(">H", rd[:2])[0]
                out.append((pref, _read_name(msg, off + 2)[0]))
            elif t == 5:
                out.append(_read_name(msg, off)[0])
        off += ln
    return out


def _udp_tcp_query(name, qtype, server):
    qid = random.randint(0, 65535)
    q = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + _qname(name) + struct.pack(">HH", QTYPES[qtype], 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(TIMEOUT / 2)
        s.sendto(q, (server, DNS_PORT))
        msg = s.recv(4096)
    if struct.unpack(">H", msg[2:4])[0] & 0x0200:  # truncated: retry over TCP
        with socket.create_connection((server, DNS_PORT), timeout=TIMEOUT) as s:
            s.sendall(struct.pack(">H", len(q)) + q)
            ln = struct.unpack(">H", s.recv(2))[0]
            msg = b""
            while len(msg) < ln:
                chunk = s.recv(ln - len(msg))
                if not chunk:
                    break
                msg += chunk
    return _parse(msg, qid, QTYPES[qtype])


def _doh(name, qtype):
    url = "https://cloudflare-dns.com/dns-query?" + urllib.parse.urlencode({"name": name, "type": qtype})
    req = urllib.request.Request(url, headers={"accept": "application/dns-json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        d = json.load(r)
    if d.get("Status") == 3:
        return []
    if d.get("Status") not in (0, None):
        raise OSError(f"DNS error {d.get('Status')}")
    out = []
    for a in d.get("Answer") or []:
        if a.get("type") != QTYPES[qtype]:
            continue
        v = a.get("data", "")
        if qtype == "TXT":
            v = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', v)) or v
        elif qtype == "MX":
            p, _, h = v.partition(" ")
            v = (int(p), h.rstrip("."))
        elif qtype == "CNAME":
            v = v.rstrip(".")
        out.append(v)
    return out


def resolve(name, qtype):
    """Records for name/qtype. [] = none exist. None = couldn't look it up."""
    try:
        import dns.resolver  # optional
        try:
            ans = dns.resolver.resolve(name, qtype, lifetime=TIMEOUT)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return []
        if qtype == "TXT":
            return [b"".join(r.strings).decode("utf-8", "replace") for r in ans]
        if qtype == "MX":
            return [(r.preference, str(r.exchange).rstrip(".")) for r in ans]
        return [str(r).rstrip(".") for r in ans]
    except ImportError:
        pass
    except Exception:
        pass
    for server in _nameservers()[:3]:
        try:
            return _udp_tcp_query(name, qtype, server)
        except Exception:
            continue
    try:
        return _doh(name, qtype)
    except Exception:
        return None


# ------------------------------------------------------------------------------------------------
# Email authentication
# ------------------------------------------------------------------------------------------------
def _spf_records(domain):
    txt = resolve(domain, "TXT")
    return None if txt is None else [t for t in txt if t.lower().startswith("v=spf1")]


def spf_lookups(domain, seen=None, depth=0):
    """Counts the DNS lookups an SPF check needs (RFC 7208 limit: 10). Returns (count, problems)."""
    seen = seen if seen is not None else set()
    if depth > 10 or domain in seen:
        return 0, ["include loop" if domain in seen else "includes nested too deep"]
    seen.add(domain)
    recs = _spf_records(domain)
    if recs is None:
        return 0, [f"couldn't read {domain}"] if depth else []
    if not recs:
        return 0, [f"{domain} has no SPF record"] if depth else []
    n, probs = 0, []
    for term in recs[0].split()[1:]:
        t = term.lstrip("+-~?").lower()
        mech = re.split(r"[:=/]", t, maxsplit=1)[0]
        if mech in ("a", "mx", "ptr", "exists"):
            n += 1
        elif mech in ("include", "redirect"):
            n += 1
            target = t.split(":" if mech == "include" else "=", 1)[1] if (":" in t or "=" in t) else ""
            if target and "%" not in target:
                c, p = spf_lookups(target, seen, depth + 1)
                n += c
                probs += p
    return n, probs


def _all_qualifier(rec):
    m = re.search(r"(?:^|\s)([+\-~?]?)all(?:\s|$)", rec, re.I)
    if m:
        return m.group(1) or "+"
    return "redirect" if "redirect=" in rec.lower() else None


def _tags(rec):
    return {k.strip().lower(): v.strip() for k, _, v in (p.partition("=") for p in rec.split(";")) if k.strip()}


def _provider(mx):
    for host in [h for _, h in mx]:
        for pat, name, inc in SPF_PROVIDERS:
            if re.search(pat, host, re.I):
                return name, inc
    return None, None


# ------------------------------------------------------------------------------------------------
# Blacklists
# ------------------------------------------------------------------------------------------------
def _dqs_zone(zone):
    key = os.environ.get("SPAMHAUS_DQS_KEY", "").strip()
    if key and zone.endswith("spamhaus.org"):
        return f"{key}.{zone.split('.')[0]}.dq.spamhaus.net", True
    return zone, False


def _bl_query(name, zone, target, is_ip):
    q_zone, dqs = _dqs_zone(zone)
    q = (".".join(reversed(target.split("."))) if is_ip else target) + "." + q_zone
    ans = resolve(q, "A")
    if ans is None:
        return {"listed": None, "error": "Lookup failed"}
    if not ans:
        return {"listed": False}
    codes = sorted(set(ans))
    refused = [c for c in codes if c.startswith("127.255.255.") or c == "127.0.1.255" or
               (zone in ("multi.uribl.com", "multi.surbl.org") and c == "127.0.0.1")]
    if refused:
        msg = "The list refused this lookup"
        if zone.endswith("spamhaus.org") and not dqs:
            msg = "Spamhaus refuses lookups from public DNS servers. Add a free Spamhaus DQS key on Connections."
        return {"listed": None, "error": msg, "codes": codes}
    return {"listed": True, "codes": codes}


# ------------------------------------------------------------------------------------------------
# Registration (RDAP) and SSL
# ------------------------------------------------------------------------------------------------
_BOOT = {}


def _get_json(url):
    req = urllib.request.Request(url, headers={"Accept": "application/rdap+json, application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT * 2) as r:
        return json.load(r)


def _rdap_base(tld):
    if "services" not in _BOOT:
        _BOOT.update(_get_json("https://data.iana.org/rdap/dns.json"))
    for tlds, urls in _BOOT.get("services", []):
        if tld in tlds and urls:
            return urls[0].rstrip("/") + "/"
    return None


def rdap(domain):
    """Raw RDAP JSON for a registrable domain. Raises urllib HTTPError 404 when not a registered name."""
    try:
        return _get_json("https://rdap.org/domain/" + domain)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise
        base = _rdap_base(domain.rsplit(".", 1)[-1])
    except Exception:
        base = _rdap_base(domain.rsplit(".", 1)[-1])
    if not base:
        raise RuntimeError(f"No RDAP server for .{domain.rsplit('.', 1)[-1]}")
    return _get_json(base + "domain/" + domain)


def _parse_time(s):
    s = s.strip().replace("Z", "+00:00")
    s = re.sub(r"\.\d+", "", s)
    t = dt.datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def registration(host, now):
    labels = host.split(".")
    last_err = None
    for i in range(max(1, len(labels) - 1)):
        d = ".".join(labels[i:])
        if d.count(".") < 1:
            break
        try:
            j = rdap(d)
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}"
            if e.code == 404:
                continue
            break
        except Exception as e:
            last_err = str(e)
            break
        ev = {e.get("eventAction"): e.get("eventDate") for e in j.get("events") or [] if e.get("eventDate")}
        registrar = None
        for ent in j.get("entities") or []:
            if "registrar" in (ent.get("roles") or []):
                for row in ((ent.get("vcardArray") or [None, []])[1] or []):
                    if row and row[0] == "fn":
                        registrar = row[3]
        exp = ev.get("expiration")
        out = {"domain": d, "registrar": registrar, "created": ev.get("registration"), "expires": exp, "status": j.get("status") or []}
        if exp:
            t = _parse_time(exp)
            out["expires"], out["days"] = t.date().isoformat(), (t - now).days
        return out
    return {"domain": host, "error": last_err or "Not found in RDAP"}


def cert_info(host):
    """Returns dict(expires datetime, issuer) or raises (ssl.SSLCertVerificationError for an invalid cert)."""
    ctx = ssl.create_default_context()
    with socket.create_connection((host, 443), timeout=TIMEOUT * 2) as s:
        with ctx.wrap_socket(s, server_hostname=host) as ss:
            c = ss.getpeercert()
    exp = dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(c["notAfter"]), dt.timezone.utc)
    issuer = dict(x[0] for x in c.get("issuer", ()))
    return {"expires": exp, "issuer": issuer.get("organizationName") or issuer.get("commonName")}


# ------------------------------------------------------------------------------------------------
# Main check
# ------------------------------------------------------------------------------------------------
def domain_health(cfg, site_host, make_issue, fix, log=print, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    dh = cfg.get("domain_health") or {}
    host = site_host.lower().split(":")[0]
    domain = (dh.get("domain") or re.sub(r"^www\.", "", host)).strip().lower()
    selectors = list(dict.fromkeys([s.strip() for s in (dh.get("dkim_selectors") or []) if s.strip()] + DKIM_SELECTORS))
    issues, checks, alerts = [], [], {}

    def check(label, ok, detail="", group="Email"):
        checks.append({"label": label, "ok": ok, "detail": detail, "group": group})

    log(f"  Domain health for {domain}")
    pool = ThreadPoolExecutor(max_workers=16)
    f_mx = pool.submit(resolve, domain, "MX")
    f_txt = pool.submit(resolve, domain, "TXT")
    f_dmarc = pool.submit(resolve, "_dmarc." + domain, "TXT")
    f_dkim = {s: pool.submit(resolve, f"{s}._domainkey.{domain}", "TXT") for s in selectors}
    f_reg = pool.submit(registration, domain, now)
    twin = domain if host != domain else "www." + domain
    f_twin = pool.submit(resolve, twin, "A")

    # --- MX
    mx = f_mx.result()
    mx_sorted = sorted(mx or [])
    provider, spf_inc = _provider(mx_sorted)
    email = {"domain": domain, "mx": [{"pref": p, "host": h} for p, h in mx_sorted], "provider": provider}
    sends_mail = bool(mx_sorted)
    if mx is None:
        check("Mail servers (MX)", None, "Couldn't look up DNS")
    else:
        check("Mail servers (MX)", True if mx_sorted else None,
              ", ".join(h for _, h in mx_sorted[:3]) + (f" ({provider})" if provider else "") if mx_sorted else "No MX records: this domain doesn't receive email")

    # --- SPF
    txt = f_txt.result()
    spf = [t for t in (txt or []) if t.lower().startswith("v=spf1")]
    email["spf"] = {"records": spf}
    suggested_spf = "v=spf1 " + (spf_inc + " " if spf_inc else "include:[your email provider] ") + "-all" if sends_mail else "v=spf1 -all"
    if txt is None:
        check("SPF record", None, "Couldn't look up DNS")
    elif not spf:
        check("SPF record", False, "None found")
        issues.append(make_issue("spf_missing", domain, fix("code", f'{domain}.  TXT  "{suggested_spf}"',
            ("Add this TXT record at your DNS host. List every service that sends mail as you (email provider, CRM, newsletter tool, website forms)."
             if sends_mail else "This domain has no mail servers, so this record tells receivers that nothing should send mail from it."),
            "DNS record")))
    elif len(spf) > 1:
        check("SPF record", False, f"{len(spf)} SPF records (only one is allowed)")
        issues.append(make_issue("spf_multiple", f"{len(spf)} records", fix("steps",
            "Merge them into one TXT record that starts with v=spf1, keeping every include: from each, and delete the others."), spf))
    else:
        rec = spf[0]
        q = _all_qualifier(rec)
        n, probs = spf_lookups(domain)
        email["spf"].update(record=rec, all=q, lookups=n, problems=probs)
        ok = q in ("-", "~", "redirect") and n <= 10
        check("SPF record", ok, rec)
        if q == "+":
            issues.append(make_issue("spf_permissive", rec, fix("code", re.sub(r"\+?all\b", "-all", rec), "Replace your SPF record with this.", "DNS record")))
        elif q in ("?", None):
            new = re.sub(r"\s*\?all\b", "", rec).strip() + " -all"
            issues.append(make_issue("spf_weak", rec, fix("code", new, "Ends with -all (reject) instead of ?all or nothing. Use ~all if you're not sure every sender is listed yet.", "DNS record")))
        if n > 10:
            issues.append(make_issue("spf_too_many_lookups", f"{n} DNS lookups (limit 10)", fix("steps",
                "Remove include: entries for services you no longer use, replace a and mx with ip4:/ip6: ranges where they don't change, "
                "or move a sending service to a subdomain (for example news.yourdomain.com) with its own SPF record.")))
        if probs:
            email["spf"]["problems"] = probs

    # --- DMARC
    dtxt = f_dmarc.result()
    dmarc = [t for t in (dtxt or []) if t.lower().replace(" ", "").startswith("v=dmarc1")]
    rua = f"mailto:dmarc-reports@{domain}"
    if dtxt is None:
        check("DMARC policy", None, "Couldn't look up DNS")
    elif not dmarc:
        check("DMARC policy", False, "None found")
        issues.append(make_issue("dmarc_missing", domain, fix("code", f'_dmarc.{domain}.  TXT  "v=DMARC1; p=none; rua={rua}; fo=1"',
            "Start at p=none to collect reports for 2 to 4 weeks, check every real sender passes, then change to p=quarantine and later p=reject. "
            "Create the dmarc-reports mailbox first, or use a free DMARC report service's address.", "DNS record")))
    else:
        tg = _tags(dmarc[0])
        p = tg.get("p", "").lower()
        email["dmarc"] = {"record": dmarc[0], "policy": p, "rua": tg.get("rua"), "pct": tg.get("pct")}
        check("DMARC policy", p in ("quarantine", "reject"), dmarc[0])
        if len(dmarc) > 1:
            issues.append(make_issue("dmarc_invalid", f"{len(dmarc)} DMARC records", fix("steps", "Keep one _dmarc TXT record and delete the rest; with two, receivers ignore both."), dmarc))
        elif p not in ("none", "quarantine", "reject"):
            issues.append(make_issue("dmarc_invalid", dmarc[0], fix("code", f'v=DMARC1; p=none; rua={tg.get("rua") or rua}', "The p= tag is missing or misspelled.", "DNS record")))
        elif p == "none":
            issues.append(make_issue("dmarc_none", dmarc[0], fix("code", re.sub(r"p\s*=\s*none", "p=quarantine", dmarc[0], flags=re.I),
                "Once your DMARC reports show every real sender passing, switch to this. It sends spoofed mail to spam.", "DNS record")))
        if p in ("none", "quarantine", "reject") and not tg.get("rua"):
            issues.append(make_issue("dmarc_no_reports", dmarc[0], fix("text", f"rua={rua}", "Add this tag so receivers send you daily reports of who is sending as your domain.", "Add to the record")))

    # --- DKIM
    found = []
    for s, f in f_dkim.items():
        r = f.result()
        rec = next((t for t in (r or []) if "p=" in t.replace(" ", "")), None)
        if rec:
            key = _tags(rec).get("p", "")
            found.append({"selector": s, "revoked": not key, "type": _tags(rec).get("k", "rsa"), "key_bits": max(1024, round((len(key) * 3 / 4 - 38) * 8 / 1024) * 1024) if len(key) > 150 else None})
    email["dkim"] = {"found": found, "checked": len(selectors)}
    live = [x for x in found if not x["revoked"]]
    if live:
        check("DKIM signing key", True, "Selector " + ", ".join(x["selector"] for x in live))
    elif sends_mail:
        check("DKIM signing key", None, f"None at {len(selectors)} common selectors")
        issues.append(make_issue("dkim_not_found", f"Checked {len(selectors)} common selectors", fix("steps",
            (f"Turn on DKIM in {provider}'s admin console and add the TXT/CNAME record it gives you. " if provider else
             "Turn on DKIM signing in your email provider's admin console and publish the record it gives you. ") +
            "If DKIM is already on with a custom selector, add the selector name in this site's Settings (Domain health) so the check finds it. "
            "To find it, open an email you sent and look for s= in the DKIM-Signature header.")))

    # --- Blacklists
    mx_ips = []
    for _, h in mx_sorted[:3]:
        ips = resolve(h, "A") or []
        mx_ips += [ip for ip in ips if ip not in mx_ips]
    mx_ips = mx_ips[:4]
    jobs = [(n, z, u, domain, False) for n, z, u in DOMAIN_LISTS] + [(n, z, u, ip, True) for ip in mx_ips for n, z, u in IP_LISTS]
    bl_f = [(j, pool.submit(_bl_query, j[0], j[1], j[3], j[4])) for j in jobs]
    bl = []
    for (n, z, u, target, is_ip), f in bl_f:
        try:
            r = f.result(timeout=TIMEOUT * 3)
        except Exception as e:
            r = {"listed": None, "error": str(e)}
        bl.append({"list": n, "zone": z, "target": target, "kind": "Mail server IP" if is_ip else "Domain", "lookup_url": u, **r})
    listed = [b for b in bl if b["listed"]]
    unknown = [b for b in bl if b["listed"] is None]
    check("Not on any blacklist", False if listed else (None if bl and len(unknown) == len(bl) else True),
          f"Listed on {len(listed)}" if listed else f"{len(bl) - len(unknown)} of {len(bl)} checks clean" + (f", {len(unknown)} couldn't be checked" if unknown else ""),
          "Blacklists")
    for b in listed:
        issues.append(make_issue("blacklisted", f"{b['target']} on {b['list']}", fix("steps",
            f"Look up {b['target']} at {b['lookup_url']} to see why it was listed. Fix the cause first (a hacked site or mailbox, a form sending spam, "
            "a bought email list, a shared server another customer abused), then request removal there. "
            + ("If it's your email provider's server, contact their support." if b["kind"] == "Mail server IP" else ""))))
        alerts[f"domain|bl|{b['zone']}|{b['target']}"] = f"{b['target']} is listed on the {b['list']} blacklist"

    # --- Registration
    reg = f_reg.result()
    if reg.get("days") is not None:
        d = reg["days"]
        check("Domain registration", d > 30, f"Expires {reg['expires']} ({d} days)" + (f", {reg['registrar']}" if reg.get("registrar") else ""), "Expiry")
        if d <= 30:
            iid = "domain_expiry_critical" if d <= 7 else "domain_expiry_warning"
            issues.append(make_issue(iid, f"{reg['domain']} expires {reg['expires']} ({d} days)", fix("steps",
                f"Renew {reg['domain']} at {reg.get('registrar') or 'your registrar'} now, or turn on auto-renew and check the card on file is current. "
                "When a domain lapses the website and email stop working, and someone else can register it.")))
            alerts[f"domain|reg|{reg['domain']}|{'7' if d <= 7 else '30'}"] = f"Domain {reg['domain']} expires in {d} days ({reg['expires']})"
    else:
        check("Domain registration", None, reg.get("error") or "Registry doesn't publish an expiry date", "Expiry")

    # --- SSL
    hosts = [host] + ([twin] if f_twin.result() else [])
    ssl_rows = []
    for h in hosts:
        try:
            c = cert_info(h)
            days = (c["expires"] - now).days
            ssl_rows.append({"host": h, "expires": c["expires"].date().isoformat(), "days": days, "issuer": c["issuer"]})
        except ssl.SSLCertVerificationError as e:
            ssl_rows.append({"host": h, "invalid": True, "error": getattr(e, "verify_message", None) or str(e)})
        except Exception as e:
            ssl_rows.append({"host": h, "error": str(e)[:160]})
    for r in ssl_rows:
        if r.get("invalid"):
            check(f"SSL certificate ({r['host']})", False, r["error"], "Expiry")
            issues.append(make_issue("ssl_invalid", f"{r['host']}: {r['error']}", fix("steps",
                "Browsers show a full-page security warning on this address. Renew or reissue the certificate at your host (most include free Let's Encrypt), "
                "and make sure it covers both the www and non-www names.")))
            alerts[f"domain|ssl|{r['host']}|invalid"] = f"SSL certificate on {r['host']} is invalid: {r['error']}"
        elif r.get("days") is not None:
            d = r["days"]
            check(f"SSL certificate ({r['host']})", d > 14, f"Expires {r['expires']} ({d} days), {r['issuer']}", "Expiry")
            if d <= 14:
                iid = "ssl_expiry_critical" if d <= 7 else "ssl_expiry_warning"
                issues.append(make_issue(iid, f"{r['host']} certificate expires {r['expires']} ({d} days)", fix("steps",
                    "Certificates should renew automatically around 30 days before expiry, so one this close usually means auto-renew failed. "
                    "Check your host's SSL settings (or certbot / your CDN) and renew now.")))
                alerts[f"domain|ssl|{r['host']}|{'7' if d <= 7 else '14'}"] = f"SSL certificate on {r['host']} expires in {d} days ({r['expires']})"
        else:
            check(f"SSL certificate ({r['host']})", None, "Couldn't connect: " + r["error"], "Expiry")
    pool.shutdown(wait=False)

    known = [c for c in checks if c["ok"] is not None]
    score = round(100 * sum(1 for c in known if c["ok"]) / len(known)) if known else None
    return {"score": score, "domain": domain, "checks": checks, "email": email, "blacklists": bl, "registration": reg, "ssl": ssl_rows,
            "dqs": bool(os.environ.get("SPAMHAUS_DQS_KEY")), "alerts": alerts, "issues": issues}
