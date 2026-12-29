"""Explicit database administration, separate from schedule import."""

import argparse
import json
from pathlib import Path

import ydb
from dotenv import load_dotenv

from db.repository import StorageUnavailable
from db.ydb_store import YdbSchedule, YdbSettings
from data.cli import configure_stdout


def main():
    configure_stdout()
    parser = argparse.ArgumentParser(description='YDB schema, connectivity, catalogue and query-plan tools.')
    parser.add_argument('action', choices=('schema', 'ping', 'catalog', 'explain', 'stats'))
    parser.add_argument('--file', type=Path)
    parser.add_argument('--date', default='2026-12-19')
    parser.add_argument('--tz', default='Asia/Yekaterinburg')
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    repo = None
    try:
        repo = YdbSchedule(YdbSettings.from_env())
        repo.driver.wait(timeout=15, fail_fast=True)
        if args.action == 'schema':
            repo.initialize_schema()
            from db.routing import RoutingState
            RoutingState(repo).initialize()
            print('Schema ready (001_initial, 002_auto_broadcasts, score columns, by_kickoff index, routing_state)')
        elif args.action == 'ping':
            print(repo.pool.execute_with_retries('SELECT 1;')[0].rows)
        elif args.action == 'catalog':
            if args.file is None:
                parser.error('catalog requires --file')
            repo.apply_catalog(args.file)
            print('Catalogue applied atomically')
        elif args.action == 'stats':
            counts = {}
            for table in ('matches', 'sync_state', 'match_broadcasts', 'league_guides', 'auto_broadcasts'):
                rows = repo.pool.execute_with_retries(f'SELECT COUNT(*) AS total FROM `{repo.path}/{table}`;', retry_settings=repo.retries)
                counts[table] = rows[0].rows[0]['total']
            print(json.dumps(counts, sort_keys=True))
        else:
            from backend.main import utc_day_range
            from data.main import LEAGUES
            start, end = utc_day_range(args.date, args.tz)
            print(repo.explain_day(start, end, LEAGUES))
        return 0
    except (ValueError, KeyError, OSError, ydb.Error, TimeoutError, StorageUnavailable):
        parser.exit(2, 'YDB operation failed; check configuration, connectivity, schema and input.\n')
    finally:
        if repo:
            repo.close()


if __name__ == '__main__':
    raise SystemExit(main())
