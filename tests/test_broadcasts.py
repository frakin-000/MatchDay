import copy
import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from data.broadcasts import CatalogError, load_catalog, validate_catalog
from data.main import normalize_matches
from db.memory import MemorySchedule

ROOT = Path(__file__).parents[1]


def match():
    return normalize_matches(json.loads((ROOT / 'data/fixtures/matches.json').read_text(encoding='utf-8')), 'PL')[0]


def catalog():
    return {
        'matches': [{'matchId': 12345, 'region': 'RU', 'provider': 'Тестовый вещатель', 'url': 'https://example.org/events/12345', 'checkedOn': '2026-12-15'}],
        'guides': [{'league': 'PL', 'region': 'RU', 'provider': 'Тестовая программа', 'url': 'https://example.org/guide', 'validFrom': '2026-12-19', 'validTo': '2026-12-19', 'sourceUrl': 'https://example.org/rights', 'checkedOn': '2026-12-15'}],
    }


def test_priority_match_then_guide_then_none_uses_moscow_date():
    payload = catalog()
    # 18 Dec 21:30 UTC is already 19 Dec in Moscow.
    assert validate_catalog(payload, {12345}).select(match()) == {'kind': 'match', 'provider': 'Тестовый вещатель', 'url': 'https://example.org/events/12345'}
    payload['matches'] = []
    assert validate_catalog(payload, {12345}).select(match()) == {'kind': 'guide', 'provider': 'Тестовая программа', 'url': 'https://example.org/guide'}
    payload['guides'] = []
    assert validate_catalog(payload, {12345}).select(match()) is None


@pytest.mark.parametrize('day,expected', [('2026-12-18T20:59:59+00:00', None), ('2026-12-18T21:00:00+00:00', 'guide'), ('2026-12-19T20:59:59+00:00', 'guide'), ('2026-12-19T21:00:00+00:00', None)])
def test_guide_period_is_inclusive_in_moscow(day, expected):
    from dataclasses import replace
    payload = catalog()
    payload['matches'] = []
    result = validate_catalog(payload, {12345}).select(replace(match(), kickoff_utc=datetime.fromisoformat(day)))
    assert (result['kind'] if result else None) == expected


@pytest.mark.parametrize('field,value', [
    ('url', 'http://example.org/event'), ('url', 'javascript:alert(1)'), ('url', 'https://user:pass@example.org/event'),
    ('url', 'https://example.org/\nattack'), ('url', 123), ('provider', ''), ('provider', True),
    ('matchId', True), ('matchId', '12345'), ('matchId', -1), ('matchId', 99999),
    ('region', 'US'), ('checkedOn', '2026-02-30'), ('checkedOn', '20261215'),
])
def test_invalid_match_entries_are_rejected(field, value):
    payload = catalog()
    payload['matches'][0][field] = value
    with pytest.raises(CatalogError):
        validate_catalog(payload, {12345})


@pytest.mark.parametrize('field,value', [('league', 'XX'), ('sourceUrl', 'http://example.org/rights'), ('validFrom', '2026-12-20'), ('validTo', None)])
def test_invalid_guides_are_rejected(field, value):
    payload = catalog()
    payload['guides'][0][field] = value
    with pytest.raises(CatalogError):
        validate_catalog(payload, {12345})


@pytest.mark.parametrize('key', ['matches', 'guides'])
def test_duplicate_keys_are_rejected(key):
    payload = catalog()
    payload[key].append(copy.deepcopy(payload[key][0]))
    with pytest.raises(CatalogError):
        validate_catalog(payload, {12345})


def test_overlapping_periods_are_rejected_but_adjacent_days_allowed():
    payload = catalog()
    second = copy.deepcopy(payload['guides'][0])
    second.update(validFrom='2026-12-18', validTo='2026-12-19')
    payload['guides'].append(second)
    with pytest.raises(CatalogError):
        validate_catalog(payload, {12345})
    second['validTo'] = '2026-12-18'
    assert len(validate_catalog(payload, {12345}).guides) == 2


@pytest.mark.parametrize('payload', [None, [], {}, {'matches': [], 'guides': None}, {'matches': [], 'guides': [], 'typo': 1}])
def test_invalid_catalog_shape(payload):
    with pytest.raises(CatalogError):
        validate_catalog(payload, set())


def test_invalid_file_preserves_published_catalog_and_empty_file_clears(tmp_path):
    store = MemorySchedule()
    store.import_league('PL', [match()])
    path = tmp_path / 'catalog.json'
    path.write_text(json.dumps(catalog()), encoding='utf-8')
    store.apply_catalog(path)
    with TestClient(create_app(store)) as client:
        params = {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}
        def broadcast():
            return client.get('/api/matches', params=params).json()['matches'][0]['broadcast']
        assert broadcast()['kind'] == 'match'
        for bad in ['{', '', '{"matches": [], "matches": [], "guides": []}']:
            path.write_text(bad, encoding='utf-8')
            with pytest.raises(CatalogError):
                store.apply_catalog(path)
            assert broadcast()['kind'] == 'match'
        path.write_text(json.dumps({'matches': [], 'guides': catalog()['guides']}), encoding='utf-8')
        store.apply_catalog(path)
        assert broadcast()['kind'] == 'guide'
        path.write_text('{"matches": [], "guides": []}', encoding='utf-8')
        store.apply_catalog(path)
        assert broadcast() is None


def test_missing_catalog_is_not_an_empty_catalog(tmp_path):
    with pytest.raises(CatalogError):
        load_catalog(tmp_path / 'missing.json', set())


def test_demo_exposes_all_three_broadcast_states():
    with TestClient(create_app(demo=True)) as client:
        data = client.get('/api/matches', params={'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}).json()
        assert [(row['id'], row['broadcast']['kind'] if row['broadcast'] else None) for row in data['matches']] == [(12345, 'match'), (12346, 'guide'), (12347, None)]


def test_import_updates_time_without_losing_direct_link(tmp_path):
    from dataclasses import replace
    store = MemorySchedule()
    store.import_league('PL', [match()])
    path = tmp_path / 'catalog.json'
    path.write_text(json.dumps(catalog()), encoding='utf-8')
    store.apply_catalog(path)
    store.import_league('PL', [replace(match(), kickoff_utc=datetime.fromisoformat('2026-12-21T21:30:00+00:00'))])
    with TestClient(create_app(store)) as client:
        data = client.get('/api/matches', params={'date': '2026-12-22', 'tz': 'Europe/Moscow'}).json()
        assert data['matches'][0]['broadcast']['kind'] == 'match'


def test_validation_cli_accepts_fixture_and_rejects_missing_file():
    import subprocess
    import sys
    command = [sys.executable, '-m', 'data.validate_broadcasts', '--schedule', str(ROOT / 'data/fixtures/broadcast-matches.json')]
    result = subprocess.run([*command, str(ROOT / 'data/fixtures/broadcasts.ru.json')], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stderr
    assert '1 match' in result.stdout and '1 guide' in result.stdout
    result = subprocess.run([*command, 'missing-catalog.json'], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 2
    assert 'Traceback' not in result.stderr
