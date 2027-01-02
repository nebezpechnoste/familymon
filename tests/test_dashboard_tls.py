import hashlib
import re
import ssl
import stat
import subprocess

import pytest
from click.testing import CliRunner

from familymon.cli import main
from familymon.dashboard import tls


def test_tls_setting_is_a_clear_yes_or_no():
    assert tls.enabled("on") and tls.enabled(" True ")
    assert not tls.enabled(None) and not tls.enabled("off")
    with pytest.raises(tls.TlsError):
        tls.enabled("onn")


def test_certificate_is_made_once_and_loads(tmp_path):
    made = tls.ensure(tmp_path)
    assert made.fingerprint.count(":") == 31 and made.expires
    assert stat.S_IMODE(made.key.stat().st_mode) == 0o600
    assert sorted(p.name for p in tmp_path.iterdir()) == [tls.CERT_NAME, tls.KEY_NAME]
    assert tls.ensure(tmp_path) == made  # a restart keeps what the parent accepted
    assert tls.ensure(tmp_path, renew=True).fingerprint != made.fingerprint
    ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(made.cert, made.key)
    names = tls._openssl("x509", "-in", str(made.cert), "-noout", "-ext", "subjectAltName")
    assert "IP Address:127.0.0.1" in names and "DNS:localhost" in names


def test_an_expiring_certificate_is_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(tls, "VALID_DAYS", 5)
    old = tls.ensure(tmp_path)
    monkeypatch.setattr(tls, "VALID_DAYS", 825)
    assert tls.ensure(tmp_path).fingerprint != old.fingerprint


def test_dashboard_serves_tls_when_told_to(tmp_path, monkeypatch):
    import uvicorn

    monkeypatch.setattr(tls, "LINE_SOCKET", tmp_path / "absent" / "dashboard.sock")
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setattr("familymon.dashboard.app.create_app", lambda **kw: object())
    env = {"FAMILYMON_CONFIG_DIR": str(tmp_path), "FAMILYMON_DASH_TLS": "on"}
    # Never falls back to clear text.
    r = CliRunner().invoke(main, ["dashboard"], env=env)
    assert r.exit_code == 1 and "no certificate" in r.output and not seen
    r = CliRunner().invoke(main, ["dashboard-cert", "--if-enabled"], env=env)
    assert r.exit_code == 0 and "SHA-256" in r.output, r.output
    assert CliRunner().invoke(main, ["dashboard"], env=env).exit_code == 0
    assert seen["ssl_certfile"].endswith(tls.CERT_NAME) and seen["ssl_keyfile"]
    seen.clear()
    # Started by hand beside the service, it leaves the service's socket alone.
    monkeypatch.setattr(tls, "LINE_SOCKET", tmp_path / "service.sock")
    tls.LINE_SOCKET.touch()
    assert CliRunner().invoke(main, ["dashboard"], env=env).exit_code == 0
    assert seen["ssl_certfile"] and tls.LINE_SOCKET.exists()
    seen.clear()
    monkeypatch.setattr(tls, "LINE_SOCKET", tmp_path / "dashboard.sock")
    env["FAMILYMON_DASH_TLS"] = ""
    assert CliRunner().invoke(main, ["dashboard"], env=env).exit_code == 0
    assert seen["ssl_certfile"] is None and not tls.LINE_SOCKET.exists()


def test_no_certificate_is_made_when_tls_is_off(tmp_path):
    env = {"FAMILYMON_CONFIG_DIR": str(tmp_path), "FAMILYMON_DASH_TLS": "off"}
    assert CliRunner().invoke(main, ["dashboard-cert", "--if-enabled"], env=env).exit_code == 0
    assert list(tmp_path.iterdir()) == []


def test_a_new_certificate_is_announced(tmp_path):
    env = {"FAMILYMON_CONFIG_DIR": str(tmp_path)}
    first = CliRunner().invoke(main, ["dashboard-cert"], env=env)
    assert first.exit_code == 0 and "new certificate" not in first.output
    assert "new certificate" not in CliRunner().invoke(main, ["dashboard-cert"], env=env).output
    renewed = CliRunner().invoke(main, ["dashboard-cert", "--renew"], env=env)
    assert "new certificate" in renewed.output and "restart" in renewed.output
    # A damaged one must not stand in the way of its replacement.
    (tmp_path / tls.CERT_NAME).write_text("")
    r = CliRunner().invoke(main, ["dashboard-cert", "--renew"], env=env)
    assert r.exit_code == 0 and "SHA-256" in r.output, r.output


def test_a_renewal_keeps_the_key_that_phones_know(tmp_path):
    env = {"FAMILYMON_CONFIG_DIR": str(tmp_path)}
    old = tls.ensure(tmp_path)
    assert re.fullmatch(r"([0-9A-F]{4} ){4}[0-9A-F]{4}", old.phone_code)
    new = tls.ensure(tmp_path, renew=True)
    assert new.fingerprint != old.fingerprint and new.key_sha256 == old.key_sha256
    assert stat.S_IMODE(new.key.stat().st_mode) == 0o600
    ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(new.cert, new.key)
    r = CliRunner().invoke(main, ["dashboard-cert", "--renew"], env=env)
    assert old.phone_code in r.output and "paired again" not in r.output
    r = CliRunner().invoke(main, ["dashboard-cert", "--new-key"], env=env)
    assert old.phone_code not in r.output and "paired again" in r.output
    # A damaged key is no reason to stay without a certificate.
    (tmp_path / tls.KEY_NAME).write_text("rubbish")
    made = tls.ensure(tmp_path, renew=True)
    ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(made.cert, made.key)


def test_a_pair_that_does_not_fit_is_replaced(tmp_path):
    env = {"FAMILYMON_CONFIG_DIR": str(tmp_path / "a")}
    first, other = tls.ensure(tmp_path / "a"), tls.ensure(tmp_path / "b")
    first.key.write_bytes(other.key.read_bytes())
    made = tls.ensure(tmp_path / "a")  # as before every start of the dashboard
    ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(made.cert, made.key)
    made.key.unlink()
    r = CliRunner().invoke(main, ["dashboard-cert"], env=env)
    assert r.exit_code == 0 and "paired again" in r.output, r.output


@pytest.mark.parametrize("step", ["-check", "-pubout", "-checkend", "-fingerprint"])
@pytest.mark.parametrize("how", ["killed", "slow"])
def test_a_hiccup_of_openssl_replaces_nothing(tmp_path, monkeypatch, step, how):
    """This runs before every start of the dashboard, also while the laptop
    boots; computers and phones trust the certificate that is there."""
    made = tls.ensure(tmp_path)
    before = made.cert.read_bytes(), made.key.read_bytes()
    real = subprocess.run

    def run(argv, **kw):
        if step not in argv:
            return real(argv, **kw)
        if how == "slow":
            raise subprocess.TimeoutExpired(argv, 60)
        return subprocess.CompletedProcess(argv, -9, "", "")

    with monkeypatch.context() as m:
        m.setattr(tls.subprocess, "run", run)
        with pytest.raises(tls.TlsError):
            tls.ensure(tmp_path)
    assert (made.cert.read_bytes(), made.key.read_bytes()) == before
    assert tls.ensure(tmp_path) == made


def test_the_phone_code_is_the_key_as_openssl_sees_it(tmp_path):
    made = tls.ensure(tmp_path)
    der = subprocess.run(
        ["openssl", "pkey", "-in", str(made.key), "-pubout", "-outform", "DER"],
        capture_output=True,
        check=True,
    ).stdout
    assert hashlib.sha256(der).hexdigest() == made.key_sha256
