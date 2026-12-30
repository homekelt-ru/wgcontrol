from types import SimpleNamespace

import pytest

from app.core.crypto import encrypt_secret
from app.models.entities import Router
from app.schemas.payloads import MAX_ALLOWED_IPS, _validate_allowed_ips
from app.services import config_gen, inventory, iplist, peers, routeros
from app.services.peers import PeerCreateParams


@pytest.fixture(autouse=True)
def _clear_iplist_cache():
    iplist.clear_cache()
    yield
    iplist.clear_cache()


def test_presets_catalog_and_all_traffic(client, auth_headers):
    anon = client.__class__(client.app)
    assert anon.get("/api/allowed-ips/presets").status_code == 401

    r = client.get("/api/allowed-ips/presets")
    assert r.status_code == 200
    presets = r.json()["presets"]
    ids = {p["id"] for p in presets}
    assert {"all", "ai", "youtube"} <= ids
    all_preset = next(p for p in presets if p["id"] == "all")
    assert all_preset["all_traffic"] is True
    assert all_preset["group"] is None
    ai_preset = next(p for p in presets if p["id"] == "ai")
    assert ai_preset["all_traffic"] is False and ai_preset["group"] == "ai"

    r = client.get("/api/allowed-ips/presets/all")
    assert r.status_code == 200
    assert r.json()["cidrs"] == ["0.0.0.0/0", "::/0"]
    assert client.get("/api/allowed-ips/presets/unknown").status_code == 404


def test_preset_fetched_and_cached(client, monkeypatch):
    calls = []

    def fake_load(group):
        calls.append(group)
        return ["1.2.3.0/24", "5.6.0.0/16"]

    monkeypatch.setattr(iplist, "_load_preset_cidrs", fake_load)
    r = client.get("/api/allowed-ips/presets/ai")
    assert r.status_code == 200
    data = r.json()
    assert data["id"] == "ai" and data["cidrs"] == ["1.2.3.0/24", "5.6.0.0/16"]
    assert data["stale"] is False
    r2 = client.get("/api/allowed-ips/presets/ai")
    assert r2.status_code == 200
    assert calls == ["ai"]


def test_preset_stale_cache_and_error(client, monkeypatch):
    monkeypatch.setattr(iplist, "_load_preset_cidrs", lambda group: ["10.0.0.0/8"])
    assert client.get("/api/allowed-ips/presets/ai").json()["cidrs"] == ["10.0.0.0/8"]

    # Force the cache entry to look expired, then simulate an outage.
    iplist._cache["ai"] = (0.0, ["10.0.0.0/8"])

    def fail(group):
        raise iplist.IplistError("источник недоступен")

    monkeypatch.setattr(iplist, "_load_preset_cidrs", fail)
    r = client.get("/api/allowed-ips/presets/ai")
    assert r.status_code == 200
    body = r.json()
    assert body["stale"] is True and body["cidrs"] == ["10.0.0.0/8"]

    iplist.clear_cache()
    r = client.get("/api/allowed-ips/presets/ai")
    assert r.status_code == 502
    assert "недоступен" in r.json()["detail"]


def test_preset_error_backoff_avoids_repeated_fetches(client, monkeypatch):
    calls = []

    def fail(group):
        calls.append(group)
        raise iplist.IplistError("источник недоступен")

    monkeypatch.setattr(iplist, "_load_preset_cidrs", fail)
    for _ in range(3):
        r = client.get("/api/allowed-ips/presets/ai")
        assert r.status_code == 502
    assert calls == ["ai"]


def test_extract_cidrs_normalizes_dedupes_and_collapses():
    payloads = [
        {"a": ["192.168.1.0/25", "192.168.1.128/25", "192.168.1.0/25", "not-a-network"]},
        {"b": ["2001:db8::/33", "2001:db8:8000::/33", 123]},
    ]
    assert iplist._extract_cidrs(payloads) == ["192.168.1.0/24", "2001:db8::/32"]


def test_extract_cidrs_rejects_bad_or_dangerous_source_data():
    with pytest.raises(iplist.IplistError):
        iplist._extract_cidrs([{"error": "unavailable"}])
    with pytest.raises(iplist.IplistError):
        iplist._extract_cidrs([{"site": []}])
    with pytest.raises(iplist.IplistError):
        iplist._extract_cidrs([{"site": ["0.0.0.0/0"]}])
    with pytest.raises(iplist.IplistError):
        iplist._extract_cidrs([{"site": ["0.0.0.0/1", "128.0.0.0/1"]}])
    with pytest.raises(iplist.IplistError):
        iplist._extract_cidrs([{"site": ["10.0.0.0/8"] * (iplist.MAX_SOURCE_ENTRIES + 1)}])


