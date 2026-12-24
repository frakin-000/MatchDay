"""The JSON boundary consumed by the browser and described by OpenAPI."""

from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from db.repository import utc

LeagueCode = Literal['PL', 'BL1', 'SA', 'FL1', 'PD']
UtcTimestamp = Annotated[AwareDatetime, AfterValidator(utc)]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class BroadcastResponse(ApiModel):
    kind: Literal['match', 'guide']
    provider: str = Field(min_length=1)
    url: str = Field(min_length=1)


class MatchResponse(ApiModel):
    id: int = Field(strict=True, gt=0, lt=2**64)
    league: LeagueCode
    home: str
    away: str
    kickoffUtc: UtcTimestamp
    status: str
    broadcast: BroadcastResponse | None


class SyncResponse(ApiModel):
    lastSuccessAt: UtcTimestamp | None
    state: Literal['ok', 'failed', 'pending']


class ScheduleResponse(ApiModel):
    date: date
    tz: str
    matches: list[MatchResponse]
    nextMatchDate: date | None
    sync: dict[LeagueCode, SyncResponse]
    backendVersion: str = Field(min_length=1)
    replicaId: str = Field(min_length=1)
    dataMode: Literal['demo', 'memory', 'ydb']


class ErrorResponse(ApiModel):
    detail: str
