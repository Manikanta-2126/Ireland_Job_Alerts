"""Entry point. Run with:  python src/main.py [--test] [--dry-run]

--test     send one Telegram test message and exit
--dry-run  fetch and filter, print what would be sent, change nothing
"""
import argparse
import html
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
import yaml

sys.path.insert(0, os.path.dirname(__file__))

import notify  # noqa: E402
import state as state_mod  # noqa: E402
from filters import JobFilter  # noqa: E402
from sources import ats, greenhouse  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
FAIL_WARN_AFTER = 3          # consecutive failed runs before warning once
SEND_PAUSE_SECONDS = 1.0     # stay well under Telegram rate limits


def load_yaml(name: str) -> dict:
    with open(os.path.join(ROOT, "config", name), "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


DETAIL_API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
          "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_NUM = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"
_YEARS = re.compile(
    rf"\b{_NUM}\s*(?:\+|plus)?\s*(?:(?:-|\u2013|\u2014|to)\s*{_NUM}\s*\+?\s*)?(?:or more\s+)?years?\b",
    re.IGNORECASE)


def required_years(text):
    """Largest 'N+ years ... experience' figure in a job description, else None.

    For a range such as '3-5 years' the lower number is used.
    """
    values = []
    for m in _YEARS.finditer(text or ""):
        window = text[max(0, m.start() - 60): m.end() + 80].lower()
        if "experience" not in window and " exp" not in window:
            continue
        raw = m.group(1).lower()
        values.append(_WORDS[raw] if raw in _WORDS else int(raw))
    return max(values) if values else None


def fetch_description(job):
    """Plain-text job description, or '' if it cannot be fetched."""
    if job.get("description"):
        return job["description"]
    if job.get("source") != "greenhouse":
        return ats.detail_text(job)
    try:
        _, board, job_id = job["uid"].split(":", 2)
        r = requests.get(DETAIL_API.format(board=board, job_id=job_id), timeout=15,
                         headers={"User-Agent": "career-feed-monitor/1.0"})
        if r.status_code != 200:
            return ""
        raw = html.unescape(r.json().get("content", ""))
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        return re.sub(r"\s+", " ", text)
    except (requests.RequestException, ValueError, KeyError):
        return ""


def check_experience(job, settings):
    """Return (skip, note). Roles asking for more years than allowed are skipped."""
    limit = settings.get("max_years_required", 5)
    text = fetch_description(job)
    if not text:
        return False, "description unavailable"
    years = required_years(text)
    if years is None:
        return False, "experience not stated"
    return years > limit, f"asks {years}+ yrs"


def load_companies():
    """Merge the hand-edited list with the auto-discovered one."""
    merged = {}
    for name in ("companies.yaml", "discovered.yaml"):
        try:
            data = load_yaml(name)
        except FileNotFoundError:
            data = {}
        for kind, items in data.items():
            bucket = merged.setdefault(kind, [])
            for item in items or []:
                if item not in bucket:
                    bucket.append(item)
    return merged


def board_list(companies, settings):
    """Return [(key, fetch_function)] for every board to check."""
    boards = []
    for slug in companies.get("greenhouse", []):
        boards.append((f"greenhouse:{slug}", lambda s=slug: greenhouse.fetch_board(s)))
    for kind, fn in (("lever", ats.fetch_lever), ("ashby", ats.fetch_ashby),
                     ("workable", ats.fetch_workable),
                     ("smartrecruiters", ats.fetch_smartrecruiters)):
        for slug in companies.get(kind, []):
            boards.append((f"{kind}:{slug}", lambda s=slug, f=fn: f(s)))
    terms = settings.get("workday_search_terms", ["security"])
    for entry in companies.get("workday", []):
        boards.append((f"workday:{entry['tenant']}", lambda e=entry: ats.fetch_workday(e, terms)))
    key = os.environ.get("JOOBLE_API_KEY", "").strip()
    if key:
        age = settings.get("aggregator_max_age_days", 3)
        for kw in settings.get("aggregator_keywords", []):
            boards.append((f"jooble:{kw}", lambda k=kw: ats.fetch_jooble(key, k, age)))
    return boards


def fetch_all(boards):
    """Fetch every board in parallel. Returns [(key, jobs_or_None, error_or_None)]."""
    results = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fn): key for key, fn in boards}
        for fut in as_completed(futures):
            key = futures[fut]
            try:
                results[key] = (fut.result(), None)
            except greenhouse.SourceError as e:
                results[key] = (None, str(e))
            except Exception as e:  # never let one board stop the run
                results[key] = (None, f"unexpected error: {e.__class__.__name__}")
    return [(key, *results[key]) for key, _ in boards]


