import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
KW = [k.lower() for k in CFG["keywords"]]
QUERIES = CFG.get("search_queries", ["QA Engineer"])
INTERVAL = timedelta(minutes=CFG.get("scrape_interval_minutes", 30))
KEEP_DAYS = 30

EGYPT = re.compile(
    r"egypt|cairo|giza|alexandria|mansoura|tanta|smart village|new capital|maadi|nasr city|"
    r"heliopolis|6th of october|sheikh zayed|ismailia|suez|assiut|مصر|القاهرة|الجيزة|الإسكندرية|المنصورة",
    re.I,
)
REMOTE = re.compile(r"remote|work from home|wfh|anywhere|worldwide", re.I)

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def get_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (jobs-hub)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def clean(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def iso(v):
    try:
        if isinstance(v, (int, float)):
            if v > 1e11:
                v /= 1000
            return datetime.fromtimestamp(v, timezone.utc).isoformat()
        return str(v or "")
    except Exception:
        return ""


def mk(title, company, location, url, date, source, remote=False, apply_url=None):
    return dict(
        title=clean(title), company=clean(company), location=clean(location),
        url=url, apply_url=apply_url or url, date=date or "", source=source, remote=bool(remote),
    )


# ---------- API sources ----------
def remotive():
    d = get("https://remotive.com/api/remote-jobs?category=qa")
    return [mk(j["title"], j["company_name"], j.get("candidate_required_location") or "Remote",
               j["url"], iso(j.get("publication_date")), "Remotive", remote=True) for j in d["jobs"]]


def arbeitnow():
    d = get("https://www.arbeitnow.com/api/job-board-api")
    return [mk(j["title"], j["company_name"], j.get("location", ""), j["url"],
               iso(j.get("created_at")), "Arbeitnow", remote=j.get("remote", False)) for j in d["data"]]


def remoteok():
    d = get("https://remoteok.com/api")
    return [mk(j["position"], j["company"], j.get("location") or "Remote", j["url"],
               iso(j.get("date")), "RemoteOK", remote=True) for j in d if "position" in j]


def greenhouse(token):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs")
    return [mk(j["title"], token.title(), (j.get("location") or {}).get("name", ""),
               j["absolute_url"], iso(j.get("updated_at")), "Greenhouse") for j in d["jobs"]]


def lever(token):
    d = get(f"https://api.lever.co/v0/postings/{token}?mode=json")
    return [mk(j["text"], token.title(), (j.get("categories") or {}).get("location", ""),
               j["hostedUrl"], iso(j.get("createdAt")), "Lever",
               remote=(j.get("workplaceType") == "remote"), apply_url=j.get("applyUrl")) for j in d]


# ---------- scraped sources (public search pages, best effort) ----------
def parse_linkedin(page, remote):
    out = []
    for card in re.split(r"<li\b", page)[1:]:
        u = re.search(r'href="(https://[^"]*linkedin\.com/jobs/view/[^"]+)"', card)
        t = re.search(r"base-search-card__title[^>]*>(.*?)</h3>", card, re.S)
        if not (u and t):
            continue
        c = re.search(r"base-search-card__subtitle[^>]*>(.*?)</h4>", card, re.S)
        l = re.search(r"job-search-card__location[^>]*>(.*?)</span>", card, re.S)
        d = re.search(r'datetime="([^"]+)"', card)
        out.append(mk(t.group(1), c.group(1) if c else "", l.group(1) if l else "",
                      html.unescape(u.group(1)).split("?")[0], d.group(1) if d else "",
                      "LinkedIn", remote=remote))
    return out


def linkedin():
    out = []
    modes = [(CFG.get("search_location", "Egypt"), False), ("Worldwide", True)]
    for q in QUERIES:
        for loc, remote in modes:
            for start in (0, 25):
                params = {"keywords": q, "location": loc, "f_TPR": "r86400", "start": start}
                if remote:
                    params["f_WT"] = "2"
                url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?" + urllib.parse.urlencode(params)
                try:
                    page = get_text(url)
                except Exception as e:
                    print("linkedin request failed:", e)
                    time.sleep(3)
                    break
                cards = parse_linkedin(page, remote)
                out += cards
                time.sleep(3)
                if len(cards) < 10:
                    break
    return out


def parse_wuzzuf(page):
    out = []
    for m in re.finditer(r'<h2[^>]*>\s*<a[^>]*href="(/jobs/p/[^"]+)"[^>]*>(.*?)</a>', page, re.S):
        window = page[m.end(): m.end() + 2500]
        c = re.search(r'href="/jobs/careers/[^"]*"[^>]*>(.*?)</a>', window, re.S)
        l = re.search(r">([^<>]{0,80}Egypt)<", window)
        company = re.sub(r"\s*-\s*$", "", clean(c.group(1))) if c else ""
        loc = clean(l.group(1)) if l else "Egypt"
        if not EGYPT.search(loc):
            loc += ", Egypt"
        out.append(mk(m.group(2), company, loc, "https://wuzzuf.net" + m.group(1).split("?")[0], "", "Wuzzuf"))
    return out


def wuzzuf():
    out = []
    for q in QUERIES:
        url = "https://wuzzuf.net/search/jobs/?a=hpb&q=" + urllib.parse.quote(q)
        out += parse_wuzzuf(get_text(url))
        time.sleep(1.5)
    return out


# ---------- contacts: apply link / WhatsApp / email ----------
WA_LINK = re.compile(r"wa\.me|whatsapp\.com", re.I)
WA_WORD = re.compile(r"whats\s*app|واتس|وتس", re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<!\d)(\+?\d[\d\s\-()]{8,16}\d)(?!\d)")
SKIP_LINK = re.compile(r"(^|\.|/)t\.me/|telegram\.me/|linkedin\.com", re.I)


def wa_from_number(raw):
    digits = re.sub(r"\D", "", raw)
    if raw.strip().startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("01") and len(digits) == 11:
        digits = "20" + digits[1:]
    elif digits.startswith("1") and len(digits) == 10:
        digits = "20" + digits
    return "https://wa.me/" + digits if 10 <= len(digits) <= 15 else None


def extract_contacts(text, hrefs):
    """Returns any of: apply_url (external link), whatsapp (wa.me link), email."""
    out, ext = {}, None
    for h in hrefs:
        h = html.unescape(h)
        if h.lower().startswith("mailto:"):
            out.setdefault("email", h[7:].split("?")[0])
        elif WA_LINK.search(h):
            out.setdefault("whatsapp", h)
        elif h.startswith("http") and not SKIP_LINK.search(h):
            ext = ext or h
    if ext:
        out["apply_url"] = ext
    if "email" not in out:
        m = EMAIL.search(text or "")
        if m:
            out["email"] = m.group(0)
    if "whatsapp" not in out and WA_WORD.search(text or ""):
        lines = (text or "").split("\n")
        for i, l in enumerate(lines):
            if not WA_WORD.search(l):
                continue
            for cand in (l, lines[i + 1] if i + 1 < len(lines) else ""):
                m = PHONE.search(cand)
                w = wa_from_number(m.group(1)) if m else None
                if w:
                    out["whatsapp"] = w
                    break
            if "whatsapp" in out:
                break
    return out


# ---------- LinkedIn per-job check (open/closed + real apply link) ----------
RECHECK = timedelta(hours=3)


def li_job_id(url):
    m = re.search(r"(\d{7,})/?$", url.split("?")[0])
    return m.group(1) if m else None


def enrich_linkedin(j, now):
    jid = li_job_id(j["url"])
    if not jid:
        raise ValueError("no job id in " + j["url"])
    page = get_text(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{jid}")
    j["closed"] = bool(re.search(r"No longer accepting applications", page, re.I))
    body = re.search(r"show-more-less-html__markup[^>]*>(.*?)</div>", page, re.S)
    raw = body.group(1) if body else ""
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<br\s*/?>|</p>|</li>", "\n", raw)))
    text = "\n".join(l for l in (re.sub(r"\s+", " ", x).strip() for x in text.split("\n")) if l)
    j["description"] = text[:2000]
    c = extract_contacts(text, re.findall(r'href="([^"]+)"', raw))
    ext = re.search(r"externalApply/\d+\?url=([^&\"\\\s<]+)", page)
    if ext:
        c["apply_url"] = urllib.parse.unquote(ext.group(1))
    j["apply_url"] = c.get("apply_url") or j["url"]
    for k in ("whatsapp", "email"):
        if c.get(k):
            j[k] = c[k]
        else:
            j.pop(k, None)
    j["checked"] = now.isoformat()


# ---------- Telegram public channels (t.me/s/<channel>) ----------
TELEGRAM = CFG.get("telegram", ["SWQJobsEG", "OPENVACANCIES2022", "TechJobs0", "Turky2024"])
UNSPECIFIED = "البلد غير مذكور"

TG_KW = re.compile(
    r"\b(qa|q\.a|sdet|tester|testers|testing|quality assurance|quality engineer|test engineer|"
    r"test automation|automation engineer)\b|اختبار البرمجيات|ضمان الجودة|تستر",
    re.I,
)
OTHER_COUNTRY = re.compile(
    r"\b(saudi|ksa|riyadh|jeddah|dammam|dubai|abu dhabi|uae|emirates|sharjah|kuwait|qatar|doha|"
    r"bahrain|oman|muscat|jordan|amman|lebanon|turkey|turkiye|istanbul|germany|berlin|uk|london|"
    r"usa|united states|canada|india|pakistan|netherlands|poland|spain)\b|"
    r"السعودية|الرياض|جدة|الدمام|دبي|الإمارات|أبوظبي|الكويت|قطر|الدوحة|البحرين|مسقط|الأردن|لبنان|تركيا|اسطنبول|ألمانيا",
    re.I,
)


def parse_telegram(page, channel):
    out = []
    for blk in page.split("tgme_widget_message_wrap")[1:]:
        post = re.search(r'data-post="([^"]+)"', blk)
        body = re.search(r"tgme_widget_message_text[^>]*>(.*?)</div>", blk, re.S)
        if not (post and body):
            continue
        raw = body.group(1)
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<br\s*/?>", "\n", raw)))
        if not TG_KW.search(text):
            continue
        if EGYPT.search(text):
            loc, remote = "Egypt", False
        elif REMOTE.search(text):
            loc, remote = "Remote", True
        elif OTHER_COUNTRY.search(text):
            continue
        else:
            loc, remote = UNSPECIFIED, False
        lines = [re.sub(r"\s+", " ", l).strip() for l in text.split("\n")]
        title = (next((l for l in lines if l and TG_KW.search(l)), None)
                 or next((l for l in lines if l), "Job post"))[:120]
        desc = "\n".join(l for l in lines if l)
        c = extract_contacts(desc, re.findall(r'href="([^"]+)"', raw))
        d = re.search(r'<time[^>]*datetime="([^"]+)"', blk)
        url = "https://t.me/" + post.group(1)
        j = mk(title, "@" + channel, loc, url, d.group(1) if d else "", "Telegram",
               remote=remote, apply_url=c.get("apply_url"))
        j["unspecified"] = loc == UNSPECIFIED
        j["description"] = desc[:2000]
        for k in ("whatsapp", "email"):
            if c.get(k):
                j[k] = c[k]
        out.append(j)
    return out


def telegram():
    out = []
    for ch in TELEGRAM:
        try:
            page = get_text(f"https://t.me/s/{ch}")
        except Exception as e:
            print("telegram", ch, "failed:", e)
            continue
        if "tgme_widget_message_wrap" not in page:
            print("telegram", ch, "has no public web preview, skipped")
            continue
        posts = parse_telegram(page, ch)
        print("telegram", ch, "matching posts:", len(posts))
        out += posts
        time.sleep(1.5)
    return out


# ---------- posting time ----------
def parse_dt(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def posted_time(j, first_seen):
    """Real posting time. Date-only values (LinkedIn) are capped at end of that day."""
    raw = j.get("date") or ""
    d, fs = parse_dt(raw), parse_dt(first_seen)
    if not d:
        return fs
    if len(raw) <= 10:
        return min(fs, d + timedelta(hours=23, minutes=59))
    return d


# ---------- main ----------
def allowed(j):
    """Egypt: any job. Outside Egypt: remote only. Telegram posts with no country stay, labelled."""
    loc = j.get("location") or ""
    return bool(j.get("remote") or j.get("unspecified") or EGYPT.search(loc) or REMOTE.search(loc))


def main():
    now = datetime.now(timezone.utc)
    path = os.path.join(HERE, "jobs.json")
    old_jobs, meta = [], {}
    if os.path.exists(path):
        try:
            data = json.load(open(path, encoding="utf-8"))
            old_jobs, meta = data.get("jobs", []), data.get("meta", {})
        except Exception:
            pass
    old = {j["url"]: j for j in old_jobs}

    tasks = [remotive, arbeitnow, remoteok]
    tasks += [(lambda t=t: greenhouse(t)) for t in CFG.get("greenhouse", [])]
    tasks += [(lambda t=t: lever(t)) for t in CFG.get("lever", [])]

    found = []
    for t in tasks:
        try:
            found += t()
        except Exception as e:
            print("source failed:", e)

    attempted = meta.setdefault("attempted", {})
    # Wuzzuf blocks GitHub's servers (403), so only LinkedIn is scraped here.
    for name, fn in (("LinkedIn", linkedin), ("Telegram", telegram)):
        last = attempted.get(name)
        due = not last or now - datetime.fromisoformat(last) >= INTERVAL
        if name == "Telegram" and any(j.get("source") == "Telegram" and "description" not in j for j in old_jobs):
            due = True  # old saved posts have no details yet: refetch now
        if due:
            attempted[name] = now.isoformat()
            try:
                res = fn()
                print(name, "scraped:", len(res))
                if res:
                    found += res
                    continue
                print(name, "returned nothing, keeping previous results")
            except Exception as e:
                print(name, "failed, keeping previous results:", e)
        found += [j for j in old_jobs if j.get("source") == name]

    jobs, seen = [], set()
    for j in found:
        title = (j.get("title") or "").lower()
        title_ok = j["source"] == "Telegram" or any(k in title for k in KW)
        if j["url"] in seen or not title_ok or not allowed(j):
            continue
        seen.add(j["url"])
        o = old.get(j["url"], {})
        if j["source"] == "LinkedIn" and o.get("checked"):
            for k in ("closed", "checked", "description", "apply_url", "whatsapp", "email"):
                if k in o:
                    j[k] = o[k]
        j["first_seen"] = o.get("first_seen", now.isoformat())
        if now - datetime.fromisoformat(j["first_seen"]) > timedelta(days=KEEP_DAYS):
            continue
        j["posted"] = posted_time(j, j["first_seen"]).isoformat()
        jobs.append(j)

    jobs.sort(key=lambda j: parse_dt(j["posted"]), reverse=True)

    # LinkedIn: check each job (newest first): still accepting applicants? real apply link?
    fresh, again = 25, 10
    for j in jobs:
        if j["source"] != "LinkedIn":
            continue
        chk = parse_dt(j.get("checked")) if j.get("checked") else None
        if chk is None:
            if fresh <= 0:
                continue
            fresh -= 1
        else:
            if j.get("closed") or now - chk < RECHECK or again <= 0:
                continue
            again -= 1
        try:
            enrich_linkedin(j, now)
            time.sleep(2.5)
        except urllib.error.HTTPError as e:
            print("linkedin job check stopped:", e)
            if e.code == 429:
                break
        except Exception as e:
            print("linkedin job check failed:", e)
    print("linkedin checked:", sum(1 for j in jobs if j.get("checked")),
          "closed:", sum(1 for j in jobs if j.get("closed")))
    json.dump({"updated": now.isoformat(), "meta": meta, "jobs": jobs},
              open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(len(jobs), "jobs saved")


if __name__ == "__main__":
    main()
