"""Two artificial games per competition for the isolated rehearsal; never publish them."""

from datetime import datetime, timezone
from pathlib import Path

from data.main import LEAGUES, normalize_schedule

ATTEMPT = datetime(2026, 12, 24, tzinfo=timezone.utc)
CATALOG = Path(__file__).parents[1] / 'data/fixtures/acceptance-broadcasts.json'


def payload(league):
    league_index = list(LEAGUES).index(league)
    times = ['2026-12-18T21:30:00Z', '2026-12-19T18:59:59Z'] if league == 'PL' else (
        ['2026-12-18T19:00:00Z', '2026-12-19T19:00:00Z'] if league == 'BL1' else
        [f'2026-12-19T{league_index+8:02}:00:00Z', f'2026-12-19T{league_index+9:02}:30:00Z'])
    return {'matches': [
        {'id': 12345 + league_index * 2 + offset, 'season': {'id': 2026}, 'competition': {'code': league},
         'matchday': 16 + offset, 'status': 'POSTPONED' if league == 'PD' and offset else 'TIMED',
         'homeTeam': {'name': f'Учебный клуб {league}-{offset+1} с длинным названием'},
         'awayTeam': {'name': f'Учебный соперник {league}-{offset+1}'}, 'utcDate': kickoff}
        for offset, kickoff in enumerate(times)]}


def seed(repository):
    matches = []
    for league in LEAGUES:
        rows = normalize_schedule(payload(league))
        matches.extend(rows)
        repository.import_league(league, rows, attempted_at=ATTEMPT)
    repository.apply_catalog(CATALOG)
    return matches
