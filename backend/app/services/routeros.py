"""Minimal RouterOS binary API client and parsers.

Implements the subset of the RouterOS API needed by the application: login and
sentence-based commands. Works with RouterOS v7.
"""

from __future__ import annotations

import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from typing import Any

MAX_WORD_BYTES = 4 * 1024 * 1024
MAX_SENTENCE_WORDS = 10_000
MAX_RECORDS = 50_000


class RouterOSError(Exception):
    """Raised for transport or RouterOS API errors."""


def _sanitize_message(text: str, limit: int = 300) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()
    return cleaned[:limit]


def _encode_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    if length < 0x4000:
        return (length | 0x8000).to_bytes(2, "big")
    if length < 0x200000:
        return (length | 0xC00000).to_bytes(3, "big")
    if length < 0x10000000:
        return (length | 0xE0000000).to_bytes(4, "big")
    return b"\xf0" + length.to_bytes(4, "big")


def _encode_word(word: str) -> bytes:
    data = word.encode("utf-8")
    return _encode_length(len(data)) + data


@dataclass
class RouterOSClient:
    host: str
    port: int
    username: str
    password: str
    use_tls: bool = False
    tls_verify: bool = True
    timeout: float = 10.0

    _sock: socket.socket | None = None
    last_done: dict[str, str] | None = None
    _deadline: float = field(default=0.0, repr=False)

    def connect(self) -> None:
        sock: socket.socket | None = None
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            if self.use_tls:
                if self.tls_verify:
                    ctx = ssl.create_default_context()
                else:
                    ctx = ssl.create_default_context()
                    # Explicitly opted out (e.g. self-signed RouterOS certificate).
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                sock = ctx.wrap_socket(sock, server_hostname=self.host)
            sock.settimeout(self.timeout)
            self._sock = sock
            self._login()
        except RouterOSError:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self._sock = None
            raise
        except (OSError, ssl.SSLError) as exc:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self._sock = None
            raise RouterOSError(_sanitize_message(f"Connection/TLS error: {exc}")) from exc
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self) -> "RouterOSClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # --- protocol internals -------------------------------------------------
    def _remaining_time(self) -> float:
        if not self._deadline:
            return self.timeout
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise RouterOSError("Timed out while waiting for RouterOS reply")
        return min(self.timeout, remaining)

    def _recv_exact(self, n: int) -> bytes:
        if self._sock is None:
            raise RouterOSError("Not connected")
        chunks: list[bytes] = []
        remaining = n
        while remaining > 0:
            try:
                self._sock.settimeout(self._remaining_time())
                chunk = self._sock.recv(remaining)
            except RouterOSError:
                self.close()
                raise
            except socket.timeout as exc:
                self.close()
                raise RouterOSError("Timed out while waiting for RouterOS reply") from exc
            except OSError as exc:
                self.close()
                raise RouterOSError(_sanitize_message(f"Connection error: {exc}")) from exc
            if not chunk:
                self.close()
                raise RouterOSError("Connection closed by router")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _read_word(self) -> bytes:
        first = self._recv_exact(1)[0]
        if first < 0x80:
            length = first
        elif (first & 0xC0) == 0x80:
            length = ((first & 0x3F) << 8) | self._recv_exact(1)[0]
        elif (first & 0xE0) == 0xC0:
            length = ((first & 0x1F) << 16) | int.from_bytes(self._recv_exact(2), "big")
        elif (first & 0xF0) == 0xE0:
            length = ((first & 0x0F) << 24) | int.from_bytes(self._recv_exact(3), "big")
        else:
            length = int.from_bytes(self._recv_exact(4), "big")
        if length == 0:
            return b""
        if length > MAX_WORD_BYTES:
            self.close()
            raise RouterOSError(f"RouterOS reply word too large ({length} bytes)")
        return self._recv_exact(length)

    def _read_sentence(self) -> list[str]:
        words: list[str] = []
        while True:
            word = self._read_word()
            if word == b"":
                return words
            if len(words) >= MAX_SENTENCE_WORDS:
                self.close()
                raise RouterOSError("Too many words in RouterOS reply")
            words.append(word.decode("utf-8", errors="replace"))

    def _send_sentence(self, words: list[str]) -> None:
        if self._sock is None:
            raise RouterOSError("Not connected")
        try:
            self._sock.settimeout(self.timeout)
            self._sock.sendall(b"".join(_encode_word(w) for w in words) + b"\x00")
        except OSError as exc:
            self.close()
            raise RouterOSError(_sanitize_message(f"Failed to send command: {exc}")) from exc

    def _login(self) -> None:
        self._deadline = time.monotonic() + self.timeout
        self._send_sentence(["/login", f"=name={self.username}", f"=password={self.password}"])
        while True:
            sentence = self._read_sentence()
            if not sentence:
                continue
            if sentence[0] == "!done":
                return
            if sentence[0] in ("!trap", "!fatal"):
                raise RouterOSError(f"Login failed: {_trap_message(sentence)}")

    # --- public API ---------------------------------------------------------
    def cmd(self, *words: str) -> list[dict[str, str]]:
        """Execute a command and return all !re records as dicts.

        The whole command is bounded by one deadline; protocol errors drain the
        trailing !done before raising so the connection stays in sync.
        """
        if self._sock is None:
            self.connect()
        self._deadline = time.monotonic() + self.timeout
        self._send_sentence(list(words))
        records: list[dict[str, str]] = []
        error_message: str | None = None
        while True:
            sentence = self._read_sentence()
            if not sentence:
                continue
            tag = sentence[0]
            if tag == "!re":
                if len(records) >= MAX_RECORDS:
                    self.close()
                    raise RouterOSError("Too many records in RouterOS reply")
                record: dict[str, str] = {}
                for word in sentence[1:]:
                    if word.startswith("="):
                        key, _, value = word[1:].partition("=")
                        record[key] = value
                    elif word.startswith(".") and "=" in word:
                        key, _, value = word.partition("=")
                        record[key] = value
                records.append(record)
            elif tag == "!done":
                done: dict[str, str] = {}
                for word in sentence[1:]:
                    if word.startswith("="):
                        key, _, value = word[1:].partition("=")
                        done[key] = value
                self.last_done = done
                self._deadline = 0.0
                if error_message is not None:
                    raise RouterOSError(f"RouterOS error: {error_message}")
                return records
            elif tag == "!empty":
                # RouterOS uses !empty for empty results before !done.
                continue
            elif tag == "!trap":
                # Remember the error and keep reading until the terminating !done.
                error_message = _trap_message(sentence)
            elif tag == "!fatal":
                message = _trap_message(sentence)
                self.close()
                raise RouterOSError(f"RouterOS fatal error: {message}")
            else:
                continue


