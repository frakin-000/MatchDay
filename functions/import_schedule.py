"""Private timer entry point; provider key is injected from Lockbox."""

import json
import os
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from data.sync import SyncSettings, print_summary, run_sync, summary
from db.ydb_store import YdbSchedule, YdbSettings
from db.cost import measure_cost, reported_total

TIMER_EVENT_TYPE = 'yandex.cloud.events.serverless.triggers.TimerMessage'


def select_import_settings(settings, event, *, now=None):
    """One five-minute timer replaces a recent refresh with a full import every six hours."""
    now = now or datetime.now(timezone.utc)
    mode = event.get('mode') if isinstance(event, dict) else None
    recent = mode == 'recent'
    if mode is None and isinstance(event, dict):
        for message in event.get('messages', []):
            metadata = message.get('event_metadata', {})
            if metadata.get('event_type') == TIMER_EVENT_TYPE:
                fired_at = datetime.fromisoformat(metadata['created_at'].replace('Z', '+00:00'))
                if fired_at.tzinfo is None:
                    raise ValueError('Timer timestamp needs a timezone')
                fired_at = fired_at.astimezone(timezone.utc)
                recent = not (fired_at.minute == 0 and fired_at.hour % 6 == 0)
                break
    if recent:
        today = now.astimezone(timezone.utc).date()
        return replace(settings, date_from=today - timedelta(days=1), date_to=today + timedelta(days=2))
    return settings


def handler(event, context):
    if isinstance(event, dict) and event.get('measureRU') is True:
        with measure_cost() as meter:
            result = execute_import(context, event)
        units = reported_total(meter.records)
        if units is not None:
            result['headers']['X-MatchDay-YDB-Reported-RU'] = str(units)
        measured = [row for row in meter.records if row['method'] in ('ExecuteQuery', 'BeginTransaction', 'CommitTransaction')]
        result['headers']['X-MatchDay-YDB-Cost-Coverage'] = 'complete' if measured and all(row.get('ru') is not None for row in measured) else 'partial'
        print(json.dumps({'event': 'import_cost', 'reportedRU': str(units) if units is not None else None,
                          'rpc': meter.records}))
        return result
    return execute_import(context, event)


def execute_import(context, event=None):
    started = time.monotonic()
    config = select_import_settings(SyncSettings.from_env(), event)
    repository = YdbSchedule(YdbSettings.from_env())
    try:
        results = run_sync(repository, config)
        print_summary(results)
        duration = round(time.monotonic() - started, 3)
        memory = getattr(context, 'memory_limit_in_mb', None)
        print(json.dumps({'event': 'import_complete', 'durationSeconds': duration, 'memoryLimitMb': memory,
                          'version': os.getenv('BACKEND_VERSION', 'dev'),
                          'mode': 'recent' if config.date_from else 'full',
                          'dateFrom': config.date_from.isoformat() if config.date_from else None,
                          'dateTo': config.date_to.isoformat() if config.date_to else None}))
        return {'statusCode': 207 if any(row.state == 'failed' for row in results.values()) else 200,
                'headers': {'X-MatchDay-Import-Duration-Seconds': str(duration), 'X-MatchDay-Import-Memory-Mb': str(memory),
                            'X-MatchDay-Import-Mode': 'recent' if config.date_from else 'full'},
                'body': json.dumps(summary(results), ensure_ascii=False)}
    finally:
        repository.close()
