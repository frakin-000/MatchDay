"""Stamp static frontend version and cache keys; no bundler or external assets."""

import argparse
import re
import subprocess
from pathlib import Path

from data.cli import configure_stdout

ROOT = Path(__file__).resolve().parents[1]


def build(directory: Path, version: str):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Use a version of up to 64 letters, numbers, dots, underscores or hyphens')
    page = directory / 'index.html'
    content = page.read_text(encoding='utf-8')
    for pattern in (r'(<meta name="matchday-version" content=")[^"]*(">)',
                    r'(/static/style\.css\?v=)[A-Za-z0-9._-]+',
                    r'(/static/app\.js\?v=)[A-Za-z0-9._-]+'):
        content, count = re.subn(pattern, lambda match: match[1] + version + (match[2] if match.lastindex == 2 else ''), content)
        if count != 1:
            raise ValueError('Expected exactly one version marker and one entry asset of each kind')
    page.write_text(content, encoding='utf-8')


def main():
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version')
    parser.add_argument('--directory', type=Path, default=ROOT / 'frontend')
    args = parser.parse_args()
    version = args.version
    if version is None:
        result = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT, capture_output=True, text=True, check=True)
        version = result.stdout.strip()
    try:
        build(args.directory, version)
    except (ValueError, OSError):
        parser.exit(2, 'Invalid frontend version, directory or HTML version markers.\n')
    print(f'Frontend build: {version}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
