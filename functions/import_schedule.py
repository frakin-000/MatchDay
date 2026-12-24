"""Private timer entry point; provider key is injected from Lockbox."""

import json
import os
import time

from data.sync import SyncSettings, print_summary, run_sync, summary
from db.ydb_store import YdbSchedule, YdbSettings


def handler(event, context):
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
