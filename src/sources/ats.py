"""Public job feeds for Lever, Ashby, Workable, SmartRecruiters, Workday and Jooble.

Every fetch_* function returns a list of normalised job dicts with the keys:
uid, company, title, location, url, posted, source (and sometimes
description or detail_url). A board that cannot be read raises SourceError so
the caller can report it instead of failing silently.
"""
import html
import re
from datetime import datetime, timedelta, timezone

import requests

from sources.greenhouse import SourceError

TIMEOUT = 20
HEADERS = {"User-Agent": "career-feed-monitor/1.0"}


# ---------------------------------------------------------------- helpers
def _request(method, url, **kwargs):
    try:
        r = requests.request(method, url, timeout=TIMEOUT, headers=HEADERS, **kwargs)
    except requests.RequestException as e:
        # Only the exception class is reported: URLs can contain API keys.
        raise SourceError(f"network error: {e.__class__.__name__}") from e
    if r.status_code == 404:
        raise SourceError("board not found (404)")
    if r.status_code != 200:
        raise SourceError(f"HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise SourceError("invalid JSON") from e


def _get(url, params=None):
    return _request("GET", url, params=params)


def _post(url, payload):
    return _request("POST", url, json=payload)


def text_from_html(raw: str) -> str:
    """Strip tags from (possibly escaped) HTML and collapse whitespace."""
    s = html.unescape(raw or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _pretty(slug: str) -> str:
    return re.sub(r"[-_]+", " ", slug).strip().title()


def _ms_to_iso(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _join(parts, sep=", "):
    return sep.join(p for p in parts if p)


# ------------------------------------------------------------------ Lever
def fetch_lever(slug: str):
    data = None
    for host in ("api.lever.co", "api.eu.lever.co"):   # EU-hosted boards use the second
        try:
            data = _get(f"https://{host}/v0/postings/{slug}", {"mode": "json"})
            break
        except SourceError as e:
            if "404" not in str(e):
                raise
    if data is None:
        raise SourceError("board not found (404)")
    if not isinstance(data, list):
        raise SourceError("unexpected response")
    jobs = []
    for j in data:
        if not j.get("id"):
            continue
        cats = j.get("categories") or {}
        all_locs = cats.get("allLocations") or []
        location = " / ".join(all_locs) if all_locs else (cats.get("location") or "")
        desc = [j.get("descriptionPlain") or text_from_html(j.get("description", ""))]
        for block in j.get("lists") or []:
            desc.append(f"{block.get('text', '')} {text_from_html(block.get('content', ''))}")
        desc.append(j.get("additionalPlain") or "")
        jobs.append({
            "uid": f"lever:{slug}:{j['id']}",
            "company": _pretty(slug),
            "title": j.get("text") or "",
            "location": location,
            "url": j.get("hostedUrl") or "",
            "posted": _ms_to_iso(j.get("createdAt")),
            "source": "lever",
            "description": " ".join(d for d in desc if d),
        })
    return jobs


# ------------------------------------------------------------------ Ashby
def fetch_ashby(slug: str):
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                {"includeCompensation": "false"})
    if not isinstance(data, dict):
        raise SourceError("unexpected response")
    jobs = []
    for j in data.get("jobs") or []:
        if j.get("isListed") is False:
            continue
        url = j.get("jobUrl") or ""
        job_id = j.get("id") or url          # Ashby's public list has no documented id
        if not job_id:
            continue
        locs = [j.get("location") or ""]
        for sec in j.get("secondaryLocations") or []:
            if isinstance(sec, dict):
                locs.append(sec.get("location") or "")
        jobs.append({
            "uid": f"ashby:{slug}:{job_id}",
            "company": _pretty(slug),
            "title": j.get("title") or "",
            "location": " / ".join(l for l in locs if l),
            "url": url,
            "posted": j.get("publishedAt") or "",
            "source": "ashby",
            "description": j.get("descriptionPlain") or text_from_html(j.get("descriptionHtml", "")),
        })
    return jobs


# --------------------------------------------------------------- Workable
def fetch_workable(slug: str):
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", {"details": "true"})
    if not isinstance(data, dict):
        raise SourceError("unexpected response")
    company = data.get("name") or _pretty(slug)
    jobs = []
    for j in data.get("jobs") or []:
        code = j.get("shortcode") or j.get("code")
        if not code:
            continue
        locs = []
        for loc in j.get("locations") or []:
            if isinstance(loc, dict):
                locs.append(_join([loc.get("city"), loc.get("region"), loc.get("country")]))
        location = " / ".join(l for l in locs if l) or _join(
            [j.get("city"), j.get("state"), j.get("country")])
        jobs.append({
            "uid": f"workable:{slug}:{code}",
            "company": company,
            "title": j.get("title") or "",
            "location": location,
            "url": j.get("url") or j.get("shortlink") or "",
            "posted": j.get("published_on") or j.get("created_at") or "",
            "source": "workable",
            "description": text_from_html(j.get("description", "")),
        })
    return jobs


# -------------------------------------------------------- SmartRecruiters
def fetch_smartrecruiters(slug: str):
    jobs, offset = [], 0
    while offset < 300:
        data = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                    {"country": "ie", "limit": 100, "offset": offset})
        if not isinstance(data, dict):
            raise SourceError("unexpected response")
        items = data.get("content") or []
        for j in items:
            if not j.get("id"):
                continue
            loc = j.get("location") or {}
            code = (loc.get("countryCode") or loc.get("country") or "").lower()
            country = "Ireland" if code in ("ie", "ireland") else (loc.get("country") or "")
            location = loc.get("fullLocation") or _join([loc.get("city"), country])
            jobs.append({
                "uid": f"sr:{slug}:{j['id']}",
                "company": (j.get("company") or {}).get("name") or _pretty(slug),
                "title": j.get("name") or j.get("title") or "",
                "location": location,
                "url": f"https://jobs.smartrecruiters.com/{slug}/{j['id']}",
                "posted": j.get("releasedDate") or "",
                "source": "smartrecruiters",
                "detail_url": f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{j['id']}",
            })
        if len(items) < 100:
            break
        offset += 100
    return jobs


# ---------------------------------------------------------------- Workday
def _workday_posted(label: str) -> str:
    """Turn 'Posted 3 Days Ago' into an ISO date."""
    s = (label or "").lower()
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if "today" in s:
        return today.isoformat()
    if "yesterday" in s:
        return (today - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*days?", s)
    if m:
        return (today - timedelta(days=int(m.group(1)))).isoformat()
    return ""


def fetch_workday(entry: dict, terms):
    """entry: {tenant, site, wd (default wd1), name (optional)}."""
    tenant, site = entry["tenant"], entry["site"]
    wd = entry.get("wd", "wd1")
    base = f"https://{tenant}.{wd}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}"
    jobs, seen = [], set()
    for term in terms:
        offset = 0
        while offset < 100:
            data = _post(f"{api}/jobs", {"appliedFacets": {}, "limit": 20,
                                         "offset": offset, "searchText": term})
            postings = data.get("jobPostings") or []
            for p in postings:
                path = p.get("externalPath")
                if not path or path in seen:
                    continue
                seen.add(path)
                jobs.append({
                    "uid": f"wd:{tenant}:{path}",
                    "company": entry.get("name") or _pretty(tenant),
                    "title": p.get("title") or "",
                    "location": p.get("locationsText") or "",
                    "url": f"{base}/{site}{path}",
                    "posted": _workday_posted(p.get("postedOn", "")),
                    "source": "workday",
                    "detail_url": f"{api}{path}",
                })
            if len(postings) < 20:
                break
            offset += 20
    return jobs


# ----------------------------------------------------------------- Jooble
def fetch_jooble(api_key: str, keyword: str, max_age_days: int = 3):
    data = _post(f"https://jooble.org/api/{api_key}", {"keywords": keyword, "location": "Ireland"})
    if not isinstance(data, dict):
        raise SourceError("unexpected response")
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    jobs = []
    for j in data.get("jobs") or []:
        updated = j.get("updated") or ""
        try:
            dt = datetime.fromisoformat(updated.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                continue
        except ValueError:
            pass                                # keep roles with an unreadable date
        link = j.get("link") or ""
        job_id = j.get("id") or link
        if not job_id:
            continue
        jobs.append({
            "uid": f"jooble:{job_id}",
            "company": j.get("company") or j.get("source") or "Unknown",
            "title": text_from_html(j.get("title", "")),
            "location": j.get("location") or "",
            "url": link,
            "posted": updated,
            "source": "jooble",
            "description": text_from_html(j.get("snippet", "")),
        })
    return jobs


# ------------------------------------------------------- detail lookups
def detail_text(job: dict) -> str:
    """Full description for sources whose list has none. Returns '' on any problem."""
    url = job.get("detail_url")
    if not url:
        return ""
    try:
        data = _get(url)
    except SourceError:
        return ""
    if not isinstance(data, dict):
        return ""
    if job.get("source") == "smartrecruiters":
        sections = (data.get("jobAd") or {}).get("sections") or {}
        raw = " ".join(s.get("text", "") for s in sections.values() if isinstance(s, dict))
        return text_from_html(raw)
    if job.get("source") == "workday":
        return text_from_html((data.get("jobPostingInfo") or {}).get("jobDescription", ""))
    return ""
