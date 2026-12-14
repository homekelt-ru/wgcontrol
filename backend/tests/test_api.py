from app.core.crypto import encrypt_secret
from app.models.entities import Peer, PeerSample, Router


def router_payload(**overrides):
    data = {
        "name": "dead-router",
        "host": "127.0.0.1",
        "api_port": 1,
        "use_tls": False,
        "username": "wgctl",
        "password": "secret",
        "import_interfaces": ["wg-peers"],
        "create_interface": "wg-peers",
        "pool_name": "wg-pool",
        "peer_dns": ["10.20.0.1"],
        "public_endpoint": "127.0.0.1:51820",
        "peer_allowed_ips": ["0.0.0.0/0"],
        "peer_keepalive_s": 25,
    }
    data.update(overrides)
    return data


def test_auth_and_csrf(client):
    from tests.conftest import TEST_ADMIN_PASSWORD

    anon_client = client.__class__(client.app)
    assert anon_client.get("/api/routers").status_code == 401
    # missing CSRF header on mutating request
    assert client.post("/api/routers", json=router_payload()).status_code == 403
    assert anon_client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    # Unicode credentials must not crash the byte-wise constant-time comparison
    assert anon_client.post("/api/auth/login", json={"username": "админ", "password": "пароль"}).status_code == 401
    assert anon_client.post(
        "/api/auth/login", json={"username": "admin", "password": TEST_ADMIN_PASSWORD}
    ).status_code == 200
    assert client.get("/api/auth/me").json()["user"] == "admin"


