"""Conservative discovery and verification of public broadcaster event pages."""

import argparse
import json
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

from data.broadcasts import AutoBroadcast
from data.broadcaster_sources import PROVIDERS, SourceError, discover, fetch_page, parse_candidate
from db.repository import iso, utc

BROADCAST_CRON = '2 * * * ? *'


def normalized_name(value):
    value = unicodedata.normalize('NFKD', value.casefold())
    return ''.join(char for char in value if char.isalnum())


def alias_index(matches, aliases):
    result = defaultdict(set)
    for canonical in {name for match in matches for name in (match.home_team, match.away_team)} | aliases.keys():
        for name in [canonical, *aliases.get(canonical, [])]:
            result[normalized_name(name)].add(canonical)
    return result


def match_candidate(candidate, matches, index):
    provider = next((item for item in PROVIDERS if item.name == candidate.provider), None)
    if not provider or candidate.league not in provider.leagues or provider.url(candidate.url, event=True) != candidate.url:
        return None
    home, away = index.get(normalized_name(candidate.home), set()), index.get(normalized_name(candidate.away), set())
    if len(home) != 1 or len(away) != 1 or home == away or candidate.starts_at.tzinfo is None:
        return None
    if candidate.corroborating_teams and any(index.get(normalized_name(name), set()) != expected
                                            for name, expected in zip(candidate.corroborating_teams, (home, away))):
        return None
    found = []
    for match in matches:
        if (match.competition_code != candidate.league or match.home_team not in home or match.away_team not in away
                or not match.kickoff_utc or match.status not in ('TIMED', 'IN_PLAY', 'PAUSED', 'EXTRA_TIME', 'PENALTY_SHOOTOUT', 'FINISHED')):
            continue
        delta = utc(match.kickoff_utc) - utc(candidate.starts_at)
        # A TV broadcast may open up to 15 minutes before this exact, uniquely named game.
        valid_time = timedelta(0) <= delta <= timedelta(minutes=15) if candidate.broadcast_start and provider.name == 'Матч ТВ' else delta == timedelta(0)
        if valid_time:
            found.append(match)
    return found[0] if len(found) == 1 else None


@dataclass(frozen=True)
class CollectionSettings:
    max_runtime: float = 120
    request_timeout: float = 8
    max_event_pages: int = 24
    max_discovery_pages: int = 4
    horizon_days: int = 45

    def __post_init__(self):
        if not 0 < self.max_runtime <= 150 or not 0 < self.request_timeout <= 20 or not 1 <= self.max_event_pages <= 40 or not 1 <= self.max_discovery_pages <= 8 or not 1 <= self.horizon_days <= 90:
            raise ValueError('Invalid bounded collector settings')


