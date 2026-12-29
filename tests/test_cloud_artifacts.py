import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from scripts.cloud_artifacts import build_site, function_package, gateway_spec, load_config, bucket_policy

ROOT = Path(__file__).parents[1]


def test_static_release_has_versioned_assets_and_no_dangling_module_import(tmp_path):
    build_site(ROOT / 'frontend', tmp_path, 'check-6')
    html = (tmp_path / 'index.html').read_text(encoding='utf-8')
    assert '/static/app.check-6.js' in html and '/static/style.check-6.css' in html
    assert 'content="check-6"' in html
    script = (tmp_path / 'app.check-6.js').read_text(encoding='utf-8')
    assert "import('./schedule.check-6.js')" in script
    assert (tmp_path / 'schedule.check-6.js').is_file()
    assert {file.name for file in tmp_path.iterdir()} == {'index.html', 'app.check-6.js', 'style.check-6.css', 'schedule.check-6.js'}


@pytest.mark.parametrize('kind', ['router', 'import_schedule', 'collect_broadcasts'])
def test_function_zip_imports_in_isolation_and_contains_no_local_secrets(tmp_path, kind):
    archive = function_package(ROOT, tmp_path / (kind + '.zip'), kind)
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()
        assert all(not name.startswith(('tests/', 'frontend/', '.')) and '__pycache__' not in name for name in names)
        assert 'requirements.txt' in names
        package.extractall(tmp_path / 'extracted')
    result = subprocess.run([sys.executable, '-c', f'from functions.{kind} import handler; assert callable(handler)'], cwd=tmp_path / 'extracted', capture_output=True)
    assert result.returncode == 0, result.stderr


def test_gateway_exposes_only_site_and_router_with_private_integrations():
    spec = gateway_spec('site-bucket', 'router-id', 'gateway-sa')
    assert set(spec['paths']) == {'/', '/static/{file}', '/api/matches'}
    root = spec['paths']['/']['get']['x-yc-apigateway-integration']
    assert root == {'type': 'object_storage', 'bucket': 'site-bucket', 'object': 'index.html', 'service_account_id': 'gateway-sa'}
    api = spec['paths']['/api/matches']['get']['x-yc-apigateway-integration']
    assert api['type'] == 'cloud_functions' and api['function_id'] == 'router-id' and api['service_account_id'] == 'gateway-sa'
    assert api['payload_format_version'] == '0.1'


def test_bucket_policy_allows_only_gateway_reads_and_identified_publisher_writes():
    policy = bucket_policy('site-bucket', 'gateway-sa', 'publisher-user')
    statements = policy['Statement']
    assert {row['Principal']['CanonicalUser'] for row in statements} == {'gateway-sa', 'publisher-user'}
    gateway = [row for row in statements if row['Principal']['CanonicalUser'] == 'gateway-sa']
    assert len(gateway) == 1 and gateway[0]['Action'] == ['s3:GetObject']
    assert gateway[0]['Resource'] == ['arn:aws:s3:::site-bucket/*']
    for row in statements:
        assert row['Effect'] == 'Allow'
        assert all(resource in ('arn:aws:s3:::site-bucket', 'arn:aws:s3:::site-bucket/*') for resource in row['Resource'])
        if 's3:PutObject' in row['Action']:
            assert row['Principal']['CanonicalUser'] == 'publisher-user'


def test_configuration_rejects_embedded_tokens_and_invalid_resource_names(tmp_path):
    path = tmp_path / 'config.json'
    config = {'folderId': 'b1gmcif8um82g22bfu1e', 'prefix': 'matchday', 'bucketName': 'matchday-unique', 'profile': 'matchday'}
    path.write_text(json.dumps(config))
    assert load_config(path)['folderId'] == config['folderId']
    for key, value in [('footballToken', 'secret'), ('bucketName', '../wrong'), ('prefix', 'not,a,name'), ('folderId', '')]:
        path.write_text(json.dumps({**config, key: value}))
        with pytest.raises(ValueError):
            load_config(path)
