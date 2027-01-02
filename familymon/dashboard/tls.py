"""A self-signed certificate for the dashboard (FAMILYMON_DASH_TLS=on).

Without TLS the dashboard password crosses the home network in clear on every
request. The certificate is made on the laptop, by root, before the service
starts (ExecStartPre in familymon-dashboard.service); the key is readable by
the `familymon` group only. Browsers warn about a self-signed
certificate until they are told to trust it (docs/dashboard/certificate.md);
`familymonctl dashboard-cert` prints the fingerprint to compare.
No HSTS header anywhere: it would take away the button to accept it.
"""

import base64
import grp
import hashlib
import ipaddress
import os
import socket
import ssl
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

LINE_SOCKET = Path("/run/familymon-line/dashboard.sock")
CERT_NAME = "dashboard-tls.crt"
KEY_NAME = "dashboard-tls.key"
# Apple devices refuse server certificates valid for longer.
VALID_DAYS = 825
RENEW_DAYS = 30


class TlsError(RuntimeError):
    pass


@dataclass(frozen=True)
class Certificate:
    cert: Path
    key: Path
    fingerprint: str  # SHA-256, "AB:CD:..."
    expires: str
    key_sha256: str  # of the public key; outlives a renewal

    @property
    def phone_code(self) -> str:
        """What the parent compares when they add this laptop to the app. 80
        bits: nobody can make a second key with the same code."""
        text = self.key_sha256[:20].upper()
        return " ".join(text[i : i + 4] for i in range(0, 20, 4))


def enabled(value: str | None) -> bool:
    """FAMILYMON_DASH_TLS. Anything but a clear yes or no is an error: a typo
    must not quietly send the password in clear."""
    text = (value or "").strip().lower()
    if text in ("on", "1", "true", "yes"):
        return True
    if text in ("", "off", "0", "false", "no"):
        return False
    raise TlsError(f"FAMILYMON_DASH_TLS must be on or off, not {value!r}")


def config_dir() -> Path:
    return Path(os.environ.get("FAMILYMON_CONFIG_DIR") or "/etc/familymon")


class OpensslDidNotRun(TlsError):
    """Says nothing about the file it was to look at. A certificate that
    computers and phones trust must not be replaced for this."""