def test_load_preset_cidrs_fetches_ipv4_only(monkeypatch):
    seen_urls = []

    def fake_fetch(url, timeout):
        seen_urls.append(url)
        return {"site": ["1.2.3.0/24"]}

    monkeypatch.setattr(iplist, "_fetch_url_json", fake_fetch)
    assert iplist._load_preset_cidrs("ai") == ["1.2.3.0/24"]
    assert len(seen_urls) == 1 and "data=cidr4" in seen_urls[0]


def test_source_url_uses_configured_base(monkeypatch):
    monkeypatch.setattr(
        iplist,
        "get_settings",
        lambda: SimpleNamespace(
            iplist_base_url="http://iplist.local/",
            iplist_timeout_s=5.0,
            iplist_cache_ttl_s=60,
        ),
    )
    url = iplist._source_url("ai", "cidr4")
    assert url.startswith("http://iplist.local/?")
    assert "format=json" in url and "data=cidr4" in url and "group=ai" in url


def test_allowed_ips_accepts_large_preset_lists():
    cidrs = [f"10.{i // 256}.{i % 256}.0/24" for i in range(300)]
    assert len(_validate_allowed_ips(cidrs)) == 300
    too_many = [f"10.{i // 256}.{i % 256}.0/24" for i in range(MAX_ALLOWED_IPS + 1)]
    with pytest.raises(ValueError):
        _validate_allowed_ips(too_many)


def test_long_config_allowed_and_qr_fallback():
    cidrs = [f"10.{i // 256}.{i % 256}.0/24" for i in range(2000)]
    cfg = config_gen.build_client_config(
        private_key="priv",
        address="10.20.0.2",
        dns=["10.20.0.1"],
        mtu=1420,
        peer_public_key="srvpub",
        preshared_key=None,
        endpoint="1.2.3.4:51820",
        allowed_ips=cidrs,
        keepalive_s=25,
    )
    assert len(cfg) > 16_384
    assert "AllowedIPs = 10.0.0.0/24" in cfg
    assert config_gen.render_qr_data_url(cfg) == ""


def test_peer_create_accepts_many_allowed_ips(client, auth_headers):
    cidrs = [f"10.0.0.{i}/32" for i in range(64)]
    r = client.post(
        "/api/routers/does-not-exist/peers",
        json={"allowed_ips": cidrs},
        headers=auth_headers,
    )
    assert r.status_code == 404


def test_create_peer_with_large_allowed_ips_and_no_qr(db, monkeypatch):
    router = Router(
        name="large-preset-router",
        host="127.0.0.1",
        api_port=1,
        username="u",
        password_enc=encrypt_secret("p"),
        create_interface="wg-peers",
        pool_name="wg-pool",
        peer_dns=["10.20.0.1"],
        peer_allowed_ips=["0.0.0.0/0"],
        public_endpoint="127.0.0.1:51820",
        inventory_cache={},
    )
    db.add(router)
    db.commit()
    cache = {
        "interfaces": [{"name": "wg-peers", "mtu": 1420, "listen_port": 51820, "public_key": "SRV"}],
        "pools": [{"name": "wg-pool", "ranges": [["10.20.0.2", "10.20.0.52"]]}],
        "addresses": [],
    }

    class FakeClient:
        def connect(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(routeros, "build_client", lambda r: FakeClient())
    monkeypatch.setattr(inventory, "refresh_inventory", lambda db, r, c: cache)
    monkeypatch.setattr(routeros, "list_peer_records", lambda c: [])
    monkeypatch.setattr(routeros, "add_peer", lambda *a, **k: None)

    cidrs = [f"10.{i // 256 + 1}.{i % 256}.0/24" for i in range(2000)]
    result = peers.create_peer(db, router, PeerCreateParams(name="big", allowed_ips=cidrs), actor="admin")
    assert len(result["config"]) > 16_384
    assert result["qr"] == ""
    assert result["peer"].client_allowed_ips == cidrs
    assert result["peer"].allowed_address == "10.20.0.2"
