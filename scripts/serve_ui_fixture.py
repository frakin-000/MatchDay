"""Local UI acceptance data; no YDB or provider requests. Never deploy this helper."""

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from fastapi.responses import JSONResponse

from backend.main import create_app
from data.main import LEAGUES, normalize_schedule
from db.memory import MemorySchedule

ROOT = Path(__file__).resolve().parents[1]


def fixture_app(interactive_checks=False):
    store = MemorySchedule()
    rows = normalize_schedule(json.loads((ROOT / 'data/fixtures/ui-matches.json').read_text(encoding='utf-8')))
    for league in LEAGUES:
        matches = [row for row in rows if row.competition_code == league]
        if matches:
            store.import_league(league, matches, attempted_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    store.record_failure('BL1', datetime(2026, 1, 2, tzinfo=timezone.utc), 'timeout')
    store.record_failure('PD', datetime(2026, 1, 2, tzinfo=timezone.utc), 'timeout')
    store.apply_catalog(ROOT / 'data/fixtures/broadcasts.ru.json')
    app = create_app(store, demo=True, backend_version='ui-check', replica_id='TEST')
    failed_once = False
    @app.middleware('http')
    async def controlled_checks(request, call_next):
        nonlocal failed_once
        if interactive_checks and request.url.path == '/api/matches':
            day = request.query_params.get('date')
            if day == '2026-12-18':
                await asyncio.sleep(1.5)
            if day == '2026-12-20' and not failed_once:
                failed_once = True
                return JSONResponse(status_code=503, content={'detail': 'Учебная ошибка сети; следующий запрос пройдёт.'}, headers={'Cache-Control': 'no-store'})
        return await call_next(request)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8200)
    parser.add_argument('--interactive-checks', action='store_true', help='Delay 18 Dec requests; return 503 on first 20 Dec request')
    args = parser.parse_args()
    uvicorn.run(fixture_app(args.interactive_checks), host='127.0.0.1', port=args.port)


if __name__ == '__main__':
    main()
