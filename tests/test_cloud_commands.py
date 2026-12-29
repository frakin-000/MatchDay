import sys
import json

import pytest

from scripts.cloud import execute, Cloud
from scripts.cloud import system_ca_bundle


@pytest.mark.parametrize('existing', [False, True])
def test_timer_creates_or_updates_one_five_minute_schedule_without_extra_retries(existing):
    cloud = object.__new__(Cloud)
    cloud.prefix = 'matchday'
    cloud.state = {'accounts': {'timer': 'timer-sa'}, 'functions': {'import_schedule': {'id': 'import-id'}}}
    cloud.save = lambda: None
    calls = []
    def cli(*args):
        calls.append(args)
        if args == ('serverless', 'trigger', 'list'):
            return [{'id': 'timer-id', 'name': 'matchday-import-timer'}] if existing else []
        return {'id': 'timer-id'}
    cloud.yc = cli
    cloud.timer()
    command = calls[1]
    assert len(calls) == 2
    assert command[2] == ('update' if existing else 'create')
    flag = '--new-cron-expression' if existing else '--cron-expression'
    assert command[command.index(flag) + 1] == '*/5 * * * ? *'
    retry = '--new-function-retry-attempts' if existing else '--retry-attempts'
    assert command[command.index(retry) + 1] == '0'
    assert cloud.state['triggerId'] == 'timer-id'


def test_external_command_failure_stops_step_without_disclosing_stdin():
    with pytest.raises(RuntimeError) as error:
        execute([sys.executable, '-c', 'import sys; sys.stderr.write("failed"); sys.exit(7)'], input_text='private-secret', step='upload-secret')
    assert 'upload-secret' in str(error.value) and '7' in str(error.value)
    assert 'private-secret' not in str(error.value)


@pytest.mark.parametrize('existing', [False, True])
def test_broadcast_timer_is_hourly_and_keeps_score_refresh_separate(existing):
    cloud = object.__new__(Cloud)
    cloud.prefix = 'matchday'
    cloud.state = {'accounts': {'timer': 'timer-sa'}, 'functions': {
        'import_schedule': {'id': 'import-id'}, 'collect_broadcasts': {'id': 'broadcast-id'}}}
    cloud.save = lambda: None
    calls = []
    def cli(*args):
        calls.append(args)
        if args == ('serverless', 'trigger', 'list'):
            return [{'id': name, 'name': 'matchday-' + name} for name in ('import-timer', 'broadcast-timer')] if existing else []
        return {'id': 'trigger-id'}
    cloud.yc = cli
    cloud.timer()
    commands = [args for args in calls if args[2] != 'list']
    flag = '--new-cron-expression' if existing else '--cron-expression'
    invoke = '--new-invoke-function-id' if existing else '--invoke-function-id'
    assert [args[args.index(flag) + 1] for args in commands] == ['*/5 * * * ? *', '2 * * * ? *']
    assert [args[args.index(invoke) + 1] for args in commands] == ['import-id', 'broadcast-id']


def test_collector_deploy_does_not_inject_football_token(monkeypatch, tmp_path):
    import scripts.cloud as module
    cloud = object.__new__(Cloud)
    cloud.prefix, cloud.version, cloud.work = 'matchday', 'test', tmp_path
    cloud.config = {}
    cloud.state = {'accounts': {name: name for name in ('router', 'importer', 'gateway', 'timer')},
                   'replicas': {'A': {'url': 'https://a.test'}, 'B': {'url': 'https://b.test'}},
                   'secretId': 'secret', 'secretVersionId': 'version'}
    cloud.secret = cloud.save = lambda: None
    cloud.ensure = lambda group, name: {'id': name}
    cloud.grant = lambda *args: None
    cloud.environment = lambda: {'BACKEND_VERSION': 'test'}
    cloud.log_options = lambda: []
    monkeypatch.setattr(module, 'function_package', lambda root, output, kind: output)
    calls = []
    def cli(*args):
        calls.append(args)
        return {'id': 'version-id'}
    cloud.yc = cli
    cloud.functions()
    commands = [args for args in calls if args[2:4] == ('version', 'create')]
    assert len(commands) == 3
    assert '--secret' in commands[1] and '--secret' not in commands[2]
    assert all('FOOTBALL_DATA_TOKEN' not in str(arg) for arg in commands[2])
    assert commands[2][commands[2].index('--execution-timeout') + 1] == '180s'


def test_cli_error_diagnostic_is_not_treated_as_success_when_exit_code_is_zero():
    with pytest.raises(RuntimeError, match='upload-object'):
        execute([sys.executable, '-c', 'import sys; sys.stderr.write("ERROR: Unknown command")'], step='upload-object')


