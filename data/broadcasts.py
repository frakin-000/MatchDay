"""Validate a complete RU catalogue before publishing it. No network access."""

import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from data.main import LEAGUES, Match


class CatalogError(ValueError):
    """The catalogue could not be read or is not safe to apply."""


@dataclass(frozen=True)
class MatchBroadcast:
    match_id: int
    region: str
    provider: str
    url: str
    checked_on: date


@dataclass(frozen=True)
class LeagueGuide:
    league: str
    region: str
    provider: str
    url: str
    valid_from: date
    valid_to: date
    source_url: str
    checked_on: date


@dataclass(frozen=True)
class BroadcastCatalog:
    matches: tuple[MatchBroadcast, ...] = ()
    guides: tuple[LeagueGuide, ...] = ()

    def select(self, match: Match, region: str = 'RU') -> dict | None:
        direct = next((entry for entry in self.matches if entry.region == region and entry.match_id == match.match_id), None)
        if direct:
            return {'kind': 'match', 'provider': direct.provider, 'url': direct.url}
        if match.kickoff_utc is None:
            return None
        moscow_day = match.kickoff_utc.astimezone(ZoneInfo('Europe/Moscow')).date()
        guide = next((entry for entry in self.guides if entry.region == region and entry.league == match.competition_code and entry.valid_from <= moscow_day <= entry.valid_to), None)
        if guide:
            return {'kind': 'guide', 'provider': guide.provider, 'url': guide.url}
        return None


def _fields(value, expected: set[str]) -> dict:
    if not isinstance(value, dict) or set(value) != expected:
        raise CatalogError('Missing or unknown catalogue fields')
    return value


def _text(value) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise CatalogError('Expected nonempty text without control characters')
    return value


def _url(value) -> str:
    value = _text(value)
    try:
        parsed = urlsplit(value)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or parsed.password is not None or '\\' in value or any(char.isspace() for char in value):
            raise CatalogError('Expected an HTTPS URL without credentials')
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise CatalogError('Invalid URL port')
    except ValueError as exc:
        raise CatalogError('Invalid HTTPS URL') from exc
    return value


def _day(value) -> date:
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise CatalogError('Expected date YYYY-MM-DD')
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CatalogError('Invalid calendar date') from exc


def _region(value) -> str:
    if value != 'RU':
        raise CatalogError('Only region RU is supported')
    return value


def validate_catalog(payload, known_match_ids: Collection[int]) -> BroadcastCatalog:
    root = _fields(payload, {'matches', 'guides'})
    if not isinstance(root['matches'], list) or not isinstance(root['guides'], list):
        raise CatalogError('matches and guides must be arrays')
    matches, guides = [], []
    direct_keys, guide_keys = set(), set()
    for row in root['matches']:
        row = _fields(row, {'matchId', 'region', 'provider', 'url', 'checkedOn'})
        match_id = row['matchId']
        if type(match_id) is not int or not 0 < match_id < 2**64 or match_id not in known_match_ids:
            raise CatalogError('Unknown or invalid match ID')
        entry = MatchBroadcast(match_id, _region(row['region']), _text(row['provider']), _url(row['url']), _day(row['checkedOn']))
        key = (entry.region, entry.match_id)
        if key in direct_keys:
            raise CatalogError('Duplicate match broadcast')
        direct_keys.add(key)
        matches.append(entry)
    for row in root['guides']:
        row = _fields(row, {'league', 'region', 'provider', 'url', 'validFrom', 'validTo', 'sourceUrl', 'checkedOn'})
        if not isinstance(row['league'], str) or row['league'] not in LEAGUES:
            raise CatalogError('Unknown league')
        entry = LeagueGuide(row['league'], _region(row['region']), _text(row['provider']), _url(row['url']), _day(row['validFrom']), _day(row['validTo']), _url(row['sourceUrl']), _day(row['checkedOn']))
        if entry.valid_from > entry.valid_to:
            raise CatalogError('Reversed guide period')
        key = (entry.region, entry.league, entry.valid_from)
        if key in guide_keys:
            raise CatalogError('Duplicate guide key')
        guide_keys.add(key)
        guides.append(entry)
    groups: dict[tuple[str, str], list[LeagueGuide]] = {}
    for entry in guides:
        groups.setdefault((entry.region, entry.league), []).append(entry)
    for group in groups.values():
        ordered = sorted(group, key=lambda entry: entry.valid_from)
        for previous, current in zip(ordered, ordered[1:]):
            if previous.valid_to >= current.valid_from:
                raise CatalogError('Overlapping guide periods')
    return BroadcastCatalog(tuple(matches), tuple(guides))


def _unique_json_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CatalogError('Duplicate JSON field')
        result[key] = value
    return result


def load_catalog(path: Path, known_match_ids: Collection[int]) -> BroadcastCatalog:
    try:
        payload = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique_json_fields)
    except (OSError, UnicodeError, ValueError) as exc:
        raise CatalogError('Cannot read catalogue; published entries must be preserved') from exc
    return validate_catalog(payload, known_match_ids)
