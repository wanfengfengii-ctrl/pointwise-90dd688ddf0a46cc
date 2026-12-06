from dataclasses import asdict, dataclass
import json
import sqlite3
from uuid import uuid4

from .evidence import JoinEvidenceConflict, index_submission, verify_pair
from .measure import measure_join
from .recovery import find_order_join


@dataclass(frozen=True)
class FinalJoin:
    join_id: str
    order_id: str
    map_id: str
    width: int
    measurement: dict
    style: dict
    receipts: dict[str, dict]


def install_joins(database) -> None:
    database.initialize(
        'CREATE TABLE IF NOT EXISTS joins ('
        'join_id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE, snapshot TEXT NOT NULL)',
    )


def _for_order(connection, order_id: str) -> FinalJoin | None:
    row = connection.execute('SELECT snapshot FROM joins WHERE order_id = ?', (order_id,)).fetchone()
    return FinalJoin(**json.loads(row[0])) if row else None


def _replay(existing: FinalJoin, indexed: dict[str, dict]) -> FinalJoin:
    if json.dumps(existing.receipts, sort_keys=True) != json.dumps(indexed, sort_keys=True):
        raise JoinEvidenceConflict('The order has been joined with different evidence')
    return existing


def _insert_result(database, result: FinalJoin, indexed: dict[str, dict]) -> FinalJoin:
    """Commit the formal piece, re-checking the order unique constraint under race.

    Returns the piece that now represents the order: the inserted result, or
    the concurrently committed piece after reconciling the same evidence.
    """
    encoded = json.dumps(asdict(result))
    with database.write() as connection:
        existing = _for_order(connection, result.order_id)
        if existing is not None:
            return _replay(existing, indexed)
        try:
            connection.execute('INSERT INTO joins VALUES (?, ?, ?)',
                               (result.join_id, result.order_id, encoded))
        except sqlite3.IntegrityError:
            existing = _for_order(connection, result.order_id)
            if existing is None:
                raise
            return _replay(existing, indexed)
    return result


def _publish_to_benches(archive, result: FinalJoin) -> None:
    publish = getattr(archive, 'put_join_record', None)
    if publish is None:
        # Plain callable archives (tests/mocks) only perform receipt verification.
        return
    snapshot = asdict(result)
    for side in ('left', 'right'):
        publish(side, snapshot)


def _build_result(order_id: str, pair) -> FinalJoin:
    measurement = measure_join(pair)
    return FinalJoin(
        uuid4().hex, order_id, pair.left.map_id, measurement.width, asdict(measurement),
        dict(pair.left_basis.ticket.style), {'left': asdict(pair.left), 'right': asdict(pair.right)},
    )


def finalize_join(database, order_id: str, submitted: object, archive) -> FinalJoin:
    indexed = index_submission(order_id, submitted)

    # The acceptance archive is authoritative while it still holds the piece:
    # replay is served locally and never depends on bench availability.
    with database.read() as connection:
        existing = _for_order(connection, order_id)
    if existing is not None:
        return _replay(existing, indexed)

    # The intake archive was rolled back: re-claim the unique original number
    # from the complete formal copies replicated at the production benches.
    recovered_snapshot = find_order_join(order_id, indexed, archive)
    if recovered_snapshot is not None:
        recovered = FinalJoin(**recovered_snapshot)
        return _insert_result(database, recovered, indexed)

    # No formal piece is verifiable anywhere: first signing from the originals.
    pair = verify_pair(order_id, submitted, archive)
    result = _build_result(order_id, pair)
    committed = _insert_result(database, result, indexed)
    if committed.join_id != result.join_id:
        # A concurrent signing already committed this order's unique piece.
        return committed

    # The formal piece is committed; replicate the complete snapshot to both
    # benches before the signing response succeeds, so either bench can provide
    # the formal item independently even if the intake archive is later lost.
    _publish_to_benches(archive, committed)
    return committed


def get_join_snapshot(database, join_id: str) -> dict | None:
    with database.read() as connection:
        row = connection.execute('SELECT snapshot FROM joins WHERE join_id = ?', (join_id,)).fetchone()
    return json.loads(row[0]) if row else None
