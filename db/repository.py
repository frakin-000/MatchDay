"""Shared contract for the persistent YDB adapter and the offline demo store."""

from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Protocol
from pathlib import Path

from data.main import Match
from data.broadcasts import AutoBroadcast


class StorageUnavailable(RuntimeError):
    """Storage cannot serve the request; safe to expose as HTTP 503."""


@dataclass(frozen=True)
class ImportResult:
    received: int
    changed: int
    last_success_at: datetime | None
    state: str
    error: str | None = None


def utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError('Timezone-aware timestamp required')
    return value.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    return utc(value).isoformat().replace('+00:00', 'Z') if value else None


def timestamp_range(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    start, end = utc(start), utc(end)
    minimum = datetime(1970, 1, 1, tzinfo=timezone.utc)
    maximum = datetime(2106, 1, 1, tzinfo=timezone.utc)
    # A time-zone transition can skip a whole local date (e.g. Pacific/Apia).
    # Its two UTC boundaries coincide and describe a valid empty interval.
    if not minimum <= start <= end < maximum:
        raise ValueError('UTC day boundaries are outside the YDB Timestamp range')
    return start, end


class ScheduleRepository(Protocol):
    def import_league(self, league: str, matches: list[Match], *, attempted_at: datetime | None = None) -> ImportResult: ...

    def record_failure(self, league: str, attempted_at: datetime, error: str) -> ImportResult: ...

    def apply_catalog(self, path: Path) -> None: ...

    def broadcast_candidates(self, start: datetime, end: datetime) -> tuple[list[Match], list[AutoBroadcast]]: ...

    def merge_auto_broadcasts(self, entries: list[AutoBroadcast], invalid_urls: set[str], *, attempted_at: datetime) -> dict: ...

    def read_schedule(self, start: datetime, end: datetime, leagues: tuple[str, ...]) -> tuple[list[Match], Match | None, dict, dict[int, dict | None]]: ...
