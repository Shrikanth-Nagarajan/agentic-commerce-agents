"""Append-only, hash-chained evidence ledger.

Every entry carries the hash of the entry before it, so any later edit,
insertion or deletion breaks the chain and is detectable. This is the record a
merchant produces when someone asks "what was the agent allowed to do, and what
did it actually do?".

PROTOTYPE NOTE: tamper-evident, not tamper-proof. Whoever controls the file can
rewrite the whole chain. Production use needs external anchoring (for example a
periodically published head hash, or write-once storage).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .signing import digest

GENESIS = "0" * 64


class Ledger:
    def __init__(self) -> None:
        self.entries: list = []

    def append(self, event_type: str, ref: str, payload: dict, ts: str) -> dict:
        body = {
            "seq": len(self.entries) + 1,
            "ts": ts,
            "event_type": event_type,
            "ref": ref,
            "payload": payload,
            "prev_hash": self.entries[-1]["hash"] if self.entries else GENESIS,
        }
        entry = {**body, "hash": digest(body)}
        self.entries.append(entry)
        return entry

    def verify_chain(self) -> tuple:
        """Returns (ok, first_bad_seq). first_bad_seq is None when ok."""
        prev = GENESIS
        for entry in self.entries:
            body = {k: v for k, v in entry.items() if k != "hash"}
            if entry["prev_hash"] != prev or digest(body) != entry["hash"]:
                return False, entry["seq"]
            prev = entry["hash"]
        return True, None

    def for_ref(self, ref: str, event_type: Optional[str] = None) -> list:
        return [
            e
            for e in self.entries
            if e["ref"] == ref and (event_type is None or e["event_type"] == event_type)
        ]

    @property
    def head(self) -> str:
        return self.entries[-1]["hash"] if self.entries else GENESIS

    def save(self, path) -> None:
        Path(path).write_text("\n".join(json.dumps(e, sort_keys=True) for e in self.entries) + "\n")

    @classmethod
    def load(cls, path) -> "Ledger":
        ledger = cls()
        for line in Path(path).read_text().splitlines():
            if line.strip():
                ledger.entries.append(json.loads(line))
        return ledger
