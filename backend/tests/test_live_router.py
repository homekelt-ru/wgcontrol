"""Optional live integration checks against a RouterOS test device.

Set WGCTL_TEST_HOST, WGCTL_TEST_USER, WGCTL_TEST_PASSWORD (and optionally
WGCTL_TEST_PORT) to run. Read-only: verifies connection and inventory parsing.
"""

import os

import pytest

from app.services import routeros

pytestmark = pytest.mark.skipif(
    not os.environ.get("WGCTL_TEST_HOST"), reason="WGCTL_TEST_HOST is not set"
)


def test_live_connection_and_inventory():
    host = os.environ["WGCTL_TEST_HOST"]
    port = int(os.environ.get("WGCTL_TEST_PORT", "8728"))
    username = os.environ.get("WGCTL_TEST_USER", "wgctl")
    password = os.environ["WGCTL_TEST_PASSWORD"]

    client = routeros.RouterOSClient(host=host, port=port, username=username, password=password)
    try:
        client.connect()
        resource = routeros.get_resource(client)
        interfaces = routeros.list_wireguard_interfaces(client)
        pools = routeros.list_pools(client)
        records = routeros.list_peer_records(client)
    finally:
        client.close()

    assert resource["version"].startswith("7.")
    assert isinstance(interfaces, list)
    assert isinstance(pools, list)
    assert isinstance(records, list)
    for iface in interfaces:
        assert iface["name"] and iface["public_key"]
    for pool in pools:
        assert isinstance(pool["ranges"], list)
