"""Offline preflight: python -m data.validate_broadcasts CATALOG --schedule RESPONSE."""

import argparse
import json
from pathlib import Path

from data.broadcasts import load_catalog
from data.main import normalize_schedule
from data.cli import configure_stdout


def main() -> int:
    configure_stdout()
    parser = argparse.ArgumentParser(description='Validate a complete RU catalogue without changing published data.')
    parser.add_argument('catalog', type=Path)
    parser.add_argument('--schedule', type=Path, required=True, help='Provider-format response containing known match IDs')
    args = parser.parse_args()
    try:
        matches = normalize_schedule(json.loads(args.schedule.read_text(encoding='utf-8')))
        catalog = load_catalog(args.catalog, {match.match_id for match in matches})
    except (OSError, UnicodeError, ValueError):
        parser.exit(2, 'Catalogue or schedule is unreadable or invalid; nothing applied.\n')
    print(f'Valid catalogue: {len(catalog.matches)} match entries, {len(catalog.guides)} guide entries')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
