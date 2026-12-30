"""Opt-in, single-owner signed refund fixture. No network or persistent policy log."""

from datetime import datetime, timezone

import orch


class TemporalDenied(Exception):
    pass


def manifest(name):
    schema = {
        "type": "object",
        "properties": {"scope": {"type": "string"}},
        "required": ["scope"],
        "additionalProperties": False,
    }
    return {"name": name, "inputSchema": schema, "outputSchema": schema}


class Pilot:
    def __init__(self, db, gate, provider, clock):
        import dogwood as dw

        if gate is None:
            raise ValueError("signed fixture required")
        self.db, self.gate, self.provider, self.clock = db, gate, provider, clock
        schema = dw.mcp_to_cedar_schema([manifest("Review"), manifest("Refund")])
        self.ns = ns = schema.split()[1]
        policy = f'''
        permit(principal == {ns}::User::"trusted-fixture-actor",
               action == {ns}::Action::"Refund",
               resource == {ns}::Gateway::"fixture-gateway")
        when temporal {{
            formerly within 1m {ns}::Action::"Review"::response{{
                input.scope: context.input.scope
            }}
        }};
        '''
        report = dw.validate(policy, schema)
        if not report["passed"] or report["errors"]:
            raise ValueError(report)
        self.auth = dw.DogwoodAuthorizer(policy, schema)

    def _event(self, tool, scope, actor="trusted-fixture-actor"):
        t = self.clock()
        now = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        inp = {"scope": scope}
        logged = {"input": inp}
        if tool == "Review":
            logged["output"] = inp
        return {
            "action": f"{self.ns}::Action::{tool}",
            "kind": "response" if tool == "Review" else "request",
            "timestamp": t,
            "principal": {"type": f"{self.ns}::User", "id": actor},
            "resource": {"type": f"{self.ns}::Gateway", "id": "fixture-gateway"},
            "logged": logged,
            "context": {"input": inp, "system": {
                "now": {"__extn": {"fn": "datetime", "arg": now}}
            }},
        }

    def _scope(self, req):
        # Canonical exact equality, including current authoritative state.
        db = self.db
        op = req["operation_id"]
        grant = orch.grant_for(db, op)
        w = orch.get(db, op)
        revision = db.execute("SELECT rev FROM evidence WHERE charge=?",
                              (grant.action.original_charge,)).fetchone()
        revoked = db.execute("SELECT 1 FROM revoked WHERE id=?", (grant.id,)).fetchone()
        return orch.encode({
            "principal": "trusted-fixture-actor", "owner": w["owner"],
            "request": req, "currency": grant.action.currency,
            "revision": revision[0], "epoch": grant.id,
            "revoked": bool(revoked or w["revoked"]),
        })

    def approve(self, case, ttl):
        # Only a fresh, successful signed approval produces a review observation.
        orch.approve(self.db, case, ttl, self.gate)
        op, req, _ = orch.identify(case)
        with orch.tx(self.db):
            problem = orch.validate(self.db, orch.get(self.db, op), req, self.gate)
            if problem or not orch.verify_audit(self.db):
                raise ValueError(problem or "audit chain invalid")
            self.auth.is_authorized(self._event("Review", self._scope(req)))

    def dispatch(self, case):
        _, req, _ = orch.identify(case)
        pilot = self

        class Boundary:
            lookup = staticmethod(pilot.provider.lookup)

            def refund(self, *args):
                # Called under orch's final signed recheck transaction.
                event = pilot._event("Refund", pilot._scope(req))
                decision = pilot.auth.is_authorized(event)
                if (not decision or decision["allowed"] is not True
                        or decision["verdict"] != "allow" or decision["errors"]):
                    raise TemporalDenied("native temporal authorization denied")
                return pilot.provider.refund(*args)

        try:
            return orch.dispatch(self.db, Boundary(), case, gate=self.gate,
                                 unavailable_error=(TimeoutError,))
        except TemporalDenied as ex:
            return {"result": "denied", "reason": str(ex)}
