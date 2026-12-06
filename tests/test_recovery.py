"""New recovery behavior for the post-rollback join archive.

These cases drive the real HTTP services through the provided recovery lab,
which is also the standalone checker (`python3 -B recovery_lab.py verify`).
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import recovery_lab  # noqa: E402
from tests.fixture import SIDES, WorkshopFixture  # noqa: E402


class RecoveryScenarioTests(unittest.TestCase):
    def test_cold_read_from_either_bench_and_reclaim(self):
        result = recovery_lab.recover(lose_reply=False)
        self.assertEqual(result['single_bench_readers'], list(SIDES))
        self.assertEqual(result['piece']['width'], 215)
        self.assertEqual(result['piece']['style']['name'], 'A')
        self.assertEqual(set(result['piece']['receipts']), set(SIDES))

    def test_lost_signing_reply_reclaims_original_number(self):
        result = recovery_lab.recover(lose_reply=True)
        self.assertTrue(result['lost_reply'])
        self.assertEqual(result['piece']['width'], 215)

    def test_first_join_needs_both_benches_and_then_completes_once(self):
        result = recovery_lab.first_join_after_outage()
        self.assertEqual(result['not_found'], 404)
        self.assertEqual(result['insufficient_evidence'], 503)
        self.assertEqual(result['piece']['width'], 215)

    def test_legacy_v1_archive_served_without_benches(self):
        result = recovery_lab.legacy_read()
        self.assertEqual(result['legacy_width'], 215)

    def test_smoke_drill_observations(self):
        observation = recovery_lab.smoke()
        self.assertEqual(observation['preserved_width'], 215)
        self.assertEqual(observation['signed_width'], 215)
        self.assertEqual(observation['old_number_read_status'], 200)
        self.assertTrue(observation['retry_kept_number'])


class BenchFormalCopyTests(unittest.TestCase):
    def setUp(self):
        self.w = self.enterContext(WorkshopFixture())

    def test_each_bench_independently_serves_the_formal_piece(self):
        order = self.w.issue()
        receipts = self.w.make_pair(order)
        joined = self.w.join(order, receipts)
        for side in SIDES:
            record = self.w.ok(
                side, f'/bench/{side}/join-records/{joined["join_id"]}',
            )
            self.assertEqual(record['join_id'], joined['join_id'])
            self.assertEqual(record['order_id'], order['order_id'])
            self.assertEqual(record['width'], 215)
            self.assertEqual(record['receipts'], joined['receipts'])
            by_order = self.w.ok(
                side, f'/bench/{side}/join-records/by-order/{order["order_id"]}',
            )
            self.assertEqual(by_order['join_id'], joined['join_id'])

    def test_bench_record_is_idempotent_for_same_snapshot(self):
        order = self.w.issue()
        joined = self.w.join(order, self.w.make_pair(order))
        for side in SIDES:
            status, payload = self.w.request(
                side, f'/bench/{side}/join-record', body=joined,
            )
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['join_id'], joined['join_id'])
        self.assertEqual(self.w.count('joins', 'joins'), 1)
        self.assertEqual(self.w.count('left', 'join_records'), 1)
        self.assertEqual(self.w.count('right', 'join_records'), 1)

    def test_get_unknown_join_is_404_with_both_benches(self):
        self.assertEqual(
            self.w.request('joins', '/joins/' + 'a' * 32)[0], 404,
        )

    def test_rolled_back_get_is_read_only_and_post_recommits_original(self):
        with recovery_lab.RecoveryLab() as lab:
            order = lab.issue()
            receipts = lab.make_pair(order)
            checkpoint = lab.checkpoint()  # pre-signing acceptance backup
            original = lab.join(order, receipts)
            lab.restore(checkpoint)
            lab.stop('right')
            got = lab.ok('joins', recovery_lab.join_path(original))
            self.assertEqual(got, original)
            # A recovery read must not repopulate the rolled-back archive.
            self.assertEqual(lab.count('joins', 'joins'), 0)
            lab.start('right')
            reclaimed = lab.join(order, receipts)  # forward order, same group
            self.assertEqual(reclaimed, original)
            self.assertEqual(lab.count('joins', 'joins'), 1)
            self.assertEqual(lab.ok('joins', recovery_lab.join_path(original)), original)


if __name__ == '__main__':
    unittest.main()
