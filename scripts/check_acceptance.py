"""Plan-7 rehearsal in the dedicated localhost:2140 YDB; never touches matchday tables."""

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from data.cli import configure_stdout
from data.main import LEAGUES, normalize_schedule
from data.sync import SyncSettings, run_sync
from db.ydb_store import YdbSchedule, YdbSettings
from scripts.acceptance_data import seed, payload
from scripts.check_api import wait_for_api

ROOT = Path(__file__).parents[1]
CONTAINER = 'matchday-acceptance-ydb'


def main():
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serve', action='store_true', help='Keep A/B alive for browser checks until Ctrl+C')
    args = parser.parse_args()
    label = subprocess.check_output(['docker', 'inspect', CONTAINER, '--format', '{{index .Config.Labels "matchday.purpose"}}'], text=True).strip()
    if label != 'acceptance':
        raise ValueError('Refusing to stop a container without the acceptance label')
    namespace = 'acceptance_' + uuid.uuid4().hex
    output = ROOT / '.build/acceptance'
    output.mkdir(parents=True, exist_ok=True)
    repo = YdbSchedule(YdbSettings('grpc://localhost:2140', '/local', namespace))
    processes, logs, checks = [], [], []
    session = requests.Session()
    session.trust_env = False
    params = {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}
    urls = ['http://127.0.0.1:8230/api/matches', 'http://127.0.0.1:8231/api/matches']

    def read(date='2026-12-19', league=None, tz='Asia/Yekaterinburg'):
        response = session.get(urls[0], params={'date': date, 'tz': tz, **({'league': league} if league else {})}, timeout=40)
        assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
        return response.json()

    def passed(name, evidence):
        checks.append({'scenario': name, 'status': 'passed', 'evidence': evidence})
        print(name + ': passed', flush=True)

    try:
        repo.initialize_schema()
        originals = seed(repo)
        for replica, port in (('A', 8230), ('B', 8231)):
            env = dict(os.environ, YDB_ENDPOINT='grpc://localhost:2140', YDB_DATABASE='/local',
                       YDB_TABLE_PREFIX=namespace, REPLICA_ID=replica, PYTHONIOENCODING='utf-8')
            log = (output / (replica + '.log')).open('w', encoding='utf-8')
            logs.append(log)
            processes.append(subprocess.Popen([sys.executable, '-m', 'uvicorn', 'scripts.serve_acceptance:factory', '--factory',
                              '--host', '127.0.0.1', '--port', str(port)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0))
        a, b = [wait_for_api(session, process, url, params).json() for process, url in zip(processes, urls)]
        assert a['matches'] == b['matches'] and (a['replicaId'], b['replicaId']) == ('A', 'B')
        assert a['backendVersion'] == b['backendVersion'] == 'acceptance-7'
        assert len(a['matches']) == len(originals) - 1
        passed('two_replicas_seeded_games', {'namespace': namespace, 'dayMatches': len(a['matches']), 'versions': 'acceptance-7'})
        for league in LEAGUES:
            filtered = read(league=league)
            assert filtered['matches'] and all(row['league'] == league for row in filtered['matches'])
        passed('all_league_filters', list(LEAGUES))
        ids = {row['id'] for row in a['matches']}
        assert 12347 in ids and 12348 not in ids
        assert 12345 not in {row['id'] for row in read(tz='UTC')['matches']}
        assert 12345 in {row['id'] for row in read('2026-12-18', tz='UTC')['matches']}
        links = {row['id']: row['broadcast'] for row in a['matches']}
        assert links[12345]['kind'] == 'match' and links[12346]['kind'] == 'guide' and links[12347] is None
        passed('midnights_same_id_and_three_link_states', [12345, 12346, 12347, 12348])
        assert read('2026-12-18', 'PL')['nextMatchDate'] == '2026-12-19'
        assert read('2026-12-21', 'PL')['nextMatchDate'] is None
        passed('empty_before_and_after', {'before': '2026-12-18', 'after': '2026-12-21'})
        pl = [row for row in originals if row.competition_code == 'PL']
        assert repo.import_league('PL', pl).changed == 0
        moved = [replace(row, kickoff_utc=row.kickoff_utc + timedelta(days=1)) if row.match_id == 12345 else row for row in pl]
        assert repo.import_league('PL', moved).changed == 1
        assert 12345 not in {row['id'] for row in read()['matches']}
        changed = next(row for row in read('2026-12-20')['matches'] if row['id'] == 12345)
        assert changed['broadcast'] == links[12345]
        passed('repeat_import_move_and_preserved_link', {'changed': 1, 'matchId': 12345})

        def provider(league, **kwargs):
            if league == 'PD':
                raise requests.Timeout('simulated provider outage')
            return normalize_schedule(payload(league))

        previous = read()['sync']['PD']['lastSuccessAt']
        results = run_sync(repo, SyncSettings(token='local-test', retry_delay=0.01), fetcher=provider)
        sync = read()['sync']
        assert results['PD'].state == 'failed' and sync['PD']['lastSuccessAt'] == previous
        assert all(sync[league]['state'] == 'ok' for league in LEAGUES if league != 'PD')
        passed('one_provider_failure_preserves_success', sync)
        repo.pool.execute_with_retries(f"DELETE FROM `{repo.path}/matches` WHERE competition_code='PD'; DELETE FROM `{repo.path}/sync_state` WHERE league='PD';")
        assert read()['sync']['PD'] == {'state': 'pending', 'lastSuccessAt': None}
        repo.record_failure('PD', datetime.now(timezone.utc), 'timeout')
        assert read()['sync']['PD'] == {'state': 'failed', 'lastSuccessAt': None}
        passed('pending_and_first_failure', 'No invented success timestamp')
        for league in LEAGUES:
            repo.import_league(league, normalize_schedule(payload(league)))
        try:
            subprocess.run(['docker', 'stop', '--time', '20', CONTAINER], check=True, capture_output=True)
            failed = session.get(urls[0], params=params, timeout=45)
            assert failed.status_code == 503 and failed.headers['Cache-Control'] == 'no-store'
        finally:
            subprocess.run(['docker', 'start', CONTAINER], check=True, capture_output=True)
        recovered = wait_for_api(session, processes[0], urls[0], params, timeout=90).json()
        assert recovered['matches'] == a['matches']
        passed('real_database_stop_start_same_api_and_data', {'failure': 503, 'recovery': 200, 'matches': len(originals) - 1})
        result = {'fixtureDate': '2026-12-19', 'timezone': 'Asia/Yekaterinburg', 'seeded': len(originals), 'checks': checks,
                  'browserUrl': 'http://127.0.0.1:8230/?date=2026-12-19&tz=Asia%2FYekaterinburg', 'namespace': namespace}
        (output / 'result.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
        print('READY: ' + result['browserUrl'], flush=True)
        if args.serve:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)
        for log in logs:
            log.close()
        try:
            for table in ('matches', 'sync_state', 'match_broadcasts', 'league_guides', 'auto_broadcasts'):
                repo.pool.execute_with_retries(f'DROP TABLE IF EXISTS `{repo.path}/{table}`;')
            repo.driver.scheme_client.remove_directory(repo.path)
        finally:
            repo.close()


if __name__ == '__main__':
    main()
