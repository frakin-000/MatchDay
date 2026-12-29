"""Public broadcaster metadata only. Never fetches players, streams or browser challenges."""

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import requests

MSK = ZoneInfo('Europe/Moscow')
MONTHS = {'января': 1, 'янв': 1, 'февраля': 2, 'фев': 2, 'марта': 3, 'мар': 3,
          'апреля': 4, 'апр': 4, 'мая': 5, 'май': 5, 'июня': 6, 'июн': 6,
          'июля': 7, 'июл': 7, 'августа': 8, 'авг': 8, 'сентября': 9, 'сен': 9,
          'октября': 10, 'окт': 10, 'ноября': 11, 'ноя': 11, 'декабря': 12, 'дек': 12}


@dataclass(frozen=True)
class Provider:
    name: str
    host: str
    event_pattern: str
    leagues: tuple[str, ...]
    calendars: tuple[str, ...]

    def url(self, value: str, *, base=None, event=False) -> str | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            parsed = urlsplit(urljoin(base or f'https://{self.host}/', value))
            if (parsed.scheme != 'https' or parsed.hostname != self.host or parsed.username is not None
                    or parsed.password is not None or parsed.port not in (None, 443)
                    or '\\' in value or any(char.isspace() for char in value)
                    or '..' in parsed.path.split('/')):
                return None
            if event and not re.fullmatch(self.event_pattern, parsed.path):
                return None
            return urlunsplit(('https', self.host, parsed.path, '' if event else parsed.query, ''))
        except ValueError:
            return None


PROVIDERS = (
    Provider('Sportcast', 'sportcast.online', r'/event/[a-z0-9_-]+', ('PL',), ('https://sportcast.online/sport/football',)),
    Provider('Okko', 'okko.sport', r'/sport/live_event/[a-z0-9-]+', ('BL1', 'FL1', 'CL'),
             ('https://okko.sport/sport/calendar', 'https://okko.sport/sitemap.xml')),
    Provider('Матч ТВ', 'matchtv.ru', r'/football/(?:italy|spain)/matchtvvideo_NI\d+_translation_[A-Za-z0-9_]+',
             ('SA', 'PD'), ('https://matchtv.ru/football/jevropa/live',)),
)


@dataclass(frozen=True)
class Candidate:
    provider: str
    url: str
    league: str
    home: str
    away: str
    starts_at: datetime
    broadcast_start: bool = False
    corroborating_teams: tuple[str, str] | None = None


class SourceError(ValueError):
    pass


class Page(HTMLParser):
    def __init__(self, content):
        super().__init__(convert_charrefs=True)
        self.headings, self.text, self.anchors, self.documents = [], [], [], []
        self._heading = None
        self._anchor = None
        self._script = None
        self._skip = 0
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self._skip += 1
        if tag == 'script' and attrs.get('type') in ('application/ld+json', 'application/json'):
            self._script = []
        if tag == 'h1':
            self._heading = []
        if tag == 'a' and attrs.get('href'):
            self._anchor = [attrs['href'], []]
        if tag == 'meta' and attrs.get('name') == 'description':
            self.text.append(attrs.get('content', ''))

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self._skip = max(0, self._skip - 1)
        if tag == 'script' and self._script is not None:
            try:
                self.documents.append(json.loads(''.join(self._script)))
            except (ValueError, RecursionError):
                pass
            self._script = None
        if tag == 'h1' and self._heading is not None:
            self.headings.append(' '.join(self._heading))
            self._heading = None
        if tag == 'a' and self._anchor is not None:
            self.anchors.append((self._anchor[0], ' '.join(self._anchor[1])))
            self._anchor = None

    def handle_data(self, value):
        if self._script is not None:
            self._script.append(value)
        if self._skip or not value.strip():
            return
        value = ' '.join(value.split())
        self.text.append(value)
        if self._heading is not None:
            self._heading.append(value)
        if self._anchor is not None:
            self._anchor[1].append(value)


