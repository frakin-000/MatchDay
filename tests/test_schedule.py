import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from data.main import normalize_matches
from db.memory import MemorySchedule
from backend.main import create_app

FIXTURE = Path(__file__).parents[1] / "data/fixtures/matches.json"


def store_with_match():
    store = MemorySchedule()
    store.import_league("PL", normalize_matches(json.loads(FIXTURE.read_text(encoding="utf-8")), "PL"))
    return store


def test_vertical_example_updates_one_match_and_moves_local_day():
    store = store_with_match()
    with TestClient(create_app(store)) as client:
        params = {"date": "2026-12-19", "tz": "Asia/Yekaterinburg", "league": "PL"}
        response = client.get("/api/matches", params=params)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        match = response.json()["matches"][0]
        assert match == {"id": 12345, "league": "PL", "home": "Команда А", "away": "Команда Б", "kickoffUtc": "2026-12-18T21:30:00Z", "status": "TIMED", "score": None, "broadcast": None}
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        payload["matches"][0]["utcDate"] = "2026-12-19T22:30:00Z"
        for _ in range(2):
            store.import_league("PL", normalize_matches(payload, "PL"))
        old_day = client.get("/api/matches", params=params).json()
        assert old_day["matches"] == []
        assert old_day["nextMatchDate"] == "2026-12-20"
        params["date"] = "2026-12-20"
        matches = client.get("/api/matches", params=params).json()["matches"]
        assert len(matches) == 1
        assert matches[0]["id"] == 12345
        assert matches[0]["kickoffUtc"] == "2026-12-19T22:30:00Z"


@pytest.mark.parametrize("params", [
    {"date": "2026-02-30", "tz": "UTC"},
    {"date": "2026-12-19", "tz": "Mars/City"},
    {"date": "2026-12-19", "tz": "UTC", "league": "XX"},
])
def test_invalid_filters(params):
    with TestClient(create_app(store_with_match())) as client:
        assert client.get("/api/matches", params=params).status_code == 422


def test_all_leagues_report_pending_until_imported():
    with TestClient(create_app(store_with_match())) as client:
        data = client.get("/api/matches", params={"date": "2026-12-19", "tz": "Asia/Yekaterinburg"}).json()
        assert set(data["sync"]) == {"PL", "PD", "SA", "BL1", "FL1", "CL"}
        assert data["sync"]["PL"]["state"] == "ok"
        assert data["sync"]["PD"] == {"lastSuccessAt": None, "state": "pending"}


@pytest.mark.parametrize("day,expected_hours", [("2026-03-29", 23), ("2026-10-25", 25)])
def test_day_range_handles_dst(day, expected_hours):
    from backend.main import utc_day_range
    start, end = utc_day_range(day, "Europe/Berlin")
    assert (end - start).total_seconds() == expected_hours * 3600


def test_half_open_day_excludes_next_midnight():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["matches"][0]["utcDate"] = "2026-12-18T19:00:00Z"
    import copy
    end = copy.deepcopy(payload["matches"][0])
    end.update(id=12346, utcDate="2026-12-19T19:00:00Z")
    payload["matches"].append(end)
    store = MemorySchedule()
    store.import_league("PL", normalize_matches(payload, "PL"))
    with TestClient(create_app(store)) as client:
        data = client.get("/api/matches", params={"date": "2026-12-19", "tz": "Asia/Yekaterinburg"}).json()
        assert [m["id"] for m in data["matches"]] == [12345]


def test_without_demo_returns_unavailable_instead_of_fake_data():
    with TestClient(create_app()) as client:
        assert client.get("/api/matches", params={"date": "2026-12-19", "tz": "UTC"}).status_code == 503
        assert client.get("/").status_code == 200
        assert client.get("/static/app.js").status_code == 200


def test_unknown_kickoff_is_not_shown_in_calendar():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["matches"][0]["utcDate"] = None
    store = MemorySchedule()
    store.import_league("PL", normalize_matches(payload, "PL"))
    with TestClient(create_app(store)) as client:
        data = client.get("/api/matches", params={"date": "2026-12-19", "tz": "UTC"}).json()
        assert data["matches"] == []
        assert data["nextMatchDate"] is None


def test_unavailable_repository_returns_503_without_internal_details():
    from db.repository import StorageUnavailable
    class UnavailableRepository:
        def read_schedule(self, *args):
            raise StorageUnavailable('private endpoint and internal details')
    with TestClient(create_app(UnavailableRepository())) as client:
        response = client.get('/api/matches', params={'date': '2026-12-19', 'tz': 'UTC'})
        assert response.status_code == 503
        assert 'private' not in response.text


@pytest.mark.parametrize('day,tz', [('1960-01-01', 'UTC'), ('1970-01-01', 'Asia/Yekaterinburg'), ('2106-01-01', 'UTC'), ('2105-12-31', 'UTC')])
def test_unsupported_utc_boundaries_are_rejected_before_storage(day, tz):
    class MustNotBeQueried:
        def read_schedule(self, *args):
            raise AssertionError('unsupported timestamps reached storage')
    with TestClient(create_app(MustNotBeQueried())) as client:
        assert client.get('/api/matches', params={'date': day, 'tz': tz}).status_code == 422


@pytest.mark.parametrize('day,tz', [('1970-01-01', 'UTC'), ('1970-01-02', 'Asia/Yekaterinburg'), ('2105-12-30', 'UTC')])
def test_supported_boundary_days_remain_queryable(day, tz):
    with TestClient(create_app(MemorySchedule())) as client:
        assert client.get('/api/matches', params={'date': day, 'tz': tz}).status_code == 200
