"""Small metadata excerpts model the public pages; no live network or player access."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
import requests

from data.broadcasts import AutoBroadcast, BroadcastCatalog, LeagueGuide, MatchBroadcast
from data.broadcaster_sources import PROVIDERS, Candidate, SourceError, discover, fetch_page, parse_candidate
from data.collect_broadcasts import CollectionSettings, alias_index, collect_broadcasts, match_candidate
from data.main import Match
from db.memory import MemorySchedule

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
KICKOFF = datetime(2027, 1, 2, 11, 30, tzinfo=timezone.utc)
URL = 'https://matchtv.ru/football/italy/matchtvvideo_NI2398958_translation_Kaljari___Dzhenoa_Chempionat_Italii_Tur_17'
MATCH = Match(42, 1, 'SA', 17, 'TIMED', 'Cagliari Calcio', 'Genoa CFC', KICKOFF)
GUIDE = LeagueGuide('SA', 'RU', 'Матч ТВ', PROVIDERS[2].calendars[0], NOW.date(), KICKOFF.date(), URL, NOW.date())
HTML = f'<h1>Кальяри - Дженоа. Чемпионат Италии. Тур 17</h1><a href="{URL}">02 янв 2027, 14:25</a>'
ALIASES = {'Cagliari Calcio': ['Кальяри'], 'Genoa CFC': ['Дженоа']}


def entry(now=NOW):
    return AutoBroadcast(42, 'RU', 'Матч ТВ', URL, now.date(), 'SA', MATCH.home_team, MATCH.away_team, KICKOFF, now)


def repository():
    repo = MemorySchedule()
    repo.import_league('SA', [MATCH])
    repo._catalog = BroadcastCatalog(guides=(GUIDE,))
    return repo


def test_real_matchtv_card_pattern_and_broadcast_start():
    candidate = parse_candidate(PROVIDERS[2], URL, HTML)
    assert candidate.starts_at == KICKOFF - timedelta(minutes=5)
    assert candidate.broadcast_start
    assert match_candidate(candidate, [MATCH], alias_index([MATCH], ALIASES)) == MATCH
    for delta in (-1, 16, 1440):
        assert match_candidate(replace(candidate, starts_at=KICKOFF - timedelta(minutes=delta)), [MATCH], alias_index([MATCH], ALIASES)) is None


def test_okko_explicit_year_moscow_timezone_and_sportcast_dated_permalink():
    okko = parse_candidate(PROVIDERS[1], 'https://okko.sport/sport/live_event/marseille-brest-ligue-1-26-27',
        '<h1>Марсель - Брест: смотреть онлайн прямую трансляцию матча, Франция. Лига 1</h1>'
        '<h2>Описание</h2><p>10 апреля 2027 года. Начало матча — в 18:00 по московскому времени.</p>')
    assert (okko.home, okko.away, okko.starts_at.isoformat()) == ('Марсель', 'Брест', '2027-04-10T15:00:00+00:00')
    sportcast = parse_candidate(PROVIDERS[0], 'https://sportcast.online/event/tottenhem_brayton_epl_18_tur_291226',
        '<h1>Смотреть онлайн Тоттенхэм – Брайтон прямой эфир | EPL</h1><p>СЕГОДНЯ, 22:30</p><p>UTC+3</p>')
    assert sportcast.starts_at.isoformat() == '2026-12-29T19:30:00+00:00'
    with pytest.raises(SourceError):
        parse_candidate(PROVIDERS[0], 'https://sportcast.online/event/tottenhem_brayton_epl',
            '<h1>Смотреть онлайн Тоттенхэм – Брайтон прямой эфир | EPL</h1><p>СЕГОДНЯ, 22:30 UTC+3</p>')


@pytest.mark.parametrize('change', [dict(home='Дженоа', away='Кальяри'), dict(home='Кальяри U21'),
    dict(home='Кальяри Women'), dict(league='PD'), dict(starts_at=KICKOFF + timedelta(days=1)),
    dict(starts_at=KICKOFF.replace(tzinfo=None)), dict(url='https://evil.test/event')])
def test_no_fuzzy_or_incomplete_match(change):
    candidate = replace(parse_candidate(PROVIDERS[2], URL, HTML), **change)
    assert match_candidate(candidate, [MATCH], alias_index([MATCH], ALIASES)) is None


@pytest.mark.parametrize('status', ['SCHEDULED', 'POSTPONED', 'CANCELLED', 'SUSPENDED'])
def test_unconfirmed_or_cancelled_games_not_published(status):
    candidate = parse_candidate(PROVIDERS[2], URL, HTML)
    assert match_candidate(candidate, [replace(MATCH, status=status)], alias_index([MATCH], ALIASES)) is None
    assert not entry().applies(replace(MATCH, status=status), NOW)


def test_alias_collision_duplicate_games_and_exact_kickoff_fail_closed():
    candidate = parse_candidate(PROVIDERS[2], URL, HTML)
    assert match_candidate(candidate, [MATCH, replace(MATCH, match_id=43)], alias_index([MATCH], ALIASES)) is None
    ambiguous = alias_index([MATCH], {**ALIASES, 'Other Cagliari': ['Кальяри']})
    assert match_candidate(candidate, [MATCH], ambiguous) is None
    assert match_candidate(replace(candidate, broadcast_start=False), [MATCH], alias_index([MATCH], ALIASES)) is None


def test_structured_metadata_requires_heading_agreement_and_aware_offset():
    event = {'@type': 'SportsEvent', 'homeTeam': {'name': MATCH.home_team}, 'awayTeam': {'name': MATCH.away_team},
             'startDate': '2027-01-02T11:30:00Z'}
    heading = '<h1>Кальяри - Дженоа. Чемпионат Италии</h1>'
    def parse():
        return parse_candidate(PROVIDERS[2], URL, heading + '<script type="application/ld+json">' + json.dumps(event) + '</script>')
    assert match_candidate(parse(), [MATCH], alias_index([MATCH], ALIASES)) == MATCH
    event['homeTeam']['name'] = 'Unrelated team'
    assert match_candidate(parse(), [MATCH], alias_index([MATCH], ALIASES)) is None
    event['startDate'] = '2027-01-02T11:30:00'
    with pytest.raises(SourceError):
        parse()
    event['startDate'] = '2027-01-02T11:30:00Z'
    with pytest.raises(SourceError, match='conflicting_event_metadata'):
        parse_candidate(PROVIDERS[2], URL, HTML + '<script type="application/ld+json">' + json.dumps(event) + '</script>')


@pytest.mark.parametrize('url', ['http://matchtv.ru/football/italy/event', 'https://matchtv.ru.evil.test/x',
    'https://user:pass@matchtv.ru/x', 'https://matchtv.ru:80/x', '//127.0.0.1/x',
    'https://matchtv.ru\\@evil.test/x', 'https://matchtv.ru/x y', 'https://matchtv.ru/../x'])
def test_source_url_boundary(url):
    assert PROVIDERS[2].url(url) is None


def test_discovery_ignores_players_foreign_hosts_and_guides():
    events, maps = discover(PROVIDERS[2], URL,
        f'<a href="{URL}?track=1">match</a><a href="https://evil.test/x">x</a><a href="/player/123.m3u8">x</a>'
        '<a href="/football/jevropa/live">guide</a><a href="/sitemap.xml">map</a>')
    assert events == {URL} and maps == {'https://matchtv.ru/sitemap.xml'}
    assert discover(PROVIDERS[2], URL, f'<urlset><url><loc>{URL}</loc></url></urlset>')[0] == {URL}


class Response:
    def __init__(self, status=200, body=b'<h1>x</h1>', **headers):
        self.status_code, self.body = status, body
        self.headers = {'Content-Type': 'text/html', **headers}
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def iter_content(self, size): yield self.body


class Session:
    def __init__(self, responses): self.responses, self.calls = iter(responses), []
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return next(self.responses)


@pytest.mark.parametrize('response,reason', [
    (Response(302, Location='https://evil.test/'), 'unsafe_source_url'),
    (Response(404), 'HTTP_404'), (Response(body=b'js-challenge-loader'), 'browser_challenge'),
    (Response(body=b'x' * (3 * 1024 * 1024 + 1)), 'page_too_large'),
    (Response(**{'Content-Type': 'video/mp4'}), 'unsupported_content_type')])
def test_fetch_rejects_bad_sources_without_challenge_execution(response, reason):
    session = Session([response])
    with pytest.raises(SourceError, match=reason):
        fetch_page(PROVIDERS[2], URL, session=session)
    assert len(session.calls) == 1 and session.calls[0][1]['allow_redirects'] is False


def test_auto_priority_freshness_snapshot_and_rights_window():
    auto = entry()
    catalog = BroadcastCatalog(guides=(GUIDE,), automatic=(auto,))
    assert catalog.select(MATCH, now=NOW)['url'] == URL
    assert catalog.select(MATCH, now=NOW + timedelta(hours=49))['kind'] == 'guide'
    assert catalog.select(replace(MATCH, kickoff_utc=KICKOFF + timedelta(minutes=1)), now=NOW)['kind'] == 'guide'
    assert BroadcastCatalog(automatic=(auto,)).select(MATCH, now=NOW) is None
    manual = MatchBroadcast(42, 'RU', 'manual', 'https://manual.test/match', NOW.date())
    assert replace(catalog, matches=(manual,)).select(MATCH, now=NOW)['provider'] == 'manual'


def fake_source(provider, url, **kwargs):
    if provider.name != 'Матч ТВ':
        raise SourceError('browser_challenge')
    return url, HTML if provider.url(url, event=True) else f'<a href="{URL}">event</a>'


def test_collector_publishes_only_verified_links_dry_run_and_outage_preserves():
    repo = repository()
    first = collect_broadcasts(repo, now=NOW, fetcher=fake_source, sleep=lambda _: None, dry_run=True)
    assert first['matched'] == 1 and not repo._automatic
    result = collect_broadcasts(repo, now=NOW, fetcher=fake_source, sleep=lambda _: None)
    assert result['merge'] == {'added': 1, 'updated': 0, 'removed': 0}
    def unavailable(*args, **kwargs): raise requests.Timeout('sensitive URL not logged')
    result = collect_broadcasts(repo, now=NOW + timedelta(hours=1), fetcher=unavailable, sleep=lambda _: None)
    assert repo._automatic[42] == entry() and result['sources'][0]['errors'] == ['Timeout']
    def removed(provider, url, **kwargs):
        if provider.url(url, event=True): raise SourceError('HTTP_404')
        return fake_source(provider, url, **kwargs)
    result = collect_broadcasts(repo, now=NOW + timedelta(hours=2), fetcher=removed, sleep=lambda _: None)
    assert result['merge']['removed'] == 1 and not repo._automatic


def test_collector_rejects_ambiguous_urls_and_limits_requests():
    repo = repository()
    other = URL.replace('NI2398958', 'NI2398959')
    def source(provider, url, **kwargs):
        actual, body = fake_source(provider, url, **kwargs)
        return actual, body.replace(URL, other) if url == other else body + f'<a href="{other}">second</a>'
    result = collect_broadcasts(repo, now=NOW, fetcher=source, sleep=lambda _: None)
    assert result['ambiguous'] == 1 and not repo._automatic
    calls = []
    def many(provider, url, **kwargs):
        calls.append(url)
        return url, ''.join(f'<a href="{URL.replace("NI2398958", "NI" + str(i))}">x</a>' for i in range(100))
    result = collect_broadcasts(repo, now=NOW, fetcher=many, sleep=lambda _: None,
                                settings=CollectionSettings(max_event_pages=2, max_discovery_pages=2))
    assert len(calls) <= len(PROVIDERS) * 4


def test_runtime_budget_keeps_time_for_every_provider():
    clock = [0]
    called = []
    def slow(provider, url, *, timeout, **kwargs):
        called.append(provider.name)
        clock[0] += timeout
        raise requests.Timeout()
    collect_broadcasts(repository(), now=NOW, fetcher=slow, monotonic=lambda: clock[0], sleep=lambda _: None,
                       settings=CollectionSettings(max_runtime=3))
    assert set(called) == {provider.name for provider in PROVIDERS} and clock[0] <= 3


def test_fresh_events_are_not_starved_by_reserved_rechecks():
    repo = repository()
    repo._automatic[42] = entry()
    fresh = {URL.replace('NI2398958', 'NI' + str(number)) for number in range(1000, 1006)}
    checked, dates = set(), set()
    def source(provider, url, **kwargs):
        if provider.name != 'Матч ТВ': raise SourceError('HTTP_503')
        if provider.url(url, event=True):
            checked.add(url)
            return url, HTML.replace(URL, url)
        dates.add(url)
        return url, ''.join(f'<a href="{link}">event</a>' for link in sorted(fresh))
    for hour in range(3):
        collect_broadcasts(repo, now=NOW + timedelta(hours=hour), fetcher=source, sleep=lambda _: None, dry_run=True,
                           settings=CollectionSettings(max_event_pages=3))
    assert fresh <= checked
    assert any('date=28-12-2026' in url for url in dates)
    assert any('date=29-12-2026' in url for url in dates)
