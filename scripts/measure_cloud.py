"""Measure server-reported YDB RU for actual operations; secrets never enter the report."""

import argparse
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import grpc
from dotenv import dotenv_values

from backend.calendar import utc_day_range
from data.main import LEAGUES
from data.sync import SyncSettings, run_sync, summary
from db.routing import RoutingState
from db.cost import CostMeter, units_from_metadata
from db.ydb_store import YdbSchedule, YdbSettings
from scripts.cloud import Cloud


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--import', dest='measure_import', action='store_true', help='Perform one real import of all configured leagues')
    parser.add_argument('--output', type=Path, default=Path('.build/cloud-measurements.json'))
    args = parser.parse_args()
    cloud = Cloud(args.config)
    cloud.discover()
    environment = cloud.operator_environment()
    for key in ('YDB_METADATA_CREDENTIALS', 'YDB_SERVICE_ACCOUNT_KEY_FILE_CREDENTIALS', 'YDB_ANONYMOUS_CREDENTIALS', 'YDB_USER'):
        os.environ.pop(key, None)
    os.environ.update(environment)
    meter = CostMeter()
    secure, insecure = grpc.secure_channel, grpc.insecure_channel
    outcomes = {}
    with patch('grpc.secure_channel', side_effect=lambda *a, **k: grpc.intercept_channel(secure(*a, **k), meter)), \
         patch('grpc.insecure_channel', side_effect=lambda *a, **k: grpc.intercept_channel(insecure(*a, **k), meter)):
        repo = YdbSchedule(YdbSettings.from_env())
        try:
            repo.driver.wait(timeout=15, fail_fast=True)
            for case, day in (('gameDay', '2026-12-19'), ('emptyDay', '2099-01-01')):
                meter.case = case
                replica = RoutingState(repo).take()
                matches, future, sync, broadcasts = repo.read_schedule(*utc_day_range(day, 'Asia/Yekaterinburg'), LEAGUES)
                outcomes[case] = {'date': day, 'matches': len(matches), 'selectedReplica': replica}
            if args.measure_import:
                meter.case = 'import'
                token = os.getenv('FOOTBALL_DATA_TOKEN') or dotenv_values(Path(__file__).parents[1] / '.env').get('FOOTBALL_DATA_TOKEN')
                results = run_sync(repo, SyncSettings(token=token or ''))
                outcomes['import'] = summary(results)
        finally:
            meter.case = 'cleanup'
            repo.close()
    totals = {}
    for case in outcomes:
        rows = [row for row in meter.records if row['case'] == case]
        totals[case] = {'reportedRU': str(sum((Decimal(row['ru']) for row in rows if row['ru'] is not None), Decimal(0))),
                        'rpcCount': len(rows), 'rpcWithoutCost': [row['method'] for row in rows if row['ru'] is None],
                        'completeQueryCoverage': all(row['ru'] is not None for row in rows if row['method'] in ('ExecuteQuery', 'BeginTransaction', 'CommitTransaction'))}
    report = {'measuredAtUtc': datetime.now(timezone.utc).isoformat(), 'folderId': cloud.folder,
              'method': 'x-ydb-consumed-units per RPC; identical duplicate headers count once',
              'totals': totals, 'outcomes': outcomes, 'rpc': meter.records}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(totals), flush=True)
    if args.measure_import and any(row['state'] != 'ok' for row in outcomes['import']):
        parser.exit(1, 'Import measurement is partial; safe results and costs saved to the report.\n')


if __name__ == '__main__':
    main()
