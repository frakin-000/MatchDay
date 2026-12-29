"""Yandex CLI deployment engine used by the PowerShell entry points."""

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests
from dotenv import dotenv_values

from data.cli import configure_stdout
from data.main import LEAGUES
from data.sync import IMPORT_CRON
from data.collect_broadcasts import BROADCAST_CRON
from db.deadline import Deadline
from scripts.cloud_artifacts import build_site, function_package, gateway_spec, load_config, bucket_policy

ROOT = Path(__file__).resolve().parents[1]


def system_ca_bundle(path):
    certificates = ssl.create_default_context().get_ca_certs(binary_form=True)
    if not certificates:
        raise ValueError('System trust store is empty')
    path = Path(path)
    path.write_text(''.join(ssl.DER_cert_to_PEM_cert(cert) for cert in certificates), encoding='ascii')
    return path


def execute(command, *, input_text=None, env=None, step='command', capture=True):
    result = subprocess.run(command, cwd=ROOT, input=input_text, env=env, text=True, encoding='utf-8',
                            errors='replace', capture_output=capture)
    diagnostic_error = capture and re.search(r'(?m)^ERROR:', (result.stderr or '') + (result.stdout or ''))
    if result.returncode or diagnostic_error:
        # Commands receiving a secret never echo their payload or their error output.
        detail = '' if input_text is not None or not capture else result.stderr[-2500:]
        raise RuntimeError(f'{step} failed (exit {result.returncode}). {detail}')
    return (result.stdout or '').strip() if capture else ''


