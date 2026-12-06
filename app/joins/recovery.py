"""Reclaim formal joins from the independent bench archives.

The intake archive may be rolled back to a pre-signing backup while the two
bench archives keep their original records.  Every completed signing is
replicated to both benches as a full snapshot keyed by the original join id,
so these read-only HTTP lookups can recover the exact signed piece.
"""

import json

from app.spec.references import SIDES

from .archive import ArchiveUnavailable
from .evidence import JoinEvidenceConflict


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def find_join_by_id(archive: object, join_id: str) -> dict | None:
    """Return the replicated snapshot for join_id, or None when both verify absence.

    A positive answer from any reachable bench is authoritative: either bench
    alone can provide the complete formal piece.  If no bench has the record
    but a required endpoint could not be reached, the result cannot be
    verified and ArchiveUnavailable is raised.
    """
    lookup = getattr(archive, 'get_join_record', None)
    if lookup is None:
        return None
    unreachable = False
    for side in SIDES:
        try:
            record = lookup(side, join_id)
        except ArchiveUnavailable:
            unreachable = True
            continue
        if isinstance(record, dict):
            return record
    if unreachable:
        raise ArchiveUnavailable('A required production bench could not verify the join')
    return None


def find_order_join(order_id: str, indexed: dict[str, dict], archive: object) -> dict | None:
    """Find the unique formal piece for an order and reconcile the submitted group.

    Returns the stored snapshot when the same order/group was signed before
    the intake rollback, None when both benches verifiably never signed it,
    raises JoinEvidenceConflict for conflicting evidence and
    ArchiveUnavailable when the absence cannot be核定.
    """
    lookup = getattr(archive, 'get_order_join_record', None)
    if lookup is None:
        return None
    records: list[dict] = []
    unreachable = False
    for side in SIDES:
        try:
            record = lookup(side, order_id)
        except ArchiveUnavailable:
            unreachable = True
            continue
        if isinstance(record, dict):
            records.append(record)
    if not records:
        if unreachable:
            raise ArchiveUnavailable('A required production bench could not verify the order join')
        return None

    primary = records[0]
    for other in records[1:]:
        if _canonical(other) != _canonical(primary):
            raise JoinEvidenceConflict('The two production benches archive conflicting formal pieces')
    if primary.get('order_id') != order_id:
        raise JoinEvidenceConflict('A bench formal record belongs to a different order')
    receipts = primary.get('receipts')
    if not isinstance(receipts, dict) or _canonical(receipts) != _canonical(indexed):
        raise JoinEvidenceConflict('The order has a formal piece joined with different evidence')
    return primary
