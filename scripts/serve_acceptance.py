"""Loopback-only acceptance API with explicit fault controls. Never deploy this module."""

import asyncio
import os

from fastapi.responses import JSONResponse

from backend.main import create_app
from db.ydb_store import YdbSchedule, YdbSettings


def factory():
    settings = YdbSettings.from_env()
    if settings.endpoint != 'grpc://localhost:2140' or not settings.prefix.startswith('acceptance_'):
        raise ValueError('Acceptance requires its isolated localhost:2140 database namespace')
    repo = YdbSchedule(settings)
    repo.driver.wait(timeout=15, fail_fast=True)
    app = create_app(repo, demo=True, backend_version='acceptance-7', replica_id=os.getenv('REPLICA_ID', 'A'))
    control = {'failNext': False, 'delayDate': None, 'requests': 0}

    @app.middleware('http')
    async def faults(request, call_next):
        if request.url.path == '/api/matches':
            control['requests'] += 1
            if request.query_params.get('date') == control['delayDate']:
                await asyncio.sleep(2)
            if control['failNext']:
                control['failNext'] = False
                return JSONResponse({'detail': 'Учебный сбой приёмки; повторите текущий запрос.'}, status_code=503,
                                    headers={'Cache-Control': 'no-store'})
        return await call_next(request)

    @app.post('/__acceptance/control')
    def update(values: dict):
        for key in ('failNext', 'delayDate'):
            if key in values:
                control[key] = values[key]
        return control

    @app.get('/__acceptance/status')
    def status():
        return control

    return app
