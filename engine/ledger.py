"""The ledger: the single source of truth for both books (replaces reading Drive files back).

Each saved state names the sha256 of the state it replaced, so the chain can be audited
and a stale or skipped pass is detectable by code instead of by searching Drive.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os


def sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        st = json.load(f)
    body = {k: v for k, v in st.items() if k != "sha256"}
    if st.get("sha256") != sha(body):
        raise ValueError(f"ledger {path} fails its own checksum")
    return st


def save(path: str, state: dict, history_dir: str | None = None) -> str:
    body = {k: v for k, v in state.items() if k != "sha256"}
    digest = sha(body)
    out = dict(body, sha256=digest)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    os.replace(tmp, path)
    if history_dir:
        os.makedirs(history_dir, exist_ok=True)
        with open(os.path.join(history_dir, f"{state['pass_id']}.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, sort_keys=True)
    return digest


def next_state(prev: dict, pass_id: str) -> dict:
    st = copy.deepcopy({k: v for k, v in prev.items() if k != "sha256"})
    st["prev_sha256"] = prev["sha256"]
    st["pass_id"] = pass_id
    return st


def held(book: dict, kind: str) -> list[str]:
    return sorted(s for s, p in book["positions"].items() if p["type"] == kind)