def test_existing_named_resource_is_reused_and_ambiguous_names_fail():
    cloud = object.__new__(Cloud)
    cloud.config = {'folderId': 'project-folder'}
    cloud.yc = lambda *args, **kwargs: [{'id': 'existing', 'name': 'matchday-api', 'folder_id': 'project-folder'}]
    assert cloud.ensure(('serverless', 'container'), 'matchday-api')['id'] == 'existing'
    cloud.yc = lambda *args, **kwargs: [{'id': 'outside', 'name': 'matchday-api', 'folder_id': 'other-folder'}]
    with pytest.raises(ValueError):
        cloud.ensure(('serverless', 'container'), 'matchday-api')


def test_resource_logs_use_monium_without_retired_logging_control_plane():
    cloud = object.__new__(Cloud)
    cloud.folder = 'project-folder'
    cloud.prefix = 'matchday'
    cloud.state = {'logGroupId': 'obsolete-group', 'loggingNote': 'legacy outage'}
    cloud.ensure = lambda *args: pytest.fail('Retired Logging API must not be called')
    cloud.configure_logging()
    assert cloud.log_options() == ['--log-folder-id', 'project-folder']
    assert cloud.state['logProject'] == 'folder__project-folder'
    assert cloud.state['loggingBackend'] == 'monium'
    assert 'loggingNote' not in cloud.state


def test_operator_ca_bundle_contains_only_certificates_accepted_by_system_context(tmp_path):
    import ssl
    path = system_ca_bundle(tmp_path / 'roots.pem')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(path))
    assert set(context.get_ca_certs(binary_form=True)) == set(ssl.create_default_context().get_ca_certs(binary_form=True))


def test_missing_explicit_ydb_trust_bundle_fails_before_network_connection(tmp_path):
    from db.ydb_store import YdbSchedule, YdbSettings
    settings = YdbSettings('grpcs://localhost:2135', '/local', root_certificates_file=str(tmp_path / 'missing.pem'))
    with pytest.raises(FileNotFoundError):
        YdbSchedule(settings)


def test_iam_json_output_is_unwrapped_before_use_as_an_auth_header():
    cloud = object.__new__(Cloud)
    cloud.yc = lambda *args: {'iam_token': 'test-iam', 'expires_at': '2026-12-24T23:00:00Z'}
    assert cloud.iam_token() == 'test-iam'
    cloud.yc = lambda *args: {'iam_token': 'invalid\nheader'}
    with pytest.raises(ValueError) as error:
        cloud.iam_token()
    assert 'invalid\nheader' not in str(error.value)


def test_update_reuses_an_existing_permission_without_requiring_permission_write():
    cloud = object.__new__(Cloud)

    def cli(*args):
        if args[2] == 'list-access-bindings':
            return {'access_bindings': [{'role_id': 'functions.functionInvoker', 'subject': {'type': 'serviceAccount', 'id': 'gateway-sa'}}]}
        raise RuntimeError('PermissionDenied: editor cannot change IAM')

    cloud.yc = cli
    cloud.grant(('serverless', 'function'), 'router-id', 'functions.functionInvoker', 'gateway-sa')


def test_fresh_checkout_discovers_existing_cloud_ids_without_creating_resources():
    cloud = object.__new__(Cloud)
    cloud.prefix = 'matchday'
    cloud.folder = 'folder-id'
    cloud.config = {'folderId': 'folder-id'}
    cloud.state = {}
    cloud.save = lambda: None

    def cli(*args):
        assert 'create' not in args and 'update' not in args
        group = args[:2]
        if group == ('ydb', 'database'):
            return [{'id': 'db-id', 'name': 'matchday', 'folder_id': 'folder-id', 'endpoint': 'grpcs://ydb.example:2135/?database=/ru-central1/cloud/db-id'}]
        if group == ('iam', 'service-account'):
            return [{'id': name + '-sa', 'name': 'matchday-' + name} for name in ('api', 'router', 'importer', 'gateway', 'timer')]
        if group == ('container', 'registry'):
            return [{'id': 'registry-id', 'name': 'matchday'}]
        if group == ('serverless', 'container'):
            return [{'id': name, 'name': 'matchday-' + name.lower(), 'url': 'https://' + name + '.containers.yandexcloud.net/'} for name in ('A', 'B')]
        if group == ('serverless', 'function'):
            return [{'id': name + '-id', 'name': 'matchday-' + name} for name in ('import', 'router')]
        if group == ('logging', 'group'):
            return []
        raise AssertionError(args)

    cloud.yc = cli
    cloud.discover()
    assert cloud.state['ydbEndpoint'] == 'grpcs://ydb.example:2135'
    assert cloud.state['ydbDatabase'] == '/ru-central1/cloud/db-id'
    assert cloud.state['functions']['router']['id'] == 'router-id'
    assert cloud.state['replicas']['B']['id'] == 'B'


