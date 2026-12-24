import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from data.main import LEAGUES, normalize_matches
from db.memory import MemorySchedule
from db.repository import StorageUnavailable

ROOT = Path(__file__).parents[1]


def match():
    payload = json.loads((ROOT / 'data/fixtures/matches.json').read_text(encoding='utf-8'))
    return normalize_matches(payload, 'PL')[0]


class OfflineStorage:
    def read_schedule(self, *args):
        raise StorageUnavailable('internal details must not reach clients')


@pytest.mark.parametrize('params,status', [
    ({'date': '2026-12-19', 'tz': 'UTC'}, 503),
    ({'date': '2026-12-19', 'tz': 'UTC', 'league': 'XX'}, 422),
    ({'date': '2026-12-19'}, 422),
    ({'tz': 'UTC'}, 422),
    ({'date': '20261219', 'tz': 'UTC'}, 422),
    ({'date': '2026-12-19', 'tz': ''}, 422),
    ({'date': '2026-12-19', 'tz': 'Europe//Berlin'}, 422),
    ({'date': '2026-12-19', 'tz': 'UTC', 'league': ''}, 422),
])
def test_errors_are_short_json_and_never_cached(params, status):
    with TestClient(create_app(OfflineStorage())) as client:
        response = client.get('/api/matches', params=params)
    assert response.status_code == status
    assert response.headers['cache-control'] == 'no-store'
    assert isinstance(response.json()['detail'], str)
    assert len(response.json()['detail']) < 200
    assert 'internal' not in response.text


def test_replica_identity_is_fixed_at_creation_and_can_differ_between_apps(monkeypatch):
    store = MemorySchedule()
    store.import_league('PL', [match()])
    monkeypatch.setenv('BACKEND_VERSION', 'build-123')
    monkeypatch.setenv('REPLICA_ID', 'A')
    replica_a = create_app(store)
    monkeypatch.setenv('REPLICA_ID', 'B')
    replica_b = create_app(store)
    monkeypatch.setenv('BACKEND_VERSION', 'changed-after-start')
    monkeypatch.setenv('REPLICA_ID', 'C')
    with TestClient(replica_a) as a, TestClient(replica_b) as b:
        params = {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}
        data_a, data_b = a.get('/api/matches', params=params).json(), b.get('/api/matches', params=params).json()
    assert data_a['backendVersion'] == data_b['backendVersion'] == 'build-123'
    assert data_a['replicaId'] == 'A' and data_b['replicaId'] == 'B'
    assert data_a['matches'] == data_b['matches']


def test_openapi_documents_payload_and_error_models():
    with TestClient(create_app()) as client:
        schema = client.get('/openapi.json').json()
    responses = schema['paths']['/api/matches']['get']['responses']
    for status in ('200', '422', '503'):
        assert '$ref' in responses[status]['content']['application/json']['schema']
    name = responses['200']['content']['application/json']['schema']['$ref'].split('/')[-1]
    assert {'date', 'tz', 'matches', 'nextMatchDate', 'sync', 'backendVersion', 'replicaId'} <= set(schema['components']['schemas'][name]['required'])
    league = next(parameter for parameter in schema['paths']['/api/matches']['get']['parameters'] if parameter['name'] == 'league')
    assert set(league['schema']['anyOf'][0]['enum']) == set(LEAGUES)


def test_invalid_sync_state_cannot_be_published_as_a_success_response():
    class InvalidStorage:
        def read_schedule(self, *args):
            return [], None, {'PL': {'lastSuccessAt': None, 'state': 'garbled'}}, {}
    with TestClient(create_app(InvalidStorage()), raise_server_exceptions=False) as client:
        response = client.get('/api/matches', params={'date': '2026-12-19', 'tz': 'UTC'})
        assert response.status_code == 500
        assert response.headers['cache-control'] == 'no-store'
        assert isinstance(response.json()['detail'], str)
        assert 'garbled' not in response.text


def test_empty_day_future_date_uses_selected_league_and_local_zone():
    store = MemorySchedule()
    one = match()
    store.import_league('PL', [replace(one, kickoff_utc=datetime(2026, 12, 21, 21, 30, tzinfo=timezone.utc))])
    store.import_league('BL1', [replace(one, match_id=12346, competition_code='BL1', kickoff_utc=datetime(2026, 12, 19, 20, tzinfo=timezone.utc))])
    with TestClient(create_app(store)) as client:
        params = {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg', 'league': 'PL'}
        data = client.get('/api/matches', params=params).json()
        assert data['matches'] == []
        assert data['nextMatchDate'] == '2026-12-22'
        assert set(data['sync']) == {'PL'}
        params['date'] = '2027-01-01'
        assert client.get('/api/matches', params=params).json()['nextMatchDate'] is None


@pytest.mark.parametrize('day,start,end,hours', [
    ('2026-03-29', '2026-03-28T23:00:00+00:00', '2026-03-29T22:00:00+00:00', 23),
    ('2026-10-25', '2026-10-24T22:00:00+00:00', '2026-10-25T23:00:00+00:00', 25),
])
def test_dst_days_use_exact_utc_bounds_and_stable_id_order(day, start, end, hours):
    store = MemorySchedule()
    one = match()
    store.import_league('PL', [
        replace(one, match_id=3, kickoff_utc=datetime.fromisoformat(start)),
        replace(one, match_id=1, kickoff_utc=datetime.fromisoformat(start)),
        replace(one, match_id=2, kickoff_utc=datetime.fromisoformat(end) - timedelta(microseconds=1)),
        replace(one, match_id=4, kickoff_utc=datetime.fromisoformat(end)),
    ])
    with TestClient(create_app(store)) as client:
        response = client.get('/api/matches', params={'date': day, 'tz': 'Europe/Berlin'})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert [row['id'] for row in response.json()['matches']] == [1, 3, 2]
    assert (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() == hours * 3600


def test_skipped_local_calendar_day_is_a_valid_empty_day():
    store = MemorySchedule()
    store.import_league('PL', [replace(match(), kickoff_utc=datetime(2011, 12, 30, 10, tzinfo=timezone.utc))])
    with TestClient(create_app(store)) as client:
        response = client.get('/api/matches', params={'date': '2011-12-30', 'tz': 'Pacific/Apia'})
    assert response.status_code == 200
    assert response.json()['matches'] == []
    assert response.json()['nextMatchDate'] == '2011-12-31'
