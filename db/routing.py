"""Persistent round robin. A turn is committed before the HTTP request begins."""

import time

import ydb

from db.repository import StorageUnavailable
from db.deadline import Deadline


class RoutingState:
    def __init__(self, repository):
        self.repository = repository

    def initialize(self):
        repo = self.repository
        repo.pool.execute_with_retries(f'''CREATE TABLE IF NOT EXISTS `{repo.path}/routing_state` (
            route Utf8 NOT NULL, next_replica Utf8 NOT NULL, PRIMARY KEY (route));''', retry_settings=repo.retries)

        def operation(tx):
            rows = repo._rows(tx, "SELECT next_replica FROM `{{prefix}}/routing_state` WHERE route='matches';")
            if not rows:
                repo._rows(tx, "UPSERT INTO `{{prefix}}/routing_state` (route,next_replica) VALUES ('matches','A');")
        repo._run(operation)

    def take(self, *, deadline=None, sleep=time.sleep):
        repo = self.repository
        deadline = deadline or Deadline(10)
        try:
            repo.driver.wait(timeout=deadline.remaining(3), fail_fast=False)
            for attempt in range(13):
                try:
                    with repo.pool.checkout(timeout=deadline.remaining(3)) as session:
                        query, values = repo._sql('''
                            UPDATE `{{prefix}}/routing_state`
                            SET next_replica = CASE next_replica WHEN $a THEN $b WHEN $b THEN $a ELSE next_replica END
                            WHERE route='matches';
                            SELECT next_replica FROM `{{prefix}}/routing_state` WHERE route='matches';''',
                            {'a': ('A', ydb.PrimitiveType.Utf8), 'b': ('B', ydb.PrimitiveType.Utf8)})
                        # One serializable, auto-committed RPC: no unbounded begin/commit/rollback calls.
                        tx = session.transaction()
                        rows = [row for part in tx.execute(query, values, commit_tx=True,
                                settings=ydb.BaseRequestSettings().with_timeout(deadline.remaining(3))) for row in part.rows]
                        if not rows or rows[0]['next_replica'] not in ('A', 'B'):
                            raise StorageUnavailable('Routing state is not initialized')
                        return 'A' if rows[0]['next_replica'] == 'B' else 'B'
                except (ydb.Aborted, ydb.BadSession, ydb.SessionExpired):
                    # These statuses guarantee no committed turn. The SDK invalidates a dead session,
                    # so checkout obtains a replacement; ambiguous commit errors are never retried.
                    if attempt == 12:
                        raise
                    sleep(deadline.remaining(0.05))
        except (ydb.Error, TimeoutError) as exc:
            raise StorageUnavailable('Routing state unavailable') from exc
