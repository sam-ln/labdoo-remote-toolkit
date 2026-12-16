"""TLS between laptops and server.

Every connection is encrypted. The server has a self-signed certificate
(server/tls.py); the stick configuration can hold its SHA-256 fingerprint.
With a fingerprint the client only talks to that server: the check happens
in the TLS handshake, before the token or anything else is sent. Without a
fingerprint any server certificate is accepted (encrypted, but a fake
server on the network is not noticed).
"""

import hashlib
import re
import ssl


class WrongServer(ssl.SSLError):
    """The server's certificate is not the configured one."""


def fingerprint(der):
    """SHA-256 of a DER certificate as 64 lowercase hex digits."""
    return hashlib.sha256(der).hexdigest()


def normalize(value):
    """A fingerprint as written by people or programs ("AB:CD:…",
    "sha256:abcd…") as 64 lowercase hex digits; "" for none. ValueError if
    it is not a SHA-256 fingerprint."""
    v = (value or "").strip().lower()
    if v.startswith("sha256:"):
        v = v[7:]
    v = re.sub(r"[\s:]", "", v)
    if not v:
        return ""
    if not re.fullmatch(r"[0-9a-f]{64}", v):
        raise ValueError("not a SHA-256 fingerprint")
    return v


def check(der, pin):
    """Raise WrongServer unless the certificate matches the fingerprint."""
    got = fingerprint(der or b"")
    if der is None or got != pin:
        raise WrongServer(f"server certificate {got[:16]}… is not the configured {pin[:16]}…")


def client_context(pin=""):
    """SSL context for the client. pin: fingerprint ("" accepts any
    server). The check runs in the handshake of sockets (urllib) and of
    asyncio connections (websockets)."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False  # self-signed, reached by IP address
    ctx.verify_mode = ssl.CERT_NONE  # the fingerprint below replaces the CA check
    if pin:

        class PinnedObject(ssl.SSLObject):
            def do_handshake(self):
                super().do_handshake()
                check(self.getpeercert(binary_form=True), pin)

        class PinnedSocket(ssl.SSLSocket):
            def do_handshake(self, *args, **kwargs):
                super().do_handshake(*args, **kwargs)
                check(self.getpeercert(binary_form=True), pin)

        ctx.sslobject_class = PinnedObject
        ctx.sslsocket_class = PinnedSocket
    return ctx


def server_context(certfile, keyfile):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile, keyfile)
    return ctx
