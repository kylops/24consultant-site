"""Minimal WebAuthn (passkeys) for the portal: registration with attestation 'none' and assertion
verification for ES256 / RS256. Uses only `cryptography` (already installed via pyjwt[crypto])."""
import os, json, base64, hashlib, struct
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa, padding
from cryptography.exceptions import InvalidSignature


def b64u(b): return base64.urlsafe_b64encode(b).rstrip(b'=').decode()
def unb64u(s): s = s.encode() if isinstance(s, str) else s; return base64.urlsafe_b64decode(s + b'=' * (-len(s) % 4))
def challenge(): return b64u(os.urandom(32))


# ---- tiny CBOR decoder (enough for attestationObject / COSE keys) ----
def _cbor(b, i=0):
    ib = b[i]; mt, ai = ib >> 5, ib & 31; i += 1
    if ai < 24: val = ai
    elif ai == 24: val = b[i]; i += 1
    elif ai == 25: val = struct.unpack('>H', b[i:i + 2])[0]; i += 2
    elif ai == 26: val = struct.unpack('>I', b[i:i + 4])[0]; i += 4
    elif ai == 27: val = struct.unpack('>Q', b[i:i + 8])[0]; i += 8
    else: raise ValueError('indefinite CBOR not supported')
    if mt == 0: return val, i
    if mt == 1: return -1 - val, i
    if mt == 2: return b[i:i + val], i + val
    if mt == 3: return b[i:i + val].decode(), i + val
    if mt == 4:
        out = []
        for _ in range(val): v, i = _cbor(b, i); out.append(v)
        return out, i
    if mt == 5:
        out = {}
        for _ in range(val):
            k, i = _cbor(b, i); v, i = _cbor(b, i); out[k] = v
        return out, i
    if mt == 7: return {20: False, 21: True, 22: None}.get(ai, val), i
    raise ValueError('CBOR type %d' % mt)

def cbor(b): return _cbor(b, 0)[0]


def _cose_to_pem(cose):
    kty, alg = cose.get(1), cose.get(3)
    if kty == 2 and cose.get(-1) == 1:
        x, y = cose[-2], cose[-3]
        pub = ec.EllipticCurvePublicNumbers(int.from_bytes(x, 'big'), int.from_bytes(y, 'big'), ec.SECP256R1()).public_key()
        alg = alg or -7
    elif kty == 3:
        pub = rsa.RSAPublicNumbers(int.from_bytes(cose[-2], 'big'), int.from_bytes(cose[-1], 'big')).public_key()
        alg = alg or -257
    else:
        raise ValueError('unsupported key type')
    pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return pem, alg


def _client_data(b64, typ, chal, origin):
    raw = unb64u(b64); cd = json.loads(raw)
    if cd.get('type') != typ: raise ValueError('type')
    if cd.get('challenge') != chal: raise ValueError('challenge')
    if cd.get('origin') != origin: raise ValueError('origin %s' % cd.get('origin'))
    return raw


def _auth_data(ad, rp_id):
    if ad[:32] != hashlib.sha256(rp_id.encode()).digest(): raise ValueError('rpId')
    flags = ad[32]
    if not flags & 0x01: raise ValueError('user not present')
    return flags, struct.unpack('>I', ad[33:37])[0]


def verify_registration(cred, chal, origin, rp_id):
    """returns dict(cred_id, pem, alg, sign_count)"""
    r = cred['response']
    _client_data(r['clientDataJSON'], 'webauthn.create', chal, origin)
    att = cbor(unb64u(r['attestationObject'])); ad = att['authData']
    flags, count = _auth_data(ad, rp_id)
    if not flags & 0x40: raise ValueError('no credential data')
    n = struct.unpack('>H', ad[53:55])[0]; cid = ad[55:55 + n]
    pem, alg = _cose_to_pem(cbor(ad[55 + n:]))
    if b64u(cid) != cred.get('id'): raise ValueError('id mismatch')
    return dict(cred_id=b64u(cid), pem=pem, alg=alg, sign_count=count)


def verify_assertion(cred, chal, origin, rp_id, pem, alg, old_count):
    """returns new sign_count; raises on failure"""
    r = cred['response']
    raw = _client_data(r['clientDataJSON'], 'webauthn.get', chal, origin)
    ad = unb64u(r['authenticatorData'])
    _, count = _auth_data(ad, rp_id)
    data = ad + hashlib.sha256(raw).digest(); sig = unb64u(r['signature'])
    pub = serialization.load_pem_public_key(pem.encode())
    try:
        if alg == -7: pub.verify(sig, data, ec.ECDSA(hashes.SHA256()))
        elif alg == -257: pub.verify(sig, data, padding.PKCS1v15(), hashes.SHA256())
        else: raise ValueError('alg')
    except InvalidSignature:
        raise ValueError('signature')
    if count and old_count and count <= old_count: raise ValueError('cloned authenticator?')
    return count