def fingerprint(job):
    """Same role posted on two systems (employer page and aggregator) matches."""
    return re.sub(r"[^a-z0-9]+", " ", f"{job['company']} {job['title']}".lower()).strip()


def collect(settings, companies, st, today):
    """Check all boards. Returns (candidates, ok_boards, failed_boards, seeded_job_count)."""
    jf = JobFilter(settings)
    st.setdefault("fingerprints", {})
    candidates, ok, failed = [], [], []
    run_fps = set()
    seeded_jobs = 0
    for key, jobs, error in fetch_all(board_list(companies, settings)):
        if error:
            failed.append((key, error))
            st["board_failures"][key] = st["board_failures"].get(key, 0) + 1
            continue
        ok.append(key)
        st["board_failures"][key] = 0
        if key in st["warned_boards"]:
            st["warned_boards"].remove(key)

        legacy = key.split(":", 1)[1] if key.startswith("greenhouse:") else None
        first_time = key not in st["seeded_boards"] and legacy not in st["seeded_boards"]
        for job in jobs:
            if not jf.is_ireland(job["location"]):
                continue
            if job["uid"] in st["seen"]:
                continue
            if first_time:
                # Existing roles on a board we have never seen: record silently.
                st["seen"][job["uid"]] = today
                seeded_jobs += 1
                continue
            tier = jf.classify(job["title"])
            if tier == "A":
                fp = fingerprint(job)
                if fp in st["fingerprints"] or fp in run_fps:
                    st["seen"][job["uid"]] = today      # same role already alerted elsewhere
                    continue
                skip, note = check_experience(job, settings)
                if skip:
                    st["seen"][job["uid"]] = today
                    print(f"skipped over-level role: {job['title']} ({note})")
                    continue
                job["location"] = f"{job['location']} | {note}"
                run_fps.add(fp)
                candidates.append(job)                  # marked seen only after sending
            elif tier == "B":
                st["digest_queue"].append(job)
                st["seen"][job["uid"]] = today
            else:
                st["seen"][job["uid"]] = today          # Ireland role that does not match
        if first_time:
            st["seeded_boards"].append(key)
    return candidates, ok, failed, seeded_jobs


def send_candidates(candidates, st, today, cap, dry):
    candidates.sort(key=lambda j: j.get("posted", ""), reverse=True)
    sent = 0
    for job in candidates[:cap]:
        if dry:
            print("[ALERT]", job["title"], "|", job["company"], "|", job["location"])
        else:
            try:
                notify.send(notify.format_job(job))
            except RuntimeError as e:
                print("send failed, will retry next run:", e)
                continue
            time.sleep(SEND_PAUSE_SECONDS)
        st["seen"][job["uid"]] = today
        st.setdefault("fingerprints", {})[fingerprint(job)] = today
        sent += 1
    rest = candidates[cap:]
    for group in chunks(rest, 10):
        text = notify.format_digest(group).replace("Daily digest", "More new roles", 1)
        if dry:
            print("[ALERT-LIST]", len(group), "more roles")
        else:
            try:
                notify.send(text)
            except RuntimeError as e:
                print("send failed, will retry next run:", e)
                continue
            time.sleep(SEND_PAUSE_SECONDS)
        for job in group:
            st["seen"][job["uid"]] = today
            st.setdefault("fingerprints", {})[fingerprint(job)] = today
    return sent


