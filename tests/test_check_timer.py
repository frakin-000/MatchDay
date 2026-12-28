import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scripts import check_timer


def test_failed_timer_check_restores_the_original_schedule_instead_of_six_hours(monkeypatch):
    start = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    instants = iter([start, start + timedelta(minutes=7)])
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(instants)
    updates, closed = [], []
    cloud = SimpleNamespace(prefix='matchday', discover=lambda: None, operator_environment=lambda: {})
    def cli(*args):
        if args == ('serverless', 'trigger', 'list'):
            return [{'id': 'timer-id', 'name': 'matchday-import-timer',
                     'rule': {'timer': {'cron_expression': '*/5 * * * ? *'}}}]
        updates.append(args)
    cloud.yc = cli
    repository = SimpleNamespace(driver=SimpleNamespace(wait=lambda **kwargs: None), close=lambda: closed.append(True))
    monkeypatch.setattr(check_timer, 'Cloud', lambda path: cloud)
    monkeypatch.setattr(check_timer, 'YdbSchedule', lambda settings: repository)
    monkeypatch.setattr(check_timer, 'datetime', Clock)
    monkeypatch.setattr(sys, 'argv', ['check_timer', '--config', 'unused'])
    with pytest.raises(RuntimeError, match='No all-league timer attempt'):
        check_timer.main()
    assert updates[-1][-1] == '*/5 * * * ? *'
    assert len(updates) == 2 and closed == [True]


@pytest.mark.parametrize('cached', [{}, {'ydbEndpoint': 'grpcs://stale.example:2135', 'ydbDatabase': '/stale/db'}])
def test_timer_discovers_current_resources_before_opening_ydb(monkeypatch, cached):
    calls = []
    cloud = SimpleNamespace(state=dict(cached), prefix='matchday')

    def discover():
        calls.append('discover')
        cloud.state.update(ydbEndpoint='grpcs://current.example:2135', ydbDatabase='/current/db')

    def cli(*args):
        assert args == ('serverless', 'trigger', 'list')
        return [{'id': 'timer-id', 'name': 'matchday-import-timer'}]

    def environment():
        return {'YDB_ENDPOINT': cloud.state['ydbEndpoint'], 'YDB_DATABASE': cloud.state['ydbDatabase']}

    def repository(settings):
        assert calls == ['discover']
        assert settings.endpoint == 'grpcs://current.example:2135'
        assert settings.database == '/current/db'
        raise RuntimeError('stop before changing timer')

    cloud.discover = discover
    cloud.yc = cli
    cloud.operator_environment = environment
    monkeypatch.setenv('YDB_ENDPOINT', 'grpc://localhost:2136')
    monkeypatch.setenv('YDB_DATABASE', '/local')
    monkeypatch.setattr(check_timer, 'Cloud', lambda path: cloud)
    monkeypatch.setattr(check_timer, 'YdbSchedule', repository)
    monkeypatch.setattr(sys, 'argv', ['check_timer', '--config', 'unused'])
    with pytest.raises(RuntimeError, match='stop before changing timer'):
        check_timer.main()
