"""A self-signed certificate for the dashboard (FAMILYMON_DASH_TLS=on).

Without TLS the dashboard password crosses the home network in clear on every
request. The certificate is made on the laptop, by root, before the service
starts (ExecStartPre in familymon-dashboard.service); the key is readable by
the `familymon` group only. Browsers warn about a self-signed
certificate until they are told to trust it (docs/dashboard/certificate.md);
`familymonctl dashboard-cert` prints the fingerprint to compare.
No HSTS header anywhere: it would take away the button to accept it.
"""

import grp
import ipaddress
import os
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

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


def _openssl(*args: str) -> str:
    try:
        proc = subprocess.run(["openssl", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise TlsError(f"cannot run openssl: {e}") from None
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
    cert, key = directory / CERT_NAME, directory / KEY_NAME
    if not cert.is_file() or not key.is_file():
        return None
    out = _openssl("x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256", "-enddate")
    fields = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    fingerprint = next((v for k, v in fields.items() if "ingerprint" in k), "")
    return Certificate(cert, key, fingerprint, fields.get("notAfter", ""))


def _expires_soon(cert: Path) -> bool:
    proc = subprocess.run(
        ["openssl", "x509", "-in", str(cert), "-noout", "-checkend", str(RENEW_DAYS * 86400)],
        capture_output=True,
        timeout=60,
    )
    return proc.returncode != 0


def ensure(directory: Path, *, renew: bool = False) -> Certificate:
    """The certificate in `directory`, made when there is none, when the one
    there is about to expire, or when `renew` asks for a new one."""
    if not renew and (have := read(directory)) is not None and not _expires_soon(have.cert):
        return have
    directory.mkdir(parents=True, exist_ok=True)
    # mkdtemp is 0700, so the key is never readable on its way.
    with tempfile.TemporaryDirectory(dir=directory, prefix=".tls-") as tmp:
        cert, key = Path(tmp, CERT_NAME), Path(tmp, KEY_NAME)
        _openssl(
            *("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1"),
            *("-nodes", "-days", str(VALID_DAYS), "-subj", "/CN=familymon dashboard"),
            *("-addext", f"subjectAltName={','.join(subject_names())}"),
            *("-addext", "basicConstraints=critical,CA:FALSE"),
            *("-addext", "extendedKeyUsage=serverAuth"),
            *("-keyout", str(key), "-out", str(cert)),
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
