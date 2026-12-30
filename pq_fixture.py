"""Synthetic CF-KYA research fixtures only. No production key storage."""
import hashlib
import json
import time
from dataclasses import asdict, dataclass

import cryptography

if cryptography.__version__ != "51.0.1":
    raise RuntimeError("PQ fixture requires cryptography==51.0.1")

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem

from delegation import Action, Denied, Gate

DSA = mldsa.MLDSA65PrivateKey
KEM = mlkem.MLKEM768PrivateKey
MODE = "cfkya-grant-v1-ML-DSA-65"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def kid(key):
    return hashlib.sha256(key.public_bytes_raw()).hexdigest()


def fixtures(root):
    root.mkdir()
    public = root / "public"
    public.mkdir()
    for name, algorithm in (("issuer", DSA), ("receipt", DSA), ("recipient", KEM)):
        key = algorithm.generate()
        (root / name).write_bytes(key.private_bytes_raw())
        (public / name).write_bytes(key.public_key().public_bytes_raw())


def signer(path, trusted):
    key = DSA.from_seed_bytes(path.read_bytes())
    if key.public_key() != trusted:
        raise Denied("wrong fixture signer")
    return key


@dataclass(frozen=True)
class PQAction(Action):
    operation_id: str


@dataclass(frozen=True)
class PQGrant:
    id: str
    action: PQAction
    expires: int
    mode: str
    issuer: str
    epoch: int
    signature: str


class PQGate(Gate):
    def __init__(self, args, address):
        self.epoch = args.pq_epoch
        if not 0 < self.epoch < 2**63:
            raise Denied("invalid PQ epoch")
        public = args.pq_public
        self.key = mldsa.MLDSA65PublicKey.from_public_bytes((public / "issuer").read_bytes())
        self.issuer = kid(self.key)
        self.private = signer(args.pq_issuer, self.key) if args.pq_issuer else None
        self.evidence = None
        pins = [MODE, self.epoch, self.issuer, address]
        if args.stripe_fixture_url:
            self.evidence = Evidence(public, self.epoch, args.pq_receipt_signer)
            if self.evidence.key == self.key:
                raise Denied("separate receipt signer required")
            pins.append(self.evidence.header)
        self.pin = "pq-v1:" + canonical(pins).decode()

    def initialize(self, path):
        self._initialize(path, None, time.time)
        if self.evidence:
            with self._tx() as db:
                db.execute("CREATE TABLE IF NOT EXISTS pq_receipts("
                           "op TEXT PRIMARY KEY, envelope BLOB NOT NULL)")

    def bind(self, action, op):
        return PQAction(**asdict(action), operation_id=op)

    def _payload(self, gid, act, expires):
        if type(act) is not PQAction:
            raise Denied("missing operation")
        body = json.loads(super()._payload(gid, act, expires))
        return canonical(dict(body, mode=MODE, issuer=self.issuer, epoch=self.epoch))

    def issue(self, action, expires):
        import secrets

        if self.private is None:
            raise Denied("issuer required")
        gid = secrets.token_hex(16)
        signature = self.private.sign(self._payload(gid, action, expires))
        return PQGrant(gid, action, expires, MODE, self.issuer, self.epoch, signature.hex())

    def parse(self, raw):
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise Denied("invalid grant")
        data["action"] = PQAction(**data["action"])
        grant = PQGrant(**data)
        self._payload(grant.id, grant.action, grant.expires)
        if canonical(asdict(grant)).decode() != raw:
            raise Denied("noncanonical grant")
        return grant

    def _verify(self, grant, payload):
        if (type(grant) is not PQGrant or grant.mode != MODE or grant.issuer != self.issuer
                or type(grant.epoch) is not int or grant.epoch != self.epoch
                or type(grant.signature) is not str):
            raise Denied("wrong PQ grant configuration")
        signature = bytes.fromhex(grant.signature)
        if signature.hex() != grant.signature:
            raise Denied("invalid signature encoding")
        try:
            self.key.verify(signature, payload)
        except InvalidSignature:
            raise Denied("invalid PQ signature") from None


class Evidence:
    def __init__(self, public, epoch, signing_path=None):
        self.key = mldsa.MLDSA65PublicKey.from_public_bytes((public / "receipt").read_bytes())
        self.recipient = mlkem.MLKEM768PublicKey.from_public_bytes(
            (public / "recipient").read_bytes())
        self.path = signing_path
        self.header = dict(mode="cfkya-receipt-v1-draft-MLKEM768-HKDF256-AES256GCM-MLDSA65",
                           epoch=epoch, signer=kid(self.key), recipient=kid(self.recipient))
        self.suite = hpke.Suite(hpke.KEM.MLKEM768, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)

    def seal(self, receipt):
        key = signer(self.path, self.key)
        body = canonical(dict(currency="USD", receipt=receipt))
        ciphertext = self.suite.encrypt(body, self.recipient, canonical(self.header))
        signed = dict(self.header, ciphertext=ciphertext.hex())
        return canonical(dict(signed, signature=key.sign(canonical(signed)).hex()))

    def verify(self, envelope, private, expected):
        data = json.loads(envelope)
        if canonical(data) != envelope:
            raise Denied("noncanonical envelope")
        signature = data.pop("signature")
        if bytes.fromhex(signature).hex() != signature:
            raise Denied("invalid signature encoding")
        self.key.verify(bytes.fromhex(signature), canonical(data))
        ciphertext = bytes.fromhex(data.pop("ciphertext"))
        if canonical(data) != canonical(self.header) or private.public_key() != self.recipient:
            raise Denied("wrong receipt context")
        body = self.suite.decrypt(ciphertext, private, canonical(self.header))
        if body != canonical(dict(currency="USD", receipt=expected)):
            raise Denied("receipt mismatch")
        return json.loads(body)["receipt"]
