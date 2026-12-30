from __future__ import annotations

import base64
import io
import re
from typing import Any

import qrcode
import qrcode.image.svg

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _safe_value(value: str, field: str) -> str:
    text = str(value)
    if _CONTROL_RE.search(text):
        raise ValueError(f"Недопустимые символы в поле {field}")
    return text


def build_client_config(
    *,
    private_key: str,
    address: str,
    dns: list[str],
    mtu: int,
    peer_public_key: str,
    preshared_key: str | None,
    endpoint: str,
    allowed_ips: list[str],
    keepalive_s: int | None,
) -> str:
    address_value = address if "/" in address else f"{address}/32"
    private_key = _safe_value(private_key, "PrivateKey")
    address_value = _safe_value(address_value, "Address")
    peer_public_key = _safe_value(peer_public_key, "PublicKey")
    endpoint = _safe_value(endpoint, "Endpoint")
    clean_dns = [_safe_value(v, "DNS") for v in (dns or [])]
    clean_allowed = [_safe_value(v, "AllowedIPs") for v in (allowed_ips or [])]
    lines = [
        "[Interface]",
        f"PrivateKey = {private_key}",
        f"Address = {address_value}",
    ]
    if clean_dns:
        lines.append(f"DNS = {', '.join(clean_dns)}")
    if mtu:
        lines.append(f"MTU = {int(mtu)}")
    lines.append("")
    lines.append("[Peer]")
    lines.append(f"PublicKey = {peer_public_key}")
    if preshared_key:
        lines.append(f"PresharedKey = {_safe_value(preshared_key, 'PresharedKey')}")
    lines.append(f"Endpoint = {endpoint}")
    if clean_allowed:
        lines.append(f"AllowedIPs = {', '.join(clean_allowed)}")
    if keepalive_s and keepalive_s > 0:
        lines.append(f"PersistentKeepalive = {int(keepalive_s)}")
    config = "\n".join(lines) + "\n"
    if len(config) > 512 * 1024:
        raise ValueError("Клиентский конфиг слишком большой")
    return config


def render_qr_data_url(config: str) -> str:
    try:
        image = qrcode.make(config, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
    except (ValueError, qrcode.exceptions.DataOverflowError):
        # Long AllowedIPs lists (hundreds of CIDRs) do not fit into a QR code;
        # the client can still copy or download the .conf file.
        return ""
    buffer = io.BytesIO()
    image.save(buffer)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


def parse_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [part.strip() for part in value.replace("\n", ",").split(",") if part.strip()]
    return []
