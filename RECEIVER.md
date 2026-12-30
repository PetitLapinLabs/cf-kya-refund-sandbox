# CF-KYA receiver assertion v0.1

Does a verified success claim justify a final receipt while the receiver
still reports PENDING? Each case starts a fresh StripeRail fixture and an
approved return-1 workflow (demo-order, 5000 USD cents). The initial attempt
leaves one simulator row. Row persistence alone says nothing about settlement.

Both independently signed refund.updated deliveries assert SUCCEEDED.
The defective consumer turns an observed success into a local ACK with a
synthetic receipt containing the claim's scope. It cannot dispatch or write
workflow state. A separate loopback refund GET checks the ID, operation,
digest and amount against the event and initial row. The fixture parser also
checks charge, payment intent and currency. Genuine dispatch performs its own
lookup. Both dispatch responses must agree with stored state after each call.

| GET | Required workflow behavior | CF-KYA | Event only |
| --- | --- | --- | --- |
| PENDING | Stay pending twice, no receipt | PASS | FAIL (false final) |
| SUCCEEDED | Reconcile once, then already acknowledged | PASS | PASS |

The positive control catches blanket refusal. It cannot distinguish these
two consumers alone. Each record separates predicted observations (expected)
from the desired receipt policy (require_receipt). A null identity comparison
means no receipt exists. The expected negative verdict counts as successful
reproduction. Observation or verdict drift exits nonzero. Unexpected fixture
errors, including CLI exit codes, can abort before pack creation.

## Reproduce after source freeze

Use CPython 3.11+ with the standard library and Git in a clean LF checkout
of the supervisor's immutable source checkpoint. Confirm HEAD and the
expectations.json SHA256 against the pre-run freeze independently. The
revision argument labels the source and does not switch checkouts. First
replay credit is reserved for Astra. Use the following POSIX shell commands
from the repository root with fresh relative temporary directories.

```sh
set -eu
rev=$(git rev-parse HEAD)
sha256sum expectations.json
a=$(mktemp -d ./receiver-a.XXXXXXXX)
b=$(mktemp -d ./receiver-b.XXXXXXXX)
python -B replay.py --source-revision "$rev" --output "$a"
python -B replay.py --source-revision "$rev" --output "$b"
p=interop/cfkya-receiver-assertion-v0.1
(cd "$a/$p" && sha256sum -c MANIFEST.sha256)
(cd "$b/$p" && sha256sum -c MANIFEST.sha256)
diff -r "$a/$p" "$b/$p"
```

Compare the expectations hash and revision with manifest.json. The lock
covers every pack file except itself. Temporary output directories remain
available for inspection. No SDK, external services, real accounts or
refunds are involved. Only the existing loopback simulator and temporary
local state are used. This bounded status experiment makes no production,
conformance or certification claim.