def objects(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from objects(item)
    elif isinstance(value, list):
        for item in value:
            yield from objects(item)


def discover(provider, url, content):
    """Follow only public, same-provider event pages or sitemap children."""
    if content.lstrip().startswith('<?xml') or '<urlset' in content[:400] or '<sitemapindex' in content[:400]:
        try:
            root = ElementTree.fromstring(content)
            links = [node.text for node in root.iter() if node.tag.rsplit('}', 1)[-1] == 'loc' and node.text]
        except ElementTree.ParseError as exc:
            raise SourceError('invalid_sitemap') from exc
    else:
        page = Page(content)
        links = [href for href, _ in page.anchors]
        links += [item['url'] for doc in page.documents for item in objects(doc) if isinstance(item.get('url'), str)]
    events, maps = set(), set()
    for link in links:
        event = provider.url(link, base=url, event=True)
        if event:
            events.add(event)
        else:
            child = provider.url(link, base=url)
            if child and urlsplit(child).path.endswith('.xml'):
                maps.add(child)
    return events, maps


def league_from(value, provider):
    value = value.casefold()
    patterns = {'PL': ('премьер-лига', 'премьер лига', 'epl', 'premier league'),
                'BL1': ('bundesliga', 'бундеслига'), 'FL1': ('ligue-1', 'ligue 1', 'лига 1'),
                'CL': ('champions-league', 'champions league', 'лига чемпионов'),
                'SA': ('чемпионат италии', 'серия а', '/italy/'),
                'PD': ('чемпионат испании', 'ла лига', '/spain/')}
    found = [league for league in provider.leagues if any(word in value for word in patterns[league])]
    return found[0] if len(found) == 1 else None


def russian_dates(text):
    pattern = r'(?<!\d)(\d{1,2})\s+(' + '|'.join(MONTHS) + r')\.?\s+(20\d{2})(?!\d)'
    dates = set()
    for day, month, year in re.findall(pattern, text.casefold()):
        try:
            dates.add(datetime(int(year), MONTHS[month], int(day)).date())
        except ValueError:
            continue
    return dates


def parse_candidate(provider, url, content):
    url = provider.url(url, event=True)
    if not url:
        raise SourceError('not_event_url')
    page = Page(content)
    if len(set(page.headings)) != 1:
        raise SourceError('missing_or_ambiguous_heading')
    heading = page.headings[0]
    league = league_from(heading + ' ' + url, provider)
    if not league:
        raise SourceError('unknown_competition')
    title = re.sub(r'^Смотреть онлайн\s+', '', heading, flags=re.I)
    title = re.split(r':\s*смотреть|\s+прямой эфир|\.\s*Чемпионат', title, maxsplit=1, flags=re.I)[0]
    teams = re.split(r'\s+[—–-]\s+', title)
    if len(teams) != 2 or not all(teams):
        raise SourceError('missing_teams')
    # Structured events must name both teams and carry an explicit UTC offset.
    structured = set()
    for document in page.documents:
        for item in objects(document):
            if item.get('@type') not in ('SportsEvent', 'SoccerEvent'):
                continue
            try:
                home, away = item['homeTeam']['name'], item['awayTeam']['name']
                stamp = datetime.fromisoformat(item['startDate'].replace('Z', '+00:00'))
                if stamp.tzinfo is not None and isinstance(home, str) and isinstance(away, str):
                    structured.add((home, away, stamp.astimezone(timezone.utc)))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    if len(structured) > 1:
        raise SourceError('conflicting_event_metadata')
    text = '\n'.join(page.text)
    stamps = set()
    if provider.name == 'Okko':
        # Restrict metadata to the description, excluding recommendations and news.
        description = text.rsplit('Описание', 1)[-1] if 'Описание' in text else ''
        dates = russian_dates(description)
        times = set(re.findall(r'Начало матча\s*[—–-]\s*(?:в\s+)?(\d{1,2}:\d{2})\s+по московскому времени', description))
        if len(dates) == len(times) == 1:
            stamps.add(datetime.combine(next(iter(dates)), datetime.strptime(next(iter(times)), '%H:%M').time(), MSK))
    elif provider.name == 'Sportcast':
        dated_slug = re.search(r'_(\d{6})$', url)
        times = set(re.findall(r'(?:СЕГОДНЯ|ЗАВТРА|\d{1,2}\s+[а-я]+)[,\s]+(\d{1,2}:\d{2})', text, re.I))
        if dated_slug and len(times) == 1 and 'UTC+3' in text:
            try:
                day = datetime.strptime(dated_slug[1], '%d%m%y').date()
                stamps.add(datetime.combine(day, datetime.strptime(next(iter(times)), '%H:%M').time(), MSK))
            except ValueError:
                pass
    else:
        # Match TV labels the start of the broadcast, commonly five minutes before kickoff.
        for href, label in page.anchors:
            if provider.url(href, base=url, event=True) != url:
                continue
            dates, times = russian_dates(label), re.findall(r'(?<!\d)(\d{1,2}:\d{2})(?!\d)', label)
            if len(dates) == len(times) == 1:
                stamps.add(datetime.combine(next(iter(dates)), datetime.strptime(times[0], '%H:%M').time(), MSK))
    if structured:
        home, away, stamp = next(iter(structured))
        if stamps and (len(stamps) != 1 or next(iter(stamps)) != stamp):
            raise SourceError('conflicting_event_metadata')
        return Candidate(provider.name, url, league, teams[0], teams[1], stamp,
                         corroborating_teams=(home, away))
    if len(stamps) != 1:
        raise SourceError('missing_or_conflicting_start_time')
    stamp = next(iter(stamps)).astimezone(timezone.utc)
    return Candidate(provider.name, url, league, teams[0], teams[1], stamp, provider.name == 'Матч ТВ')


def fetch_page(provider, url, *, timeout=10, session=None):
    """Bounded HTML requests with same-host redirects and no challenge solving."""
    if session is None:
        with requests.Session() as owned:
            return fetch_page(provider, url, timeout=timeout, session=owned)
    deadline = time.monotonic() + timeout
    for _ in range(4):
        url = provider.url(url)
        if not url:
            raise SourceError('unsafe_source_url')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SourceError('request_budget_exhausted')
        with session.get(url, timeout=remaining, allow_redirects=False, stream=True,
                         headers={'User-Agent': 'MatchDay/0.9 broadcaster metadata collector'}) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = provider.url(response.headers.get('Location', ''), base=url)
                continue
            if response.status_code != 200:
                raise SourceError(f'HTTP_{response.status_code}')
            kind = response.headers.get('Content-Type', '').split(';')[0].strip()
            if kind not in ('text/html', 'application/xhtml+xml', 'application/xml', 'text/xml', 'text/plain', 'application/json'):
                raise SourceError('unsupported_content_type')
            body = bytearray()
            for block in response.iter_content(65536):
                if time.monotonic() >= deadline:
                    raise SourceError('request_budget_exhausted')
                body.extend(block)
                if len(body) > 3 * 1024 * 1024:
                    raise SourceError('page_too_large')
            content = body.decode('utf-8-sig', errors='strict')
            if any(marker in content.lower() for marker in ('js-challenge-loader', 'servicepipe.tech/', 'g-recaptcha')):
                raise SourceError('browser_challenge')
            return url, content
    raise SourceError('too_many_redirects')
