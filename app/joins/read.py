from .finalize import get_join_snapshot
from .recovery import find_join_by_id


class UnknownJoin(LookupError):
    pass


def read_join(database, join_id: str, archive=None) -> dict:
    # The acceptance archive is checked first and, when it holds the piece,
    # answers without any cross-end call so bench outages cannot affect reads.
    snapshot = get_join_snapshot(database, join_id)
    if snapshot is not None:
        return snapshot

    # After an intake rollback the original number is recovered from the
    # formal copies kept independently by the production benches.  This path
    # is strictly read-only: it never writes the intake archive.
    if archive is not None:
        snapshot = find_join_by_id(archive, join_id)
        if snapshot is not None:
            return snapshot

    raise UnknownJoin('Joined piece does not exist')