def test_admin_catalog_waits_for_driver_discovery_before_opening_a_transaction(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from db import manage
    ready = []

    def apply(path):
        assert ready, 'Connection discovery has not completed'

    repository = SimpleNamespace(driver=SimpleNamespace(wait=lambda **kwargs: ready.append(True)), apply_catalog=apply, close=lambda: None)
    monkeypatch.setattr(manage, 'YdbSchedule', lambda *args: repository)
    monkeypatch.setattr(sys, 'argv', ['db.manage', 'catalog', '--file', str(tmp_path / 'catalog.json')])
    assert manage.main() == 0


def import_response():
    from data.main import LEAGUES
    return {'statusCode': 200, 'body': json.dumps([
        {'league': league, 'state': 'ok', 'lastSuccessAt': '2026-12-24T13:17:21Z'} for league in LEAGUES
    ])}


@pytest.mark.parametrize('defect', ['partial', 'missing', 'duplicate', 'failed', 'timestamp', 'malformed'])
def test_full_deploy_stops_before_catalog_and_publication_when_import_is_incomplete(monkeypatch, tmp_path, defect):
    from scripts import cloud as module
    cloud = object.__new__(Cloud)
    cloud.work = tmp_path
    cloud.state = {'functions': {'import_schedule': {'id': 'import-id'}}}
    response = import_response()
    rows = json.loads(response['body'])
    if defect == 'partial':
        response['statusCode'] = 207
    elif defect == 'missing':
        rows.pop()
    elif defect == 'duplicate':
        rows[-1] = rows[0]
    elif defect == 'failed':
        rows[0]['state'] = 'failed'
    elif defect == 'timestamp':
        rows[0]['lastSuccessAt'] = 'invalid'
    response['body'] = 'broken-json' if defect == 'malformed' else json.dumps(rows)
    cloud.yc = lambda *args: response
    steps = []
    for name in ('resources', 'schema', 'containers', 'functions', 'catalog', 'timer', 'site'):
        setattr(cloud, name, lambda *args, name=name: steps.append(name))
    monkeypatch.setattr(module, 'Cloud', lambda path: cloud)
    monkeypatch.setattr(sys, 'argv', ['scripts.cloud', 'all', '--config', 'unused'])
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 1
    assert steps == ['resources', 'schema', 'containers', 'functions']


def test_initial_import_accepts_all_configured_successful_leagues(tmp_path):
    cloud = object.__new__(Cloud)
    cloud.work = tmp_path
    cloud.state = {'functions': {'import_schedule': {'id': 'import-id'}}}
    cloud.yc = lambda *args: import_response()
    cloud.import_once()
    assert json.loads((tmp_path / 'import-result.json').read_text()) == import_response()


def test_reused_site_directory_never_publishes_extra_files(tmp_path):
    cloud = object.__new__(Cloud)
    cloud.work = tmp_path
    cloud.version = 'check-6'
    cloud.prefix = 'matchday'
    cloud.config = {'bucketName': 'matchday-site'}
    cloud.state = {'functions': {'router': {'id': 'router-id'}}, 'accounts': {'gateway': 'gateway-sa'}}
    output = tmp_path / cloud.version / 'site'
    output.mkdir(parents=True)
    (output / 'config.backup.json').write_text('{"private":"not-for-publication"}')
    uploads = []

    def cli(*args):
        if args[:3] == ('storage', 's3api', 'put-object'):
            uploads.append(args[args.index('--key') + 1])
            return {}
        if args[-1] == 'list':
            return []
        return {'id': 'gateway-id', 'domain': 'test.apigw.yandexcloud.net'}

    cloud.yc = cli
    cloud.save = lambda: None
    cloud.site()
    assert set(uploads) == {'index.html', 'style.check-6.css', 'app.check-6.js', 'schedule.check-6.js'}
    assert uploads[-1] == 'index.html'


def test_explicit_operator_credentials_cannot_be_overridden_by_dotenv(tmp_path, monkeypatch):
    cloud = object.__new__(Cloud)
    cloud.work = tmp_path
    cloud.prefix = 'matchday'
    cloud.state = {'ydbEndpoint': 'grpcs://ydb.example:2135', 'ydbDatabase': '/cloud/db'}
    cloud.iam_token = lambda: 'test-operator-iam'
    monkeypatch.delenv('PYTHON_DOTENV_DISABLED', raising=False)
    monkeypatch.delenv('YDB_ANONYMOUS_CREDENTIALS', raising=False)
    dotenv = tmp_path / '.env'
    dotenv.write_text('YDB_ANONYMOUS_CREDENTIALS=1\n')
    env = cloud.operator_environment()
    execute([sys.executable, '-c',
             'import os,sys; from dotenv import load_dotenv; load_dotenv(sys.argv[1]); '
             'assert os.getenv("YDB_ANONYMOUS_CREDENTIALS") is None; '
             'assert os.environ["YDB_ACCESS_TOKEN_CREDENTIALS"] == "test-operator-iam"', str(dotenv)],
            env=env, step='credential-isolation')


@pytest.mark.parametrize('existing', [False, True])
def test_bucket_reader_is_scoped_before_removing_only_the_gateway_folder_grant(monkeypatch, existing):
    from scripts import cloud as module
    cloud = object.__new__(Cloud)
    cloud.folder = 'project-folder'
    cloud.config = {'bucketName': 'matchday-site'}
    cloud.state = {'accounts': {'gateway': 'gateway-sa'}}
    cloud.iam_token = lambda: 'test-operator-iam'
    gateway = {'type': 'serviceAccount', 'id': 'gateway-sa'}
    binding = {'roleId': 'storage.viewer', 'subject': gateway}
    assigned = [existing]
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        assert '/buckets/bucket-resource-id:' in url
        if method == 'PATCH':
            assert kwargs['json'] == {'accessBindingDeltas': [{'action': 'ADD', 'accessBinding': binding}]}
            assigned[0] = True
            data = {'done': True}
        elif kwargs.get('params', {}).get('pageToken') == 'next':
            data = {'accessBindings': [binding] if assigned[0] else []}
        else:
            data = {'accessBindings': [{'roleId': 'storage.admin', 'subject': {'type': 'userAccount', 'id': 'owner'}}], 'nextPageToken': 'next'}
        return type('Response', (), {'raise_for_status': lambda self: None, 'json': lambda self: data})()

    def cli(*args):
        if args[:3] == ('storage', 'bucket', 'get'):
            return {'resource_id': 'bucket-resource-id', 'folder_id': cloud.folder}
        if args[2] == 'list-access-bindings':
            return {'access_bindings': [{'role_id': 'storage.viewer', 'subject': gateway},
                                        {'role_id': 'storage.viewer', 'subject': {'type': 'userAccount', 'id': 'colleague'}}]}
        assert args == ('resource-manager', 'folder', 'remove-access-binding', cloud.folder,
                        '--role', 'storage.viewer', '--subject', 'serviceAccount:gateway-sa')
        assert assigned[0], 'Bucket grant must be confirmed before removing the old folder grant'
        calls.append(('REMOVE_FOLDER',))
        return {}

    cloud.yc = cli
    monkeypatch.setattr(module.requests, 'request', request)
    cloud.configure_bucket_reader()
    assert sum(row[0] == 'PATCH' for row in calls) == (0 if existing else 1)
    assert calls[-1] == ('REMOVE_FOLDER',)


def test_bucket_permission_failure_does_not_remove_existing_access(monkeypatch):
    import requests
    from scripts import cloud as module
    cloud = object.__new__(Cloud)
    cloud.folder = 'project-folder'
    cloud.config = {'bucketName': 'matchday-site'}
    cloud.state = {'accounts': {'gateway': 'gateway-sa'}}
    cloud.iam_token = lambda: 'test-operator-iam'

    def cli(*args):
        assert args[:3] == ('storage', 'bucket', 'get'), 'Must not remove the folder grant on failure'
        return {'resource_id': 'bucket-resource-id', 'folder_id': cloud.folder}

    def request(*args, **kwargs):
        raise requests.ConnectionError('unavailable')

    cloud.yc = cli
    monkeypatch.setattr(module.requests, 'request', request)
    with pytest.raises(requests.ConnectionError):
        cloud.configure_bucket_reader()


def test_bucket_migration_rejects_another_folder_before_changing_policy():
    cloud = object.__new__(Cloud)
    cloud.folder = 'project-folder'
    cloud.config = {'bucketName': 'wrong-folder-bucket'}

    def cli(*args):
        assert args == ('storage', 'bucket', 'get', '--name', 'wrong-folder-bucket'), 'No writes or IAM changes allowed before checking the bucket folder'
        return {'folder_id': 'another-folder'}

    cloud.yc = cli
    with pytest.raises(ValueError, match='folder'):
        cloud.configure_bucket()
