import argparse
from contextlib import closing, contextmanager
from http.client import RemoteDisconnected
import json
from pathlib import Path
from queue import Empty, Queue
import sqlite3

from tests.fixture import SIDES, WorkshopFixture


def expect(actual, expected, operation):
    if actual != expected:
        raise AssertionError(f"{operation}: expected {expected!r}, got {actual!r}")


def copy_database(source, target):
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original,
        closing(sqlite3.connect(target)) as copy,
    ):
        original.backup(copy)


class _DropReply(Exception):
    pass


class RecoveryLab(WorkshopFixture):
    def checkpoint(self):
        snapshot = Path(self.directory.name) / "intake-checkpoint.sqlite3"
        copy_database(self.paths["joins"], snapshot)
        return snapshot

    def restore(self, snapshot):
        self.stop("joins")
        copy_database(snapshot, self.paths["joins"])
        self.start("joins")

    @contextmanager
    def intercept(self, role, hook):
        server, _ = self.running[role]
        dispatch = server.dispatch

        def intercepted(method, path, body):
            return hook(method, path, body, lambda: dispatch(method, path, body))

        server.dispatch = intercepted
        try:
            yield
        finally:
            server.dispatch = dispatch

    def join_without_reply(self, order, receipts):
        server, _ = self.running["joins"]
        handler = server.RequestHandlerClass
        completed = Queue()

        class DropJoinReply(handler):
            def do_POST(self):
                try:
                    super().do_POST()
                except _DropReply:
                    self.close_connection = True

        def drop_join(method, path, body, proceed):
            status, payload = proceed()
            if method == "POST" and path == ("joins",) and status == 200:
                completed.put(payload)
                raise _DropReply
            return status, payload

        server.RequestHandlerClass = DropJoinReply
        try:
            with self.intercept("joins", drop_join):
                try:
                    self.request("joins", "/joins", join_body(order, receipts))
                except RemoteDisconnected:
                    try:
                        return completed.get_nowait()
                    except Empty as error:
                        raise AssertionError("Disconnected before the server completed signing") from error
                raise AssertionError("Expected the client to receive no signing response")
        finally:
            server.RequestHandlerClass = handler


def join_body(order, receipts):
    return {"order_id": order["order_id"], "receipts": list(receipts)}


def join_path(snapshot):
    return "/joins/" + snapshot["join_id"]


def smoke():
    with RecoveryLab() as lab:
        preserved_order = lab.issue()
        preserved = lab.join(preserved_order, lab.make_pair(preserved_order))
        order = lab.issue()
        receipts = lab.make_pair(order)
        checkpoint = lab.checkpoint()
        dropped = lab.join_without_reply(order, receipts)
        expect(dropped["width"], 215, "signing completed before reply was dropped")
        lab.restore(checkpoint)
        lab.stop("right")
        expect(lab.ok("joins", join_path(preserved)), preserved, "read from restored backup")
        status, _ = lab.request("joins", join_path(dropped))
        lab.start("right")
        retried = lab.join(order, list(reversed(receipts)))
        return {"preserved_width": preserved["width"], "signed_width": dropped["width"],
                "old_number_read_status": status, "retry_kept_number": retried["join_id"] == dropped["join_id"]}


def recover(lose_reply=False):
    with RecoveryLab() as lab:
        order = lab.issue()
        receipts = lab.make_pair(order)
        checkpoint = lab.checkpoint()
        if lose_reply:
            original = lab.join_without_reply(order, receipts)
        else:
            original = lab.join(order, receipts)
        expect(original["width"], 215, "day sample width")
        expect(original["style"]["name"], "A", "day sample style")
        expect(original["receipts"], dict(zip(SIDES, receipts)), "original receipt pair")
        readers = []
        if not lose_reply:
            for active in SIDES:
                lab.restore(checkpoint)
                offline = next(side for side in SIDES if side != active)
                lab.stop(offline)
                expect(lab.ok("joins", join_path(original)), original, f"recovery with only {active} bench")
                lab.start(offline)
                readers.append(active)
        lab.restore(checkpoint)
        expect(lab.join(order, list(reversed(receipts))), original, "resubmit after rollback")
        lab.restore(checkpoint)
        left, right = receipts
        altered = {**right, "style": {**right["style"], "overlap": right["style"]["overlap"] + 1}}
        lab.ok("joins", "/joins", join_body(order, [left, altered]), status=409)
        expect(lab.ok("joins", join_path(original)), original, "conflict preserves signed piece")
        return {"lost_reply": lose_reply, "single_bench_readers": readers, "piece": original}


def first_join_after_outage():
    with RecoveryLab() as lab:
        order = lab.issue()
        receipts = lab.make_pair(order)
        unknown = "/joins/" + "f" * 32
        lab.ok("joins", unknown, status=404)
        lab.stop("right")
        lab.ok("joins", unknown, status=503)
        lab.ok("joins", "/joins", join_body(order, receipts), status=503)
        lab.start("right")
        lab.ok("joins", unknown, status=404)
        joined = lab.join(order, receipts)
        expect(joined["width"], 215, "first join after reopening right bench")
        expect(lab.join(order, list(reversed(receipts))), joined, "retry completes exactly one piece")
        return {"not_found": 404, "insufficient_evidence": 503, "piece": joined}


def legacy_read():
    with RecoveryLab() as lab:
        order = lab.issue()
        left, right = lab.make_pair(order)
        original = {"join_id": "0" * 32, "order_id": order["order_id"], "map_id": left["map_id"],
                    "width": 215, "measurement": {"left_width": 100, "right_width": 120,
                                                 "overlap": 5, "width": 215},
                    "style": left["style"], "receipts": {"left": left, "right": right}}
        archive = Path(lab.directory.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(archive)) as db, db:
            db.execute("CREATE TABLE joins (join_id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE, snapshot TEXT NOT NULL)")
            db.execute("INSERT INTO joins VALUES (?, ?, ?)",
                       (original["join_id"], original["order_id"], json.dumps(original)))
        lab.restore(archive)
        for side in SIDES:
            lab.stop(side)
        expect(lab.ok("joins", join_path(original)), original, "read a V1 archive without benches")
        expect(lab.join(order, [right, left]), original, "replay a V1 archive without benches")
        return {"legacy_width": original["width"]}


def verify():
    return {"cold_read": recover(), "lost_reply": recover(lose_reply=True),
            "first_signing": first_join_after_outage(), "legacy": legacy_read()}


def main():
    parser = argparse.ArgumentParser(description="Join archive recovery scenarios")
    parser.add_argument("mode", choices=("smoke", "verify"))
    args = parser.parse_args()
    result = smoke() if args.mode == "smoke" else verify()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
