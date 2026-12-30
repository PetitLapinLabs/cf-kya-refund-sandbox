import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import orch
from delegation import Gate
from dogwood_pilot import Pilot
from provider import Provider

CASE = "return-1"


class Dependency(unittest.TestCase):
    def test_missing_sdk_blocks_construction(self):
        with patch.dict(sys.modules, dogwood=None), self.assertRaises(ImportError):
            Pilot(None, None, None, None)


@unittest.skipUnless(importlib.util.find_spec("dogwood"), "optional dogwood-aws")
class Native(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = 1800000000
        clock = patch.object(orch, "epoch", self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        self.restart()
        self.op, self.req, _ = orch.identify(CASE)
        orch.proposed(self.db, CASE, "proposer", "one")
        orch.review(self.db, CASE, "challenger", "two")

    def clock(self):
        return self.now

    def restart(self):
        path = self.root / "workflow.sqlite"
        self.db = orch.db_connect(path)
        self.addCleanup(self.db.close)
        orch.init(self.db)
        self.gate = Gate(path, b"synthetic-test-only-dogwood-key-0001", clock=self.clock)
        self.provider = Provider(self.root / "provider.sqlite")
        self.p = Pilot(self.db, self.gate, self.provider, self.clock)

    def approve(self):
        self.p.approve(CASE, 300)
        self.now += 1

    def verdict(self, expected, **kwargs):
        event = self.p._event("Refund", self.p._scope(self.req), **kwargs)
        d = self.p.auth.is_authorized(event)
        self.assertEqual((d["verdict"], d["allowed"], d["errors"]),
                         (expected, expected == "allow", []))
        self.now += 1

    def test_native_history(self):
        self.approve()
        self.verdict("allow")
        self.verdict("deny", actor="proposer")
        for field in ("operation_id", "amount_cents", "evidence_digest", "currency", "epoch"):
            scope = json.loads(self.p._scope(self.req))
            target = scope["request"] if field in scope["request"] else scope
            target[field] = 1 if field == "amount_cents" else "different"
            event = self.p._event("Refund", orch.encode(scope))
            self.assertEqual(self.p.auth.is_authorized(event)["verdict"], "deny")
            self.now += 1
        self.now += 61
        self.verdict("deny")
        self.assertEqual(self.p.dispatch(CASE)["result"], "denied")
        self.assertEqual(self.provider.list_receipts(), [])

    def test_signed_without_observed_review(self):
        orch.approve(self.db, CASE, 300, self.gate)
        self.verdict("deny")
        self.assertEqual(self.p.dispatch(CASE)["result"], "denied")
        self.assertEqual(self.provider.list_receipts(), [])

    def test_evidence(self):
        self.approve()
        orch.change_evidence(self.db, CASE, self.gate)
        self.verdict("deny")

    def test_revocation(self):
        self.approve()
        orch.revoke_grant(self.db, CASE, self.gate)
        self.verdict("deny")

    def retained(self, receipt):
        self.assertEqual(self.provider.list_receipts(), [receipt])
        self.assertEqual(json.loads(orch.get(self.db, self.op)["receipt"]), receipt)
        self.assertEqual(self.p.dispatch(CASE),
                         {"result": "already_acknowledged", "receipt": receipt})

    def test_success_and_duplicate(self):
        self.approve()
        result = self.p.dispatch(CASE)
        self.assertEqual(result["result"], "committed")
        self.verdict("allow")
        self.retained(result["receipt"])

    def test_lost_reply_and_restart(self):
        self.approve()
        send = self.provider.refund

        def lost(*args):
            send(*args)
            raise TimeoutError

        with patch.object(self.provider, "refund", lost):
            self.assertEqual(self.p.dispatch(CASE)["result"], "pending")
        self.assertEqual(orch.get(self.db, self.op)["provider_unknown"], 1)
        receipt, = self.provider.list_receipts()
        self.verdict("allow")
        self.db.close()
        self.restart()
        self.verdict("deny")
        with patch.object(self.provider, "refund", side_effect=AssertionError):
            with patch.object(self.provider, "lookup", return_value=None):
                self.assertEqual(self.p.dispatch(CASE)["result"], "pending")
            self.assertEqual(self.p.dispatch(CASE),
                             {"result": "reconciled", "receipt": receipt})
            self.retained(receipt)

    def test_invalid_policy(self):
        with patch("dogwood.validate", return_value={"passed": False}):
            with self.assertRaises(ValueError):
                Pilot(self.db, self.gate, self.provider, self.clock)
        self.assertEqual(self.provider.list_receipts(), [])

    def test_no_decision_blocks_send(self):
        self.approve()
        with patch.object(self.p, "auth") as broken:
            broken.is_authorized.return_value = None
            self.assertEqual(self.p.dispatch(CASE)["result"], "denied")
            broken.is_authorized.assert_called_once()
        self.assertEqual(self.provider.list_receipts(), [])

    def test_signed_check_independent_of_history(self):
        self.approve()
        token = json.loads(self.db.execute("SELECT token FROM signed_grants").fetchone()[0])
        token["mac"] = "0" * 64
        with self.db:
            self.db.execute("UPDATE signed_grants SET token=?", (orch.encode(token),))
        self.verdict("allow")
        self.assertIn("bad binding authenticator", self.p.dispatch(CASE)["reason"])
        self.assertEqual(self.provider.list_receipts(), [])
