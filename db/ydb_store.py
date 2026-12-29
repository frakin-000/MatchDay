"""Typed YDB repository. Every import and catalogue replacement is serializable."""

import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import ydb

from data.broadcasts import AutoBroadcast, BroadcastCatalog, LeagueGuide, MatchBroadcast, load_catalog, validate_automatic, guide_allows
from data.main import LEAGUES, Match
from db.repository import ImportResult, StorageUnavailable, iso, utc, timestamp_range

P = ydb.PrimitiveType
SCORE_TYPES = {'home_score': P.Int64, 'away_score': P.Int64, 'score_duration': P.Utf8,
               'home_penalties': P.Int64, 'away_penalties': P.Int64}
MATCH_TYPES = {'match_id': P.Uint64, 'season_id': P.Uint64, 'competition_code': P.Utf8, 'matchday': P.Int64, 'status': P.Utf8, 'home_team': P.Utf8, 'away_team': P.Utf8, 'kickoff_utc': P.Timestamp, **SCORE_TYPES}
AUTO_TYPES = {'region': P.Utf8, 'match_id': P.Uint64, 'provider': P.Utf8, 'url': P.Utf8,
              'checked_on': P.Date, 'competition_code': P.Utf8, 'home_team': P.Utf8,
              'away_team': P.Utf8, 'kickoff_utc': P.Timestamp, 'verified_at': P.Timestamp}
AUTO_STRUCT = ydb.StructType()
for _field, _type in AUTO_TYPES.items():
    AUTO_STRUCT.add_member(_field, _type)
MATCH_STRUCT = ydb.StructType()
for _field, _type in MATCH_TYPES.items():
    MATCH_STRUCT.add_member(_field, _type if _field == 'match_id' else ydb.OptionalType(_type))


@dataclass(frozen=True)
class YdbSettings:
    endpoint: str
    database: str
    prefix: str = 'matchday'
    root_certificates_file: str | None = None

    def __post_init__(self):
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,80}', self.prefix):
            raise ValueError('YDB_TABLE_PREFIX must be a simple namespace')
        parsed = urlsplit(self.endpoint)
        if parsed.scheme not in ('grpc', 'grpcs') or not parsed.hostname or not self.database.startswith('/'):
            raise ValueError('Invalid YDB endpoint/database')
        if parsed.scheme == 'grpc' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('Plain gRPC is allowed only on loopback')

    @classmethod
    def from_env(cls):
        return cls(os.getenv('YDB_ENDPOINT', 'grpc://localhost:2136'), os.getenv('YDB_DATABASE', '/local'), os.getenv('YDB_TABLE_PREFIX', 'matchday'), os.getenv('YDB_SSL_ROOT_CERTIFICATES_FILE'))


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def _match(row):
    values = {field: row[field] for field in MATCH_TYPES}
    values['kickoff_utc'] = _aware(values['kickoff_utc'])
    return Match(**values)


def _automatic(row):
    values = {field: row[field] for field in AUTO_TYPES}
    for field in ('kickoff_utc', 'verified_at'):
        values[field] = _aware(values[field])
    return AutoBroadcast(**values)


