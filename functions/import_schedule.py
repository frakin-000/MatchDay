"""Timer entry point. Deployment and secret injection belong to plan 6."""

import json

from data.sync import SyncSettings, print_summary, run_sync, summary
from db.ydb_store import YdbSchedule, YdbSettings


def handler(event, context):
    config = SyncSettings.from_env()
    repository = YdbSchedule(YdbSettings.from_env())
    try:
        results = run_sync(repository, config)
        print_summary(results)
        return {'statusCode': 207 if any(row.state == 'failed' for row in results.values()) else 200,
                'body': json.dumps(summary(results), ensure_ascii=False)}
    finally:
        repository.close()
