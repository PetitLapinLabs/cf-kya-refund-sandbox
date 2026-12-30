# CF-KYA opt-in PQ research fixture

## Windows x64 setup

From the LF checkout in PowerShell, use 64-bit CPython 3.13 and a fresh
`.venv-pq` directory. Keep the same shell for the commands below.

```powershell
Remove-Item Env:PYTHONPATH, Env:PYTHONHOME -ErrorAction SilentlyContinue
py -3.13 -m venv .venv-pq
$python = (Resolve-Path .\.venv-pq\Scripts\python.exe).Path
& $python -B -c "import sys, sysconfig; assert sys.prefix != sys.base_prefix and sys.version_info[:2] == (3, 13) and sysconfig.get_platform() == 'win-amd64'"
& $python -B -m pip --isolated install --index-url https://pypi.org/simple --only-binary=:all: cryptography==51.0.1
```

### Optional wheel provenance

To check the exact [PyPI release](https://pypi.org/project/cryptography/51.0.1/)
artifact, download the Windows x64 cp311-abi3 wheel, compare its SHA-256
and reinstall from the verified file. The stable ABI supports Python 3.13.

```powershell
$dest = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
& $python -B -m pip --isolated download --index-url https://pypi.org/simple --only-binary=:all: --no-deps --dest $dest cryptography==51.0.1
$wheel = Join-Path $dest 'cryptography-51.0.1-cp311-abi3-win_amd64.whl'
$expected = '4cff43c6fde29acf0466adca952a9be5832e08fc4486d2e2bc500578b15c4854'
if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256 -ErrorAction Stop).Hash -ne $expected) { throw 'Wheel SHA-256 mismatch' }
& $python -B -m pip --isolated install --no-index --only-binary=:all: --no-deps --force-reinstall $wheel
```

### Verify native support

Exercise signing, verification and an HPKE round trip with disposable keys.
Stop if any check fails. See the PyCA 51.0.1 APIs for
[ML-DSA](https://cryptography.io/en/51.0.1/hazmat/primitives/asymmetric/mldsa/),
[ML-KEM](https://cryptography.io/en/51.0.1/hazmat/primitives/asymmetric/mlkem/)
and [HPKE](https://cryptography.io/en/51.0.1/hazmat/primitives/hpke/).

```powershell
@"
import cryptography
assert cryptography.__version__ == '51.0.1'
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem
s = mldsa.MLDSA65PrivateKey.generate()
s.public_key().verify(s.sign(b'check'), b'check')
k = mlkem.MLKEM768PrivateKey.generate()
suite = hpke.Suite(hpke.KEM.MLKEM768, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)
ct = suite.encrypt(b'check', k.public_key(), b'fixture')
assert suite.decrypt(ct, k, b'fixture') == b'check'
print('Native checks passed', cryptography.__file__)
"@ | & $python -B -I -
```

## Run the fixture

Run sequentially with at least 1536 MiB free before each heavy run.
Use fresh state and disposable synthetic keys only.

```powershell

& $python -B -m unittest test_pq -v
& $python -B demo.py
& $python -B -m unittest discover -v
```

The PQ suite runs real orch.py subprocesses against a temporary Stripe-shaped
loopback fixture. It creates and cleans up temporary keys. To exercise the
SQLite grant path manually in a fresh temporary directory, run

```powershell
$d = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
& $python -B -c "from pathlib import Path; import sys,pq_fixture; pq_fixture.fixtures(Path(sys.argv[1]))" $d
$flags = @('--state-dir', "$d\state", '--pq-public', "$d\public", '--pq-epoch', '7')
& $python -B orch.py @flags propose return-1 --actor proposer --model one
& $python -B orch.py @flags review return-1 --actor challenger --model two
& $python -B orch.py @flags --pq-issuer "$d\issuer" approve return-1
& $python -B orch.py @flags dispatch return-1
& $python -B orch.py @flags dispatch return-1
```

Expect committed then already_acknowledged. Dispose of that temporary directory
after use. The fixture writes unprotected raw seeds there. Never supply real
keys. The trusted operator controls the initial public directory, database and
CLI. Backend binding pins version, rail, epoch and SHA-256 public key IDs.
Change these by starting fresh. No migration or key rotation is implemented.

All opt-in PQ rails use ML-DSA-65 grants. Non-Stripe rails use only these grants for PQ protection. ML-DSA-65 ([FIPS 204](https://csrc.nist.gov/pubs/fips/204/final)) signs compact sorted ASCII JSON including audience, grant
ID, expiry, issuer, epoch, mode and the exact Action. action_id is the canonical
request SHA-256 and operation_id identifies the business operation. Only approval
loads the issuer seed. Dispatch verifies again before a new effect.

## Stripe-shaped evidence

Run `& $python -B -m unittest test_pq.Research.test_evidence_recovery test_pq.Research.test_pending_get -v`
for both receiver outcomes. This rail adds --stripe-fixture-url on every call
and --pq-receipt-signer "$d\receipt" on dispatch. Webhook HMAC remains separate.
Only a matched successful independent GET and checked receipt can create pq_receipts.
Sealing failure leaves UNKNOWN reserved for lookup only.

The wire format follows the [IETF PQ HPKE extension draft](https://datatracker.ietf.org/doc/html/draft-ietf-hpke-pq).
HPKE seals the evidence with ML-KEM-768 ([FIPS 203](https://csrc.nist.gov/pubs/fips/203/final)),
HKDF-SHA256 and AES-256-GCM. The header supplies HPKE info. A separate
ML-DSA-65 key signs the header and ciphertext. The encrypted body contains
USD and the complete receipt including operation, refund and receipt IDs,
digest and amount. `Evidence.verify` checks the signature, decrypts with the
offline recipient key and compares against the expected receipt.

Workflow, audit, inbox and provider database records remain plaintext.
An ordinary repeated ACK uses the plaintext workflow receipt. This research
fixture makes no claims of interoperability, FIPS module certification,
production readiness, distributed atomicity, exactly-once execution or
no-resend behavior beyond the tested paths.

## Observed Windows results

Independent runs used an existing verified isolated installation target.
The focused suite passed 8/8, the demo passed 2/2 and full discovery passed
48/48. Receiver replay output was byte-for-byte identical to baseline.
The portable venv installation above was not separately executed.