def maybe_digest(st, settings, now, dry):
    today = now.strftime("%Y-%m-%d")
    if st["last_digest_date"] == today or now.hour < settings.get("digest_hour_dublin", 9):
        return
    queue = st["digest_queue"]
    if queue:
        for group in chunks(queue, 15):
            if dry:
                print("[DIGEST]", len(group), "roles")
            else:
                try:
                    notify.send(notify.format_digest(group))
                except RuntimeError as e:
                    print("digest send failed, keeping queue:", e)
                    return
                time.sleep(SEND_PAUSE_SECONDS)
        st["digest_queue"] = []
    st["last_digest_date"] = today


def health_messages(st, ok, failed, seeded_jobs, total_boards, now, dry):
    msgs = []
    # One-time warnings for boards failing several runs in a row.
    for token, reason in failed:
        if st["board_failures"].get(token, 0) >= FAIL_WARN_AFTER and token not in st["warned_boards"]:
            st["warned_boards"].append(token)
            msgs.append(f"Source problem: '{token}' has failed "
                        f"{st['board_failures'][token]} runs in a row ({reason}). "
                        "Check its name in config/companies.yaml.")
    if total_boards and not ok:
        msgs.append("Warning: no job sources could be reached in this run.")
    # Weekly heartbeat, Monday after 08:00 Dublin time.
    week = now.strftime("%G-W%V")
    if now.weekday() == 0 and now.hour >= 8 and st["last_heartbeat_week"] != week:
        st["last_heartbeat_week"] = week
        bad = [t for t, n in st["board_failures"].items() if n > 0]
        msgs.append(f"Weekly check: running. {len(ok)} of {total_boards} sources reachable"
                    + (f"; failing: {', '.join(bad)}." if bad else "."))
    return msgs


def preview(settings, companies):
    """Send the roles open right now that match the filters. Changes no state."""
    jf = JobFilter(settings)
    found = []
    for key, jobs, error in fetch_all(board_list(companies, settings)):
        if error:
            continue
        for job in jobs:
            if jf.match(job["title"], job["location"]) == "A":
                skip, note = check_experience(job, settings)
                if skip:
                    continue
                job["location"] = f"{job['location']} | {note}"
                found.append(job)
    found.sort(key=lambda j: j.get("posted", ""), reverse=True)
    if not found:
        notify.send("Preview: no currently open roles match your filters on the watched companies.")
        return
    notify.send(f"Preview: {len(found)} currently open matching roles (newest first). "
                "These are not new alerts. This only shows the filters are working.")
    for group in chunks(found[:40], 10):
        body = notify.format_digest(group).split("\n", 1)[1]
        notify.send("<b>Open matches</b>\n" + body)
        time.sleep(SEND_PAUSE_SECONDS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.test:
        notify.send("Test message: your job alert bot is connected and working.")
        print("Test message sent.")
        preview(load_yaml("settings.yaml"), load_companies())
        return

    settings = load_yaml("settings.yaml")
    companies = load_companies()
    now = datetime.now(ZoneInfo("Europe/Dublin"))
    today = now.strftime("%Y-%m-%d")

    st = state_mod.load()
    total_boards = len(board_list(companies, settings))
    candidates, ok, failed, seeded_jobs = collect(settings, companies, st, today)

    print(f"boards ok: {len(ok)}/{total_boards}; failed: {len(failed)}; "
          f"new alert candidates: {len(candidates)}; baseline-recorded: {seeded_jobs}")
    for token, reason in failed:
        print(f"  failed: {token}: {reason}")

    sent = send_candidates(candidates, st, today,
                           settings.get("max_instant_alerts_per_run", 15), args.dry_run)
    maybe_digest(st, settings, now, args.dry_run)

    msgs = health_messages(st, ok, failed, seeded_jobs, total_boards, now, args.dry_run)
    newly_seeded = seeded_jobs > 0
    if newly_seeded:
        msgs.insert(0, f"Setup complete: recorded {seeded_jobs} existing Ireland roles as a "
                       f"baseline across {len(ok)} sources. You will now only be alerted "
                       "about roles posted after this point.")
    for m in msgs:
        if args.dry_run:
            print("[HEALTH]", m)
        else:
            try:
                notify.send(m)
            except RuntimeError as e:
                print("health message failed:", e)

    if not args.dry_run:
        state_mod.save(st)
    print(f"done. alerts sent: {sent}")


if __name__ == "__main__":
    main()
