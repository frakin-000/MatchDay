from collections import Counter
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from backend.main import create_app
from db.memory import MemorySchedule
from data.main import LEAGUES
from scripts.acceptance_data import seed


def test_acceptance_dataset_covers_all_leagues_and_boundary_and_link_states():
    store = MemorySchedule()
    matches = seed(store)
    assert Counter(row.competition_code for row in matches) == dict.fromkeys(LEAGUES, 2)
    with TestClient(create_app(store, backend_version='acceptance', replica_id='A')) as api:
        body = api.get('/api/matches', params={'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}).json()
        ids = [row['id'] for row in body['matches']]
        assert 12347 in ids and 12348 not in ids
        assert len(body['matches']) == len(matches) - 1
        links = {row['id']: row['broadcast'] for row in body['matches']}
        assert links[12345]['kind'] == 'match'
        assert links[12346]['kind'] == 'guide'
        assert links[12347] is None
        assert all(row['state'] == 'ok' for row in body['sync'].values())
        assert next(row for row in matches if row.match_id == 12345).kickoff_utc == datetime(2026, 12, 18, 21, 30, tzinfo=timezone.utc)
