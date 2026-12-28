import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.persistence.sqlite_quota import (
    QuotaUnavailable,
    ReservationStatus,
    SQLiteQuotaLedger,
)


class SQLiteQuotaLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "quota.sqlite3"
        self.ledger = SQLiteQuotaLedger(self.path, max_observation_age_seconds=60)
        self.now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.temp.cleanup()

    def observe(self, remaining=2, **kwargs):
        return self.ledger.observe(
            "groq", "model-a", remaining,
            observed_at=kwargs.get("observed_at", self.now),
            reset_at=kwargs.get("reset_at"),
        )

    def test_only_allowlisted_provider_rate_headers_are_persisted(self):
        state = self.ledger.observe(
            "groq", "model-a", 5, observed_at=self.now,
            observed_headers={
                "x-ratelimit-remaining-requests": "5",
                "x-ratelimit-reset-requests": "2s",
                "Authorization": "Bearer do-not-store",
                "Set-Cookie": "session=secret",
            },
        )
        self.assertEqual(
            dict(state.observed_headers),
            {
                "x-ratelimit-remaining-requests": "5",
                "x-ratelimit-reset-requests": "2s",
            },
        )
        self.assertNotIn("Authorization", dict(state.observed_headers))

    def test_unknown_quota_fails_closed(self):
        with self.assertRaises(QuotaUnavailable):
            self.ledger.reserve("groq", "model-a", now=self.now)

    def test_reservation_is_durable_across_repository_restart(self):
        self.observe(remaining=3)
        first = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=1))
        reopened = SQLiteQuotaLedger(self.path)
        second = reopened.reserve("groq", "model-a", now=self.now + timedelta(seconds=2))
        self.assertNotEqual(first.reservation_id, second.reservation_id)
        state = reopened.state("groq", "model-a", now=self.now + timedelta(seconds=2))
        self.assertEqual(state.available, 1)
        self.assertEqual(state.locally_reserved, 2)

    def test_concurrent_reservations_never_exceed_observed_allowance(self):
        self.observe(remaining=7)
        barrier = threading.Barrier(12)

        def reserve(index):
            repo = SQLiteQuotaLedger(self.path)
            barrier.wait()
            try:
                return repo.reserve("groq", "model-a", now=self.now + timedelta(seconds=1)).reservation_id
            except QuotaUnavailable:
                return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(reserve, range(12)))
        self.assertEqual(sum(item is not None for item in results), 7)

    def test_known_pre_dispatch_failure_can_release_capacity(self):
        self.observe(remaining=1)
        reservation = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=1))
        with self.assertRaises(QuotaUnavailable):
            self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=2))
        self.ledger.settle(reservation.reservation_id, ReservationStatus.RELEASED,
                           now=self.now + timedelta(seconds=3))
        self.assertEqual(self.ledger.state("groq", "model-a",
                          now=self.now + timedelta(seconds=3)).available, 1)

    def test_dispatched_request_consumes_reservation(self):
        self.observe(remaining=2)
        reservation = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=1))
        self.ledger.settle(reservation.reservation_id, ReservationStatus.CONSUMED,
                           now=self.now + timedelta(seconds=2))
        state = self.ledger.state("groq", "model-a", now=self.now + timedelta(seconds=2))
        self.assertEqual(state.available, 1)
        self.assertEqual(state.locally_reserved, 1)

    def test_unknown_dispatch_outcome_remains_reserved(self):
        self.observe(remaining=1)
        reservation = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=1))
        reopened = SQLiteQuotaLedger(self.path)
        with self.assertRaises(QuotaUnavailable):
            reopened.reserve("groq", "model-a", now=self.now + timedelta(seconds=2))
        self.assertEqual(reopened.state("groq", "model-a",
                         now=self.now + timedelta(seconds=2)).available, 0)
        self.assertEqual(reservation.status, ReservationStatus.RESERVED)

    def test_new_provider_snapshot_reconciles_older_reservations(self):
        self.observe(remaining=3)
        reservation = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=1))
        refreshed_at = self.now + timedelta(seconds=5)
        state = self.ledger.observe("groq", "model-a", 2, observed_at=refreshed_at)
        self.assertEqual(state.available, 2)
        with self.assertRaises(QuotaUnavailable):
            self.ledger.settle(reservation.reservation_id, ReservationStatus.CONSUMED,
                               now=refreshed_at + timedelta(seconds=1))

    def test_newer_but_lagging_provider_snapshot_cannot_restore_local_spend(self):
        self.observe(remaining=2)
        first = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=1))
        # Simulate a provider endpoint that reports its old value after the
        # local request was dispatched but before its quota counter is visible.
        state = self.ledger.observe(
            "groq", "model-a", 2, observed_at=self.now + timedelta(seconds=2)
        )
        self.assertEqual(state.available, 1)
        second = self.ledger.reserve(
            "groq", "model-a", now=self.now + timedelta(seconds=3)
        )
        self.assertEqual(self.ledger.state(
            "groq", "model-a", now=self.now + timedelta(seconds=3)
        ).available, 0)
        self.assertNotEqual(first.reservation_id, second.reservation_id)

    def test_stale_or_out_of_order_observation_cannot_replace_newer_snapshot(self):
        self.observe(remaining=4)
        with self.assertRaises(QuotaUnavailable):
            self.ledger.observe("groq", "model-a", 99,
                                observed_at=self.now - timedelta(seconds=1))
        self.assertEqual(self.ledger.state("groq", "model-a", now=self.now).available, 4)

    def test_observation_ages_out_and_fails_closed(self):
        self.observe(remaining=4)
        with self.assertRaises(QuotaUnavailable):
            self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=61))

    def test_reset_boundary_requires_fresh_provider_observation(self):
        reset = self.now + timedelta(seconds=10)
        self.observe(remaining=4, reset_at=reset)
        with self.assertRaises(QuotaUnavailable):
            self.ledger.reserve("groq", "model-a", now=reset)
        self.ledger.observe("groq", "model-a", 8, observed_at=reset + timedelta(seconds=1),
                            reset_at=reset + timedelta(days=1))
        reservation = self.ledger.reserve("groq", "model-a", now=reset + timedelta(seconds=2))
        self.assertEqual(reservation.status, ReservationStatus.RESERVED)

    def test_cooldown_blocks_until_expiry(self):
        self.observe(remaining=4)
        until = self.now + timedelta(seconds=30)
        self.ledger.set_cooldown("groq", "model-a", until, now=self.now)
        with self.assertRaises(QuotaUnavailable):
            self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=20))
        reservation = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=31))
        self.assertEqual(reservation.status, ReservationStatus.RESERVED)

    def test_settlement_is_idempotent_but_cannot_change_outcome(self):
        self.observe(remaining=2)
        reservation = self.ledger.reserve("groq", "model-a", now=self.now + timedelta(seconds=1))
        self.ledger.settle(reservation.reservation_id, ReservationStatus.CONSUMED,
                           now=self.now + timedelta(seconds=2))
        self.ledger.settle(reservation.reservation_id, ReservationStatus.CONSUMED,
                           now=self.now + timedelta(seconds=3))
        with self.assertRaises(QuotaUnavailable):
            self.ledger.settle(reservation.reservation_id, ReservationStatus.RELEASED,
                               now=self.now + timedelta(seconds=4))

    def test_invalid_reset_and_naive_datetimes_are_rejected(self):
        with self.assertRaises(ValueError):
            self.observe(reset_at=self.now)
        with self.assertRaises(ValueError):
            self.ledger.observe("groq", "model-a", 2,
                                observed_at=datetime(2026, 12, 28, 12, 0))

    def test_private_database_permissions_and_memory_database_rejection(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            SQLiteQuotaLedger(":memory:")


if __name__ == "__main__":
    unittest.main()