def _run_openssl(*args: str, pem: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            ["openssl", *args], input=pem, capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise OpensslDidNotRun(f"cannot run openssl: {e}") from None
    if proc.returncode < 0:
        raise OpensslDidNotRun(f"openssl {args[0]} was killed (signal {-proc.returncode})")
    return proc


def _openssl(*args: str, pem: str | None = None) -> str:
    proc = _run_openssl(*args, pem=pem)
    if proc.returncode != 0:
        raise TlsError(f"openssl {args[0]} failed: {proc.stderr.strip()[-300:]}")
    return proc.stdout


def subject_names() -> list[str]:
    """What the parent may type into the address bar: the host name, the
    host name on mDNS, and every address the laptop has now."""
    host = socket.gethostname().split(".")[0]
    names = [f"DNS:{n}" for n in (host, f"{host}.local", "localhost")]
    try:
        found = subprocess.run(
            ["hostname", "-I"], capture_output=True, text=True, timeout=10
        ).stdout.split()
    except OSError, subprocess.SubprocessError:
        found = []
    for text in ("127.0.0.1", *found):
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            continue
        if not ip.is_link_local:
            names.append(f"IP:{ip}")
    return names


def read(directory: Path) -> Certificate | None:
    """The certificate, whether or not its key is still there."""
    cert, key = directory / CERT_NAME, directory / KEY_NAME
    if not cert.is_file():
        return None
    out = _openssl("x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256", "-enddate")
    fields = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    fingerprint = next((v for k, v in fields.items() if "ingerprint" in k), "")
    digest = _key_sha256("x509", "-in", str(cert), "-noout", "-pubkey")
    return Certificate(cert, key, fingerprint, fields.get("notAfter", ""), digest)


def _expires_soon(cert: Path) -> bool:
    seconds = str(RENEW_DAYS * 86400)
    return _run_openssl("x509", "-in", str(cert), "-noout", "-checkend", seconds).returncode != 0


def _key_sha256(*openssl_args: str, certificate: str | None = None) -> str:
    """SHA-256 of a public key (DER SubjectPublicKeyInfo)."""
    pem = _openssl(*openssl_args, pem=certificate)
    der = base64.b64decode("".join(x for x in pem.splitlines() if not x.startswith("-----")))
    return hashlib.sha256(der).hexdigest()


def portal_socket() -> Path:
    """For a relay's own page for parents (docs/reference/relay.md)."""
    return LINE_SOCKET.with_name("portal.sock")


def portal_mark() -> Path:
    """Root's yes to it. Without this file the dashboard has no such socket."""
    return config_dir() / "relay-portal"


def local_context() -> ssl.SSLContext:
    """For the dashboard's sockets: who answers there is settled by the directory."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def line_key() -> str:
    """Ask the running dashboard, even if a new certificate is already on disk.
    The directory protects the socket. Only the dashboard can put it there."""
    context = local_context()
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(4)
        sock.connect(str(LINE_SOCKET))
        with context.wrap_socket(sock) as secure:
            pem = ssl.DER_cert_to_PEM_cert(secure.getpeercert(binary_form=True))
    return _key_sha256("x509", "-noout", "-pubkey", certificate=pem)


def _private_key(path: Path) -> str | None:
    """The SHA-256 of the public half, or None for a key nothing can be done
    with. That one is replaced; the app then asks the parent to pair again."""
    try:
        _openssl("pkey", "-in", str(path), "-noout", "-check")
        return _key_sha256("pkey", "-in", str(path), "-pubout")
    except OpensslDidNotRun:
        raise
    except TlsError:
        return None


def ensure(directory: Path, *, renew: bool = False, new_key: bool = False) -> Certificate:
    """The certificate in `directory`, made when there is none, when the one
    there is about to expire, or when `renew` asks for a new one. The key stays
    unless `new_key` is set: the app on the parent's phone knows the laptop by
    it."""
    if not (renew or new_key):
        have = read(directory)
        # A server cannot start with a key that is not the certificate's.
        fits = have is not None and _private_key(have.key) == have.key_sha256
        if have is not None and fits and not _expires_soon(have.cert):
            return have
    directory.mkdir(parents=True, exist_ok=True)
    # mkdtemp is 0700, so the key is never readable on its way.
    with tempfile.TemporaryDirectory(dir=directory, prefix=".tls-") as tmp:
        cert, key = Path(tmp, CERT_NAME), Path(tmp, KEY_NAME)
        old = directory / KEY_NAME
        if not new_key and _private_key(old) is not None:
            key.touch(mode=0o600)
            key.write_bytes(old.read_bytes())
        else:
            curve = ("-pkeyopt", "ec_paramgen_curve:prime256v1")
            _openssl("genpkey", "-algorithm", "EC", *curve, "-out", str(key))
        _openssl(
            *("req", "-x509", "-key", str(key)),
            *("-days", str(VALID_DAYS), "-subj", "/CN=familymon dashboard"),
            *("-addext", f"subjectAltName={','.join(subject_names())}"),
            *("-addext", "basicConstraints=critical,CA:FALSE"),
            *("-addext", "extendedKeyUsage=serverAuth"),
            *("-out", str(cert)),
        )
        cert.chmod(0o644)
        key.chmod(0o600)
        if os.geteuid() == 0:
            try:
                os.chown(key, 0, grp.getgrnam("familymon").gr_gid)
                key.chmod(0o640)
            except KeyError:
                pass  # no service account: root serves it itself
        key.replace(directory / KEY_NAME)
        cert.replace(directory / CERT_NAME)
    made = read(directory)
    assert made is not None
    return made
