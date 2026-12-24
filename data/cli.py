"""Consistent CLI output on Windows, including redirected query plans."""

import sys


def configure_stdout():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
