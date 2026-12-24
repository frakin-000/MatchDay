"""Persistent round robin. A turn is committed before the HTTP request begins."""

import ydb

from db.repository import StorageUnavailable


class RoutingState:
    def __init__(self, repository):
        self.repository = repository
        self.retries = ydb.RetrySettings(max_retries=12, max_session_acquire_timeout=3, backoff_slot_duration=0.05)

    def initialize(self):
        repo = self.repository
        repo.pool.execute_with_retries(f'''CREATE TABLE IF NOT EXISTS `{repo.path}/routing_state` (
            route Utf8 NOT NULL, next_replica Utf8 NOT NULL, PRIMARY KEY (route));''', retry_settings=repo.retries)

        def operation(tx):
            rows = repo._rows(tx, "SELECT next_replica FROM `{{prefix}}/routing_state` WHERE route='matches';")
            if not rows:
                repo._rows(tx, "UPSERT INTO `{{prefix}}/routing_state` (route,next_replica) VALUES ('matches','A');")
        repo._run(operation)

    def take(self):
        repo = self.repository

        def operation(tx):
            rows = repo._rows(tx, "SELECT next_replica FROM `{{prefix}}/routing_state` WHERE route='matches';")
            if not rows or rows[0]['next_replica'] not in ('A', 'B'):
                raise StorageUnavailable('Routing state is not initialized')
            selected = rows[0]['next_replica']
            repo._rows(tx, "UPDATE `{{prefix}}/routing_state` SET next_replica=$next WHERE route='matches';",
                       {'next': ('B' if selected == 'A' else 'A', ydb.PrimitiveType.Utf8)})
            return selected
        try:
            return repo.pool.retry_tx_sync(operation, retry_settings=self.retries)
        except (ydb.Error, TimeoutError) as exc:
            raise StorageUnavailable('Routing state unavailable') from exc