def test_wireguard_key_generator(client, auth_headers):
    import base64

    anon = client.__class__(client.app)
    assert anon.post("/api/tools/wireguard-keys").status_code == 403
    r = client.post("/api/tools/wireguard-keys", headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    for field in ("private_key", "public_key", "preshared_key"):
        assert len(base64.b64decode(data[field])) == 32
    r2 = client.post("/api/tools/wireguard-keys", headers=auth_headers)
    assert r2.json()["private_key"] != data["private_key"]
    assert r2.json()["public_key"] != data["public_key"]


def test_router_crud_unreachable(client, auth_headers, db):
    r = client.post("/api/routers/test", json={"host": "127.0.0.1", "api_port": 1, "username": "u", "password": "p"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["ok"] is False

    r = client.post("/api/routers", json=router_payload(), headers=auth_headers)
    assert r.status_code == 201, r.text
    router = r.json()
    assert router["status"] == "error"
    assert router["import_interfaces"] == ["wg-peers"]
    assert router["create_interface"] == "wg-peers"
    assert router["has_password"] is True
    rid = router["id"]

    assert client.post("/api/routers", json=router_payload(), headers=auth_headers).status_code == 409

    r = client.put(
        f"/api/routers/{rid}",
        json=router_payload(name="renamed", import_interfaces=["wg-peers", "wg-guests"], create_interface=None),
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["name"] == "renamed"
    assert sorted(updated["import_interfaces"]) == ["wg-guests", "wg-peers"]
    assert updated["create_interface"] is None

    r = client.post(f"/api/routers/{rid}/sync", headers=auth_headers)
    assert r.status_code == 502
    assert client.get(f"/api/routers/{rid}/interfaces").status_code == 502

    r = client.delete(f"/api/routers/{rid}", headers=auth_headers)
    assert r.status_code == 200
    assert client.get("/api/routers").json() == []


def seed_peer(db):
    router = Router(
        name="seeded",
        host="127.0.0.1",
        api_port=1,
        username="u",
        password_enc=encrypt_secret("p"),
        create_interface="wg-peers",
        pool_name="wg-pool",
        public_endpoint="127.0.0.1:51820",
    )
    db.add(router)
    db.flush()
    peer = Peer(
        id="22222222-2222-2222-2222-222222222222",
        router_id=router.id,
        interface="wg-peers",
        public_key="PUBKEY",
        comment="seeded peer",
        allowed_address="10.20.0.2",
        allowed_address_raw="10.20.0.2/32",
        source="imported",
        desired_state="active",
        observed_state="active",
        online=True,
        total_rx_bytes=1000,
        total_tx_bytes=2000,
        rx_bytes=100,
        tx_bytes=200,
    )
    db.add(peer)
    db.add(PeerSample(peer_id=peer.id, ts=__import__("app.core.timeutil", fromlist=["utcnow"]).utcnow(), rx_bps=12, tx_bps=34, online=True))
    db.commit()
    return router, peer


def test_saved_password_not_reused_for_new_target_and_validation(client, auth_headers, db):
    router = Router(
        name="saved",
        host="127.0.0.1",
        api_port=1,
        username="u",
        password_enc=encrypt_secret("saved-router-password"),
    )
    db.add(router)
    db.commit()
    rid = router.id

    # Same connection, no password -> stored password is used for the probe (fails to connect, not rejected)
    r = client.post(
        "/api/routers/test",
        json={"router_id": rid, "host": "127.0.0.1", "api_port": 1, "use_tls": False, "tls_verify": True, "username": "u"},
        headers=auth_headers,
    )
    assert r.status_code == 200 and r.json()["ok"] is False
    assert "пароль заново" not in (r.json()["error"] or "")

    # Different host, no password -> stored password must NOT be sent to the new target
    r = client.post(
        "/api/routers/test",
        json={"router_id": rid, "host": "127.0.0.2", "api_port": 1, "use_tls": False, "tls_verify": True, "username": "u"},
        headers=auth_headers,
    )
    assert r.status_code == 200 and r.json()["ok"] is False
    assert "пароль заново" in r.json()["error"]

    # Changing connection settings via PUT without a new password is rejected
    r = client.put(
        f"/api/routers/{rid}",
        json={"host": "127.0.0.2"},
        headers=auth_headers,
    )
    assert r.status_code == 422
    assert "пароль заново" in r.json()["detail"]
    # With a password it is accepted (router unreachable, saved with error status)
    r = client.put(
        f"/api/routers/{rid}",
        json={"host": "127.0.0.2", "password": "new-password"},
        headers=auth_headers,
    )
    assert r.status_code == 200 and r.json()["host"] == "127.0.0.2"


def test_validation_rejects_config_injection_and_bad_values(client, auth_headers):
    base = router_payload()
    bad_variants = [
        {"peer_dns": ["10.20.0.1\nPostUp = evil"]},
        {"peer_dns": ["not-an-ip"]},
        {"public_endpoint": "1.2.3.4:51820\nPostUp=evil"},
        {"public_endpoint": "1.2.3.4:99999"},
        {"peer_allowed_ips": ["0.0.0.0/0\nPostUp=evil"]},
        {"host": "bad host\n"},
        {"api_port": 70000},
        {"name": "bad\nname"},
        {"password": "   "},
    ]
    for patch in bad_variants:
        payload = dict(base)
        payload.update(patch)
        r = client.post("/api/routers", json=payload, headers=auth_headers)
        assert r.status_code == 422, f"expected 422 for {patch}, got {r.status_code}: {r.text}"

    # Peer-level overrides are validated as well (without needing a reachable router)
    r = client.post(
        "/api/routers/does-not-exist/peers",
        json={"name": "x\nPostUp=evil"},
        headers=auth_headers,
    )
    assert r.status_code == 422
    r = client.post(
        "/api/routers/does-not-exist/peers",
        json={"dns": ["1.1.1.1\nPostUp=evil"]},
        headers=auth_headers,
    )
    assert r.status_code == 422


def test_peer_endpoints_and_stats_clear(client, auth_headers, db):
    router, peer = seed_peer(db)
    rid = router.id
    pid = peer.id

    peers = client.get(f"/api/routers/{rid}/peers").json()
    assert len(peers) == 1
    assert peers[0]["status"] == "online"
    assert peers[0]["source"] == "imported"
    assert client.get(f"/api/routers/{rid}/peers?q=seeded").json()[0]["id"] == pid
    assert client.get(f"/api/routers/{rid}/peers?q=nope").json() == []
    assert client.get(f"/api/routers/{rid}/peers?source=managed").json() == []

    detail = client.get(f"/api/peers/{pid}").json()
    assert detail["peer"]["id"] == pid and detail["router_name"] == "seeded"

    stats_resp = client.get(f"/api/peers/{pid}/stats?range=1h").json()
    assert len(stats_resp["points"]) == 1
    assert stats_resp["points"][0]["rx_bps"] == 12
    assert stats_resp["total_rx_bytes"] == 1000
    assert client.get(f"/api/peers/{pid}/stats?range=bad").status_code == 400

    spark = client.get(f"/api/routers/{rid}/peers/sparklines?range=1h").json()
    assert pid in spark and spark[pid][0][1] == 46
    overview = client.get(f"/api/routers/{rid}/stats/overview?range=1h").json()
    assert overview["online_now"] == 1 and overview["total_peers"] == 1
    assert overview["top_peers"][0]["id"] == pid
    assert overview["total_rx_bytes"] == 1000 and overview["total_tx_bytes"] == 2000

    # Disable is queued when the router is unreachable
    r = client.post(f"/api/peers/{pid}/disable", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["warning"] is not None
    assert body["peer"]["desired_state"] == "disabled"
    assert body["peer"]["status"] == "disabled"

    # Enable queued again
    r = client.post(f"/api/peers/{pid}/enable", headers=auth_headers)
    assert r.status_code == 200 and r.json()["peer"]["desired_state"] == "active"

    # Rotate requires router connectivity
    r = client.post(f"/api/peers/{pid}/rotate", headers=auth_headers)
    assert r.status_code == 502

    # Clear stats for peer
    r = client.post(f"/api/peers/{pid}/stats/clear", json={"reset_totals": True}, headers=auth_headers)
    assert r.status_code == 200
    after = client.get(f"/api/peers/{pid}/stats?range=1h").json()
    assert after["points"] == [] and after["total_rx_bytes"] == 0 and after["total_tx_bytes"] == 0
    peer_detail = client.get(f"/api/peers/{pid}").json()["peer"]
    assert peer_detail["total_rx_bytes"] == 0
    assert peer_detail["rx_bytes"] == 100  # baseline counter kept

    # Revoke queued: desired revoked, hidden from default list
    r = client.post(f"/api/peers/{pid}/revoke", headers=auth_headers)
    assert r.status_code == 200 and r.json()["peer"]["desired_state"] == "revoked"
    assert client.get(f"/api/routers/{rid}/peers").json() == []
    assert len(client.get(f"/api/routers/{rid}/peers?include_revoked=true").json()) == 1
    assert client.post(f"/api/peers/{pid}/enable", headers=auth_headers).status_code == 409

    audit = client.get(f"/api/audit?router_id={rid}").json()
    actions = [a["action"] for a in audit]
    assert "peer.disabled" in actions and "stats.clear_peer" in actions and "peer.revoked" in actions

    # Router overview clear all stats
    r = client.post(f"/api/routers/{rid}/stats/clear", json={"reset_totals": False}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["affected_peers"] == 1
    r = client.post("/api/stats/clear", json={"reset_totals": True}, headers=auth_headers)
    assert r.status_code == 200
