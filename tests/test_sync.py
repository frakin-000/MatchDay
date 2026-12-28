import json
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import requests

from data.main import LEAGUES, normalize_matches
from data.sync import SyncSettings, run_sync
from db.memory import MemorySchedule

PAYLOAD = json.loads((Path(__file__).parents[1] / 'data/fixtures/matches.json').read_text(encoding='utf-8'))


def test_recent_result_update_keeps_the_rest_of_the_season():
    store = MemorySchedule()
    one = rows('PL')[0]
    future = replace(one, match_id=999, kickoff_utc=datetime(2027, 2, 1, tzinfo=timezone.utc))
    store.import_league('PL', [one, future], attempted_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    calls = []
    def fetch(league, **kwargs):
        calls.append(league)
        assert kwargs['date_from'] == date(2026, 12, 18)
        assert kwargs['date_to'] == date(2026, 12, 21)
        return [replace(one, status='FINISHED', home_score=0, away_score=1)] if league == 'PL' else []
    settings = SyncSettings(token='test', date_from=date(2026, 12, 18), date_to=date(2026, 12, 21))
    result = run_sync(store, settings, fetcher=fetch)
    assert calls == list(LEAGUES) and result['PL'].changed == 1
    saved = store.read_schedule(datetime(2026, 12, 18, tzinfo=timezone.utc), datetime(2026, 12, 20, tzinfo=timezone.utc), ('PL',))[0]
    assert saved[0].finished_score['away'] == 1
    assert store.read_schedule(datetime(2027, 2, 1, tzinfo=timezone.utc), datetime(2027, 2, 2, tzinfo=timezone.utc), ('PL',))[0] == [future]


@pytest.mark.parametrize('start,end', [(date(2026, 1, 1), None), (None, date(2026, 1, 1)),
                                       (date(2026, 1, 1), date(2026, 1, 1)), (date(2026, 1, 2), date(2026, 1, 1))])
def test_invalid_partial_refresh_windows_are_rejected(start, end):
    with pytest.raises(ValueError):
        SyncSettings(token='test', date_from=start, date_to=end)


def rows(league):
    import copy
    payload = copy.deepcopy(PAYLOAD)
    payload['matches'][0]['competition']['code'] = league
    payload['matches'][0]['id'] = 10000 + LEAGUES.index(league)
    return normalize_matches(payload, league)


def http_error(status, retry_after=None):
    response = requests.Response()
    response.status_code = status
    if retry_after is not None:
        response.headers['Retry-After'] = retry_after
    return requests.HTTPError('secret token must not escape', response=response)


class Clock:
    def __init__(self):
        self.elapsed = 0
        self.sleeps = []

    def now(self):
        return self.elapsed

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.elapsed += delay


def test_six_leagues_with_retries_stay_within_ten_calls_per_minute():
    clock, calls = Clock(), []
    def fetch(league, **kwargs):
        calls.append(clock.now())
        raise http_error(503)
    result = run_sync(MemorySchedule(), SyncSettings(token='test'), fetcher=fetch, monotonic=clock.now, sleep=clock.sleep)
    assert len(calls) == 2 * len(LEAGUES)
    assert all(sum(0 <= now - when < 60 for when in calls) <= 10 for now in calls)
    assert all(row.state == 'failed' for row in result.values())
    assert clock.elapsed < 180


def test_normal_import_fetches_each_competition_once_without_score_requests():
    clock, calls = Clock(), []
    def fetch(league, **kwargs):
        calls.append(league)
        return rows(league)
    result = run_sync(MemorySchedule(), SyncSettings(token='test'), fetcher=fetch, monotonic=clock.now, sleep=clock.sleep)
    assert calls == list(LEAGUES) and 'CL' in calls
    assert clock.sleeps == []
    assert all(row.state == 'ok' for row in result.values())


def test_rate_limit_wait_never_exceeds_remaining_execution_budget():
    clock, calls = Clock(), []
    def fetch(league, **kwargs):
        calls.append(clock.now())
        raise http_error(503)
    result = run_sync(MemorySchedule(), SyncSettings(token='test', max_runtime=30), fetcher=fetch, monotonic=clock.now, sleep=clock.sleep)
    assert len(calls) == 10
    assert clock.elapsed < 30
    assert result['CL'].error == 'execution_budget_exhausted'


@pytest.mark.parametrize('error', [requests.Timeout('secret'), http_error(503), http_error(429, '2')])
def test_transient_error_retries_once_then_imports(error):
    clock, store, calls = Clock(), MemorySchedule(), []
    def fetch(league, **kwargs):
        calls.append(kwargs['timeout'])
        if len(calls) == 1:
            raise error
        return rows(league)
    result = run_sync(store, SyncSettings(token='test'), ('PL',), fetcher=fetch, monotonic=clock.now, sleep=clock.sleep)
    assert result['PL'].state == 'ok' and result['PL'].changed == 1
    assert len(calls) == 2
    assert clock.sleeps == ([2] if getattr(error, 'response', None) is not None and error.response.status_code == 429 else [1])


@pytest.mark.parametrize('error', [http_error(401), http_error(403), ValueError('bad payload with secret')])
def test_permanent_failure_keeps_success_and_continues_other_leagues(error):
    store = MemorySchedule()
    for league in LEAGUES:
        store.import_league(league, rows(league), attempted_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    before = store.read_schedule(datetime(2026, 12, 18, tzinfo=timezone.utc), datetime(2026, 12, 20, tzinfo=timezone.utc), LEAGUES)[2]['SA']['lastSuccessAt']
    calls = []
    def fetch(league, **kwargs):
        calls.append(league)
        if league == 'SA':
            raise error
        return rows(league)
    result = run_sync(store, SyncSettings(token='test'), fetcher=fetch)
    assert calls == list(LEAGUES)
    assert result['SA'].state == 'failed' and result['SA'].last_success_at is not None
    assert 'secret' not in result['SA'].error
    assert all(result[league].state == 'ok' for league in LEAGUES if league != 'SA')
    start, end = datetime(2026, 12, 18, tzinfo=timezone.utc), datetime(2026, 12, 20, tzinfo=timezone.utc)
    found, _, sync, _ = store.read_schedule(start, end, LEAGUES)
    assert len(found) == len(LEAGUES)
    assert sync['SA']['lastSuccessAt'] == before


def test_retry_after_exceeding_remaining_budget_does_not_sleep():
    clock, calls = Clock(), []
    def fetch(league, **kwargs):
        calls.append(league)
        if league == 'PL':
            raise http_error(429, '120')
        return rows(league)
    result = run_sync(MemorySchedule(), SyncSettings(token='test', max_runtime=10), fetcher=fetch, monotonic=clock.now, sleep=clock.sleep)
    assert calls == list(LEAGUES) and clock.sleeps == []
    assert result['PL'].state == 'failed'
    assert result['PD'].state == 'ok'


def test_persistent_server_error_is_not_retried_forever():
    calls = []
    def fetch(league, **kwargs):
        calls.append(league)
        raise http_error(500)
    clock = Clock()
    result = run_sync(MemorySchedule(), SyncSettings(token='test'), ('PL',), fetcher=fetch, monotonic=clock.now, sleep=clock.sleep)
    assert calls == ['PL', 'PL']
    assert result['PL'].state == 'failed'


def test_whole_run_budget_prevents_new_network_calls():
    clock, calls = Clock(), []
    def fetch(league, **kwargs):
        calls.append(kwargs['timeout'])
        clock.elapsed += 11
        return rows(league)
    result = run_sync(MemorySchedule(), SyncSettings(token='test', max_runtime=10), fetcher=fetch, monotonic=clock.now, sleep=clock.sleep)
    assert calls == [10]
    assert all(result[league].state == 'failed' for league in LEAGUES if league != 'PL')


def test_storage_failure_is_reported_even_when_rejected_data_cannot_be_recorded():
    from db.repository import StorageUnavailable
    class BrokenStorage:
        def import_league(self, *args, **kwargs):
            raise ValueError('conflicting identifier')
        def record_failure(self, *args):
            raise StorageUnavailable('database offline')
    result = run_sync(BrokenStorage(), SyncSettings(token='test'), ('PL',), fetcher=lambda league, **kwargs: rows(league))
    assert result['PL'].state == 'failed'
    assert result['PL'].error == 'storage_unavailable'
