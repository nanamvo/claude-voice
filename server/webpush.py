"""휴대폰 앱(웹 앱)이 닫혀 있어도 알림이 오게 하는 웹 푸시.

표준만 씀: RFC 8291 (내용 암호화 aes128gcm) + RFC 8292 (VAPID 서버 서명).
내용은 휴대폰만 풀 수 있게 암호화되어 브라우저 회사의 푸시 서버(구글·애플·모질라·MS)를 거쳐 갑니다.
라이브러리는 cryptography (Apache-2.0/BSD) 만 씀.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
import time
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger("webpush")

# 브라우저 회사의 푸시 서버만 (다른 주소로는 보내지 않음)
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com",
              "web.push.apple.com", "notify.windows.com")


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pub_bytes(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def allowed_endpoint(url: str) -> bool:
    u = urlparse(url or "")
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


class VapidKey:
    """서버 서명 키: 처음에 한 번 만들어 data 폴더에 둠 (값은 기록하지 않음)."""

    def __init__(self, path):
        self.path = path
        if path.exists():
            self.key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        else:
            self.key = ec.generate_private_key(ec.SECP256R1())
            path.write_bytes(self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass

    @property
    def public(self) -> str:
        return b64u(_pub_bytes(self.key))

    def header(self, endpoint: str, sub: str) -> str:
        u = urlparse(endpoint)
        claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": sub}
        head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        body = b64u(json.dumps(claims, separators=(",", ":")).encode())
        der = self.key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        sig = b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return f"vapid t={head}.{body}.{sig}, k={self.public}"


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None, eph=None) -> bytes:
    """RFC 8291 aes128gcm 한 덩어리."""
    ua_pub = unb64u(p256dh)
    auth_secret = unb64u(auth)
    eph = eph or ec.generate_private_key(ec.SECP256R1())
    as_pub = _pub_bytes(eph)
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub)
    secret = eph.exchange(ec.ECDH(), peer)
    prk_key = _hmac(auth_secret, secret)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    salt = salt or os.urandom(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">IB", 4096, len(as_pub)) + as_pub + body


class Pusher:
    """구독 목록을 들고 있다가 알림을 보냄. 없어진 구독(404/410)은 지움."""

    def __init__(self, data_dir):
        self.vapid = VapidKey(data_dir / "vapid.pem")
        self.file = data_dir / "push_subs.json"

    def subs(self) -> list[dict]:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _save(self, subs: list[dict]) -> None:
        self.file.write_text(json.dumps(subs[-10:], ensure_ascii=False), encoding="utf-8")

    def add(self, sub: dict, origin: str) -> bool:
        ep = str(sub.get("endpoint", ""))
        keys = sub.get("keys") or {}
        if not allowed_endpoint(ep) or not keys.get("p256dh") or not keys.get("auth"):
            return False
        try:
            if len(unb64u(keys["p256dh"])) != 65 or len(unb64u(keys["auth"])) != 16:
                return False
        except (ValueError, TypeError):
            return False
        subs = [s for s in self.subs() if s["endpoint"] != ep]
        subs.append({"endpoint": ep, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]},
                     "sub": origin if origin.startswith("https://") else "https://localhost"})
        self._save(subs)
        return True

    def remove(self, endpoint: str) -> None:
        self._save([s for s in self.subs() if s["endpoint"] != endpoint])

    async def send(self, session, title: str, text: str) -> int:
        """모든 구독에 보냄. 보낸 개수."""
        data = json.dumps({"title": title, "body": text}, ensure_ascii=False).encode()
        ok, gone = 0, []
        for s in self.subs():
            try:
                body = encrypt(data, s["keys"]["p256dh"], s["keys"]["auth"])
                headers = {"Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                           "TTL": "86400", "Urgency": "high",
                           "Authorization": self.vapid.header(s["endpoint"], s.get("sub", "https://localhost"))}
                async with session.post(s["endpoint"], data=body, headers=headers, timeout=10) as resp:
                    if resp.status in (404, 410):
                        gone.append(s["endpoint"])
                    elif resp.status < 300:
                        ok += 1
                    else:
                        log.warning("푸시 실패 %s", resp.status)
            except Exception as e:  # noqa: BLE001
                log.warning("푸시 오류: %s", type(e).__name__)
        for ep in gone:
            self.remove(ep)
        return ok
