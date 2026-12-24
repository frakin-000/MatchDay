"""Process-local demo only. No persistence and no sharing between replicas."""

from datetime import datetime, timezone
from threading import RLock
from pathlib import Path

from data.main import LEAGUES, Match
from data.broadcasts import BroadcastCatalog, load_catalog
from db.repository import ImportResult, iso, utc


class MemorySchedule:
    def __init__(self):
        self._matches: dict[int, Match] = {}
        self._sync: dict[str, dict] = {}
        self._lock = RLock()
        self._catalog = BroadcastCatalog()
        self._attempts: dict[str, datetime] = {}
        self._success: dict[str, datetime] = {}

    def apply_catalog(self, path: Path) -> None:
        with self._lock:
            # Validate everything before replacing the current immutable snapshot.
            catalog = load_catalog(path, self._matches.keys())
            self._catalog = catalog

    def import_league(self, league: str, matches: list[Match], *, attempted_at: datetime | None = None) -> ImportResult:
        if league not in LEAGUES or any(m.competition_code != league for m in matches) or len({m.match_id for m in matches}) != len(matches):
            raise ValueError("Wrong league")
        with self._lock:
            if any(m.match_id in self._matches and self._matches[m.match_id].competition_code != league for m in matches):
                raise ValueError('Match ID already belongs to another league')
            attempt = utc(attempted_at or datetime.now(timezone.utc))
            if league in self._attempts and self._attempts[league] >= attempt:
                return ImportResult(len(matches), 0, self._success.get(league), 'skipped')
            changed = sum(self._matches.get(m.match_id) != m for m in matches)
            self._matches.update({m.match_id: m for m in matches})
            success = datetime.now(timezone.utc)
            self._attempts[league], self._success[league] = attempt, success
            self._sync[league] = {'lastSuccessAt': iso(success), 'state': 'ok'}
            return ImportResult(len(matches), changed, success, 'ok')

    def record_failure(self, league: str, attempted_at: datetime, error: str) -> ImportResult:
        if league not in LEAGUES:
            raise ValueError('Unknown league')
        with self._lock:
            attempt = utc(attempted_at)
            success = self._success.get(league)
            if league in self._attempts and self._attempts[league] >= attempt:
                return ImportResult(0, 0, success, 'skipped')
            self._attempts[league] = attempt
            self._sync[league] = {'lastSuccessAt': iso(success), 'state': 'failed'}
            return ImportResult(0, 0, success, 'failed', error)

    def read_schedule(self, start: datetime, end: datetime, leagues: tuple[str, ...]):
        with self._lock:
            rows = sorted((m for m in self._matches.values() if m.competition_code in leagues and m.kickoff_utc is not None), key=lambda m: (m.kickoff_utc, m.match_id))
            today = [m for m in rows if start <= m.kickoff_utc < end]
            future = next((m for m in rows if m.kickoff_utc >= end), None)
            sync = {league: dict(self._sync.get(league, {"lastSuccessAt": None, "state": "pending"})) for league in leagues}
            broadcasts = {m.match_id: self._catalog.select(m) for m in today}
            return today, future, sync, broadcasts