def collect_broadcasts(repository, *, settings=None, now=None, fetcher=fetch_page,
                       monotonic=time.monotonic, sleep=time.sleep, dry_run=False):
    settings = settings or CollectionSettings()
    now = utc(now or datetime.now(timezone.utc))
    deadline = monotonic() + settings.max_runtime
    matches, existing = repository.broadcast_candidates(now - timedelta(days=1), now + timedelta(days=settings.horizon_days))
    aliases = json.loads(Path(__file__).with_name('team_aliases.json').read_text(encoding='utf-8'))
    index = alias_index(matches, aliases)
    sources, accepted, invalid_urls = [], defaultdict(dict), set()
    for position, provider in enumerate(PROVIDERS):
        source_deadline = monotonic() + max(0, deadline - monotonic()) / (len(PROVIDERS) - position)
        report = {'provider': provider.name, 'discovered': 0, 'fetched': 0, 'verified': 0, 'rejected': 0, 'errors': []}
        sources.append(report)
        with requests.Session() as session:
            def fetch(url):
                remaining = source_deadline - monotonic()
                if remaining <= 0.2:
                    raise SourceError('execution_budget_exhausted')
                result = fetcher(provider, url, timeout=min(settings.request_timeout, remaining), session=session)
                sleep(min(0.15, max(0, source_deadline - monotonic())))
                return result
            queue = deque(provider.calendars)
            if provider.name == 'Матч ТВ':
                # Always check today/tomorrow; cover the remaining week over six hourly runs.
                offsets = (0, 1, 2 + int(now.timestamp() // 3600) % 6)
                for offset in offsets:
                    day = now.date() + timedelta(days=offset)
                    queue.append(provider.calendars[0] + '?date=' + day.strftime('%d-%m-%Y'))
            events, visited_sources = set(), set()
            while queue and len(visited_sources) < settings.max_discovery_pages:
                url = queue.popleft()
                if url in visited_sources:
                    continue
                visited_sources.add(url)
                try:
                    actual, content = fetch(url)
                    found, maps = discover(provider, actual, content)
                    events.update(found)
                    queue.extend(sorted(maps - visited_sources))
                except (requests.RequestException, SourceError, UnicodeError, ValueError, RecursionError) as exc:
                    report['errors'].append(str(exc) if isinstance(exc, SourceError) else type(exc).__name__)
                    if monotonic() >= source_deadline - 0.2:
                        break
            report['discovered'] = len(events)
            review = [entry.url for entry in sorted(existing, key=lambda entry: entry.verified_at) if entry.provider == provider.name]
            fresh = sorted(events - set(review))
            reserved = min(len(review), max(1, settings.max_event_pages // 3))
            # Rotate by the actual discovery quota, so reserved rechecks cannot starve any links.
            quota = max(1, settings.max_event_pages - reserved)
            if len(fresh) > quota:
                offset = (int(now.timestamp() // 3600) * quota) % len(fresh)
                fresh = fresh[offset:] + fresh[:offset]
            pending = deque(dict.fromkeys(review[:reserved] + fresh + review[reserved:]))
            visited = set()
            while pending and len(visited) < settings.max_event_pages:
                url = pending.popleft()
                if url in visited:
                    continue
                visited.add(url)
                downloaded = False
                try:
                    actual, content = fetch(url)
                    if not provider.url(actual, event=True):
                        raise SourceError('event_redirected_to_non_event')
                    report['fetched'] += 1
                    downloaded = True
                    more, _ = discover(provider, actual, content)
                    pending.extend(sorted(more - visited))
                    candidate = parse_candidate(provider, actual, content)
                    match = match_candidate(candidate, matches, index)
                    if match is None:
                        invalid_urls.add(url)
                        report['rejected'] += 1
                        continue
                    entry = AutoBroadcast(match.match_id, 'RU', provider.name, candidate.url, now.date(),
                                          match.competition_code, match.home_team, match.away_team, utc(match.kickoff_utc), now)
                    accepted[match.match_id][candidate.url] = entry
                    report['verified'] += 1
                except (requests.RequestException, SourceError, UnicodeError, ValueError, RecursionError) as exc:
                    reason = str(exc) if isinstance(exc, SourceError) else type(exc).__name__
                    report['errors'].append(reason)
                    if downloaded:
                        report['rejected'] += 1
                    if reason in ('HTTP_404', 'HTTP_410', 'event_redirected_to_non_event'):
                        invalid_urls.add(url)
                    if monotonic() >= source_deadline - 0.2:
                        break
            report['errors'] = sorted(set(report['errors']))
    verified = []
    for choices in accepted.values():
        if len(choices) == 1:
            verified.append(next(iter(choices.values())))
        else:
            invalid_urls.update(choices)
    # Never erase manual entries or guides, nor links from a failed/unavailable source.
    merge = {'added': 0, 'updated': 0, 'removed': 0}
    if not dry_run and (verified or invalid_urls):
        merge = repository.merge_auto_broadcasts(verified, invalid_urls, attempted_at=now)
    return {'checkedAt': iso(now), 'dryRun': dry_run, 'sources': sources, 'matched': len(verified),
            'ambiguous': sum(len(choices) > 1 for choices in accepted.values()), 'merge': merge}


def main():
    from data.cli import configure_stdout
    from db.ydb_store import YdbSchedule, YdbSettings
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='Verify metadata without publishing links')
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    repository = YdbSchedule(YdbSettings.from_env())
    try:
        result = collect_broadcasts(repository, dry_run=args.dry_run)
        print(json.dumps(result, ensure_ascii=False))
        return int(any(source['errors'] for source in result['sources']))
    finally:
        repository.close()


if __name__ == '__main__':
    raise SystemExit(main())
