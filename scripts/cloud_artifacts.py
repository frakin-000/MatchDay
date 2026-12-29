"""Build allowlisted public assets and cloud-function packages."""

import json
import re
import shutil
import zipfile
from pathlib import Path

from scripts.build_frontend import build


def load_config(path):
    value = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    allowed = {'folderId', 'profile', 'prefix', 'bucketName', 'region', 'version', 'secretId', 'secretVersionId', 'secretKey'}
    if not isinstance(value, dict) or set(value) - allowed:
        raise ValueError('Unknown configuration keys; never store token values here')
    patterns = {'folderId': r'[a-z0-9]{10,50}', 'prefix': r'[a-z][a-z0-9-]{2,30}',
                'bucketName': r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', 'profile': r'[A-Za-z0-9_.-]+'}
    for key, pattern in patterns.items():
        if not isinstance(value.get(key), str) or not re.fullmatch(pattern, value[key]):
            raise ValueError(f'Invalid config field: {key}')
    if value.get('region', 'ru-central1') != 'ru-central1':
        raise ValueError('This deployment is configured for ru-central1')
    if value.get('version') and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', value['version']):
        raise ValueError('Invalid release version')
    for key in ('secretId', 'secretVersionId', 'secretKey'):
        if value.get(key) and not re.fullmatch(r'[A-Za-z0-9_-]+', value[key]):
            raise ValueError(f'Invalid config field: {key}')
    return value


def build_site(source, output, version):
    source, output = Path(source), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / 'index.html', output / 'index.html')
    build(output, version)
    html = (output / 'index.html').read_text(encoding='utf-8')
    for file in ('style.css', 'app.js'):
        stem, suffix = file.rsplit('.', 1)
        html = html.replace(f'/static/{file}?v={version}', f'/static/{stem}.{version}.{suffix}')
    (output / 'index.html').write_text(html, encoding='utf-8')
    shutil.copyfile(source / 'style.css', output / f'style.{version}.css')
    shutil.copyfile(source / 'schedule.js', output / f'schedule.{version}.js')
    script = (source / 'app.js').read_text(encoding='utf-8')
    old = '`./schedule.js?v=${encodeURIComponent(FRONTEND_VERSION)}`'
    if script.count(old) != 1:
        raise ValueError('Expected one versioned schedule module import')
    (output / f'app.{version}.js').write_text(script.replace(old, f"'./schedule.{version}.js'"), encoding='utf-8')
    return tuple(output / name for name in (f'style.{version}.css', f'schedule.{version}.js', f'app.{version}.js', 'index.html'))


def function_package(root, output, kind):
    if kind not in ('router', 'import_schedule', 'collect_broadcasts'):
        raise ValueError('Unknown function package')
    root, output = Path(root), Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    files = ['backend/__init__.py', 'backend/calendar.py', 'data/__init__.py', 'data/main.py', 'data/broadcasts.py',
             'data/broadcaster_sources.py', 'data/collect_broadcasts.py', 'data/team_aliases.json',
             'data/sync.py', 'data/cli.py', 'db/__init__.py', 'db/repository.py', 'db/ydb_store.py', 'db/routing.py', 'db/deadline.py', 'db/cost.py',
             'functions/__init__.py', f'functions/{kind}.py']
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for file in files:
            archive.write(root / file, file)
        archive.write(root / 'infra/requirements.functions.txt', 'requirements.txt')
    return output


def gateway_spec(bucket, router, account):
    def objects(key):
        return {'type': 'object_storage', 'bucket': bucket, 'object': key, 'service_account_id': account}

    def operation(integration):
        return {'responses': {'200': {'description': 'Response'}}, 'x-yc-apigateway-integration': integration}

    assets = operation(objects('{file}'))
    assets['parameters'] = [{'name': 'file', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}]
    return {'openapi': '3.0.0', 'info': {'title': 'MatchDay', 'version': '1.0'}, 'paths': {
        '/': {'get': operation(objects('index.html'))}, '/static/{file}': {'get': assets},
        '/api/matches': {'get': operation({'type': 'cloud_functions', 'function_id': router,
                                         'service_account_id': account, 'payload_format_version': '0.1'})}}}


def bucket_policy(bucket, gateway, publisher):
    def allow(subject, actions, resources):
        return {'Effect': 'Allow', 'Principal': {'CanonicalUser': subject}, 'Action': actions, 'Resource': resources}

    objects = [f'arn:aws:s3:::{bucket}/*']
    return {'Version': '2012-10-17', 'Statement': [
        allow(gateway, ['s3:GetObject'], objects),
        allow(publisher, ['s3:GetObject', 's3:PutObject'], objects),
        allow(publisher, ['s3:ListBucket', 's3:GetBucketLocation'], [f'arn:aws:s3:::{bucket}']),
    ]}