class Cloud:
    def __init__(self, path):
        self.config = load_config(path)
        self.folder = self.config['folderId']
        self.prefix = self.config['prefix']
        self.work = ROOT / '.build' / self.folder
        self.work.mkdir(parents=True, exist_ok=True)
        self.state_path = self.work / 'state.json'
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.version = self.config.get('version') or execute(['git', 'rev-parse', '--short', 'HEAD'])
        folder = self.yc('resource-manager', 'folder', 'get', '--id', self.folder)
        if folder['id'] != self.folder or folder['name'] != 'matchday':
            raise ValueError('Deployment requires the configured matchday folder')

    def yc(self, *args, decode=True, input_text=None):
        step = ' '.join(args[:4])
        text = execute(['yc', *map(str, args), '--profile', self.config['profile'], '--folder-id', self.config['folderId'],
                        '--endpoint', 'api.cloud.yandex.net:443', '--format', 'json'], input_text=input_text, step=step)
        return json.loads(text) if decode and text else text

    def save(self):
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding='utf-8')

    def iam_token(self):
        value = self.yc('iam', 'create-token')['iam_token']
        if not isinstance(value, str) or not value or not value.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in value):
            raise ValueError('Invalid IAM token response')
        return value

    def ensure(self, group, name, *options):
        resources = self.yc(*group, 'list')
        resources = resources if isinstance(resources, list) else resources.get('buckets', [])
        matches = [resource for resource in resources if resource.get('name') == name]
        if len(matches) > 1:
            raise ValueError(f'Ambiguous resource name: {name}')
        if matches:
            resource = matches[0]
        else:
            print(f'Creating {" ".join(group)}: {name}', flush=True)
            resource = self.yc(*group, 'create', '--name', name, *options)
        if resource.get('folder_id', self.config['folderId']) != self.config['folderId']:
            raise ValueError(f'Resource outside configured folder: {name}')
        return resource

    def grant(self, group, resource, role, account):
        bindings = self.yc(*group, 'list-access-bindings', resource)
        rows = bindings if isinstance(bindings, list) else bindings.get('access_bindings', [])
        if any(row['role_id'] == role and row['subject'] == {'type': 'serviceAccount', 'id': account} for row in rows):
            return
        self.yc(*group, 'add-access-binding', resource, '--role', role, '--subject', 'serviceAccount:' + account)

    def discover(self):
        """Rebuild the nonsecret cache from project names in a fresh checkout."""
        databases = self.yc('ydb', 'database', 'list')
        database = next((row for row in databases if row['name'] == self.prefix), None)
        if database is None or database.get('folder_id', self.folder) != self.folder:
            raise ValueError('Project YDB not found; run Deploy-All.ps1 first')
        from urllib.parse import parse_qs
        endpoint = urlsplit(database['endpoint'])
        self.state.update(databaseId=database['id'], ydbEndpoint=f'grpcs://{endpoint.netloc}', ydbDatabase=parse_qs(endpoint.query)['database'][0])
        accounts = self.yc('iam', 'service-account', 'list')
        self.state['accounts'] = {name: next(row['id'] for row in accounts if row['name'] == self.prefix + '-' + name)
                                  for name in ('api', 'router', 'importer', 'gateway', 'timer')}
        self.state['registryId'] = next(row['id'] for row in self.yc('container', 'registry', 'list') if row['name'] == self.prefix)
        replicas = self.yc('serverless', 'container', 'list')
        self.state['replicas'] = {name: {**self.state.get('replicas', {}).get(name, {}), 'id': row['id'], 'url': row['url']}
                                   for name in ('A', 'B') for row in replicas if row['name'] == self.prefix + '-' + name.lower()}
        functions = self.yc('serverless', 'function', 'list')
        self.state['functions'] = {name: {**self.state.get('functions', {}).get(name, {}), 'id': row['id']}
                                    for name, suffix in (('router', 'router'), ('import_schedule', 'import'), ('collect_broadcasts', 'broadcasts'))
                                    for row in functions if row['name'] == self.prefix + '-' + suffix}
        self.configure_logging()
        self.save()

    def configure_logging(self):
        # New customers use Monium; Cloud Logging's retired read/write APIs return Unavailable.
        # Resource log delivery remains enabled with the documented folder integration.
        self.state.update(logGroupId=None, loggingBackend='monium', logProject='folder__' + self.folder)
        self.state.pop('loggingNote', None)
        print('Resource logs: https://monium.yandex.cloud/projects/' + self.state['logProject'] + '/logs', flush=True)

    def log_options(self):
        return ['--log-group-id', self.state['logGroupId']] if self.state.get('logGroupId') else ['--log-folder-id', self.folder]

    def configure_bucket(self):
        bucket = self.yc('storage', 'bucket', 'get', '--name', self.config['bucketName'])
        if bucket['folder_id'] != self.folder:
            raise ValueError('Bucket must belong to matchday folder')
        subject = self.yc('iam', 'whoami')
        if isinstance(subject, str):
            ids = re.findall(r'(?<![A-Za-z0-9])[a-z0-9]{20}(?![A-Za-z0-9])', subject)
            if len(ids) != 1:
                raise ValueError('Unable to identify publisher from yc iam whoami')
            publisher = ids[0]
        else:
            publisher = subject['id']
        policy = bucket_policy(self.config['bucketName'], self.state['accounts']['gateway'], publisher)
        policy_file = self.work / 'bucket-policy.json'
        policy_file.write_text(json.dumps(policy), encoding='utf-8')
        self.yc('storage', 'bucket', 'update', '--name', self.config['bucketName'], '--policy-from-file', str(policy_file))
        self.configure_bucket_reader()

    def configure_bucket_reader(self):
        """Grant access on this bucket before removing the legacy folder grant."""
        bucket = self.yc('storage', 'bucket', 'get', '--name', self.config['bucketName'])
        if bucket['folder_id'] != self.folder:
            raise ValueError('Bucket must belong to matchday folder')
        url = f'https://storage.api.cloud.yandex.net/storage/v1/buckets/{bucket["resource_id"]}'
        subject = {'type': 'serviceAccount', 'id': self.state['accounts']['gateway']}
        binding = {'roleId': 'storage.viewer', 'subject': subject}
        headers = {'Authorization': 'Bearer ' + self.iam_token()}
        deadline = Deadline(30)

        def request(method, suffix, **kwargs):
            response = requests.request(method, url + suffix, headers=headers, timeout=deadline.remaining(10), **kwargs)
            response.raise_for_status()
            return response.json()

        def assigned():
            token = ''
            while True:
                page = request('GET', ':listAccessBindings', params={'pageSize': 1000, 'pageToken': token})
                if any(row['roleId'] == binding['roleId'] and row['subject'] == subject for row in page.get('accessBindings', [])):
                    return True
                token = page.get('nextPageToken')
                if not token:
                    return False

        if not assigned():
            operation = request('PATCH', ':updateAccessBindings', json={'accessBindingDeltas': [{'action': 'ADD', 'accessBinding': binding}]})
            if operation.get('error'):
                raise RuntimeError('Bucket access binding update failed; legacy access retained')
            while not assigned():
                time.sleep(deadline.remaining(1))
        bindings = self.yc('resource-manager', 'folder', 'list-access-bindings', self.folder)
        rows = bindings if isinstance(bindings, list) else bindings.get('access_bindings', [])
        if any(row['role_id'] == 'storage.viewer' and row['subject'] == subject for row in rows):
            self.yc('resource-manager', 'folder', 'remove-access-binding', self.folder,
                    '--role', 'storage.viewer', '--subject', 'serviceAccount:' + subject['id'])
        print('Gateway storage.viewer is scoped to the project bucket; legacy folder grant absent', flush=True)

    def resources(self):
        print('Checking project resources and scoped permissions', flush=True)
        accounts = {name: self.ensure(('iam', 'service-account'), f'{self.prefix}-{name}')['id']
                    for name in ('api', 'router', 'importer', 'gateway', 'timer')}
        self.state['accounts'] = accounts
        self.save()
        registry = self.ensure(('container', 'registry'), self.prefix)
        self.state['registryId'] = registry['id']
        database = self.ensure(('ydb', 'database'), self.prefix, '--serverless', '--location', 'ru-central1',
                               '--sls-enable-throttling-rcu', '--sls-throttling-rcu', '20',
                               '--sls-provisioned-rcu', '0', '--sls-storage-size', '1GB')
        database = self.yc('ydb', 'database', 'get', '--id', database['id'])
        self.state['databaseId'] = database['id']
        endpoint = urlsplit(database['endpoint'])
        from urllib.parse import parse_qs
        self.state['ydbEndpoint'] = f'grpcs://{endpoint.netloc}'
        self.state['ydbDatabase'] = parse_qs(endpoint.query)['database'][0]
        self.configure_logging()
        bucket = self.ensure(('storage', 'bucket'), self.config['bucketName'], '--max-size', '10485760', '--default-storage-class', 'STANDARD')
        if any(bucket.get('anonymous_access_flags', {}).values()):
            raise ValueError('Expected a private bucket')
        for name in ('api', 'router', 'importer'):
            self.grant(('ydb', 'database'), database['id'], 'ydb.viewer' if name == 'api' else 'ydb.editor', accounts[name])
            if self.state.get('logGroupId'):
                self.grant(('logging', 'group'), self.state['logGroupId'], 'logging.writer', accounts[name])
            else:
                self.grant(('resource-manager', 'folder'), self.folder, 'logging.writer', accounts[name])
        self.grant(('container', 'registry'), registry['id'], 'container-registry.images.puller', accounts['api'])
        self.configure_bucket()
        self.save()

    def operator_environment(self):
        env = os.environ.copy()
        env.update(YDB_ENDPOINT=self.state['ydbEndpoint'], YDB_DATABASE=self.state['ydbDatabase'],
                   YDB_TABLE_PREFIX=self.prefix.replace('-', '_'), YDB_ACCESS_TOKEN_CREDENTIALS=self.iam_token(),
                   PYTHONIOENCODING='utf-8', PYTHON_DOTENV_DISABLED='1')
        env['YDB_SSL_ROOT_CERTIFICATES_FILE'] = str(system_ca_bundle(self.work / 'operator-roots.pem'))
        # A local metadata/key setting must not override this short-lived operator token.
        for key in ('YDB_METADATA_CREDENTIALS', 'YDB_SERVICE_ACCOUNT_KEY_FILE_CREDENTIALS', 'YDB_ANONYMOUS_CREDENTIALS', 'YDB_USER'):
            env.pop(key, None)
        return env

    def schema(self):
        print('Applying schema without resetting matches or routing state', flush=True)
        print(execute([sys.executable, '-m', 'db.manage', 'schema'], env=self.operator_environment(), step='initialize-schema'))

    def environment(self):
        return {'YDB_ENDPOINT': self.state['ydbEndpoint'], 'YDB_DATABASE': self.state['ydbDatabase'],
                'YDB_TABLE_PREFIX': self.prefix.replace('-', '_'), 'YDB_METADATA_CREDENTIALS': '1', 'BACKEND_VERSION': self.version}

    @staticmethod
    def variables(values):
        if any(',' in str(value) or '\n' in str(value) for value in values.values()):
            raise ValueError('Unsupported environment value')
        return ','.join(f'{key}={value}' for key, value in values.items())

    def containers(self):
        image = f'cr.yandex/{self.state["registryId"]}/{self.prefix}:{self.version}'
        self.yc('container', 'registry', 'configure-docker', decode=False)
        print(f'Building and pushing Linux amd64 image {image}', flush=True)
        execute(['docker', 'buildx', 'build', '--platform', 'linux/amd64', '--tag', image, '--provenance=false',
                 '--output', 'type=image,push=true,oci-mediatypes=false', '.'], step='build-container', capture=False)
        replicas = {}
        for replica in ('A', 'B'):
            container = self.ensure(('serverless', 'container'), f'{self.prefix}-{replica.lower()}')
            self.grant(('serverless', 'container'), container['id'], 'serverless.containers.invoker', self.state['accounts']['router'])
            revision = self.yc('serverless', 'container', 'revision', 'deploy', '--container-id', container['id'], '--image', image,
                               '--memory', '256MB', '--cores', '1', '--core-fraction', '20', '--execution-timeout', '45s',
                               '--concurrency', '4', '--min-instances', '0', '--zone-instances-limit', '2',
                               '--service-account-id', self.state['accounts']['api'], *self.log_options(),
                               '--environment', self.variables({**self.environment(), 'REPLICA_ID': replica, 'MATCHDAY_DEMO': '0'}))
            replicas[replica] = {'id': container['id'], 'url': container['url'], 'revisionId': revision['id']}
            self.state['replicas'] = replicas
            self.save()
        self.state['image'] = image
        self.save()
        self.check_replicas()

    def secret(self):
        if self.config.get('secretId'):
            secret = self.yc('lockbox', 'secret', 'get', '--id', self.config['secretId'])
            if secret['folder_id'] != self.folder:
                raise ValueError('Secret must belong to matchday folder')
        else:
            existing = self.yc('lockbox', 'secret', 'list')
            secret = next((row for row in existing if row['name'] == self.prefix + '-football'), None)
            if secret is None:
                token = os.getenv('FOOTBALL_DATA_TOKEN') or dotenv_values(ROOT / '.env').get('FOOTBALL_DATA_TOKEN')
                if not token:
                    raise ValueError('Set FOOTBALL_DATA_TOKEN or provide an existing Lockbox secret ID')
                key = self.config.get('secretKey') or 'FOOTBALL_DATA_TOKEN'
                secret = self.yc('lockbox', 'secret', 'create', '--name', self.prefix + '-football', '--payload', '-',
                                 input_text=json.dumps([{'key': key, 'text_value': token}]))
        self.state['secretId'] = secret['id']
        self.state['secretVersionId'] = self.config.get('secretVersionId') or secret['current_version']['id']
        self.grant(('lockbox', 'secret'), secret['id'], 'lockbox.payloadViewer', self.state['accounts']['importer'])
        self.save()

    def functions(self):
        self.secret()
        functions = {}
        for kind, account, timeout in (('router', 'router', '60s'), ('import_schedule', 'importer', '240s'), ('collect_broadcasts', 'importer', '180s')):
            name = self.prefix + '-' + {'router': 'router', 'import_schedule': 'import', 'collect_broadcasts': 'broadcasts'}[kind]
            function = self.ensure(('serverless', 'function'), name)
            archive = function_package(ROOT, self.work / (kind + '.zip'), kind)
            env = self.environment()
            options = []
            if kind == 'router':
                env.update(REPLICA_A_URL=self.state['replicas']['A']['url'], REPLICA_B_URL=self.state['replicas']['B']['url'])
                caller = self.state['accounts']['gateway']
            elif kind == 'import_schedule':
                env.update(IMPORT_MAX_RUNTIME='180', IMPORT_REQUEST_TIMEOUT='20')
                caller = self.state['accounts']['timer']
                options = ['--secret', f'id={self.state["secretId"]},version-id={self.state["secretVersionId"]},key={self.config.get("secretKey") or "FOOTBALL_DATA_TOKEN"},environment-variable=FOOTBALL_DATA_TOKEN']
            else:
                caller = self.state['accounts']['timer']
            self.grant(('serverless', 'function'), function['id'], 'functions.functionInvoker', caller)
            version = self.yc('serverless', 'function', 'version', 'create', '--function-id', function['id'], '--runtime', 'python312',
                              '--entrypoint', f'functions.{kind}.handler', '--memory', '256MB' if kind == 'router' else '512MB',
                              '--execution-timeout', timeout, '--service-account-id', self.state['accounts'][account],
                              '--source-path', str(archive), *self.log_options(),
                              '--environment', self.variables(env), '--description', self.version, *options)
            functions[kind] = {'id': function['id'], 'versionId': version['id']}
            self.yc('serverless', 'function', 'set-scaling-policy', function['id'], '--tag', '$latest',
                    '--provisioned-instances-count', '0', '--zone-instances-limit', '2' if kind == 'router' else '1',
                    '--zone-requests-limit', '10' if kind == 'router' else '1')
            self.state.setdefault('functions', {}).update(functions)
            self.save()

    def import_once(self):
        print('Invoking importer; provider key is supplied by Lockbox', flush=True)
        result = self.yc('serverless', 'function', 'invoke', self.state['functions']['import_schedule']['id'], '--data', '{}')
        (self.work / 'import-result.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
        try:
            rows = json.loads(result['body'])
            ready = (result['statusCode'] == 200 and isinstance(rows, list) and len(rows) == len(LEAGUES)
                     and all(isinstance(row, dict) for row in rows)
                     and {row.get('league') for row in rows} == set(LEAGUES)
                     and all(row.get('state') == 'ok' and datetime.fromisoformat(row['lastSuccessAt']).utcoffset() is not None
                             for row in rows))
        except (KeyError, TypeError, ValueError):
            ready = False
        if not ready:
            raise RuntimeError('Import incomplete: all configured leagues require successful synchronization and timestamps; publication stopped')
        print(json.dumps(result, ensure_ascii=False), flush=True)

    def catalog(self, file):
        print(execute([sys.executable, '-m', 'db.manage', 'catalog', '--file', str(Path(file).resolve())],
                      env=self.operator_environment(), step='publish-catalog'))

    def broadcasts(self, *, dry_run=False):
        result = self.yc('serverless', 'function', 'invoke', self.state['functions']['collect_broadcasts']['id'],
                         '--data', json.dumps({'dryRun': dry_run}))
        (self.work / 'broadcast-result.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
        if result.get('statusCode') not in (200, 207):
            raise RuntimeError('Broadcaster collection failed; inspect private function logs')
        print(result['body'], flush=True)

    def timer(self):
        name = self.prefix + '-import-timer'
        trigger = next((row for row in self.yc('serverless', 'trigger', 'list') if row['name'] == name), None)
        if trigger is None:
            trigger = self.yc('serverless', 'trigger', 'create', 'timer', '--name', name,
                              '--cron-expression', IMPORT_CRON, '--invoke-function-id', self.state['functions']['import_schedule']['id'],
                              '--invoke-function-service-account-id', self.state['accounts']['timer'], '--retry-attempts', '0')
        else:
            trigger = self.yc('serverless', 'trigger', 'update', 'timer', '--id', trigger['id'],
                              '--new-cron-expression', IMPORT_CRON, '--new-invoke-function-id', self.state['functions']['import_schedule']['id'],
                              '--new-invoke-function-service-account-id', self.state['accounts']['timer'], '--new-function-retry-attempts', '0')
        self.state['triggerId'] = trigger['id']
        if 'collect_broadcasts' in self.state['functions']:
            name = self.prefix + '-broadcast-timer'
            trigger = next((row for row in self.yc('serverless', 'trigger', 'list') if row['name'] == name), None)
            if trigger is None:
                trigger = self.yc('serverless', 'trigger', 'create', 'timer', '--name', name,
                                  '--cron-expression', BROADCAST_CRON, '--invoke-function-id', self.state['functions']['collect_broadcasts']['id'],
                                  '--invoke-function-service-account-id', self.state['accounts']['timer'], '--retry-attempts', '0')
            else:
                trigger = self.yc('serverless', 'trigger', 'update', 'timer', '--id', trigger['id'],
                                  '--new-cron-expression', BROADCAST_CRON, '--new-invoke-function-id', self.state['functions']['collect_broadcasts']['id'],
                                  '--new-invoke-function-service-account-id', self.state['accounts']['timer'], '--new-function-retry-attempts', '0')
            self.state['broadcastTriggerId'] = trigger['id']
        self.save()

    def site(self):
        output = self.work / self.version / 'site'
        files = build_site(ROOT / 'frontend', output, self.version)
        # HTML last: an old page never refers to an asset that has not been uploaded.
        for file in files:
            mime = 'text/html; charset=utf-8' if file.suffix == '.html' else 'text/css; charset=utf-8' if file.suffix == '.css' else 'text/javascript; charset=utf-8'
            cache = 'no-cache' if file.name == 'index.html' else 'public,max-age=31536000,immutable'
            self.yc('storage', 's3api', 'put-object', '--bucket', self.config['bucketName'], '--key', file.name,
                    '--body', str(file), '--content-type', mime, '--cache-control', cache)
        spec = gateway_spec(self.config['bucketName'], self.state['functions']['router']['id'], self.state['accounts']['gateway'])
        path = self.work / 'gateway.json'
        path.write_text(json.dumps(spec, indent=2), encoding='utf-8')
        existing = self.yc('serverless', 'api-gateway', 'list')
        gateway = next((row for row in existing if row['name'] == self.prefix), None)
        if gateway:
            gateway = self.yc('serverless', 'api-gateway', 'update', '--id', gateway['id'], '--spec', str(path))
        else:
            gateway = self.yc('serverless', 'api-gateway', 'create', '--name', self.prefix, '--spec', str(path))
        self.state['gatewayId'] = gateway['id']
        self.state['url'] = 'https://' + gateway['domain']
        self.state['version'] = self.version
        self.save()
        print('MatchDay: ' + self.state['url'], flush=True)

    def check_replicas(self):
        token = self.iam_token()
        for replica, resource in self.state['replicas'].items():
            response = requests.get(resource['url'].rstrip('/') + '/api/matches', params={'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'},
                                    headers={'Authorization': 'Bearer ' + token}, timeout=60)
            response.raise_for_status()
            data = response.json()
            if data['replicaId'] != replica or data['backendVersion'] != self.version:
                raise ValueError('Published container version/replica does not match release')
            print(f'Replica {replica}: {data["backendVersion"]}, {len(data["matches"])} matches', flush=True)


def main():
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('all', 'resources', 'schema', 'containers', 'functions', 'catalog', 'broadcasts', 'import', 'site', 'timer', 'check', 'bucket'))
    parser.add_argument('--config', required=True)
    parser.add_argument('--file', default=str(ROOT / 'data/broadcasts.ru.json'))
    parser.add_argument('--dry-run', action='store_true', help='Verify broadcaster links without publishing them (broadcasts action)')
    args = parser.parse_args()
    try:
        cloud = Cloud(args.config)
        if args.action not in ('all', 'resources'):
            cloud.discover()
        if args.action == 'all':
            cloud.resources()
            cloud.schema()
            cloud.containers()
            cloud.functions()
            cloud.import_once()
            cloud.catalog(args.file)
            cloud.timer()
            cloud.site()
        elif args.action == 'catalog':
            cloud.catalog(args.file)
        elif args.action == 'import':
            cloud.import_once()
        elif args.action == 'broadcasts':
            cloud.broadcasts(dry_run=args.dry_run)
        elif args.action == 'check':
            cloud.check_replicas()
        elif args.action == 'bucket':
            cloud.configure_bucket()
        else:
            getattr(cloud, args.action)()
        return 0
    except (ValueError, KeyError, OSError, RuntimeError, StopIteration, requests.RequestException) as exc:
        parser.exit(1, f'Deployment stopped: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
