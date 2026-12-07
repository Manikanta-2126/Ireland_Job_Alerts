"""Greenhouse public job board source.

Each company exposes a public JSON feed at:
https://boards-api.greenhouse.io/v1/boards/<token>/jobs
"""
import requests

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
TIMEOUT = 20


class SourceError(Exception):
    pass


def fetch_board(token: str):
    """Return a list of normalised jobs for one Greenhouse board.

    Raises SourceError if the board cannot be read, so the caller can report it.
    """
    try:
        r = requests.get(API.format(token=token), timeout=TIMEOUT,
                         headers={"User-Agent": "career-feed-monitor/1.0"})
    except requests.RequestException as e:
        raise SourceError(f"network error: {e.__class__.__name__}") from e
    if r.status_code == 404:
        raise SourceError("board not found (404)")
    if r.status_code != 200:
        raise SourceError(f"HTTP {r.status_code}")
    try:
        data = r.json()
    except ValueError as e:
        raise SourceError("invalid JSON") from e
    return parse_jobs(token, data)


def parse_jobs(token: str, data: dict):
    jobs = []
    for j in data.get("jobs", []):
        job_id = j.get("id")
        if job_id is None:
            continue
        jobs.append({
            "uid": f"gh:{token}:{job_id}",
            "company": j.get("company_name") or token,
            "title": j.get("title") or "",
            "location": (j.get("location") or {}).get("name", ""),
            "url": j.get("absolute_url") or "",
            # Greenhouse sometimes provides first_published; fall back to updated_at.
            "posted": j.get("first_published") or j.get("updated_at") or "",
            "source": "greenhouse",
        })
    return jobs
