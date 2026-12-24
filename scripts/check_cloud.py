"""Read-only HTTPS acceptance of a published release. No IAM credentials sent."""

import argparse
import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.version = None
        self.assets = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta' and attrs.get('name') == 'matchday-version':
            self.version = attrs['content']
        if tag == 'script' and attrs.get('type') == 'module':
            self.assets.append(attrs['src'])
        if tag == 'link' and attrs.get('rel') == 'stylesheet':
            self.assets.append(attrs['href'])


def check(url, state=None):
    session = requests.Session()
    root = session.get(url, timeout=60)
    root.raise_for_status()
    assert 'text/html' in root.headers['Content-Type']
    page = Page()
    page.feed(root.text)
    assert page.version and len(page.assets) == 2
    assets = []
    for path in page.assets:
        response = session.get(urljoin(url, path), timeout=30)
        response.raise_for_status()
        assert page.version in path
        assert 'max-age' in response.headers.get('Cache-Control', '')
        assets.append({'path': path, 'type': response.headers.get('Content-Type'), 'cache': response.headers.get('Cache-Control')})
        if path.endswith('.js'):
            imports = re.findall(r"import\('([^']+)'\)", response.text)
            assert len(imports) == 1
            module = session.get(urljoin(response.url, imports[0]), timeout=30)
            module.raise_for_status()
            assets.append({'path': module.url, 'type': module.headers.get('Content-Type'), 'cache': module.headers.get('Cache-Control')})
    params = {'date': '2026-12-19', 'tz': 'Asia/Yekaterinburg'}
    bodies = []
    for _ in range(4):
        response = session.get(url.rstrip('/') + '/api/matches', params=params, timeout=90)
        response.raise_for_status()
        assert response.headers.get('Cache-Control') == 'no-store'
        data = response.json()
        assert data['backendVersion'] == page.version and data['dataMode'] == 'ydb'
        assert data['matches'], 'Expected real saved matches for demo date'
        bodies.append(data)
    turns = [body['replicaId'] for body in bodies]
    assert turns in (['A', 'B', 'A', 'B'], ['B', 'A', 'B', 'A']), turns
    assert all(body['matches'] == bodies[0]['matches'] for body in bodies)
    invalid = session.get(url.rstrip('/') + '/api/matches', params={**params, 'date': 'bad'}, timeout=30)
    assert invalid.status_code == 422 and invalid.headers.get('Cache-Control') == 'no-store'
    empty = session.get(url.rstrip('/') + '/api/matches', params={**params, 'date': '2099-01-01'}, timeout=60)
    assert empty.status_code == 200 and empty.json()['matches'] == []
    assert empty.headers.get('Cache-Control') == 'no-store'
    assert empty.json()['replicaId'] == turns[0], 'Invalid input must not advance routing state'
    privacy = {}
    if state:
        for replica, resource in state['replicas'].items():
            result = session.get(resource['url'], timeout=30)
            assert result.status_code in (401, 403), 'Container must remain private'
            privacy[replica] = result.status_code
    return {'url': url, 'version': page.version, 'assets': assets, 'replicas': turns, 'matches': len(bodies[0]['matches']),
            'sync': bodies[0]['sync'], 'privateContainers': privacy, 'invalidStatus': invalid.status_code, 'emptyStatus': empty.status_code}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    parser.add_argument('--state')
    parser.add_argument('--output')
    args = parser.parse_args()
    state = json.loads(open(args.state, encoding='utf-8').read()) if args.state else None
    result = check(args.url, state)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        from pathlib import Path
        Path(args.output).write_text(text, encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
