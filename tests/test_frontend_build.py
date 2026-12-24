import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).parents[1]


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.version = None
        self.urls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta' and attrs.get('name') == 'matchday-version':
            self.version = attrs['content']
        if tag == 'link' and attrs.get('rel') == 'stylesheet':
            self.urls.append(attrs['href'])
        if tag == 'script' and attrs.get('type') == 'module':
            self.urls.append(attrs['src'])


def test_build_stamps_display_version_and_invalidates_static_entry_assets(tmp_path):
    page = tmp_path / 'index.html'
    page.write_bytes((ROOT / 'frontend/index.html').read_bytes())
    result = subprocess.run([sys.executable, '-m', 'scripts.build_frontend', '--directory', str(tmp_path), '--version', 'test-5.0'], cwd=ROOT, capture_output=True)
    assert result.returncode == 0, result.stderr
    assets = Assets()
    assets.feed(page.read_text(encoding='utf-8'))
    assert assets.version == 'test-5.0'
    assert len(assets.urls) == 2
    assert all(parse_qs(urlsplit(url).query)['v'] == ['test-5.0'] for url in assets.urls)
    before = page.read_bytes()
    result = subprocess.run([sys.executable, '-m', 'scripts.build_frontend', '--directory', str(tmp_path), '--version', '<script>'], cwd=ROOT, capture_output=True)
    assert result.returncode == 2
    assert page.read_bytes() == before
