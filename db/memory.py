"""Process-local demo only. No persistence and no sharing between replicas."""

from datetime import datetime, timezone
from threading import RLock
from pathlib import Path

from data.main import LEAGUES, Match
from data.broadcasts import BroadcastCatalog, load_catalog, validate_automatic, guide_allows
from db.repository import ImportResult, iso, utc


class MemorySchedule:
    def __init__(self):
        self._matches: dict[int, Match] = {}
        self._sync: dict[str, dict] = {}
        self._lock = RLock()
        self._catalog = BroadcastCatalog()
        self._automatic = {}
        self._attempts: dict[str, datetime] = {}
        self._success: dict[str, datetime] = {}

    def apply_catalog(self, path: Path) -> None:
        with self._lock:
            # Validate everything before replacing the current immutable snapshot.
            catalog = load_catalog(path, self._matches.keys())
            self._catalog = catalog

    def broadcast_candidates(self, start, end):
        with self._lock:
            matches = [match for match in self._matches.values() if match.kickoff_utc and start <= match.kickoff_utc < end]
            ids = {match.match_id for match in matches}
            return matches, [entry for entry in self._automatic.values() if entry.match_id in ids]

    def merge_auto_broadcasts(self, entries, invalid_urls, *, attempted_at):
        attempt = utc(attempted_at)
        validate_automatic(entries, attempt)
        result = {'added': 0, 'updated': 0, 'removed': 0}
        with self._lock:
            manual = {entry.match_id for entry in self._catalog.matches}
            for match_id, entry in list(self._automatic.items()):
                if entry.url in invalid_urls and entry.verified_at <= attempt:
                    del self._automatic[match_id]
                    result['removed'] += 1
            for entry in entries:
                match = self._matches.get(entry.match_id)
                old = self._automatic.get(entry.match_id)
                if (entry.match_id in manual or not match or not entry.applies(match, attempt)
                        or not guide_allows(self._catalog.guides, entry, match) or old and old.verified_at >= attempt):
                    continue
                self._automatic[entry.match_id] = entry
                result['updated' if old else 'added'] += 1
        return result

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
            catalog = BroadcastCatalog(self._catalog.matches, self._catalog.guides, tuple(self._automatic.values()))
            broadcasts = {m.match_id: catalog.select(m) for m in today}
            return today, future, sync, broadcasts
