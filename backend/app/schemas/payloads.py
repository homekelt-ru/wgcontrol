from __future__ import annotations

import ipaddress
import re

from pydantic import BaseModel, Field, field_validator

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]+$")
_ENDPOINT_RE = re.compile(
    r"^(?:\[[0-9a-fA-F:]+\]|[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?):(\d{1,5})$"
)


def _clean_text(value: str | None, field: str, *, max_len: int, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{field}: поле обязательно")
        return None
    text = str(value).strip()
    if required and not text:
        raise ValueError(f"{field}: поле обязательно")
    if len(text) > max_len:
        raise ValueError(f"{field}: не длиннее {max_len} символов")
    if _CONTROL_RE.search(text):
        raise ValueError(f"{field}: управляющие символы и переводы строк запрещены")
    return text


def _validate_interface_name(value: str | None) -> str | None:
    text = _clean_text(value, "Интерфейс", max_len=120)
    return text or None


def _validate_import_list(v: list[str]) -> list[str]:
    if len(v) > 32:
        raise ValueError("import_interfaces: слишком много интерфейсов")
    out: list[str] = []
    for item in v:
        name = _validate_interface_name(item)
        if name and name not in out:
            out.append(name)
    return out


def _validate_dns(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if len(value) > 8:
        raise ValueError("DNS: не более 8 адресов")
    out: list[str] = []
    for item in value:
        text = str(item).strip()
        if not text:
            continue
        try:
            addr = ipaddress.ip_address(text)
        except ValueError as exc:
            raise ValueError(f"DNS: некорректный IP-адрес '{text}'") from exc
        normalized = str(addr)
        if normalized not in out:
            out.append(normalized)
    return out


MAX_ALLOWED_IPS = 8192


def _validate_allowed_ips(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if len(value) > MAX_ALLOWED_IPS:
        raise ValueError(f"AllowedIPs: не более {MAX_ALLOWED_IPS} подсетей")
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = str(item).strip()
        if not text:
            continue
        try:
            net = ipaddress.ip_network(text, strict=False)
        except ValueError as exc:
            raise ValueError(f"AllowedIPs: некорректная подсеть '{text}'") from exc
        normalized = str(net)
        if normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return out


def _validate_endpoint(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) > 255:
        raise ValueError("Endpoint: слишком длинный")
    m = _ENDPOINT_RE.match(text)
    if not m:
        raise ValueError("Endpoint должен быть в формате host:port (IPv6 в скобках [::1]:port)")
    port = int(m.group(1))
    if not (1 <= port <= 65535):
        raise ValueError("Endpoint: порт должен быть в диапазоне 1–65535")
    return text


class LoginIn(BaseModel):
    username: str = Field(max_length=120)
    password: str = Field(max_length=256)


class TestConnectionIn(BaseModel):
    router_id: str | None = None
    host: str | None = None
    api_port: int = Field(default=8728, ge=1, le=65535)
    use_tls: bool = False
    tls_verify: bool = True
    username: str | None = None
    password: str | None = None

    @field_validator("host", "username")
    @classmethod
    def _clean_conn_fields(cls, v: str | None, info):
        if v is None:
            return None
        field = info.field_name or "field"
        text = _clean_text(v, field, max_len=255)
        if not text:
            return ""
        if _CONTROL_RE.search(text):
            raise ValueError("Недопустимые символы")
        return text

    @field_validator("host")
    @classmethod
    def _host_chars(cls, v: str | None):
        if v and not _HOST_RE.match(v):
            raise ValueError("Хост содержит недопустимые символы")
        return v


class RouterBaseIn(BaseModel):
    name: str = Field(max_length=120)
    host: str = Field(max_length=255)
    api_port: int = Field(default=8728, ge=1, le=65535)
    use_tls: bool = False
    tls_verify: bool = True
    username: str = Field(max_length=120)
    enabled: bool = True
    poll_interval_s: int = Field(default=20, ge=5, le=3600)
    import_interfaces: list[str] = Field(default_factory=list)
    create_interface: str | None = None
    pool_name: str | None = None
    peer_dns: list[str] = Field(default_factory=list)
    public_endpoint: str | None = None
    peer_allowed_ips: list[str] = Field(default_factory=lambda: ["0.0.0.0/0", "::/0"])
    peer_keepalive_s: int = Field(default=25, ge=0, le=3600)
    psk_enabled: bool = False
    online_threshold_s: int = Field(default=180, ge=30, le=3600)

    @field_validator("name", "username")
    @classmethod
    def _strip_required(cls, v: str, info) -> str:
        text = _clean_text(v, info.field_name or "field", max_len=120, required=True)
        assert text is not None
        return text

    @field_validator("host")
    @classmethod
    def _clean_host(cls, v: str) -> str:
        text = _clean_text(v, "host", max_len=255, required=True) or ""
        if not _HOST_RE.match(text):
            raise ValueError("host: допустимы буквы, цифры, точка, дефис, двоеточие и подчёркивание")
        return text

    @field_validator("create_interface")
    @classmethod
    def _clean_create(cls, v: str | None) -> str | None:
        return _validate_interface_name(v)

    @field_validator("pool_name")
    @classmethod
    def _clean_pool(cls, v: str | None) -> str | None:
        return _clean_text(v, "pool_name", max_len=120) or None

    @field_validator("public_endpoint")
    @classmethod
    def _clean_endpoint(cls, v: str | None) -> str | None:
        return _validate_endpoint(v)

    @field_validator("import_interfaces")
    @classmethod
    def _clean_imports(cls, v: list[str]) -> list[str]:
        return _validate_import_list(v)

    @field_validator("peer_dns")
    @classmethod
    def _clean_dns(cls, v: list[str]) -> list[str]:
        return _validate_dns(v) or []

    @field_validator("peer_allowed_ips")
    @classmethod
    def _clean_allowed(cls, v: list[str]) -> list[str]:
        return _validate_allowed_ips(v) if v else []


class RouterCreateIn(RouterBaseIn):
    password: str = Field(min_length=1, max_length=256)

    @field_validator("password")
    @classmethod
    def _password_nonempty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Пароль не может быть пустым")
        if _CONTROL_RE.search(v):
            raise ValueError("Пароль содержит управляющие символы")
        return v


class RouterUpdateIn(BaseModel):
    name: str | None = None
    host: str | None = None
    api_port: int | None = Field(default=None, ge=1, le=65535)
    use_tls: bool | None = None
    tls_verify: bool | None = None
    username: str | None = None
    password: str | None = Field(default=None, max_length=256)
    enabled: bool | None = None
    poll_interval_s: int | None = Field(default=None, ge=5, le=3600)
    import_interfaces: list[str] | None = None
    create_interface: str | None = None
    pool_name: str | None = None
    peer_dns: list[str] | None = None
    public_endpoint: str | None = None
    peer_allowed_ips: list[str] | None = None
    peer_keepalive_s: int | None = Field(default=None, ge=0, le=3600)
    psk_enabled: bool | None = None
    online_threshold_s: int | None = Field(default=None, ge=30, le=3600)

    @field_validator("name", "username")
    @classmethod
    def _clean_req_fields(cls, v: str | None, info):
        if v is None:
            return None
        text = _clean_text(v, info.field_name or "field", max_len=120, required=True)
        return text

    @field_validator("host")
    @classmethod
    def _clean_host_upd(cls, v: str | None):
        if v is None:
            return None
        text = _clean_text(v, "host", max_len=255, required=True) or ""
        if not _HOST_RE.match(text):
            raise ValueError("host: недопустимые символы")
        return text

    @field_validator("password")
    @classmethod
    def _clean_password_upd(cls, v: str | None):
        if v is None or v == "":
            return None
        if _CONTROL_RE.search(v):
            raise ValueError("Пароль содержит управляющие символы")
        return v

    @field_validator("import_interfaces")
    @classmethod
    def _clean_imports_upd(cls, v: list[str] | None):
        if v is None:
            return None
        return _validate_import_list(v)

    @field_validator("create_interface")
    @classmethod
    def _clean_create_upd(cls, v: str | None):
        return _validate_interface_name(v)

    @field_validator("pool_name")
    @classmethod
    def _clean_pool_upd(cls, v: str | None):
        return _clean_text(v, "pool_name", max_len=120) or None

    @field_validator("public_endpoint")
    @classmethod
    def _clean_endpoint_upd(cls, v: str | None):
        return _validate_endpoint(v)

    @field_validator("peer_dns")
    @classmethod
    def _clean_dns_upd(cls, v: list[str] | None):
        return _validate_dns(v)

    @field_validator("peer_allowed_ips")
    @classmethod
    def _clean_allowed_upd(cls, v: list[str] | None):
        return _validate_allowed_ips(v)


class PeerCreateIn(BaseModel):
    name: str | None = None
    comment: str | None = None
    owner: str | None = None
    psk: bool | None = None
    dns: list[str] | None = None
    allowed_ips: list[str] | None = None
    keepalive_s: int | None = Field(default=None, ge=0, le=3600)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str | None):
        return _clean_text(v, "Имя пира", max_len=120)

    @field_validator("comment")
    @classmethod
    def _clean_comment(cls, v: str | None):
        return _clean_text(v, "Комментарий", max_len=255)

    @field_validator("owner")
    @classmethod
    def _clean_owner(cls, v: str | None):
        return _clean_text(v, "Владелец", max_len=120)

    @field_validator("dns")
    @classmethod
    def _clean_list_dns(cls, v: list[str] | None):
        return _validate_dns(v)

    @field_validator("allowed_ips")
    @classmethod
    def _clean_list_ips(cls, v: list[str] | None):
        return _validate_allowed_ips(v)


class StatsClearIn(BaseModel):
    reset_totals: bool = True
