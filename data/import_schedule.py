"""python -m data.import_schedule [--fixture RESPONSE] [--league PL]."""

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from data.main import LEAGUES, normalize_schedule
from data.cli import configure_stdout
from data.sync import SyncSettings, print_summary, run_sync
from db.repository import StorageUnavailable
from db.ydb_store import YdbSchedule, YdbSettings


def main():
    configure_stdout()
    parser = argparse.ArgumentParser(description='Import validated matches and sync state into existing YDB tables.')
    parser.add_argument('--league', action='append', choices=LEAGUES)
    parser.add_argument('--fixture', type=Path, help='Artificial provider response; no provider network requests')
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    repository = None
    try:
        settings = YdbSettings.from_env()
        config = SyncSettings(token='offline-fixture') if args.fixture else SyncSettings.from_env()
        fetcher = None
        if args.fixture:
            # Validate the whole response before any write, including mixed-league IDs.
            rows = normalize_schedule(json.loads(args.fixture.read_text(encoding='utf-8')))
            def fetcher(league, **kwargs):
                return [match for match in rows if match.competition_code == league]
        repository = YdbSchedule(settings)
        results = run_sync(repository, config, tuple(args.league or LEAGUES), fetcher=fetcher)
        print_summary(results)
        return int(any(result.state == 'failed' for result in results.values()))
    except (OSError, UnicodeError, ValueError, KeyError, StorageUnavailable):
        parser.exit(2, 'Invalid configuration/fixture or unavailable storage; check YDB and schema.\n')
    finally:
        if repository:
            repository.close()


if __name__ == '__main__':
    raise SystemExit(main())