def _trap_message(sentence: list[str]) -> str:
    parts: list[str] = []
    for word in sentence[1:]:
        if word.startswith("=message="):
            parts.append(word[len("=message=") :])
        elif word.startswith("=detail="):
            parts.append(word[len("=detail=") :])
    return _sanitize_message("; ".join(parts) or " ".join(sentence))


# --- value parsers ----------------------------------------------------------
_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|w|d|h|m|s)", re.IGNORECASE)
_SUFFIX_MULT = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kb": 1024,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "gib": 1024**3,
    "t": 1024**4,
    "tb": 1024**4,
    "tib": 1024**4,
}
_NUM_RE = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*$")


def parse_duration(value: Any) -> float | None:
    """Parse RouterOS durations like ``1m2s``, ``2d3h``, ``25s`` into seconds."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s or s.lower() in ("never", "none", "n/a"):
        return None
    if ":" in s:
        # RouterOS may return 1w2d03:04:05 style values.
        days = 0
        if "d" in s:
            head, _, s = s.partition("d")
            m = re.match(r"(?:(\d+)w)?(\d+)$", head)
            if not m:
                return None
            weeks = int(m.group(1) or 0)
            days = weeks * 7 + int(m.group(2) or 0)
        parts = s.split(":")
        if len(parts) != 3:
            return None
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            return None
        total = days * 86400 + nums[0] * 3600 + nums[1] * 60 + nums[2]
        return total
    matches = _DURATION_RE.findall(s)
    if not matches:
        try:
            return float(s)
        except ValueError:
            return None
    mult = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001}
    total = 0.0
    for num, unit in matches:
        total += float(num) * mult[unit.lower()]
    return total


def parse_number(value: Any) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    s = str(value).strip()
    if not s:
        return None
    m = _NUM_RE.match(s)
    if not m:
        return None
    number_text = m.group(1)
    suffix = m.group(2).lower()
    if suffix and suffix not in _SUFFIX_MULT:
        # Unknown suffix, try plain number part only.
        suffix = ""
    if not suffix:
        # Preserve precision for large byte counters.
        try:
            if "." not in number_text:
                return int(number_text)
            value = float(number_text)
            return int(value) if value.is_integer() else value
        except ValueError:
            return None
    result = float(number_text) * _SUFFIX_MULT[suffix]
    if result.is_integer():
        return int(result)
    return result


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("true", "yes", "1", "on")


def parse_routeros_addresses(raw: str | None) -> tuple[list[str], str | None, str | None]:
    """Parse an allowed-address field.

    Returns (all_host_addresses, raw, primary_ipv4_host_or_None).
    """
    if not raw:
        return [], raw, None
    import ipaddress

    items = [p.strip() for p in str(raw).split(",") if p.strip()]
    hosts: list[str] = []
    primary_v4: str | None = None
    for item in items:
        try:
            iface = ipaddress.ip_interface(item)
        except ValueError:
            continue
        ip = iface.ip
        if isinstance(ip, ipaddress.IPv4Address):
            if primary_v4 is None:
                primary_v4 = str(ip)
            # Reserve only host addresses (/32) or single IPs, not whole subnets.
            if iface.network.prefixlen >= 32:
                hosts.append(str(ip))
            else:
                # e.g. /24 allowed-address on a peer should not reserve every address;
                # still expose its first host as informational.
                pass
        elif isinstance(ip, ipaddress.IPv6Address):
            if iface.network.prefixlen >= 128:
                hosts.append(str(ip))
    return hosts, raw, primary_v4


# --- high level operations --------------------------------------------------
def _truthy(record: dict[str, str], key: str) -> bool:
    return parse_bool(record.get(key))


def get_resource(client: RouterOSClient) -> dict[str, Any]:
    resources = client.cmd("/system/resource/print")
    identity = client.cmd("/system/identity/print")
    res = resources[0] if resources else {}
    ident = identity[0] if identity else {}
    return {
        "version": res.get("version", "unknown"),
        "board": res.get("board-name", ""),
        "platform": res.get("platform", ""),
        "architecture": res.get("architecture-name", ""),
        "identity": ident.get("name", ""),
        "uptime": res.get("uptime", ""),
    }


def list_wireguard_interfaces(client: RouterOSClient) -> list[dict[str, Any]]:
    records = client.cmd(
        "/interface/wireguard/print",
        "=.proplist=.id,name,mtu,listen-port,public-key,running,disabled",
    )
    result: list[dict[str, Any]] = []
    for rec in records:
        name = rec.get("name", "").strip()
        listen_port = parse_number(rec.get("listen-port"))
        mtu = parse_number(rec.get("mtu"))
        result.append(
            {
                "id": rec.get(".id"),
                "name": name,
                "mtu": int(mtu) if mtu is not None else 1420,
                "listen_port": int(listen_port) if listen_port is not None else 51820,
                "public_key": rec.get("public-key", ""),
                "running": _truthy(rec, "running"),
                "disabled": _truthy(rec, "disabled"),
            }
        )
    return result


def parse_pool_ranges(raw: str | None) -> list[list[str]]:
    import ipaddress

    if not raw:
        return []
    result: list[list[str]] = []
    for part in str(raw).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, _, end = part.partition("-")
            try:
                s = ipaddress.IPv4Address(start.strip())
                e = ipaddress.IPv4Address(end.strip())
            except ValueError:
                continue
            if int(e) >= int(s):
                result.append([str(s), str(e)])
        else:
            try:
                s = ipaddress.IPv4Address(part)
            except ValueError:
                continue
            result.append([str(s), str(s)])
    return result


def list_pools(client: RouterOSClient) -> list[dict[str, Any]]:
    records = client.cmd("/ip/pool/print", "=.proplist=.id,name,ranges,total,used,available")
    pools: list[dict[str, Any]] = []
    for rec in records:
        raw_name = (rec.get("name") or "").strip()
        pools.append(
            {
                "id": rec.get(".id"),
                "name": raw_name,
                "ranges_raw": (rec.get("ranges") or "").strip(),
                "ranges": parse_pool_ranges(rec.get("ranges")),
                "total": parse_number(rec.get("total")),
                "used": parse_number(rec.get("used")),
                "available": parse_number(rec.get("available")),
            }
        )
    return pools


def list_addresses(client: RouterOSClient) -> list[dict[str, Any]]:
    records = client.cmd("/ip/address/print", "=.proplist=.id,address,network,interface,disabled")
    out: list[dict[str, Any]] = []
    for rec in records:
        out.append(
            {
                "address": rec.get("address", ""),
                "network": rec.get("network", ""),
                "interface": (rec.get("interface") or "").strip(),
                "disabled": _truthy(rec, "disabled"),
            }
        )
    return out


PEER_PROPLIST = (
    ".id,interface,name,public-key,allowed-address,comment,disabled,last-handshake,rx,tx,"
    "current-endpoint-address,current-endpoint-port,persistent-keepalive,"
    "endpoint-address,endpoint-port"
)


def list_peer_records(client: RouterOSClient) -> list[dict[str, str]]:
    return client.cmd(
        "/interface/wireguard/peers/print",
        f"=.proplist={PEER_PROPLIST}",
    )


def add_peer(
    client: RouterOSClient,
    *,
    interface: str,
    public_key: str,
    allowed_address: str,
    name: str | None = None,
    comment: str | None = None,
    keepalive_s: int | None = None,
    preshared_key: str | None = None,
    disabled: bool = False,
) -> None:
    words = [
        "/interface/wireguard/peers/add",
        f"=interface={interface}",
        f"=public-key={public_key}",
        f"=allowed-address={allowed_address}",
    ]
    if name:
        words.append(f"=name={name}")
    if comment:
        words.append(f"=comment={comment}")
    if keepalive_s and keepalive_s > 0:
        words.append(f"=persistent-keepalive={keepalive_s}s")
    if preshared_key:
        words.append(f"=preshared-key={preshared_key}")
    if disabled:
        words.append("=disabled=yes")
    client.cmd(*words)


def set_peer(client: RouterOSClient, ros_id: str, **fields: Any) -> None:
    words = ["/interface/wireguard/peers/set", f"=.id={ros_id}"]
    for key, value in fields.items():
        if value is None:
            continue
        api_key = key.replace("_", "-")
        if isinstance(value, bool):
            words.append(f"={api_key}={'yes' if value else 'no'}")
        else:
            words.append(f"={api_key}={value}")
    if len(words) > 2:
        client.cmd(*words)


def remove_peer(client: RouterOSClient, ros_id: str) -> None:
    client.cmd("/interface/wireguard/peers/remove", f"=.id={ros_id}")


def build_client(router) -> RouterOSClient:
    from app.core.config import get_settings
    from app.core.crypto import decrypt_secret

    password = decrypt_secret(router.password_enc) or ""
    return RouterOSClient(
        host=router.host,
        port=router.api_port,
        username=router.username,
        password=password,
        use_tls=bool(router.use_tls),
        tls_verify=bool(getattr(router, "tls_verify", True)),
        timeout=float(get_settings().router_api_timeout_s),
    )
