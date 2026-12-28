"""Observe one real timer invocation, then restore the six-hour schedule."""

import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone

from scripts.cloud import Cloud
from db.ydb_store import YdbSchedule, YdbSettings
from data.main import LEAGUES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    cloud = Cloud(args.config)
    cloud.discover()
    trigger = next(row for row in cloud.yc('serverless', 'trigger', 'list') if row['name'] == cloud.prefix + '-import-timer')
    os.environ.update(cloud.operator_environment())
    repository = YdbSchedule(YdbSettings.from_env())
    repository.driver.wait(timeout=15, fail_fast=True)
    target = (datetime.now(timezone.utc) + timedelta(minutes=3)).replace(second=0, microsecond=0)
    expression = f'{target.minute} {target.hour} {target.day} {target.month} ? {target.year}'
    observed = None
    try:
        cloud.yc('serverless', 'trigger', 'update', 'timer', '--id', trigger['id'], '--new-cron-expression', expression)
        print('Waiting for real timer invocation at ' + target.isoformat(), flush=True)
        while datetime.now(timezone.utc) < target + timedelta(minutes=3):
            if datetime.now(timezone.utc) >= target:
                result = repository.pool.execute_with_retries(f'SELECT * FROM `{repository.path}/sync_state`;', retry_settings=repository.retries)
                rows = [dict(row) for part in result for row in part.rows]
                if {row['league'] for row in rows} == set(LEAGUES) and all(row['last_attempt_at'].replace(tzinfo=timezone.utc) >= target for row in rows):
                    observed = rows
                    break
            time.sleep(10)
        if observed is None:
            raise RuntimeError('No all-league timer attempt observed before deadline')
    finally:
        cloud.yc('serverless', 'trigger', 'update', 'timer', '--id', trigger['id'], '--new-cron-expression', '0 */6 * * ? *')
        repository.close()
        print('Restored cron: 0 */6 * * ? *', flush=True)
    output = {'triggerId': trigger['id'], 'targetUtc': target.isoformat(), 'restoredCron': '0 */6 * * ? *', 'sync': observed}
    text = json.dumps(output, default=str, indent=2)
    (cloud.work / 'timer-acceptance.json').write_text(text, encoding='utf-8')
    print(text, flush=True)


if __name__ == '__main__':
    main()
