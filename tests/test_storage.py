import json
import os
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from data.broadcasts import CatalogError
from data.main import normalize_schedule
from db.memory import MemorySchedule

ROOT = Path(__file__).parents[1]
ATTEMPT = datetime(2026, 12, 24, 8, tzinfo=timezone.utc)
START = datetime(2026, 12, 18, 19, tzinfo=timezone.utc)
END = START + timedelta(days=1)


@pytest.fixture(params=['memory', 'ydb'])
def store(request):
    if request.param == 'memory':
        yield MemorySchedule()
        return
    if os.getenv('MATCHDAY_TEST_YDB') != '1':
        pytest.skip('Set MATCHDAY_TEST_YDB=1 to run against local YDB')
    from db.ydb_store import YdbSchedule, YdbSettings
    settings = YdbSettings(os.getenv('YDB_TEST_ENDPOINT', 'grpc://localhost:2136'), '/local', 'test_' + uuid.uuid4().hex)
    repo = YdbSchedule(settings)
    repo.initialize_schema()
    yield repo
    # Only the random namespace created by this fixture is removed.
    for table in ('matches', 'sync_state', 'match_broadcasts', 'league_guides'):
        repo.pool.execute_with_retries(f'DROP TABLE `{repo.path}/{table}`;')
    repo.driver.scheme_client.remove_directory(repo.path)
    repo.close()


def rows():
    return normalize_schedule(json.loads((ROOT / 'data/fixtures/broadcast-matches.json').read_text(encoding='utf-8')))


def test_champions_league_result_updates_and_repeat_import_is_unchanged(store):
    one = replace(rows()[0], competition_code='CL')
    store.import_league('CL', [one], attempted_at=ATTEMPT)
    finished = replace(one, status='FINISHED', home_score=0, away_score=0, score_duration='EXTRA_TIME')
    assert store.import_league('CL', [finished], attempted_at=ATTEMPT + timedelta(minutes=1)).changed == 1
    assert store.import_league('CL', [finished], attempted_at=ATTEMPT + timedelta(minutes=2)).changed == 0
    with TestClient(create_app(store)) as api:
        response = api.get('/api/matches', params={'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg', 'league': 'CL'})
        assert response.status_code == 200
        assert response.json()['matches'][0]['score'] == {'home': 0, 'away': 0, 'duration': 'EXTRA_TIME', 'penalties': None}
        assert set(response.json()['sync']) == {'CL'}
    corrected = replace(finished, home_score=2)
    assert store.import_league('CL', [corrected], attempted_at=ATTEMPT + timedelta(minutes=3)).changed == 1
    assert store.read_schedule(START, END, ('CL',))[0][0].home_score == 2


def test_schema_adds_result_columns_to_existing_matches_without_losing_data(store):
    if isinstance(store, MemorySchedule):
        pytest.skip('YDB migration only')
    from db.ydb_store import SCORE_TYPES
    store.import_league('PL', [rows()[0]], attempted_at=ATTEMPT)
    for column in SCORE_TYPES:
        store.pool.execute_with_retries(f'ALTER TABLE `{store.path}/matches` DROP COLUMN {column};')
    store.initialize_schema()
    store.initialize_schema()
    saved = store.read_schedule(START, END, ('PL',))[0][0]
    assert saved.match_id == rows()[0].match_id and saved.finished_score is None
    finished = replace(saved, status='FINISHED', home_score=1, away_score=0)
    assert store.import_league('PL', [finished], attempted_at=ATTEMPT + timedelta(minutes=1)).changed == 1
    assert store.read_schedule(START, END, ('PL',))[0][0].home_score == 1


