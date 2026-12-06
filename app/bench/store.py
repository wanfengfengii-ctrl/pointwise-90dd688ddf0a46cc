from contextlib import contextmanager
import json
import sqlite3


class LoadedSnapshotConflict(ValueError):
    pass


class JoinRecordConflict(ValueError):
    """A bench already archives a different formal piece for the same id/order."""


class BenchStore:
    def __init__(self, database, side: str):
        self.database = database
        self.side = side
        database.initialize(
            'CREATE TABLE IF NOT EXISTS bench_identity (slot INTEGER PRIMARY KEY CHECK (slot = 1), side TEXT NOT NULL)',
            'CREATE TABLE IF NOT EXISTS loaded ('
            'ticket_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL UNIQUE, snapshot TEXT NOT NULL)',
            'CREATE TABLE IF NOT EXISTS trials ('
            'trial_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES loaded(ticket_id), '
            'snapshot TEXT NOT NULL, UNIQUE (ticket_id, trial_id))',
            'CREATE TABLE IF NOT EXISTS receipts ('
            'receipt_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL UNIQUE, trial_id TEXT NOT NULL, snapshot TEXT NOT NULL, '
            'FOREIGN KEY (ticket_id, trial_id) REFERENCES trials(ticket_id, trial_id))',
            'CREATE TABLE IF NOT EXISTS join_records ('
            'join_id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE, snapshot TEXT NOT NULL)',
        )
        with self.write_transaction() as connection:
            connection.execute('INSERT OR IGNORE INTO bench_identity VALUES (1, ?)', (side,))
            saved_side = connection.execute('SELECT side FROM bench_identity WHERE slot = 1').fetchone()[0]
            if saved_side != side:
                raise ValueError('This bench archive belongs to the other side')

    @contextmanager
    def write_transaction(self):
        with self.database.write() as connection:
            yield connection

    def load_ticket(self, connection, snapshot: dict) -> dict:
        ticket_id = snapshot['ticket']['ticket_id']
        claim_id = snapshot['claim_id']
        row = connection.execute(
            'SELECT snapshot FROM loaded WHERE ticket_id = ? OR claim_id = ?', (ticket_id, claim_id),
        ).fetchone()
        if row:
            existing = json.loads(row[0])
            if existing != snapshot:
                raise LoadedSnapshotConflict('The stored claim is different')
            return existing
        connection.execute('INSERT INTO loaded VALUES (?, ?, ?)', (ticket_id, claim_id, json.dumps(snapshot)))
        return snapshot

    def _snapshot(self, statement: str, value: str, connection=None) -> dict | None:
        if connection is None:
            with self.database.read() as connection:
                return self._snapshot(statement, value, connection)
        row = connection.execute(statement, (value,)).fetchone()
        return json.loads(row[0]) if row else None

    def get_ticket(self, reference: str, *, by_claim: bool = False, connection=None) -> dict | None:
        if by_claim:
            return self._snapshot('SELECT snapshot FROM loaded WHERE claim_id = ?', reference, connection)
        return self._snapshot('SELECT snapshot FROM loaded WHERE ticket_id = ?', reference, connection)

    def save_trial(self, connection, trial: dict) -> None:
        connection.execute(
            'INSERT INTO trials VALUES (?, ?, ?)', (trial['trial_id'], trial['ticket_id'], json.dumps(trial)),
        )

    def get_trial(self, trial_id: str, *, connection=None) -> dict | None:
        return self._snapshot('SELECT snapshot FROM trials WHERE trial_id = ?', trial_id, connection)

    def find_first_receipt(self, connection, ticket_id: str) -> dict | None:
        return self._snapshot('SELECT snapshot FROM receipts WHERE ticket_id = ?', ticket_id, connection)

    def get_receipt(self, receipt_id: str) -> dict | None:
        return self._snapshot('SELECT snapshot FROM receipts WHERE receipt_id = ?', receipt_id)

    def save_first_receipt(self, connection, receipt: dict) -> None:
        connection.execute(
            'INSERT INTO receipts VALUES (?, ?, ?, ?)',
            (receipt['receipt_id'], receipt['ticket_id'], receipt['trial_id'], json.dumps(receipt)),
        )

    def get_join_record(self, join_id: str) -> dict | None:
        return self._snapshot('SELECT snapshot FROM join_records WHERE join_id = ?', join_id)

    def get_order_join_record(self, order_id: str) -> dict | None:
        return self._snapshot('SELECT snapshot FROM join_records WHERE order_id = ?', order_id)

    def save_join_record(self, snapshot: dict) -> dict:
        """Store a replicated formal join snapshot, idempotently for identical content."""
        join_id = snapshot['join_id']
        order_id = snapshot['order_id']
        encoded = json.dumps(snapshot)
        with self.write_transaction() as connection:
            row = connection.execute(
                'SELECT snapshot FROM join_records WHERE join_id = ?', (join_id,),
            ).fetchone()
            if row is not None:
                existing = json.loads(row[0])
                if existing != snapshot:
                    raise JoinRecordConflict('The join id already carries a different formal piece')
                return existing
            row = connection.execute(
                'SELECT snapshot FROM join_records WHERE order_id = ?', (order_id,),
            ).fetchone()
            if row is not None:
                existing = json.loads(row[0])
                if existing.get('join_id') != join_id or existing != snapshot:
                    raise JoinRecordConflict('The order already carries a different formal piece')
                return existing
            try:
                connection.execute(
                    'INSERT INTO join_records VALUES (?, ?, ?)', (join_id, order_id, encoded),
                )
            except sqlite3.IntegrityError:
                # A concurrent replication won the unique key; reconcile with its record.
                row = connection.execute(
                    'SELECT snapshot FROM join_records WHERE join_id = ? OR order_id = ?',
                    (join_id, order_id),
                ).fetchone()
                if row is None:
                    raise
                existing = json.loads(row[0])
                if existing != snapshot:
                    raise JoinRecordConflict('Concurrent replication stored a different formal piece')
                return existing
        return snapshot
