from decimal import Decimal

import pytest

from scripts.measure_cloud import units_from_metadata


def test_duplicate_cost_headers_are_not_double_counted():
    assert units_from_metadata([('x-ydb-consumed-units', '1.5'), ('x-ydb-consumed-units', '1.5')]) == Decimal('1.5')
    assert units_from_metadata([('other', 'value')]) is None
    with pytest.raises(ValueError):
        units_from_metadata([('x-ydb-consumed-units', '1'), ('x-ydb-consumed-units', '2')])


def test_cost_collection_preserves_original_rpc_headers():
    from types import SimpleNamespace
    from db.cost import CostMeter
    details = SimpleNamespace(method='/Query/ExecuteQuery', timeout=3, metadata=[('authorization', 'test-token')],
                              credentials=None, wait_for_ready=None, compression=None)
    seen = []
    call = SimpleNamespace(add_done_callback=lambda callback: None)

    def continuation(actual, request):
        seen.append(actual.metadata)
        return call

    CostMeter().intercept_unary_unary(continuation, details, object())
    assert seen == [details.metadata]
