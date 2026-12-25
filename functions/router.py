"""API Gateway HTTP integration; private replicas authenticated by function IAM."""

import json
import os
import re
import time
from zoneinfo import ZoneInfoNotFoundError

import requests
from urllib3.util import Timeout

from backend.calendar import utc_day_range
from data.main import LEAGUES
from db.repository import StorageUnavailable
from db.routing import RoutingState
from db.deadline import Deadline
from db.ydb_store import YdbSchedule, YdbSettings

_repository = None


def reply(status, message):
    return {'statusCode': status, 'headers': {'Content-Type': 'application/json', 'Cache-Control': 'no-store'},
            'isBase64Encoded': False, 'body': json.dumps({'detail': message}, ensure_ascii=False)}


def route_request(event, context, state, urls, *, send=requests.get, clock=time.monotonic):
    if event.get('httpMethod') != 'GET':
        return reply(405, 'Метод не поддерживается.')
    if event.get('path') != '/api/matches':
        return reply(404, 'Маршрут не найден.')
    params = event.get('queryStringParameters') or {}
    try:
        if not isinstance(params.get('date'), str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', params['date']):
            raise ValueError()
        if not isinstance(params.get('tz'), str) or not params['tz']:
            raise ValueError()
        if 'league' in params and params['league'] not in LEAGUES:
            raise ValueError()
        utc_day_range(params['date'], params['tz'])
    except (ValueError, ZoneInfoNotFoundError, OverflowError, TypeError):
        return reply(422, 'Неверные дата, часовой пояс или лига.')
    stage, selected = 'routing', None
    started = clock()
    try:
        remaining = getattr(context, 'get_remaining_time_in_millis', lambda: 60000)() / 1000
        deadline = Deadline(min(50, remaining - 2), clock=clock)
        token = context.token['access_token']
        if not token:
            raise ValueError()
        selected = state.take(deadline=deadline.capped(10))
        stage = 'replica'
        remaining = deadline.remaining()
        response = send(urls[selected].rstrip('/') + '/api/matches',
                        params={key: params[key] for key in ('date', 'tz', 'league') if key in params},
                        headers={'Authorization': f'Bearer {token}'},
                        timeout=Timeout(total=remaining, connect=min(5, remaining), read=remaining), allow_redirects=False)
        deadline.remaining()
        return {'statusCode': response.status_code, 'headers': {'Content-Type': 'application/json', 'Cache-Control': 'no-store'},
                'isBase64Encoded': False, 'body': response.content.decode('utf-8')}
    except (StorageUnavailable, requests.RequestException, TimeoutError, KeyError, AttributeError, ValueError) as exc:
        print(json.dumps({'event': 'schedule_failed', 'stage': stage, 'replica': selected,
                          'errorType': type(exc).__name__, 'requestId': getattr(context, 'request_id', None),
                          'elapsedSeconds': round(clock() - started, 3)}))
        return reply(503, 'Расписание временно недоступно. Повторите запрос позже.')


def handler(event, context):
    global _repository
    if _repository is None:
        _repository = YdbSchedule(YdbSettings.from_env())
    return route_request(event, context, RoutingState(_repository), {'A': os.getenv('REPLICA_A_URL', ''), 'B': os.getenv('REPLICA_B_URL', '')})
