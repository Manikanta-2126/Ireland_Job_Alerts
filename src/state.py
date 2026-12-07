"""Small JSON state file committed back to the repo after each run."""
import json
import os

STATE_PATH = os.path.join(os.path.dirname(__file__), "..", "state", "state.json")

DEFAULT = {
    "seen": {},             # uid -> first-seen ISO date
    "seeded_boards": [],    # boards whose existing jobs were recorded silently
    "board_failures": {},   # board -> consecutive failed runs
    "warned_boards": [],    # boards already warned about
    "digest_queue": [],     # tier B jobs waiting for the daily digest
    "last_digest_date": "",
    "last_heartbeat_week": "",
}


def load(path: str = STATE_PATH) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError):
        data = {}
    merged = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DEFAULT.items()}
    merged.update(data)
    return merged


def save(state: dict, path: str = STATE_PATH) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Keep the seen list from growing forever: retain the newest 20,000 entries.
    if len(state["seen"]) > 20000:
        items = sorted(state["seen"].items(), key=lambda kv: kv[1])[-20000:]
        state["seen"] = dict(items)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, sort_keys=True)
        f.write("\n")
