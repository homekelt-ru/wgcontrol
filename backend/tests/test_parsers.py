import base64

from app.core.crypto import decrypt_secret, encrypt_secret, generate_keypair, generate_psk
from app.models.entities import Peer
from app.services import config_gen
from app.services.peers import format_comment, parse_tag
from app.services.routeros import (
    parse_bool,
    parse_duration,
    parse_number,
    parse_pool_ranges,
    parse_routeros_addresses,
)


def test_parse_duration():
    assert parse_duration("1m2s") == 62
    assert parse_duration("25s") == 25
    assert parse_duration("2d3h") == 2 * 86400 + 3 * 3600
    assert parse_duration("1w") == 604800
    assert parse_duration("500ms") == 0.5
    assert parse_duration("01:02:03") == 3723
    assert parse_duration("never") is None
    assert parse_duration(None) is None
    assert parse_duration(42) == 42.0


def test_parse_number_and_bool():
    assert parse_number("1024") == 1024
    assert parse_number("1.5 KiB") == 1536
    assert parse_number("2M") == 2 * 1024 * 1024
    assert parse_number("") is None
    assert parse_bool("true") is True
    assert parse_bool("false") is False
    assert parse_bool(None) is False


def test_pool_ranges():
    assert parse_pool_ranges("10.20.0.2-10.20.0.52") == [["10.20.0.2", "10.20.0.52"]]
    assert parse_pool_ranges("10.0.0.1, 10.0.0.5-10.0.0.7") == [
        ["10.0.0.1", "10.0.0.1"],
        ["10.0.0.5", "10.0.0.7"],
    ]
    assert parse_pool_ranges("") == []


def test_parse_routeros_addresses():
    hosts, raw, primary = parse_routeros_addresses("10.20.0.5/32, fd00::5/128")
    assert primary == "10.20.0.5"
    assert "10.20.0.5" in hosts and "fd00::5" in hosts
    assert raw == "10.20.0.5/32, fd00::5/128"
    _, _, primary2 = parse_routeros_addresses("10.20.0.0/24")
    assert primary2 == "10.20.0.0"
    hosts3, _, _ = parse_routeros_addresses("10.20.0.0/24")
    assert hosts3 == []


def test_tag_roundtrip():
    p = Peer(id="12345678-1234-1234-1234-1234567890ab", comment="ivan laptop", interface="wg")
    comment = format_comment(p)
    assert comment == "wgctl:12345678-1234-1234-1234-1234567890ab ivan laptop"
    tag, clean = parse_tag(comment)
    assert tag == p.id and clean == "ivan laptop"
    assert parse_tag("manual peer") == (None, "manual peer")


def test_crypto():
    priv, pub = generate_keypair()
    assert len(base64.b64decode(priv)) == 32
    assert len(base64.b64decode(pub)) == 32
    assert priv != generate_keypair()[0]
    assert len(base64.b64decode(generate_psk())) == 32
    token = encrypt_secret("secret-value")
    assert token != "secret-value"
    assert decrypt_secret(token) == "secret-value"
    assert decrypt_secret(None) is None


def test_client_config_and_qr():
    cfg = config_gen.build_client_config(
        private_key="priv",
        address="10.20.0.2",
        dns=["10.20.0.1", "1.1.1.1"],
        mtu=1420,
        peer_public_key="srvpub",
        preshared_key="psk",
        endpoint="1.2.3.4:51820",
        allowed_ips=["0.0.0.0/0", "::/0"],
        keepalive_s=25,
    )
    assert "Address = 10.20.0.2/32" in cfg
    assert "DNS = 10.20.0.1, 1.1.1.1" in cfg
    assert "MTU = 1420" in cfg
    assert "PresharedKey = psk" in cfg
    assert "Endpoint = 1.2.3.4:51820" in cfg
    assert "PersistentKeepalive = 25" in cfg
    qr = config_gen.render_qr_data_url(cfg)
    assert qr.startswith("data:image/svg+xml;base64,")
