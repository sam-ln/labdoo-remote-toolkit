"""The server's own TLS certificate.

Created once, next to the server configuration (server.crt, server.key).
The laptops recognise the server by its fingerprint, which the USB dialog
writes into the stick configuration. A new certificate means: write the
configuration onto the sticks again.
"""

import datetime
import logging
import os
import ssl
import tempfile

from ..common import tls

log = logging.getLogger(__name__)

CERT_NAME = "server.crt"
KEY_NAME = "server.key"


class ServerCert:
    def __init__(self, certfile, keyfile):
        self.certfile = certfile
        self.keyfile = keyfile
        with open(certfile, "rb") as f:
            der = ssl.PEM_cert_to_DER_cert(f.read().decode("ascii"))
        self.fingerprint = tls.fingerprint(der)
        self.context = tls.server_context(certfile, keyfile)  # also checks that key and certificate match

    @classmethod
    def load_or_create(cls, directory):
        certfile, keyfile = os.path.join(directory, CERT_NAME), os.path.join(directory, KEY_NAME)
        if os.path.isfile(certfile) and os.path.isfile(keyfile):
            try:
                return cls(certfile, keyfile)
            except (OSError, ValueError, ssl.SSLError) as exc:
                # set aside, never silently overwrite: the sticks know the old one
                log.error("server certificate not usable (%s), creating a new one", exc)
                for p in (certfile, keyfile):
                    try:
                        os.replace(p, p + ".broken")
                    except OSError:
                        log.warning("could not set %s aside", p, exc_info=True)
        create(certfile, keyfile)
        log.info("created a new server certificate in %s", directory)
        return cls(certfile, keyfile)

    @classmethod
    def ephemeral(cls):
        """A throwaway certificate (tests, tools without a config folder)."""
        d = tempfile.mkdtemp(prefix="labdoo-rtk-tls-")
        create(os.path.join(d, CERT_NAME), os.path.join(d, KEY_NAME))
        return cls(os.path.join(d, CERT_NAME), os.path.join(d, KEY_NAME))


def create(certfile, keyfile):
    """A new self-signed certificate (EC P-256). It never expires in
    practice: the laptops check the fingerprint, not the dates."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Labdoo RTK Server")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365 * 50))
        .sign(key, hashes.SHA256())
    )
    os.makedirs(os.path.dirname(os.path.abspath(certfile)), exist_ok=True)
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    fd = os.open(keyfile + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key_pem)
    with open(certfile + ".tmp", "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    os.replace(keyfile + ".tmp", keyfile)
    os.replace(certfile + ".tmp", certfile)
