"""Opt-in native PQ integration in the loopback refund fixture."""
import json
import sqlite3
import unittest
from contextlib import closing

import test_signed_orch as legacy
from provider import Provider
from stripe_rail import fixture_event, fixture_refund

try:
    import cryptography
except ImportError:
    cryptography = None


@unittest.skipUnless(cryptography, "optional PyCA required")
class Research(legacy.SignedBoundary):
    def setUp(self):
        super().setUp()
        self.assertEqual(cryptography.__version__, "51.0.1")
        import pq_fixture as pq

        self.pq = pq
        self.keys = self.root / "keys"
        pq.fixtures(self.keys)
        self.public = self.keys / "public"
        self.db = self.workflow / "orchestration.sqlite"
        self.epoch = 7

    def cli(self, url, *args, code=0, override=None):
        flags = ["--pq-public", self.public, "--pq-epoch", str(self.epoch)]
        if args[0] == "approve":
            flags.extend(["--pq-issuer", self.keys / "issuer"])
        if args[0] == "dispatch":
            flags.extend(["--pq-receipt-signer", self.keys / "receipt"])
        return super().cli(url, *args, code=code,
                           override=flags if override is None else override)

    def query(self, sql, *args):
        with closing(sqlite3.connect(self.db)) as db, db:
            return db.execute(sql, args).fetchall()

    def test_binding(self):
        with self.server() as url:
            self.authorize(url)
            for flags in ((), ("--delegation-key-file", self.grant_key)):
                self.cli(url, "dispatch", "return-1", override=flags, code=2)
            self.epoch += 1
            self.cli(url, "dispatch", "return-1", code=2)
            self.epoch -= 1
            (self.public / "issuer").write_bytes(
                self.pq.DSA.generate().public_key().public_bytes_raw())
            self.cli(url, "dispatch", "return-1", code=2)
            self.query("DELETE FROM backend")
            self.cli(url, "dispatch", "return-1", override=(), code=2)
            self.assertFalse(Provider(self.provider).list_receipts())

    def test_wrong_signer_and_expiry(self):
        with self.server() as url:
            self.cli(url, "propose", "return-1", "--actor", "proposer", "--model", "one")
            self.cli(url, "review", "return-1", "--actor", "challenger", "--model", "two")
            issuer = self.keys / "issuer"
            original = issuer.read_bytes()
            issuer.write_bytes(self.pq.DSA.generate().private_bytes_raw())
            self.cli(url, "approve", "return-1", code=2)
            issuer.write_bytes(original)
            self.cli(url, "approve", "return-1", "--ttl", "1")
            import time
            time.sleep(1.1)
            self.assertIn("expired", self.cli(url, "dispatch", "return-1", code=2)["reason"])
            self.assertFalse(Provider(self.provider).list_receipts())

    def test_tampering(self):
        with self.server() as url:
            self.authorize(url)
            raw, = self.query("SELECT token FROM signed_grants")[0]
            t = json.loads(raw)
            self.assertNotIn("mac", t)
            for change in (dict(epoch=6), dict(signature="00"), dict(mac="00"),
                           dict(action=dict(t["action"], amount_minor=5000.0)),
                           dict(action=dict(t["action"], amount_minor=4999))):
                token = self.pq.canonical(dict(t, **change)).decode()
                self.query("UPDATE signed_grants SET token=?", token)
                self.cli(url, "dispatch", "return-1", code=2)
            self.query("UPDATE signed_grants SET token=?", raw)
            self.query("UPDATE workflow SET owner='challenger'")
            self.assertIn("not bound", self.cli(url, "dispatch", "return-1", code=2)["reason"])
            self.query("UPDATE workflow SET owner='proposer'")
            self.cli(url, "change-evidence", "return-1")
            self.assertIn("evidence", self.cli(url, "dispatch", "return-1", code=2)["reason"])
            self.assertFalse(Provider(self.provider).list_receipts())

    def test_queue_after_intent(self):
        with self.server() as url:
            self.authorize(url)
            self.query("UPDATE workflow SET intent=1")
            self.query("DELETE FROM queue")
            self.assertIn("queue", self.cli(url, "dispatch", "return-1", code=2)["reason"])
            self.assertFalse(Provider(self.provider).list_receipts())

    def test_unknown_before_submit(self):
        with self.server() as url:
            self.authorize(url)
            self.query("UPDATE workflow SET intent=1,provider_attempt_reserved=1")
            self.cli(url, "dispatch", "return-1", code=3)
            self.assertFalse(Provider(self.provider).list_receipts())

    def test_pending_get(self):
        with self.server("pending") as url:
            row = self.start(url)
            self.deliver(url, fixture_event(fixture_refund(row)))
            self.cli(url, "dispatch", "return-1", code=3)
            self.assertEqual(self.query("SELECT receipt FROM workflow"), [(None,)])
            self.assertFalse(self.query("SELECT * FROM pq_receipts"))

    def test_evidence_recovery(self):
        with self.server() as url:
            row = self.start(url)
            (self.keys / "issuer").unlink()
            self.cli(url, "revoke-grant", "return-1")
            self.deliver(url, fixture_event(fixture_refund(row)))
            path = self.keys / "receipt"
            saved = path.read_bytes()
            path.write_bytes(self.pq.DSA.generate().private_bytes_raw())
            self.assertIn("evidence", self.cli(url, "dispatch", "return-1", code=3)["reason"])
            self.assertEqual(self.query("SELECT provider_unknown,provider_attempt_reserved,"
                                        "receipt FROM workflow"), [(1, 1, None)])
            self.assertFalse(self.query("SELECT * FROM pq_receipts"))
            path.write_bytes(saved)
            result = self.cli(url, "dispatch", "return-1")
            self.assertEqual(result["result"], "reconciled")
            self.assertEqual(self.cli(url, "dispatch", "return-1")["result"],
                             "already_acknowledged")
            self.assertEqual(len(Provider(self.provider).list_receipts()), 1)
            [(wire,)] = self.query("SELECT envelope FROM pq_receipts")
            ev = self.pq.Evidence(self.public, 7)
            key = self.pq.KEM.from_seed_bytes((self.keys / "recipient").read_bytes())
            expected = result["receipt"]
            self.assertEqual(ev.verify(wire, key, expected), expected)
            with self.assertRaises(ValueError):
                ev.verify(wire, self.pq.KEM.generate(), expected)
            with self.assertRaises(ValueError):
                ev.verify(wire, key, dict(expected, amount_cents=1))
            bad = dict(json.loads(wire), ciphertext="00")
            with self.assertRaises(self.pq.InvalidSignature):
                ev.verify(self.pq.canonical(bad), key, expected)


def load_tests(loader, tests, pattern):
    names = [n for n in Research.__dict__ if n.startswith("test_")]
    names.append("test_only_grant_revoked_ordinary_approval_cannot_dispatch")
    return unittest.TestSuite(Research(n) for n in names)
