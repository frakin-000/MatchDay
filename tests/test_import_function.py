import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from db.repository import ImportResult
from functions import import_schedule
from data.sync import SyncSettings


@pytest.mark.parametrize('stamp,full', [
    ('2026-12-28T00:00:14Z', True), ('2026-12-28T06:00:01Z', True),
    ('2026-12-28T12:00:59Z', True), ('2026-12-28T18:00:00Z', True),
    ('2026-12-28T12:05:00Z', False), ('2026-12-28T17:55:00Z', False),
    ('2026-12-28T07:00:00Z', False), ('2026-12-29T00:05:00+05:00', False),
])
def test_one_timer_refreshes_recent_games_and_replaces_four_runs_with_full_import(stamp, full):
    event = {'messages': [{'event_metadata': {'event_type': import_schedule.TIMER_EVENT_TYPE, 'created_at': stamp}}]}
    now = datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)
    settings = import_schedule.select_import_settings(SyncSettings(token='test'), event, now=now)
    if full:
        assert settings.date_from is settings.date_to is None
    else:
        assert settings.date_from.isoformat() == '2026-12-30'
        assert settings.date_to.isoformat() == '2027-01-02'


def test_manual_import_remains_full_and_recent_mode_can_be_checked_explicitly():
    config = SyncSettings(token='test')
    assert import_schedule.select_import_settings(config, {}) is config
    recent = import_schedule.select_import_settings(config, {'mode': 'recent'}, now=datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert recent.date_from.isoformat() == '2026-12-31'
    assert recent.date_to.isoformat() == '2027-01-03'


def test_recent_timer_mode_reaches_sync_and_is_reported_without_secrets(monkeypatch, capsys):
    seen = []
    monkeypatch.setenv('FOOTBALL_DATA_TOKEN', 'private-provider-token')
    monkeypatch.setattr(import_schedule, 'YdbSchedule', lambda *args: SimpleNamespace(close=lambda: None))
    def sync(repository, config):
        seen.append(config)
        return {'PL': ImportResult(0, 0, None, 'ok')}
    monkeypatch.setattr(import_schedule, 'run_sync', sync)
    result = import_schedule.handler({'mode': 'recent'}, SimpleNamespace(memory_limit_in_mb=512))
    assert seen[0].date_from is not None
    assert result['headers']['X-MatchDay-Import-Mode'] == 'recent'
    assert 'private-provider-token' not in capsys.readouterr().out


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
