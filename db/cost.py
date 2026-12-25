"""Opt-in per-RPC cost measurement, collecting only method/status/RU metadata."""

import threading
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

import grpc


def units_from_metadata(metadata):
    values = {Decimal(value) for key, value in metadata or [] if key == 'x-ydb-consumed-units'}
    if not values:
        return None
    if len(values) != 1 or any(not value.is_finite() or value < 0 for value in values):
        raise ValueError('Ambiguous or invalid server cost metadata')
    return values.pop()


class CostMeter(grpc.UnaryUnaryClientInterceptor, grpc.UnaryStreamClientInterceptor):
    def __init__(self):
        self.case = 'setup'
        self.records = []
        self.lock = threading.Lock()

    def intercept(self, continuation, details, request, streaming):
        call = continuation(details, request)
        case, recorded = self.case, [False]

        def finish(*args):
            try:
                units = units_from_metadata(call.trailing_metadata())
                record = {'case': case, 'method': details.method.rsplit('/', 1)[-1],
                          'ru': str(units) if units is not None else None, 'status': call.code().name}
            except Exception as exc:
                record = {'case': case, 'method': details.method.rsplit('/', 1)[-1], 'ru': None, 'errorType': type(exc).__name__}
                if isinstance(exc, ValueError):
                    record['ambiguousRUHeaders'] = [value for key, value in call.trailing_metadata() if key == 'x-ydb-consumed-units']
            with self.lock:
                if not recorded[0]:
                    recorded[0] = True
                    self.records.append(record)

        if streaming:
            if not call.add_callback(finish):
                finish()
        else:
            call.add_done_callback(finish)
        return call

    def intercept_unary_unary(self, continuation, details, request):
        return self.intercept(continuation, details, request, False)

    def intercept_unary_stream(self, continuation, details, request):
        return self.intercept(continuation, details, request, True)


@contextmanager
def measure_cost():
    meter = CostMeter()
    secure, insecure = grpc.secure_channel, grpc.insecure_channel
    with patch('grpc.secure_channel', side_effect=lambda *a, **k: grpc.intercept_channel(secure(*a, **k), meter)), \
         patch('grpc.insecure_channel', side_effect=lambda *a, **k: grpc.intercept_channel(insecure(*a, **k), meter)):
        yield meter


def reported_total(records):
    values = [Decimal(row['ru']) for row in records if row.get('ru') is not None]
    return sum(values, Decimal(0)) if values else None
