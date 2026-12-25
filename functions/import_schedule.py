"""Private timer entry point; provider key is injected from Lockbox."""

import json
import os
import time

from data.sync import SyncSettings, print_summary, run_sync, summary
from db.ydb_store import YdbSchedule, YdbSettings
from db.cost import measure_cost, reported_total


def handler(event, context):
    if isinstance(event, dict) and event.get('measureRU') is True:
        with measure_cost() as meter:
            result = execute_import(context)
        units = reported_total(meter.records)
        if units is not None:
            result['headers']['X-MatchDay-YDB-Reported-RU'] = str(units)
        measured = [row for row in meter.records if row['method'] in ('ExecuteQuery', 'BeginTransaction', 'CommitTransaction')]
        result['headers']['X-MatchDay-YDB-Cost-Coverage'] = 'complete' if measured and all(row.get('ru') is not None for row in measured) else 'partial'
        print(json.dumps({'event': 'import_cost', 'reportedRU': str(units) if units is not None else None,
                          'rpc': meter.records}))
        return result
    return execute_import(context)


def execute_import(context):
    started = time.monotonic()
    config = SyncSettings.from_env()
    repository = YdbSchedule(YdbSettings.from_env())
    try:
        results = run_sync(repository, config)
        print_summary(results)
        duration = round(time.monotonic() - started, 3)
        memory = getattr(context, 'memory_limit_in_mb', None)
        print(json.dumps({'event': 'import_complete', 'durationSeconds': duration, 'memoryLimitMb': memory,
                          'version': os.getenv('BACKEND_VERSION', 'dev')}))
        return {'statusCode': 207 if any(row.state == 'failed' for row in results.values()) else 200,
                'headers': {'X-MatchDay-Import-Duration-Seconds': str(duration), 'X-MatchDay-Import-Memory-Mb': str(memory)},
                'body': json.dumps(summary(results), ensure_ascii=False)}
    finally:
        repository.close()
