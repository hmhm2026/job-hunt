import json
import os
import urllib.request
from datetime import datetime, timezone

cfg = json.load(open("config.json", encoding="utf-8"))
KW = [k.lower() for k in cfg["keywords"]]


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (jobs-hub)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def iso(v):
    try:
        if isinstance(v, (int, float)):
            if v > 1e11:
                v /= 1000
            return datetime.fromtimestamp(v, timezone.utc).isoformat()
        return str(v)
    except Exception:
        return ""


def remotive():
    d = get("https://remotive.com/api/remote-jobs?category=qa")
    return [dict(title=j["title"], company=j["company_name"], location=j.get("candidate_required_location", "Remote"),
                 url=j["url"], date=iso(j.get("publication_date")), source="Remotive") for j in d["jobs"]]


def arbeitnow():
    d = get("https://www.arbeitnow.com/api/job-board-api")
    return [dict(title=j["title"], company=j["company_name"], location=j.get("location", ""),
                 url=j["url"], date=iso(j.get("created_at")), source="Arbeitnow") for j in d["data"]]


def remoteok():
    d = get("https://remoteok.com/api")
    return [dict(title=j["position"], company=j["company"], location=j.get("location") or "Remote",
                 url=j["url"], date=iso(j.get("date")), source="RemoteOK") for j in d if "position" in j]


def greenhouse(token):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs")
    return [dict(title=j["title"], company=token.title(), location=(j.get("location") or {}).get("name", ""),
                 url=j["absolute_url"], date=iso(j.get("updated_at")), source="Greenhouse") for j in d["jobs"]]


def lever(token):
    d = get(f"https://api.lever.co/v0/postings/{token}?mode=json")
    return [dict(title=j["text"], company=token.title(), location=(j.get("categories") or {}).get("location", ""),
                 url=j["hostedUrl"], date=iso(j.get("createdAt")), source="Lever") for j in d]


tasks = [remotive, arbeitnow, remoteok]
tasks += [(lambda t=t: greenhouse(t)) for t in cfg.get("greenhouse", [])]
tasks += [(lambda t=t: lever(t)) for t in cfg.get("lever", [])]

found = []
for t in tasks:
    try:
        found += t()
    except Exception as e:
        print("source failed:", e)

old = {}
if os.path.exists("jobs.json"):
    try:
        old = {j["url"]: j for j in json.load(open("jobs.json", encoding="utf-8"))["jobs"]}
    except Exception:
        pass

now = datetime.now(timezone.utc).isoformat()
jobs, seen = [], set()
for j in found:
    title = (j.get("title") or "").lower()
    if not any(k in title for k in KW) or j["url"] in seen:
        continue
    seen.add(j["url"])
    j["first_seen"] = old.get(j["url"], {}).get("first_seen", now)
    jobs.append(j)

jobs.sort(key=lambda j: j.get("date") or j["first_seen"], reverse=True)
json.dump({"updated": now, "jobs": jobs}, open("jobs.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(jobs), "jobs saved")
