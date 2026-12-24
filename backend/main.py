"""Run with python -m uvicorn backend.main:app from the project root."""

import json
import os
from contextlib import asynccontextmanager
from datetime import date as Date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from data.main import LEAGUES, normalize_schedule
from db.memory import MemorySchedule
from db.repository import ScheduleRepository, StorageUnavailable, timestamp_range
from db.ydb_store import YdbSchedule, YdbSettings

ROOT = Path(__file__).resolve().parents[1]


def utc_day_range(day: str, tz: str) -> tuple[datetime, datetime]:
    zone = ZoneInfo(tz)
    date = Date.fromisoformat(day)
    start = datetime.combine(date, time.min, zone)
    end = datetime.combine(date + timedelta(days=1), time.min, zone)
    return timestamp_range(start.astimezone(timezone.utc), end.astimezone(timezone.utc))


def create_app(repository: ScheduleRepository | None = None, *, demo: bool = False, ydb_settings: YdbSettings | None = None) -> FastAPI:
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
    app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")

    @app.get("/")
    def index():
        return FileResponse(ROOT / "frontend/index.html")

    @app.get("/api/matches")
    def matches(response: Response, date: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"), tz: str = Query(min_length=1), league: str | None = None):
        if league is not None and league not in LEAGUES:
            raise HTTPException(422, "Неизвестная лига")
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
            "backendVersion": os.getenv("BACKEND_VERSION", "dev"),
            "replicaId": os.getenv("REPLICA_ID", "A"),
            "dataMode": 'demo' if demo else ('memory' if isinstance(repository, MemorySchedule) else 'ydb'),
        }

    return app


app = create_app(demo=os.getenv("MATCHDAY_DEMO") == "1", ydb_settings=YdbSettings.from_env() if os.getenv('YDB_ENDPOINT') else None)