class YdbSchedule:
    def __init__(self, settings: YdbSettings):
        self.settings = settings
        self.path = settings.database.rstrip('/') + '/' + settings.prefix
        local = urlsplit(settings.endpoint).hostname in ('localhost', '127.0.0.1', '::1')
        credentials = ydb.AnonymousCredentials() if local else ydb.credentials_from_env_variables()
        roots = Path(settings.root_certificates_file).read_bytes() if settings.root_certificates_file and urlsplit(settings.endpoint).scheme == 'grpcs' else None
        self.driver = ydb.Driver(endpoint=settings.endpoint, database=settings.database, credentials=credentials, root_certificates=roots)
        self.pool = ydb.QuerySessionPool(self.driver, size=5)
        self.retries = ydb.RetrySettings(max_retries=2, max_session_acquire_timeout=3, backoff_slot_duration=0.1)

    def close(self):
        self.pool.stop()
        self.driver.stop()

    def _sql(self, query, parameters=None):
        parameters = parameters or {}
        declarations = ''.join(f'DECLARE ${name} AS {kind};\n' for name, (_, kind) in parameters.items())
        query = query.replace('{{prefix}}', self.path)
        values = {'$' + name: ydb.TypedValue(value, kind) for name, (value, kind) in parameters.items()}
        return declarations + query, values

    def _rows(self, tx, query, parameters=None):
        query, values = self._sql(query, parameters)
        return [row for result in tx.execute(query, values, settings=ydb.BaseRequestSettings().with_timeout(10)) for row in result.rows]

    def _run(self, operation):
        try:
            return self.pool.retry_tx_sync(operation, retry_settings=self.retries)
        except (ydb.Error, TimeoutError) as exc:
            raise StorageUnavailable('YDB temporarily unavailable') from exc

    def initialize_schema(self):
        self.driver.wait(timeout=10, fail_fast=True)
        self.driver.scheme_client.make_directory(self.path)
        for path in sorted((Path(__file__).parent / 'schema').glob('*.sql')):
            for statement in path.read_text(encoding='utf-8').split(';'):
                if statement.strip():
                    self.pool.execute_with_retries(statement.replace('{{prefix}}', self.path), retry_settings=self.retries)
        # CREATE IF NOT EXISTS also recovers missing tables; recover a missing index separately.
        with ydb.SessionPool(self.driver, size=1) as sessions:
            description = sessions.retry_operation_sync(lambda session: session.describe_table(self.path + '/matches'))
        # Existing installations gain nullable result columns without rewriting matches.
        columns = {column.name for column in description.columns}
        for name, kind in SCORE_TYPES.items():
            if name not in columns:
                self.pool.execute_with_retries(f'ALTER TABLE `{self.path}/matches` ADD COLUMN {name} {kind};', retry_settings=self.retries)
        if not any(index.name == 'by_kickoff' for index in description.indexes):
            self.pool.execute_with_retries(f'ALTER TABLE `{self.path}/matches` ADD INDEX by_kickoff GLOBAL SYNC ON (kickoff_utc, match_id) COVER (competition_code, season_id, matchday, status, home_team, away_team);', retry_settings=self.retries)

    def _state(self, tx, league):
        rows = self._rows(tx, 'SELECT * FROM `{{prefix}}/sync_state` WHERE league=$league;', {'league': (league, P.Utf8)})
        return rows[0] if rows else None

    def _write_state(self, tx, league, attempt, success, state, received, changed, error):
        self._rows(tx, '''UPSERT INTO `{{prefix}}/sync_state`
            (league,last_attempt_at,last_success_at,state,received,changed,error)
            VALUES ($league,$attempt,$success,$state,$received,$changed,$error);''', {
                'league': (league, P.Utf8), 'attempt': (attempt, P.Timestamp),
                'success': (success, ydb.OptionalType(P.Timestamp)), 'state': (state, P.Utf8),
                'received': (received, P.Uint64), 'changed': (changed, P.Uint64), 'error': (error, ydb.OptionalType(P.Utf8)),
            })

    def import_league(self, league, matches, *, attempted_at=None):
        if league not in LEAGUES or any(match.competition_code != league for match in matches) or len({match.match_id for match in matches}) != len(matches):
            raise ValueError('Invalid league or duplicate match ID')
        attempt = utc(attempted_at or datetime.now(timezone.utc))
        def operation(tx):
            state = self._state(tx, league)
            success = _aware(state['last_success_at']) if state else None
            if state and _aware(state['last_attempt_at']) >= attempt:
                return ImportResult(len(matches), 0, success, 'skipped')
            existing = self._rows(tx, 'SELECT * FROM `{{prefix}}/matches` WHERE match_id IN $ids;', {'ids': ([match.match_id for match in matches], ydb.ListType(P.Uint64))}) if matches else []
            if any(row['competition_code'] != league for row in existing):
                raise ValueError('Match ID already belongs to another league')
            old = {row['match_id']: asdict(_match(row)) for row in existing}
            changed = [asdict(match) for match in matches if old.get(match.match_id) != asdict(match)]
            for offset in range(0, len(changed), 250):
                self._rows(tx, 'UPSERT INTO `{{prefix}}/matches` SELECT * FROM AS_TABLE($rows);', {'rows': (changed[offset:offset+250], ydb.ListType(MATCH_STRUCT))})
            success = datetime.now(timezone.utc)
            self._write_state(tx, league, attempt, success, 'ok', len(matches), len(changed), None)
            return ImportResult(len(matches), len(changed), success, 'ok')
        return self._run(operation)

    def record_failure(self, league, attempted_at, error):
        if league not in LEAGUES:
            raise ValueError('Unknown league')
        attempt = utc(attempted_at)
        def operation(tx):
            state = self._state(tx, league)
            success = _aware(state['last_success_at']) if state else None
            if state and _aware(state['last_attempt_at']) >= attempt:
                return ImportResult(0, 0, success, 'skipped')
            self._write_state(tx, league, attempt, success, 'failed', 0, 0, error)
            return ImportResult(0, 0, success, 'failed', error)
        return self._run(operation)

    def apply_catalog(self, path):
        def operation(tx):
            ids = {row['match_id'] for row in self._rows(tx, 'SELECT match_id FROM `{{prefix}}/matches`;')}
            catalog = load_catalog(path, ids)
            self._rows(tx, 'DELETE FROM `{{prefix}}/match_broadcasts`;')
            self._rows(tx, 'DELETE FROM `{{prefix}}/league_guides`;')
            for table, entries, types in (
                ('match_broadcasts', catalog.matches, {'match_id': P.Uint64, 'region': P.Utf8, 'provider': P.Utf8, 'url': P.Utf8, 'checked_on': P.Date}),
                ('league_guides', catalog.guides, {'league': P.Utf8, 'region': P.Utf8, 'provider': P.Utf8, 'url': P.Utf8, 'valid_from': P.Date, 'valid_to': P.Date, 'source_url': P.Utf8, 'checked_on': P.Date}),
            ):
                struct = ydb.StructType()
                for field, kind in types.items():
                    struct.add_member(field, kind)
                values = [asdict(entry) for entry in entries]
                for offset in range(0, len(values), 250):
                    self._rows(tx, f'UPSERT INTO `{{{{prefix}}}}/{table}` SELECT * FROM AS_TABLE($rows);', {'rows': (values[offset:offset+250], ydb.ListType(struct))})
        self._run(operation)

    def broadcast_candidates(self, start, end):
        params = self._day_params(start, end, LEAGUES)
        def operation(tx):
            matches = [_match(row) for row in self._rows(tx, self._day_query(), params)]
            automatic = [_automatic(row) for row in self._rows(tx,
                'SELECT * FROM `{{prefix}}/auto_broadcasts` WHERE region="RU" AND match_id IN $ids;',
                {'ids': ([match.match_id for match in matches], ydb.ListType(P.Uint64))})] if matches else []
            return matches, automatic
        return self._run(operation)

    def merge_auto_broadcasts(self, entries, invalid_urls, *, attempted_at):
        attempt = utc(attempted_at)
        validate_automatic(entries, attempt)
        def operation(tx):
            result = {'added': 0, 'updated': 0, 'removed': 0}
            old = {row['match_id']: _automatic(row) for row in self._rows(tx,
                'SELECT * FROM `{{prefix}}/auto_broadcasts` WHERE region="RU";')}
            ids = {'ids': ([entry.match_id for entry in entries], ydb.ListType(P.Uint64))}
            matches = {row['match_id']: _match(row) for row in self._rows(tx,
                'SELECT * FROM `{{prefix}}/matches` WHERE match_id IN $ids;', ids)} if entries else {}
            manual = {row['match_id'] for row in self._rows(tx,
                'SELECT match_id FROM `{{prefix}}/match_broadcasts` WHERE region="RU" AND match_id IN $ids;', ids)} if entries else set()
            guides = [LeagueGuide(row['league'], row['region'], row['provider'], row['url'], row['valid_from'], row['valid_to'], row['source_url'], row['checked_on'])
                      for row in self._rows(tx, 'SELECT * FROM `{{prefix}}/league_guides` WHERE region="RU";')] if entries else []
            for match_id, entry in list(old.items()):
                if entry.url in invalid_urls and entry.verified_at <= attempt:
                    self._rows(tx, 'DELETE FROM `{{prefix}}/auto_broadcasts` WHERE region="RU" AND match_id=$id;', {'id': (match_id, P.Uint64)})
                    del old[match_id]
                    result['removed'] += 1
            changed = []
            for entry in entries:
                match, previous = matches.get(entry.match_id), old.get(entry.match_id)
                if (entry.match_id in manual or not match or not entry.applies(match, attempt)
                        or not guide_allows(guides, entry, match) or previous and previous.verified_at >= attempt):
                    continue
                changed.append(asdict(entry))
                result['updated' if previous else 'added'] += 1
            if changed:
                self._rows(tx, 'UPSERT INTO `{{prefix}}/auto_broadcasts` SELECT * FROM AS_TABLE($rows);',
                           {'rows': (changed, ydb.ListType(AUTO_STRUCT))})
            return result
        return self._run(operation)

    def _day_query(self):
        return '''SELECT * FROM `{{prefix}}/matches` VIEW by_kickoff
            WHERE kickoff_utc >= $start AND kickoff_utc < $end AND competition_code IN $leagues
            ORDER BY kickoff_utc, match_id;'''

    def _day_params(self, start, end, leagues):
        start, end = timestamp_range(start, end)
        return {'start': (start, P.Timestamp), 'end': (end, P.Timestamp), 'leagues': (list(leagues), ydb.ListType(P.Utf8))}

    def read_schedule(self, start, end, leagues):
        params = self._day_params(start, end, leagues)
        def operation(tx):
            matches = [_match(row) for row in self._rows(tx, self._day_query(), params)]
            future = [] if matches else self._rows(tx, '''SELECT * FROM `{{prefix}}/matches` VIEW by_kickoff
                WHERE kickoff_utc >= $end AND competition_code IN $leagues
                ORDER BY kickoff_utc, match_id LIMIT 1;''', {key: value for key, value in params.items() if key != 'start'})
            states = self._rows(tx, 'SELECT * FROM `{{prefix}}/sync_state` WHERE league IN $leagues;', {'leagues': params['leagues']})
            sync = {league: {'lastSuccessAt': None, 'state': 'pending'} for league in leagues}
            for row in states:
                sync[row['league']] = {'lastSuccessAt': iso(_aware(row['last_success_at'])), 'state': row['state']}
            direct, guides = [], []
            if matches:
                direct = [MatchBroadcast(row['match_id'], row['region'], row['provider'], row['url'], row['checked_on']) for row in self._rows(tx, 'SELECT * FROM `{{prefix}}/match_broadcasts` WHERE region="RU" AND match_id IN $ids;', {'ids': ([m.match_id for m in matches], ydb.ListType(P.Uint64))})]
                guides = [LeagueGuide(row['league'], row['region'], row['provider'], row['url'], row['valid_from'], row['valid_to'], row['source_url'], row['checked_on']) for row in self._rows(tx, 'SELECT * FROM `{{prefix}}/league_guides` WHERE region="RU" AND league IN $leagues;', {'leagues': params['leagues']})]
            automatic = [_automatic(row) for row in self._rows(tx,
                'SELECT * FROM `{{prefix}}/auto_broadcasts` WHERE region="RU" AND match_id IN $ids;',
                {'ids': ([m.match_id for m in matches], ydb.ListType(P.Uint64))})] if matches else []
            catalog = BroadcastCatalog(tuple(direct), tuple(guides), tuple(automatic))
            return matches, _match(future[0]) if future else None, sync, {m.match_id: catalog.select(m) for m in matches}
        return self._run(operation)

    def explain_day(self, start, end, leagues):
        query, params = self._sql(self._day_query(), self._day_params(start, end, leagues))
        return self.pool.explain_with_retries(query, params, retry_settings=self.retries)
