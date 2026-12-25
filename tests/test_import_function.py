import json
from types import SimpleNamespace

from db.repository import ImportResult
from functions import import_schedule


def test_import_reports_duration_and_memory_without_exposing_provider_token(monkeypatch, capsys):
    closed = []
    monkeypatch.setenv('FOOTBALL_DATA_TOKEN', 'private-provider-token')
    monkeypatch.setattr(import_schedule, 'YdbSchedule', lambda *args: SimpleNamespace(close=lambda: closed.append(True)))
    monkeypatch.setattr(import_schedule, 'run_sync', lambda *args: {'PL': ImportResult(0, 0, None, 'failed', 'timeout')})
    result = import_schedule.handler({}, SimpleNamespace(memory_limit_in_mb=512))
    assert result['statusCode'] == 207
    assert float(result['headers']['X-MatchDay-Import-Duration-Seconds']) >= 0
    assert result['headers']['X-MatchDay-Import-Memory-Mb'] == '512'
    output = capsys.readouterr().out
    assert 'private-provider-token' not in output
    metrics = [json.loads(line) for line in output.splitlines() if 'import_complete' in line][0]
    assert metrics['memoryLimitMb'] == 512
    assert metrics['durationSeconds'] >= 0
    assert closed == [True]


def test_private_import_can_report_server_ru_without_changing_summary_contract(monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def measure():
        yield SimpleNamespace(records=[{'method': 'ExecuteQuery', 'ru': '2', 'status': 'OK'}])

    monkeypatch.setenv('FOOTBALL_DATA_TOKEN', 'private-provider-token')
    monkeypatch.setattr(import_schedule, 'measure_cost', measure, raising=False)
    monkeypatch.setattr(import_schedule, 'YdbSchedule', lambda *args: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(import_schedule, 'run_sync', lambda *args: {'PL': ImportResult(1, 0, None, 'ok')})
    result = import_schedule.handler({'measureRU': True}, SimpleNamespace(memory_limit_in_mb=512))
    assert result['headers']['X-MatchDay-YDB-Reported-RU'] == '2'
    assert result['headers']['X-MatchDay-YDB-Cost-Coverage'] == 'complete'
    assert isinstance(json.loads(result['body']), list)
