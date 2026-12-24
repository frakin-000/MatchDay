import sys
from types import SimpleNamespace

import pytest

from scripts import check_timer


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
