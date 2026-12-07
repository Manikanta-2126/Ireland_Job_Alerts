import os
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import main as runner  # noqa: E402
import notify  # noqa: E402
from filters import JobFilter  # noqa: E402
from sources import greenhouse  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
SETTINGS = yaml.safe_load(open(os.path.join(ROOT, "config", "settings.yaml")))
F = JobFilter(SETTINGS)
DUB = "Dublin, Ireland"


def test_core_roles_match():
    for t in ["Security Engineer", "Senior Cyber Security Engineer", "Application Security Engineer",
              "AppSec Engineer", "DevSecOps Engineer", "Cloud Security Engineer (AWS)",
              "Vulnerability Management Analyst", "Product Security Engineer",
              "Cyber-Security Analyst", "Information Security Analyst"]:
        assert F.match(t, DUB) == "A", t


def test_soc_variants_match():
    for t in ["SOC Analyst", "SOC L2 Analyst", "SOC Level 3 Analyst", "Tier 2 SOC Analyst",
              "Security Operations Analyst", "Detection Engineer", "Detection & Response Engineer",
              "Detection and Response Analyst", "Incident Responder", "Cyber Defence Analyst",
              "L3 SOC Engineer", "Threat Hunter"]:
        assert F.match(t, DUB) == "A", t


def test_iam_grc_adjacent():
    for t in ["IAM Engineer", "Identity and Access Management Analyst", "Identity Security Engineer",
              "GRC Analyst", "Security Compliance Analyst", "Systems Engineer", "Endpoint Security Engineer"]:
        assert F.match(t, DUB) == "A", t


def test_short_terms_are_whole_word():
    # "iam" appears inside these words but must not match
    assert F.match("Liam Williams Marketing Lead", DUB) is None
    assert F.match("Identity Verification Specialist", DUB) is None
    assert F.match("Internal Tools Engineer", DUB) is None


def test_exclusions():
    for t in ["Principal Security Engineer", "Director of Security", "Security Operations Manager",
              "Security Engineering Intern", "Graduate Security Analyst", "Junior SOC Analyst",
              "SOC Analyst L1", "SOC Analyst Tier 1", "Security Sales Engineer",
              "Security Officer", "CCTV Security Guard", "Technical Recruiter, Security",
              "Head of Security"]:
        assert F.match(t, DUB) is None, t


def test_senior_is_allowed():
    assert F.match("Senior SOC Analyst", DUB) == "A"


def test_tier_b_digest():
    for t in ["IT Support Engineer", "Technical Support Specialist", "Desktop Support Analyst",
              "Service Desk Analyst"]:
        assert F.match(t, DUB) == "B", t


def test_irrelevant_titles():
    for t in ["Software Engineer", "Account Manager", "Data Scientist", "Frontend Developer"]:
        assert F.match(t, DUB) is None, t


def test_location_filter():
    assert F.match("Security Engineer", "Dublin, Ireland") == "A"
    assert F.match("Security Engineer", "Cork") == "A"
    assert F.match("Security Engineer", "Remote - Ireland") == "A"
    assert F.match("Security Engineer", "London, UK") is None
    assert F.match("Security Engineer", "") is None


def test_greenhouse_parser():
    data = {"jobs": [{"id": 1, "title": "Security Engineer", "location": {"name": "Dublin"},
                      "absolute_url": "https://x/1", "updated_at": "2026-12-07T10:00:00Z",
                      "company_name": "Acme"},
                     {"title": "no id"}]}
    jobs = greenhouse.parse_jobs("acme", data)
    assert len(jobs) == 1 and jobs[0]["uid"] == "gh:acme:1" and jobs[0]["company"] == "Acme"


def test_full_run_baseline_then_alert(monkeypatch):
    """First run records a baseline silently; a later new job triggers one alert."""
    sent = []
    monkeypatch.setattr(notify, "send", lambda text: sent.append(text))
    monkeypatch.setattr(runner.time, "sleep", lambda s: None)

    board = [
        {"uid": "gh:acme:1", "company": "Acme", "title": "Security Engineer",
         "location": DUB, "url": "https://x/1", "posted": "", "source": "greenhouse"},
        {"uid": "gh:acme:2", "company": "Acme", "title": "Chef",
         "location": DUB, "url": "https://x/2", "posted": "", "source": "greenhouse"},
        {"uid": "gh:acme:3", "company": "Acme", "title": "Security Engineer",
         "location": "London", "url": "https://x/3", "posted": "", "source": "greenhouse"},
    ]
    monkeypatch.setattr(greenhouse, "fetch_board", lambda token: list(board))

    st = runner.state_mod.load("/nonexistent/state.json")
    companies = {"greenhouse": ["acme"]}
    today = "2026-12-07"

    # Run 1: baseline only, no alerts
    cands, ok, failed, seeded = runner.collect(SETTINGS, companies, st, today)
    assert cands == [] and seeded == 2 and ok == ["acme"] and failed == []

    # Run 2: nothing new
    cands, *_ = runner.collect(SETTINGS, companies, st, today)
    assert cands == []

    # Run 3: a new matching job, a new non-matching job, a new support job
    board.append({"uid": "gh:acme:4", "company": "Acme", "title": "SOC L2 Analyst",
                  "location": DUB, "url": "https://x/4", "posted": "", "source": "greenhouse"})
    board.append({"uid": "gh:acme:5", "company": "Acme", "title": "Marketing Lead",
                  "location": DUB, "url": "https://x/5", "posted": "", "source": "greenhouse"})
    board.append({"uid": "gh:acme:6", "company": "Acme", "title": "Service Desk Analyst",
                  "location": DUB, "url": "https://x/6", "posted": "", "source": "greenhouse"})
    cands, *_ = runner.collect(SETTINGS, companies, st, today)
    assert [c["uid"] for c in cands] == ["gh:acme:4"]
    assert [j["uid"] for j in st["digest_queue"]] == ["gh:acme:6"]

    runner.send_candidates(cands, st, today, 15, False)
    assert len(sent) == 1 and "SOC L2 Analyst" in sent[0]

    # Run 4: no duplicate alert
    cands, *_ = runner.collect(SETTINGS, companies, st, today)
    assert cands == []


def test_failed_board_is_reported_not_fatal(monkeypatch):
    def boom(token):
        raise greenhouse.SourceError("board not found (404)")
    monkeypatch.setattr(greenhouse, "fetch_board", boom)
    st = runner.state_mod.load("/nonexistent/state.json")
    cands, ok, failed, seeded = runner.collect(SETTINGS, {"greenhouse": ["nope"]}, st, "2026-12-07")
    assert ok == [] and failed == [("nope", "board not found (404)")]
    assert st["board_failures"]["nope"] == 1


def test_message_format_escapes_html():
    job = {"title": "Security <Engineer> & Co", "company": "A&B", "location": DUB,
           "url": "https://x/1?a=1&b=2", "posted": ""}
    text = notify.format_job(job)
    assert "&lt;Engineer&gt;" in text and "&amp;" in text and "<Engineer>" not in text
