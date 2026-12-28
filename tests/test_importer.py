import copy
import importlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
from datetime import date

FIXTURE = Path(__file__).parents[1] / "data/fixtures/matches.json"


def test_recent_fetch_requests_only_the_date_window_without_separate_score_calls():
    from data.main import fetch_matches
    response = requests.Response()
    response.status_code = 200
    response._content = FIXTURE.read_bytes()
    with patch('requests.get', return_value=response) as get:
        assert len(fetch_matches('PL', base_url='https://example.org/v4/competitions', token='test',
                                 date_from=date(2026, 12, 18), date_to=date(2026, 12, 21))) == 1
    get.assert_called_once_with('https://example.org/v4/competitions/PL/matches', headers={'X-Auth-Token': 'test'},
                                timeout=20, params={'dateFrom': '2026-12-18', 'dateTo': '2026-12-21'})


@pytest.mark.parametrize('status,score,expected', [
    ('FINISHED', {'fullTime': {'home': 0, 'away': 0}, 'duration': 'REGULAR'},
     {'home': 0, 'away': 0, 'duration': 'REGULAR', 'penalties': None}),
    ('FINISHED', {'fullTime': {'home': 7, 'away': 6}, 'duration': 'PENALTY_SHOOTOUT', 'penalties': {'home': 6, 'away': 5}},
     {'home': 7, 'away': 6, 'duration': 'PENALTY_SHOOTOUT', 'penalties': {'home': 6, 'away': 5}}),
    ('AWARDED', {'fullTime': {'home': 3, 'away': 0}},
     {'home': 3, 'away': 0, 'duration': None, 'penalties': None}),
    ('FINISHED', None, None),
    ('FINISHED', {'fullTime': {'home': None, 'away': None}}, None),
    ('FINISHED', {'fullTime': {'home': 1, 'away': None}}, None),
    ('TIMED', {'fullTime': {'home': 0, 'away': 0}}, None),
    ('IN_PLAY', {'fullTime': {'home': 2, 'away': 1}}, None),
])
def test_champions_league_knockout_scores_and_missing_results(status, score, expected):
    from data.main import normalize_matches
    payload = json.loads(FIXTURE.read_text(encoding='utf-8'))
    payload['matches'][0].update(competition={'code': 'CL'}, matchday=None, status=status, score=score)
    match = normalize_matches(payload, 'CL')[0]
    assert match.competition_code == 'CL' and match.matchday is None
    assert match.finished_score == expected


@pytest.mark.parametrize('score', [
    [], {'fullTime': []}, {'fullTime': {'home': -1, 'away': 0}},
    {'fullTime': {'home': True, 'away': 0}}, {'fullTime': {'home': '2', 'away': 0}},
    {'fullTime': {'home': 2**63, 'away': 0}}, {'duration': 'UNKNOWN'},
    {'penalties': {'home': 1.5, 'away': 0}},
])
def test_malformed_result_cannot_replace_saved_data(score):
    from data.main import normalize_matches
    payload = json.loads(FIXTURE.read_text(encoding='utf-8'))
    payload['matches'][0].update(status='FINISHED', score=score)
    with pytest.raises(ValueError):
        normalize_matches(payload, 'PL')


def importer():
    # Import must never issue an HTTP request, even with no configured token.
    with patch("requests.get", side_effect=AssertionError("network during import")):
        return importlib.reload(importlib.import_module("data.main"))


def test_import_is_offline_and_normalization_keeps_all_matchdays():
    module = importer()
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    second = copy.deepcopy(payload["matches"][0])
    second.update(id=12346, matchday=18)
    payload["matches"].append(second)
    matches = module.normalize_matches(payload, "PL")
    assert [m.match_id for m in matches] == [12345, 12346]
    assert matches[0].kickoff_utc.isoformat() == "2026-12-18T21:30:00+00:00"
    assert matches[0].home_team == "Команда А"
    assert module.normalize_matches({"matches": []}, "PL") == []


def test_missing_opponent_and_kickoff():
    module = importer()
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["matches"][0].update(awayTeam={"name": None}, utcDate=None)
    match = module.normalize_matches(payload, "PL")[0]
    assert match.away_team == "Соперник уточняется"
    assert match.kickoff_utc is None


@pytest.mark.parametrize("field,value", [("id", -1), ("utcDate", "2026-12-18T21:30:00"), ("competition", {"code": "SA"})])
def test_rejects_bad_provider_data(field, value):
    module = importer()
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["matches"][0][field] = value
    with pytest.raises(ValueError):
        module.normalize_matches(payload, "PL")


def test_http_error_is_checked_before_json():
    module = importer()
    response = requests.Response()
    response.status_code = 401
    with patch("requests.get", return_value=response):
        with pytest.raises(requests.HTTPError):
            module.fetch_matches("PL", base_url="https://example.org", token="test")


@pytest.mark.parametrize("payload", [None, [], "maintenance", 123])
def test_invalid_json_root_is_a_validation_error(payload):
    with pytest.raises(ValueError):
        importer().normalize_matches(payload, "PL")


def test_cli_sample_reports_all_leagues_and_continues_after_failure(capsys):
    module = importer()
    payload = json.loads(FIXTURE.read_text(encoding='utf-8'))
    def fetch(league, **kwargs):
        if league == 'BL1':
            raise requests.Timeout('sensitive request context must not be logged')
        data = copy.deepcopy(payload)
        data['matches'][0]['competition']['code'] = league
        return module.normalize_matches(data, league)
    with patch('sys.argv', ['main.py', '--sample']), patch.object(module, 'load_dotenv'), patch.dict('os.environ', {'FOOTBALL_DATA_TOKEN': 'test'}), patch.object(module, 'fetch_matches', side_effect=fetch):
        assert module.main() == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(module.LEAGUES)
    assert lines[0].startswith('PL: 1 matches')
    assert '12345' in lines[0] and '2026-12-18T21:30:00Z' in lines[0]
    assert lines[1] == 'BL1: fetch/validation failed'
    assert lines[-1].startswith('CL: 1 matches')
    assert 'sensitive' not in '\n'.join(lines)


def test_combined_schedule_validates_leagues_and_global_ids():
    module = importer()
    payload = json.loads((FIXTURE.parent / 'broadcast-matches.json').read_text(encoding='utf-8'))
    assert [row.match_id for row in module.normalize_schedule(payload)] == [12345, 12346, 12347]
    payload['matches'][2]['id'] = 12345
    with pytest.raises(ValueError):
        module.normalize_schedule(payload)
    payload['matches'][2]['competition']['code'] = 'XX'
    with pytest.raises(ValueError):
        module.normalize_schedule(payload)


@pytest.mark.parametrize('field,value', [('id', 2**64), ('season', {'id': 2**64}), ('matchday', '17'), ('utcDate', '2200-01-01T00:00:00Z')])
def test_source_fields_fit_ydb_types(field, value):
    payload = json.loads(FIXTURE.read_text(encoding='utf-8'))
    payload['matches'][0][field] = value
    with pytest.raises(ValueError):
        importer().normalize_matches(payload, 'PL')