def test_repeat_import_counts_changes_and_keeps_links(store):
    pl = [row for row in rows() if row.competition_code == 'PL']
    first = store.import_league('PL', pl, attempted_at=ATTEMPT)
    assert (first.received, first.changed, first.state) == (2, 2, 'ok')
    store.apply_catalog(ROOT / 'data/fixtures/broadcasts.ru.json')
    again = store.import_league('PL', pl, attempted_at=ATTEMPT + timedelta(seconds=1))
    assert (again.received, again.changed) == (2, 0)
    assert again.last_success_at >= first.last_success_at
    changed = [replace(pl[0], kickoff_utc=pl[0].kickoff_utc + timedelta(days=1), status='POSTPONED'), pl[1]]
    result = store.import_league('PL', changed, attempted_at=ATTEMPT + timedelta(seconds=2))
    assert result.changed == 1
    with TestClient(create_app(store)) as client:
        old = client.get('/api/matches', params={'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}).json()
        new = client.get('/api/matches', params={'date': '2026-12-20', 'tz': 'Asia/Yekaterinburg'}).json()
        assert [row['id'] for row in old['matches']] == [12346]
        assert [row['id'] for row in new['matches']] == [12345]
        assert new['matches'][0]['broadcast']['kind'] == 'match'
        assert new['matches'][0]['status'] == 'POSTPONED'


def test_older_import_cannot_overwrite_newer_success_or_failure(store):
    pl = [row for row in rows() if row.competition_code == 'PL']
    store.import_league('PL', pl, attempted_at=ATTEMPT + timedelta(seconds=2))
    obsolete = [replace(pl[0], home_team='obsolete')]
    assert store.import_league('PL', obsolete, attempted_at=ATTEMPT).state == 'skipped'
    assert store.record_failure('PL', ATTEMPT, 'timeout').state == 'skipped'
    found, _, sync, _ = store.read_schedule(START, END, ('PL',))
    assert found[0].home_team == 'Команда А'
    assert sync['PL']['state'] == 'ok'
    success = sync['PL']['lastSuccessAt']
    store.record_failure('PL', ATTEMPT + timedelta(seconds=4), 'timeout')
    assert store.import_league('PL', obsolete, attempted_at=ATTEMPT + timedelta(seconds=3)).state == 'skipped'
    found, _, sync, _ = store.read_schedule(START, END, ('PL',))
    assert len(found) == 2
    assert sync['PL']['state'] == 'failed' and sync['PL']['lastSuccessAt'] == success


def test_failure_does_not_change_other_leagues_or_known_matches(store):
    for index, league in enumerate(('PL', 'BL1', 'SA', 'FL1', 'PD')):
        store.import_league(league, [replace(rows()[0], match_id=30000 + index, competition_code=league)], attempted_at=ATTEMPT)
    store.record_failure('SA', ATTEMPT + timedelta(seconds=1), 'HTTP 401')
    found, _, sync, _ = store.read_schedule(START, END, ('PL', 'BL1', 'SA', 'FL1', 'PD'))
    assert len(found) == 5
    assert sync['SA']['state'] == 'failed' and sync['SA']['lastSuccessAt'] is not None
    assert all(sync[league]['state'] == 'ok' for league in ('PL', 'BL1', 'FL1', 'PD'))


def test_unknown_kickoff_and_nearest_match_filter(store):
    pl = [replace(rows()[0], kickoff_utc=None)]
    bl = [replace(rows()[2], kickoff_utc=END + timedelta(days=2))]
    store.import_league('PL', pl)
    store.import_league('BL1', bl)
    found, future, _, _ = store.read_schedule(START, END, ('PL',))
    assert found == [] and future is None
    _, future, _, _ = store.read_schedule(START, END, ('BL1',))
    assert future.match_id == 12347


def test_bad_catalog_preserves_previous_snapshot(store, tmp_path):
    store.import_league('PL', [r for r in rows() if r.competition_code == 'PL'])
    store.apply_catalog(ROOT / 'data/fixtures/broadcasts.ru.json')
    path = tmp_path / 'bad.json'
    path.write_text('{', encoding='utf-8')
    with pytest.raises(CatalogError):
        store.apply_catalog(path)
    assert store.read_schedule(START, END, ('PL',))[3][12345]['kind'] == 'match'
    path.write_text('{"matches": [], "guides": []}', encoding='utf-8')
    store.apply_catalog(path)
    assert store.read_schedule(START, END, ('PL',))[3][12345] is None


def test_wrong_league_does_not_partially_write(store):
    with pytest.raises(ValueError):
        store.import_league('PL', rows())
    assert store.read_schedule(START, END, ('PL',))[0] == []


def test_schema_repeat_and_index_explain(store):
    if isinstance(store, MemorySchedule):
        pytest.skip('YDB schema and index only')
    store.initialize_schema()
    store.import_league('PL', [rows()[0]])
    store.initialize_schema()
    assert store.read_schedule(START, END, ('PL',))[0][0].match_id == 12345
    plan = store.explain_day(START, END, ('PL',))
    assert 'by_kickoff' in plan
    assert 'kickoff_utc' in plan
    import subprocess
    import sys
    env = dict(os.environ, YDB_ENDPOINT=store.settings.endpoint, YDB_DATABASE=store.settings.database,
               YDB_TABLE_PREFIX=store.settings.prefix, PYTHONIOENCODING='ascii')
    result = subprocess.run([sys.executable, '-m', 'db.manage', 'explain'], cwd=ROOT, env=env, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert 'by_kickoff' in result.stdout.decode('utf-8')


def test_app_can_open_configured_ydb_and_release_it(store):
    if isinstance(store, MemorySchedule):
        pytest.skip('YDB lifecycle only')
    store.import_league('PL', [rows()[0]])
    with TestClient(create_app(ydb_settings=store.settings)) as client:
        response = client.get('/api/matches', params={'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'})
        assert response.status_code == 200
        assert response.json()['dataMode'] == 'ydb'
        assert response.json()['matches'][0]['id'] == 12345


def test_duplicate_batch_and_cross_league_id_are_rejected(store):
    one = rows()[0]
    with pytest.raises(ValueError):
        store.import_league('PL', [one, one])
    store.import_league('PL', [one])
    with pytest.raises(ValueError):
        store.import_league('BL1', [replace(one, competition_code='BL1')])
    assert store.read_schedule(START, END, ('PL',))[0][0].competition_code == 'PL'


def test_overlapping_imports_finish_with_newest_attempt(store):
    from concurrent.futures import ThreadPoolExecutor
    one = rows()[0]
    with ThreadPoolExecutor(max_workers=2) as executor:
        old = executor.submit(store.import_league, 'PL', [replace(one, home_team='older')], attempted_at=ATTEMPT)
        new = executor.submit(store.import_league, 'PL', [replace(one, home_team='newer')], attempted_at=ATTEMPT + timedelta(seconds=1))
        old.result()
        new.result()
    assert store.read_schedule(START, END, ('PL',))[0][0].home_team == 'newer'


def test_schema_repairs_missing_objects_without_dropping_matches(store):
    if isinstance(store, MemorySchedule):
        pytest.skip('YDB DDL only')
    store.import_league('PL', [rows()[0]])
    store.pool.execute_with_retries(f'DROP TABLE `{store.path}/league_guides`;')
    store.pool.execute_with_retries(f'ALTER TABLE `{store.path}/matches` DROP INDEX by_kickoff;')
    store.initialize_schema()
    assert store.read_schedule(START, END, ('PL',))[0][0].match_id == 12345


@pytest.mark.parametrize('day,start,end', [
    ('2026-03-29', '2026-03-28T23:00:00+00:00', '2026-03-29T22:00:00+00:00'),
    ('2026-10-25', '2026-10-24T22:00:00+00:00', '2026-10-25T23:00:00+00:00'),
])
def test_api_dst_boundaries_sorting_and_unknown_kickoff(store, day, start, end):
    one = rows()[0]
    store.import_league('PL', [
        replace(one, match_id=3, kickoff_utc=datetime.fromisoformat(start)),
        replace(one, match_id=1, kickoff_utc=datetime.fromisoformat(start)),
        replace(one, match_id=2, kickoff_utc=datetime.fromisoformat(end) - timedelta(microseconds=1)),
        replace(one, match_id=4, kickoff_utc=datetime.fromisoformat(end)),
        replace(one, match_id=5, kickoff_utc=None),
    ])
    with TestClient(create_app(store)) as client:
        result = client.get('/api/matches', params={'date': day, 'tz': 'Europe/Berlin', 'league': 'PL'})
        assert result.status_code == 200 and result.headers['cache-control'] == 'no-store'
        assert [row['id'] for row in result.json()['matches']] == [1, 3, 2]


def test_api_reports_failure_before_first_success_with_other_leagues_pending(store):
    store.record_failure('PL', ATTEMPT, 'HTTP 401')
    store.import_league('BL1', [rows()[2]])
    with TestClient(create_app(store)) as client:
        data = client.get('/api/matches', params={'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}).json()
        assert data['sync']['PL'] == {'lastSuccessAt': None, 'state': 'failed'}
        assert data['sync']['BL1']['state'] == 'ok'
        assert data['sync']['PD'] == {'lastSuccessAt': None, 'state': 'pending'}
        assert set(data['sync']) == {'PL', 'BL1', 'SA', 'FL1', 'PD', 'CL'}


def test_api_can_query_skipped_local_date_as_empty_interval(store):
    store.import_league('PL', [replace(rows()[0], kickoff_utc=datetime(2011, 12, 30, 10, tzinfo=timezone.utc))])
    with TestClient(create_app(store)) as client:
        response = client.get('/api/matches', params={'date': '2011-12-30', 'tz': 'Pacific/Apia'})
        assert response.status_code == 200
        assert response.json()['matches'] == []
        assert response.json()['nextMatchDate'] == '2011-12-31'
