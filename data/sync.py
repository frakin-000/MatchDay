"""One import implementation for the CLI and timer. Never logs request secrets."""

import json
import math
import os
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from data.main import DEFAULT_URL, LEAGUES, fetch_matches
from db.repository import ImportResult, StorageUnavailable, iso

IMPORT_CRON = '*/5 * * * ? *'


@dataclass(frozen=True)
class SyncSettings:
    token: str = field(repr=False)
    base_url: str = DEFAULT_URL
    request_timeout: float = 20
    max_runtime: float = 180
    retry_delay: float = 1
    date_from: date | None = None
    date_to: date | None = None

    def __post_init__(self):
        if not self.token or any(not math.isfinite(value) or value <= 0 for value in (self.request_timeout, self.max_runtime, self.retry_delay)):
            raise ValueError('Token and finite positive timeout settings required')
        if (self.date_from is None) != (self.date_to is None) or self.date_from is not None and self.date_from >= self.date_to:
            raise ValueError('A nonempty date range is required')

    @classmethod
    def from_env(cls):
        return cls(os.getenv('FOOTBALL_DATA_TOKEN', ''), os.getenv('URL_API') or DEFAULT_URL,
                   float(os.getenv('IMPORT_REQUEST_TIMEOUT', '20')), float(os.getenv('IMPORT_MAX_RUNTIME', '180')))


def _failure(exc):
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f'HTTP {exc.response.status_code}'
    if isinstance(exc, requests.Timeout):
        return 'timeout'
    if isinstance(exc, requests.RequestException):
        return 'connection_error'
    return 'invalid_provider_data'


def _retry_delay(exc, settings, now):
    if isinstance(exc, requests.HTTPError):
        response = exc.response
        if response is None or response.status_code not in (429,) and response.status_code < 500:
            return None
        if response.status_code == 429:
            value = response.headers.get('Retry-After')
            if value:
                try:
                    delay = float(value)
                    if math.isfinite(delay) and delay >= 0:
                        return delay
                except ValueError:
                    try:
                        when = parsedate_to_datetime(value)
                        return max(0, (when - now).total_seconds())
                    except (ValueError, TypeError, OverflowError):
                        pass
        return settings.retry_delay
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return settings.retry_delay
    return None


def run_sync(repository, settings: SyncSettings, leagues=LEAGUES, *, fetcher=None, monotonic=time.monotonic, sleep=time.sleep):
    if len(set(leagues)) != len(leagues) or any(league not in LEAGUES for league in leagues):
        raise ValueError('Unknown or duplicate leagues')
    fetcher = fetcher or fetch_matches
    deadline = monotonic() + settings.max_runtime
    results = {}
    requests_at = deque()
    date_filter = {'date_from': settings.date_from, 'date_to': settings.date_to} if settings.date_from else {}
    for league in leagues:
        attempt = datetime.now(timezone.utc)
        error = 'execution_budget_exhausted'
        rows = None
        for number in range(2):
            # Include retries in the free plan's rolling 10 calls/minute budget.
            now = monotonic()
            while requests_at and now - requests_at[0] >= 60:
                requests_at.popleft()
            if len(requests_at) >= 10:
                delay = 60 - (now - requests_at[0]) + 0.1
                if delay + 0.1 >= deadline - now:
                    break
                sleep(delay)
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            try:
                requests_at.append(monotonic())
                rows = fetcher(league, base_url=settings.base_url, token=settings.token, timeout=min(settings.request_timeout, remaining), **date_filter)
                break
            except (requests.RequestException, ValueError) as exc:
                error = _failure(exc)
                delay = _retry_delay(exc, settings, datetime.now(timezone.utc))
                if number == 1 or delay is None or delay + 0.1 >= deadline - monotonic():
                    break
                sleep(delay)
        try:
            if rows is None:
                results[league] = repository.record_failure(league, attempt, error)
            else:
                results[league] = repository.import_league(league, rows, attempted_at=attempt)
        except StorageUnavailable:
            results[league] = ImportResult(len(rows) if rows is not None else 0, 0, None, 'failed', 'storage_unavailable')
        except ValueError:
            try:
                results[league] = repository.record_failure(league, attempt, 'invalid_provider_data')
            except StorageUnavailable:
                results[league] = ImportResult(len(rows) if rows is not None else 0, 0, None, 'failed', 'storage_unavailable')
    return results


def summary(results):
    return [{'league': league, 'received': result.received, 'changed': result.changed,
             'lastSuccessAt': iso(result.last_success_at), 'state': result.state, 'error': result.error}
            for league, result in results.items()]


def print_summary(results):
    for row in summary(results):
        print(json.dumps(row, ensure_ascii=False))
