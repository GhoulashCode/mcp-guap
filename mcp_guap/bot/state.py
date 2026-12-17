"""Persistent JSON state store for push-notification deduplication."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class MonitorState:
    initialized: bool = False
    tasks: dict[str, str] = field(default_factory=dict)  # task_id -> status
    reports: dict[str, dict[str, str | None]] = field(default_factory=dict)  # report_id -> {status, points}
    notice_ids: list[int] = field(default_factory=list)
    lms_event_ids: list[int] = field(default_factory=list)
    lms_conv_unread: dict[str, int] = field(default_factory=dict)  # conv_id -> unread_count
    alerted_deadlines: list[str] = field(default_factory=list)  # e.g. "task:123:2026-12-20"
    last_digest_date: str | None = None

    def to_dict(self) -> dict:
        return {
            "initialized": self.initialized,
            "tasks": self.tasks,
            "reports": self.reports,
            "notice_ids": self.notice_ids,
            "lms_event_ids": self.lms_event_ids,
            "lms_conv_unread": self.lms_conv_unread,
            "alerted_deadlines": self.alerted_deadlines[-500:],
            "last_digest_date": self.last_digest_date,
        }

    @classmethod
    def from_dict(cls, data: dict) -> MonitorState:
        return cls(
            initialized=bool(data.get("initialized", False)),
            tasks=dict(data.get("tasks") or {}),
            reports=dict(data.get("reports") or {}),
            notice_ids=[int(x) for x in (data.get("notice_ids") or [])],
            lms_event_ids=[int(x) for x in (data.get("lms_event_ids") or [])],
            lms_conv_unread={str(k): int(v) for k, v in (data.get("lms_conv_unread") or {}).items()},
            alerted_deadlines=[str(x) for x in (data.get("alerted_deadlines") or [])],
            last_digest_date=data.get("last_digest_date"),
        )


class BotStateStore:
    """Loads and atomically persists MonitorState to disk."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> MonitorState:
        if not self.path.exists():
            return MonitorState()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return MonitorState.from_dict(raw)
        except (OSError, json.JSONDecodeError, ValueError):
            pass
        return MonitorState()

    def save(self, state: MonitorState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(state.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)
