"""Run with python -m uvicorn backend.main:app from the project root."""

import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import date as Date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, Query, Response, Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from data.main import LEAGUES, normalize_schedule
from db.memory import MemorySchedule
from db.repository import ScheduleRepository, StorageUnavailable, timestamp_range
from db.ydb_store import YdbSchedule, YdbSettings
from backend.schemas import ScheduleResponse, ErrorResponse, LeagueCode

ROOT = Path(__file__).resolve().parents[1]


def utc_day_range(day: str, tz: str) -> tuple[datetime, datetime]:
    zone = ZoneInfo(tz)
    date = Date.fromisoformat(day)
    start = datetime.combine(date, time.min, zone)
    end = datetime.combine(date + timedelta(days=1), time.min, zone)
    return timestamp_range(start.astimezone(timezone.utc), end.astimezone(timezone.utc))


def create_app(repository: ScheduleRepository | None = None, *, demo: bool = False, ydb_settings: YdbSettings | None = None, backend_version: str | None = None, replica_id: str | None = None) -> FastAPI:
    # Capture identity once; changes to process environment cannot relabel a running replica.
    backend_version = backend_version if backend_version is not None else os.getenv('BACKEND_VERSION', 'dev')
    replica_id = replica_id if replica_id is not None else os.getenv('REPLICA_ID', 'A')
    if not backend_version.strip() or not replica_id.strip():
        raise ValueError('Backend version and replica ID must be nonempty')
    owned_repository = repository is None and ydb_settings is not None and not demo
    if demo and repository is None:
        repository = MemorySchedule()
        payload = json.loads((ROOT / "data/fixtures/broadcast-matches.json").read_text(encoding="utf-8"))
        matches = normalize_schedule(payload)
        for league in LEAGUES:
            rows = [match for match in matches if match.competition_code == league]
            if rows:
                repository.import_league(league, rows)
        repository.apply_catalog(ROOT / 'data/fixtures/broadcasts.ru.json')
    @asynccontextmanager
    async def lifespan(app):
        nonlocal repository
        if owned_repository:
            repository = YdbSchedule(ydb_settings)
        try:
            yield
        finally:
            if owned_repository and repository is not None:
                repository.close()

    app = FastAPI(title="MatchDay", version="0.1.0", lifespan=lifespan)

    @app.middleware('http')
    async def schedule_cache_control(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.rstrip('/') == '/api/matches':
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_parameters(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={'detail': 'Неверные параметры запроса: проверьте date (YYYY-MM-DD), tz (зона IANA) и league.'})

    @app.exception_handler(ResponseValidationError)
    async def invalid_response(request: Request, exc: ResponseValidationError):
        logging.getLogger(__name__).error('Schedule response failed contract validation')
        return JSONResponse(status_code=500, content={'detail': 'Внутренняя ошибка расписания.'})

    app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")

    @app.get("/")
    def index():
        return FileResponse(ROOT / "frontend/index.html")

    @app.get('/api/matches', response_model=ScheduleResponse, responses={
        422: {'model': ErrorResponse, 'description': 'Invalid date, timezone or league'},
        503: {'model': ErrorResponse, 'description': 'Schedule storage unavailable'},
        500: {'model': ErrorResponse, 'description': 'Internal response contract violation'},
    })
    def matches(response: Response, date: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$", description='Local calendar date, YYYY-MM-DD'), tz: str = Query(min_length=1, description='IANA timezone, e.g. Asia/Yekaterinburg'), league: LeagueCode | None = None):
        try:
            start, end = utc_day_range(date, tz)
        except (ValueError, ZoneInfoNotFoundError, OverflowError):
            raise HTTPException(422, "Неверная дата или часовой пояс") from None
        if repository is None:
            raise HTTPException(503, "Хранилище не настроено. Запустите локальный деморежим.")
        try:
            rows, future, sync, broadcasts = repository.read_schedule(start, end, (league,) if league else LEAGUES)
        except StorageUnavailable:
            raise HTTPException(503, 'Расписание временно недоступно. Повторите запрос позже.') from None
        response.headers["Cache-Control"] = "no-store"
        return {
            "date": date, "tz": tz,
            "matches": [{"id": m.match_id, "league": m.competition_code, "home": m.home_team, "away": m.away_team, "kickoffUtc": m.kickoff_utc.isoformat().replace("+00:00", "Z"), "status": m.status, "broadcast": broadcasts[m.match_id]} for m in rows],
            "nextMatchDate": future.kickoff_utc.astimezone(ZoneInfo(tz)).date().isoformat() if not rows and future else None,
            "sync": sync,
            "backendVersion": backend_version,
            "replicaId": replica_id,
            "dataMode": 'demo' if demo else ('memory' if isinstance(repository, MemorySchedule) else 'ydb'),
        }

    return app


app = create_app(demo=os.getenv("MATCHDAY_DEMO") == "1", ydb_settings=YdbSettings.from_env() if os.getenv('YDB_ENDPOINT') else None)
