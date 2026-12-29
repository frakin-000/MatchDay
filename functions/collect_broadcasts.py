"""Private hourly collector; never changes the match import or manual catalogue."""

import json

from data.collect_broadcasts import collect_broadcasts
from db.ydb_store import YdbSchedule, YdbSettings


def handler(event, context):
    repository = YdbSchedule(YdbSettings.from_env())
    try:
        result = collect_broadcasts(repository, dry_run=isinstance(event, dict) and event.get('dryRun') is True)
        print(json.dumps({'event': 'broadcast_collection', **result}, ensure_ascii=False))
        return {'statusCode': 207 if any(source['errors'] for source in result['sources']) else 200,
                'body': json.dumps(result, ensure_ascii=False)}
    finally:
        repository.close()
