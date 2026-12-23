import ssl
import stat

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

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setattr("familymon.dashboard.app.create_app", lambda: object())
    env = {"FAMILYMON_CONFIG_DIR": str(tmp_path), "FAMILYMON_DASH_TLS": "on"}
    # Never falls back to clear text.
    r = CliRunner().invoke(main, ["dashboard"], env=env)
    assert r.exit_code == 1 and "no certificate" in r.output and not seen
    r = CliRunner().invoke(main, ["dashboard-cert", "--if-enabled"], env=env)
    assert r.exit_code == 0 and "SHA-256" in r.output, r.output
    assert CliRunner().invoke(main, ["dashboard"], env=env).exit_code == 0
    assert seen["ssl_certfile"].endswith(tls.CERT_NAME) and seen["ssl_keyfile"]
    seen.clear()
    env["FAMILYMON_DASH_TLS"] = ""
    assert CliRunner().invoke(main, ["dashboard"], env=env).exit_code == 0
    assert seen["ssl_certfile"] is None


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
