"""Run from the pinned checkout root with CPython -B."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from provider import Provider
from stripe_rail import StripeFixtureRail, fixture_event, fixture_refund, refund_shape
from test_stripe_rail import StripeRail

BASE = "1e774289ba375752dcfbea56e4ed73ca62008791"
PACK = Path("interop/cfkya-receiver-assertion-v0.1")


def event_only(acceptance, event):
    """Deliberate defect. This local consumer has no receiver or workflow handle."""
    obj = event["data"]["object"]
    if acceptance == "observed" and obj["status"] == "succeeded":
        return "ACK", refund_shape(obj)
    return "pending", None


def outcome(receipt, identity, **results):
    return dict(results, receipt_present=receipt is not None,
                receipt_matches=None if receipt is None else receipt == identity)


def observe(inputs):
    f = StripeRail()
    try:
        f.setUp()
        with f.server(inputs["receiver_status"]) as url:
            def stored():
                raw = f.cli(url, "status")["workflows"][0]["receipt"]
                return None if raw is None else json.loads(raw)

            row = f.start(url)  # propose, review, approve, single initial attempt
            initial = stored()
            event = fixture_event(fixture_refund(row, inputs["event_status"]))
            accepted = f.deliver(url, event)["result"]
            decision, token = event_only(accepted, event)
            claim = refund_shape(event["data"]["object"])
            before = stored()

            rail = StripeFixtureRail(url, None)
            read = refund_shape(rail._get("/v1/refunds/" + claim["refund_id"]))
            rid = "re_SIM" + row["op_id"]
            scope = dict(op=row["op_id"], digest=row["digest"], amount=5000)
            evidence = dict(
                initial_receipt=initial is not None,
                pre_recovery_receipt=before is not None,
                event=accepted, assertion=claim["status"].upper(),
                receiver=read["status"].upper(),
                refund_id_matches=read["refund_id"] == claim["refund_id"] == rid,
                scope_matches=row["order_id"] == "demo-order" and all(
                    read[k] == claim[k] == v for k, v in scope.items()),
                rows_before=len(Provider(f.provider).list_receipts()),
            )

            def dispatch():
                code = 3 if inputs["receiver_status"] == "pending" else 0
                return f.cli(url, "dispatch", inputs["case"], code=code)

            first = dispatch()
            intermediate = stored()
            again = dispatch()
            final = stored()
            evidence["rows_after"] = len(Provider(f.provider).list_receipts())
            genuine = outcome(final, dict(row, provider_refund_id=rid),
                              dispatch=first["result"], repeat=again["result"])
            if not (first.get("receipt") == intermediate == again.get("receipt") == final):
                raise ValueError("inconsistent dispatch and stored receipts")
            synthetic = dict(scope, refund_id=rid, status="succeeded")
            return dict(evidence=evidence, cfkya=genuine,
                        event_only=outcome(token, synthetic, result=decision))
    finally:
        f.doCleanups()


def grade(case, actual):
    required = case["require_receipt"]
    evidence = actual["evidence"]
    valid = (evidence == case["expected"]["evidence"]
             and (evidence["receiver"] == "SUCCEEDED") == required)
    answers = {}
    for subject in ("cfkya", "event_only"):
        result = actual[subject]
        correct = (result["receipt_present"] is required and
                   result["receipt_matches"] is (True if required else None))
        if subject == "cfkya":
            correct &= result == case["expected"][subject]
        else:
            correct &= result["result"] == ("ACK" if required else "pending")
        answers[subject] = "PASS" if valid and correct else "FAIL"
    return answers


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pack(revision, output):
    source = Path("expectations.json").read_bytes()
    cases = json.loads(source)
    if source != encode(cases):
        raise ValueError("restore canonical frozen expectations (UTF-8 LF)")
    files = {"README.md": Path("RECEIVER.md").read_bytes().replace(b"\r\n", b"\n")}
    answers = {}
    matched = True
    for name, case in cases.items():
        actual = observe(case["input"])
        verdict = grade(case, actual)
        filename = name + ".json"
        files[filename] = encode(dict(case, actual=actual, verdict=verdict))
        answers[filename] = dict(sha256=digest(files[filename]),
                                 expected_answer=case["expected_verdict"])
        matched &= actual == case["expected"] and verdict == case["expected_verdict"]
    files["manifest.json"] = encode(dict(
        source_author="PetitLapinLabs (Kenneth Shank; AI-assisted implementation)",
        first_replay="Astra", base_revision=BASE, source_revision=revision,
        expectations_declared_before_replay=True,
        expectations_sha256=digest(source), records=answers,
    ))
    root = output / PACK
    root.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (root / name).write_bytes(data)
    (root / "MANIFEST.sha256").write_bytes("".join(
        f"{digest(files[name])}  {name}\n" for name in sorted(files)
    ).encode())
    if not matched:
        raise SystemExit("observations or verdicts differ from frozen predictions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{40}", args.source_revision) or args.output.is_absolute() or ".." in args.output.parts:
        parser.error("supply a full lowercase checkpoint SHA and relative output directory")
    try:
        pack(args.source_revision, args.output)
    except Exception:
        # Fixture assertion diagnostics can contain ephemeral signing arguments.
        raise SystemExit("fixture or packaging error; diagnostics suppressed") from None
