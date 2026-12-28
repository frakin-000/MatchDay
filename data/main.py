"""Football-data.org boundary. Importing never accesses the network."""

import argparse
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

LEAGUES = ("PL", "BL1", "SA", "FL1", "PD", "CL")
DEFAULT_URL = "https://api.football-data.org/v4/competitions"


@dataclass(frozen=True)
class Match:
    match_id: int
    season_id: int
    competition_code: str
    matchday: int | None
    status: str
    home_team: str
    away_team: str
    kickoff_utc: datetime | None
    home_score: int | None = None
    away_score: int | None = None
    score_duration: str | None = None
    home_penalties: int | None = None
    away_penalties: int | None = None

    @property
    def finished_score(self) -> dict | None:
        if self.status not in ('FINISHED', 'AWARDED') or self.home_score is None or self.away_score is None:
            return None
        penalties = None
        if self.home_penalties is not None and self.away_penalties is not None:
            penalties = {'home': self.home_penalties, 'away': self.away_penalties}
        return {'home': self.home_score, 'away': self.away_score,
                'duration': self.score_duration, 'penalties': penalties}


def normalize_score(row: dict) -> dict:
    if row['status'] not in ('FINISHED', 'AWARDED') or row.get('score') is None:
        return {}
    score = row['score']
    if not isinstance(score, dict):
        raise ValueError('Invalid score')
    duration = score.get('duration')
    if duration not in (None, 'REGULAR', 'EXTRA_TIME', 'PENALTY_SHOOTOUT'):
        raise ValueError('Invalid score duration')
    result = {'score_duration': duration}
    for key, fields in (('fullTime', ('home_score', 'away_score')),
                        ('penalties', ('home_penalties', 'away_penalties'))):
        pair = score.get(key)
        if pair is None:
            continue
        if not isinstance(pair, dict):
            raise ValueError('Invalid score pair')
        for side, field in zip(('home', 'away'), fields):
            value = pair.get(side)
            if value is not None and (type(value) is not int or not 0 <= value < 2**63):
                raise ValueError('Invalid goal count')
            result[field] = value
    return result


def normalize_matches(payload: dict, league: str) -> list[Match]:
    if league not in LEAGUES:
        raise ValueError("Unknown league")
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    rows = payload.get("matches")
    if not isinstance(rows, list):
        raise ValueError("Expected matches array")
    result = []
    ids = set()
    for row in rows:
        try:
            match_id, season_id = row["id"], row["season"]["id"]
            if any(type(value) is not int or not 0 < value < 2**64 for value in (match_id, season_id)):
                raise ValueError("Invalid identifier")
            if row["competition"]["code"] != league or match_id in ids:
                raise ValueError("Wrong league or duplicate match ID")
            kickoff = row["utcDate"]
            if kickoff is not None:
                kickoff = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
                if kickoff.tzinfo is None:
                    raise ValueError("Kickoff needs a timezone")
                kickoff = kickoff.astimezone(timezone.utc)
                if not datetime(1970, 1, 1, tzinfo=timezone.utc) <= kickoff < datetime(2106, 1, 1, tzinfo=timezone.utc):
                    raise ValueError('Kickoff is outside YDB Timestamp range')
            matchday = row.get('matchday')
            if matchday is not None and (type(matchday) is not int or not 0 <= matchday < 2**63):
                raise ValueError('Invalid matchday')
            teams = []
            for key in ("homeTeam", "awayTeam"):
                name = row[key].get("name")
                if name is not None and not isinstance(name, str):
                    raise ValueError("Invalid team name")
                teams.append(name or "Соперник уточняется")
            if not isinstance(row["status"], str) or not row["status"]:
                raise ValueError("Missing status")
            result.append(Match(match_id, season_id, league, row.get("matchday"), row["status"], *teams, kickoff, **normalize_score(row)))
            ids.add(match_id)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Malformed match") from exc
    return result


def normalize_schedule(payload: dict) -> list[Match]:
    """Normalize a mixed-league fixture using the same single-league validator."""
    if not isinstance(payload, dict) or not isinstance(payload.get('matches'), list):
        raise ValueError('Expected matches array')
    result, ids = [], set()
    for row in payload['matches']:
        try:
            league = row['competition']['code']
        except (KeyError, TypeError) as exc:
            raise ValueError('Missing competition') from exc
        match = normalize_matches({'matches': [row]}, league)[0]
        if match.match_id in ids:
            raise ValueError('Duplicate match ID across schedule')
        ids.add(match.match_id)
        result.append(match)
    return result


def fetch_matches(league: str, *, base_url: str, token: str, timeout: float = 20,
                  date_from: date | None = None, date_to: date | None = None) -> list[Match]:
    if league not in LEAGUES or not token:
        raise ValueError("Known league and FOOTBALL_DATA_TOKEN required")
    options = {}
    if date_from is not None or date_to is not None:
        if date_from is None or date_to is None or date_from >= date_to:
            raise ValueError('A nonempty date range is required')
        options['params'] = {'dateFrom': date_from.isoformat(), 'dateTo': date_to.isoformat()}
    response = requests.get(f"{base_url.rstrip('/')}/{league}/matches", headers={"X-Auth-Token": token}, timeout=timeout, **options)
    response.raise_for_status()
    return normalize_matches(response.json(), league)


def main() -> int:
    # Keep direct `python data/main.py` working as well as `python -m data.main`.
    import sys
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description="Fetch and normalize a season; does not write to a database.")
    parser.add_argument("--fixture", type=Path, help="Use an artificial response without network access")
    parser.add_argument("--league", choices=LEAGUES, help="Only this league (required with --fixture)")
    parser.add_argument("--sample", action="store_true", help="Print one normalized match per league, without credentials")
    args = parser.parse_args()
    if args.fixture:
        if not args.league:
            parser.error("--fixture requires --league")
        rows = normalize_matches(json.loads(args.fixture.read_text(encoding="utf-8")), args.league)
        print(f"{args.league}: {len(rows)} matches (fixture)")
        return 0
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    token = os.getenv("FOOTBALL_DATA_TOKEN", "")
    if not token:
        parser.error("Set FOOTBALL_DATA_TOKEN or use --fixture")
    failed = False
    for league in (args.league,) if args.league else LEAGUES:
        try:
            rows = fetch_matches(league, base_url=os.getenv("URL_API") or DEFAULT_URL, token=token)
            sample = ''
            if args.sample and rows:
                row = rows[0]
                sample = ' · ' + json.dumps({
                    'id': row.match_id, 'league': row.competition_code,
                    'kickoffUtc': row.kickoff_utc.isoformat().replace('+00:00', 'Z') if row.kickoff_utc else None,
                    'home': row.home_team, 'away': row.away_team,
                }, ensure_ascii=False)
            print(f"{league}: {len(rows)} matches{sample}")
        except (requests.RequestException, ValueError):
            print(f"{league}: fetch/validation failed")
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
