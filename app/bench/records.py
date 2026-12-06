"""Formal join copies replicated to a production bench.

A bench only stores complete join snapshots that the intake service has already
signed.  Producing a first receipt or preparing a join never writes here, so a
bench can independently answer for the formal piece after the intake archive
is rolled back.
"""

from app.spec.references import SIDES

from .store import BenchStore, JoinRecordConflict


class UnknownJoinRecord(LookupError):
    pass


SNAPSHOT_FIELDS = ('join_id', 'order_id', 'map_id', 'width', 'measurement', 'style', 'receipts')


def store_join_record(store: BenchStore, snapshot: object) -> dict:
    if not isinstance(snapshot, dict) or not all(field in snapshot for field in SNAPSHOT_FIELDS):
        raise JoinRecordConflict('A complete formal join snapshot is required')
    join_id = snapshot['join_id']
    order_id = snapshot['order_id']
    if not isinstance(join_id, str) or not join_id.strip():
        raise JoinRecordConflict('A nonempty join_id is required')
    if not isinstance(order_id, str) or not order_id.strip():
        raise JoinRecordConflict('A nonempty order_id is required')
    receipts = snapshot['receipts']
    if not isinstance(receipts, dict) or set(receipts) != set(SIDES):
        raise JoinRecordConflict('The formal snapshot must index the left and right originals')
    for side in SIDES:
        receipt = receipts[side]
        if not isinstance(receipt, dict) or receipt.get('side') != side:
            raise JoinRecordConflict(f'The {side} original does not match its bench side')
        if not isinstance(receipt.get('receipt_id'), str) or not receipt['receipt_id'].strip():
            raise JoinRecordConflict(f'The {side} original is missing its receipt identifier')
    return store.save_join_record(snapshot)


def fetch_join_record(store: BenchStore, join_id: str) -> dict | None:
    return store.get_join_record(join_id)


def fetch_order_join_record(store: BenchStore, order_id: str) -> dict | None:
    return store.get_order_join_record(order_id)
