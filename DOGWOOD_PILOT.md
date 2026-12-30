# Native Dogwood temporal pilot

Isolated synthetic experiment at `1e774289ba375752dcfbea56e4ed73ca62008791` on
`research/native-dogwood-temporal-pilot`. No production integration, certification,
AWS adoption claim or cloud calls. The only networking in discovery is existing
synthetic loopback testing.

## Reproduce offline

Use Windows AMD64 CPython with the independently checked PyPI dogwood-aws
1.2.0 cp39-abi3-win_amd64 wheel (6,019,746 bytes). In PowerShell set
`$wheel` to the local wheel filename and `$sdk` to an empty isolated target
outside the checkout. For a prepared installation skip preparation and point
`$sdk` to its installed directory. This run used the supplied installation
(16,636,366 unpacked bytes), relying on the supplied independent hash check.

```powershell
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $wheel).Hash -ne 'd7dc7da63e345be3d7dbd79e849be625338814a0f6de6a65fda3212adcebe467') { throw 'wheel mismatch' }
python -B -m pip install --no-index --no-deps --no-compile --target $sdk $wheel
```

[Official source](https://github.com/dogwood-policy/dogwood-python/tree/f65afff424c76d5ec821f21cd25e70ccdbe58680)
and [demo](https://github.com/dogwood-policy/dogwood-python/blob/f65afff424c76d5ec821f21cd25e70ccdbe58680/crates/dogwood-python/examples/demo.py).
The official native Python package `dogwood-aws` provides a PyO3 binding to
`dogwood-ops`, an internal Rust crate in the upstream project. The pinned
[DESIGN.md](https://github.com/dogwood-policy/dogwood-python/blob/f65afff424c76d5ec821f21cd25e70ccdbe58680/DESIGN.md)
documents this internal dependency and confirms that the package has no
Python runtime dependencies. The live authorizer holds observed history in memory.
This pilot does not exercise the separate durable
[dogwood-local-engine](https://github.com/dogwood-policy/dogwood-local-engine).

## Boundary and results

Use Pilot.approve after orch.proposed and orch.review, then Pilot.dispatch.
The single trusted owner supplies the clock, principal, gateway, local Provider,
Gate and SQLite state. Agent labels are workflow data. No caller-supplied
review response or identity is accepted by dispatch. A Review response records
completion of the signed approval after local verification. Its time is that
observation, not the earlier challenger step. The signature authenticates
delegated scope, not a human identity or the Dogwood log.

The validated policy requires the exact fixture User and Gateway and a matching
Review response within one minute. A strict string field carries canonical JSON
for equality over the complete request, currency, owner, principal, evidence
revision, grant ID as epoch and revocation state. Dogwood compares this value
opaquely. Native probes denied missing history, wrong principal, different
operation, amount, currency, evidence or epoch, revocation and stale history.
An exact recent observation allowed. A damaged MAC left that history match
intact but the independent signed gate blocked dispatch.

The wrapper checks the native decision inside the final signed dispatch
transaction before the mock refund. Missing SDK or invalid policy stops setup.
Absence of a valid allow decision blocks submission. Exceptions propagate. The CLI remains unchanged
and can bypass this opt-in wrapper. Use only with a trusted single fixture owner.

After success the policy can still allow. SQLite returns the retained receipt.
Losing a reply after commit left one mock row and an unknown workflow. Reopening
the databases and constructing a fresh authorizer lost history and denied a
new request. An empty lookup stayed pending. Visible evidence reconciled the
same receipt without sending again. This simulates restart in process. No
automatic resend or new authoritative-absence retry mechanism was added.
The fixture has no explicit clearance path for unknown outcomes.

## Serial run record

Commands below substitute $sdk for the local installation path. Run the first
command on the untouched baseline. Optional native cases skip without the
package in ordinary discovery. Both strict commands fail on skips.

```powershell
$ram=(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024; Write-Output $ram; if ($ram -lt 1536){throw 'RAM'}; python -B -m unittest discover -v
$ram=(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024; Write-Output $ram; if ($ram -lt 1536){throw 'RAM'}; python -B -c "import sys; sys.path.insert(0,r'$sdk'); import dogwood, unittest; r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromName('test_dogwood_pilot')); sys.exit(int(not r.wasSuccessful() or bool(r.skipped)))"
$ram=(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024; Write-Output $ram; if ($ram -lt 1536){throw 'RAM'}; python -B -c "import sys; sys.path.insert(0,r'$sdk'); import dogwood, unittest; r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover('.')); sys.exit(int(not r.wasSuccessful() or bool(r.skipped)))"
git diff --check
git status --short
```

| Run | Free MiB | Result | Seconds |
| --- | ---: | --- | ---: |
| Baseline | 1921 | 40 OK | 51.301 |
| Focused | 1839 | 10 OK | 0.572 |
| Full | 1876 | 50 OK | 51.641 |

Zero skips. Only new files are dogwood_pilot.py, test_dogwood_pilot.py and
DOGWOOD_PILOT.md. Check untracked files separately for whitespace.
