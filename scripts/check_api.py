"""Verify two real API processes against an isolated namespace in local YDB.

Run from the root: python -m scripts.check_api [--check-outage].
No provider network requests and no writes to the live matchday tables.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import requests

from data.cli import configure_stdout
from data.main import LEAGUES, normalize_schedule
from db.ydb_store import YdbSchedule, YdbSettings

ROOT = Path(__file__).resolve().parents[1]
TABLES = ('matches', 'sync_state', 'match_broadcasts', 'league_guides', 'auto_broadcasts')


def wait_for_api(session, process, url, params, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError('Verification API process exited; see its local log')
        try:
            response = session.get(url, params=params, timeout=3)
            if response.status_code == 200:
                return response
        except requests.RequestException:
            pass
        time.sleep(0.25)
    raise RuntimeError('Verification API did not become ready')


def save_example(directory, name, response):
    result = {'status': response.status_code, 'headers': {'Cache-Control': response.headers.get('Cache-Control')}, 'body': response.json()}
    (directory / (name + '.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port-a', type=int, default=8100)
    parser.add_argument('--port-b', type=int, default=8101)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'backend/examples')
    parser.add_argument('--check-outage', action='store_true', help="Temporarily stop/start this project's Docker YDB to verify 503 and recovery")
    args = parser.parse_args()
    if args.port_a == args.port_b:
        parser.error('Replica ports must differ')
    for port in (args.port_a, args.port_b):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', port))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    logs = ROOT / '.superpowers/sdd/04-api'
    logs.mkdir(parents=True, exist_ok=True)
    namespace = 'api_' + uuid.uuid4().hex
    repository = YdbSchedule(YdbSettings('grpc://localhost:2136', '/local', namespace))
    processes, handles = [], []
    initialized = False
    session = requests.Session()
    session.trust_env = False  # Localhost requests must not go through a configured external proxy.
    params = {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}
    try:
        repository.initialize_schema()
        initialized = True
        fixture = normalize_schedule(json.loads((ROOT / 'data/fixtures/broadcast-matches.json').read_text(encoding='utf-8')))
        for league in LEAGUES:
            rows = [match for match in fixture if match.competition_code == league]
            if rows:
                repository.import_league(league, rows)
        repository.apply_catalog(ROOT / 'data/fixtures/broadcasts.ru.json')
        version = 'plan4-check'
        for replica, port in (('A', args.port_a), ('B', args.port_b)):
            env = dict(os.environ, MATCHDAY_DEMO='0', YDB_ENDPOINT='grpc://localhost:2136', YDB_DATABASE='/local',
                       YDB_TABLE_PREFIX=namespace, REPLICA_ID=replica, BACKEND_VERSION=version, PYTHONIOENCODING='utf-8')
            output = (logs / f'replica-{replica}.log').open('w', encoding='utf-8')
            handles.append(output)
            process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', str(port)],
                                       cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            processes.append(process)
        urls = [f'http://127.0.0.1:{port}/api/matches' for port in (args.port_a, args.port_b)]
        responses = [wait_for_api(session, process, url, params) for process, url in zip(processes, urls)]
        a, b = [response.json() for response in responses]
        assert a['replicaId'] == 'A' and b['replicaId'] == 'B'
        assert a['backendVersion'] == b['backendVersion'] == version
        assert a['matches'] == b['matches'] and a['sync'] == b['sync']
        assert [row['id'] for row in a['matches']] == [12345, 12346, 12347]
        assert set(a['sync']) == set(LEAGUES)
        assert [row['broadcast']['kind'] if row['broadcast'] else None for row in a['matches']] == ['match', 'guide', None]
        assert all(response.headers['Cache-Control'] == 'no-store' for response in responses)
        save_example(args.output_dir, 'normal', responses[0])
        save_example(args.output_dir, 'replica-b', responses[1])
        empty = session.get(urls[0], params={**params, 'date': '2026-12-18'}, timeout=15)
        assert empty.status_code == 200 and empty.json()['matches'] == []
        assert empty.json()['nextMatchDate'] == '2026-12-19'
        save_example(args.output_dir, 'empty', empty)
        invalid = session.get(urls[0], params={**params, 'league': 'XX'}, timeout=15)
        assert invalid.status_code == 422 and invalid.headers['Cache-Control'] == 'no-store'
        save_example(args.output_dir, 'validation-error', invalid)
        schema = session.get(urls[0].replace('/api/matches', '/openapi.json'), timeout=15).json()
        assert '$ref' in schema['paths']['/api/matches']['get']['responses']['200']['content']['application/json']['schema']
        print('Two processes: A/B, same version, identical saved matches and sync, no-store; empty 200 and invalid 422 OK')
        if args.check_outage:
            try:
                subprocess.run(['docker', 'compose', 'stop', 'ydb'], cwd=ROOT, check=True)
                offline = session.get(urls[0], params=params, timeout=45)
                assert offline.status_code == 503 and offline.headers['Cache-Control'] == 'no-store'
                save_example(args.output_dir, 'unavailable', offline)
                print('Stopped local YDB: 503 + no-store OK')
            finally:
                subprocess.run(['docker', 'compose', 'start', 'ydb'], cwd=ROOT, check=True)
            recovered = wait_for_api(session, processes[0], urls[0], params, timeout=60)
            assert recovered.json()['matches'] == a['matches']
            print('Same API process after YDB recovery: 200 and identical matches OK')
        print(f'Examples saved to {args.output_dir}')
        return 0
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)
        for output in handles:
            output.close()
        session.close()
        try:
            if initialized:
                for table in TABLES:
                    repository.pool.execute_with_retries(f'DROP TABLE `{repository.path}/{table}`;', retry_settings=repository.retries)
                repository.driver.scheme_client.remove_directory(repository.path)
        finally:
            repository.close()


if __name__ == '__main__':
    raise SystemExit(main())
