import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import requests

from db.repository import StorageUnavailable
from db.ydb_store import YdbSchedule, YdbSettings
from db.routing import RoutingState
from functions.router import route_request


@pytest.fixture
def counter():
    if os.getenv('MATCHDAY_TEST_YDB') != '1':
        pytest.skip('Set MATCHDAY_TEST_YDB=1 for routing transaction tests')
    repo = YdbSchedule(YdbSettings('grpc://localhost:2136', '/local', 'route_' + uuid.uuid4().hex))
    repo.driver.wait(timeout=10, fail_fast=True)
    repo.driver.scheme_client.make_directory(repo.path)
    state = RoutingState(repo)
    state.initialize()
    yield state
    repo.pool.execute_with_retries(f'DROP TABLE `{repo.path}/routing_state`;')
    repo.driver.scheme_client.remove_directory(repo.path)
    repo.close()


def test_sequence_survives_initialization_and_new_repository(counter):
    assert counter.take() == 'A'
    counter.initialize()
    second = YdbSchedule(counter.repository.settings)
    try:
        assert RoutingState(second).take() == 'B'
        assert counter.take() == 'A'
    finally:
        second.close()


def test_conflicting_transactions_do_not_lose_turns(counter):
    with ThreadPoolExecutor(max_workers=4) as pool:
        turns = list(pool.map(lambda _: counter.take(), range(12)))
    assert turns.count('A') == turns.count('B') == 6
    assert counter.take() == 'A'


def event(**params):
    return {'httpMethod': 'GET', 'path': '/api/matches', 'queryStringParameters': {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg', **params}}


class Counter:
    def __init__(self):
        self.turns = iter(('A', 'B', 'A'))
        self.count = 0

    def take(self):
        self.count += 1
        return next(self.turns)


def test_router_preserves_status_body_and_no_store_without_forwarding_browser_auth():
    calls = []

    def send(url, **kwargs):
        calls.append((url, kwargs))
        response = requests.Response()
        response.status_code = 422 if len(calls) == 1 else 200
        response._content = b'{"detail":"test"}'
        response.headers = {'Content-Type': 'application/json', 'Set-Cookie': 'not-forwarded'}
        return response

    state = Counter()
    context = SimpleNamespace(token={'access_token': 'test-iam'})
    urls = {'A': 'https://a.containers.yandexcloud.net/', 'B': 'https://b.containers.yandexcloud.net/'}
    for code in (422, 200):
        result = route_request({**event(league='PL'), 'headers': {'Authorization': 'browser-secret'}}, context, state, urls, send=send)
        assert result['statusCode'] == code
        assert result['body'] == '{"detail":"test"}'
        assert result['headers'] == {'Content-Type': 'application/json', 'Cache-Control': 'no-store'}
    assert [call[0] for call in calls] == ['https://a.containers.yandexcloud.net/api/matches', 'https://b.containers.yandexcloud.net/api/matches']
    assert calls[0][1]['headers'] == {'Authorization': 'Bearer test-iam'}
    assert calls[0][1]['params'] == {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg', 'league': 'PL'}
    assert calls[0][1]['allow_redirects'] is False


@pytest.mark.parametrize('bad', [{'date': 'bad'}, {'date': '2026-02-30'}, {'tz': 'Nowhere/Test'}, {'league': 'XX'}])
def test_invalid_input_never_spends_a_routing_turn(bad):
    state = Counter()
    result = route_request(event(**bad), SimpleNamespace(token={}), state, {})
    assert result['statusCode'] == 422
    assert state.count == 0


def test_transport_and_counter_failure_are_safe_and_not_retried_on_another_replica():
    state = Counter()

    def fail(*args, **kwargs):
        raise requests.ConnectionError('do not disclose internals or tokens')

    context = SimpleNamespace(token={'access_token': 'test-iam'})
    result = route_request(event(), context, state, {'A': 'https://a.containers.yandexcloud.net/'}, send=fail)
    assert result['statusCode'] == 503
    assert state.count == 1
    assert 'test-iam' not in result['body'] and 'internals' not in result['body']
    state.take = lambda: (_ for _ in ()).throw(StorageUnavailable('private endpoint'))
    assert route_request(event(), context, state, {})['statusCode'] == 503
