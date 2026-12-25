import json
import os
import uuid
import time
from contextlib import contextmanager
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

    def take(self, **kwargs):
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
    state.take = lambda **kwargs: (_ for _ in ()).throw(StorageUnavailable('private endpoint'))
    assert route_request(event(), context, state, {})['statusCode'] == 503


def test_router_shares_remaining_budget_between_counter_and_http():
    now = [100.0]
    seen = []

    class SlowCounter:
        def take(self, **kwargs):
            now[0] += 8
            return 'A'

    def send(url, **kwargs):
        seen.append(kwargs['timeout'])
        response = requests.Response()
        response.status_code = 200
        response._content = b'{}'
        return response

    context = SimpleNamespace(token={'access_token': 'test-iam'}, get_remaining_time_in_millis=lambda: 12000)
    result = route_request(event(), context, SlowCounter(), {'A': 'https://a.example'}, send=send, clock=lambda: now[0])
    assert result['statusCode'] == 200
    assert seen[0].total == pytest.approx(2)


def test_exhausted_router_budget_does_not_invoke_a_replica():
    now = [0.0]

    class SlowCounter:
        def take(self, **kwargs):
            now[0] += 11
            return 'A'

    def send(*args, **kwargs):
        pytest.fail('A replica must not be invoked after the deadline')

    context = SimpleNamespace(token={'access_token': 'test-iam'}, get_remaining_time_in_millis=lambda: 12000)
    result = route_request(event(), context, SlowCounter(), {'A': 'https://a.example'}, send=send, clock=lambda: now[0])
    assert result['statusCode'] == 503
    assert result['headers']['Cache-Control'] == 'no-store'


def test_routing_conflict_retries_stop_at_the_shared_deadline():
    import ydb
    from db.deadline import Deadline
    now = [0.0]
    attempts = []

    @contextmanager
    def checkout(timeout):
        attempts.append(timeout)
        now[0] += min(timeout, 0.4)
        raise ydb.Aborted('conflict')
        yield

    repo = SimpleNamespace(driver=SimpleNamespace(wait=lambda **kwargs: None), pool=SimpleNamespace(checkout=checkout))
    with pytest.raises(StorageUnavailable):
        RoutingState(repo).take(deadline=Deadline(1, clock=lambda: now[0]), sleep=lambda delay: now.__setitem__(0, now[0] + delay))
    assert len(attempts) <= 3
    assert now[0] <= 1


def test_exhausted_real_ydb_pool_returns_before_the_request_deadline(counter):
    from db.deadline import Deadline
    repo = counter.repository
    sessions = [repo.pool.acquire(timeout=3) for _ in range(5)]
    started = time.monotonic()
    try:
        with pytest.raises(StorageUnavailable):
            counter.take(deadline=Deadline(0.1))
        assert time.monotonic() - started < 1
    finally:
        for session in sessions:
            repo.pool.release(session)


def test_slow_http_replica_returns_control_before_platform_timeout():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class SlowHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(0.5)
            try:
                self.send_response(200)
                self.end_headers()
            except OSError:
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), SlowHandler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        context = SimpleNamespace(token={'access_token': 'local-test-iam'}, get_remaining_time_in_millis=lambda: 2200)
        started = time.monotonic()
        result = route_request(event(), context, Counter(), {'A': f'http://127.0.0.1:{server.server_port}'})
        assert result['statusCode'] == 503
        assert time.monotonic() - started < 1
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=1)


def test_session_expiring_after_checkout_is_replaced_without_losing_a_turn(counter, monkeypatch):
    checkout = counter.repository.pool.checkout
    expired = []

    @contextmanager
    def expiry_race(timeout):
        with checkout(timeout) as session:
            if not expired:
                # The attach stream can invalidate a previously active session after checkout.
                session._close_session(invalidate=True, reason='test-expiry')
                expired.append(True)
            yield session

    monkeypatch.setattr(counter.repository.pool, 'checkout', expiry_race)
    assert counter.take() == 'A'
    assert counter.take() == 'B'


def test_router_failure_records_stage_without_credentials_or_exception_text(capsys):
    state = Counter()
    state.take = lambda **kwargs: (_ for _ in ()).throw(StorageUnavailable('private-token-and-endpoint'))
    context = SimpleNamespace(token={'access_token': 'private-iam-token'}, request_id='request-test')
    assert route_request(event(), context, state, {})['statusCode'] == 503
    output = capsys.readouterr().out
    assert 'private-token' not in output and 'private-iam' not in output
    record = json.loads(output)
    assert record['stage'] == 'routing' and record['requestId'] == 'request-test'
