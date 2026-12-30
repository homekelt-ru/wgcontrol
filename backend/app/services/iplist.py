from __future__ import annotations

import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from app.core.config import get_settings

ALL_TRAFFIC_CIDRS = ["0.0.0.0/0", "::/0"]
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_SOURCE_ENTRIES = 20_000
MAX_CIDRS_PER_PRESET = 4096
ERROR_BACKOFF_S = 30.0


class IplistError(Exception):
    """Raised when a network list cannot be loaded from the external source."""


@dataclass(frozen=True)
class PresetDef:
    id: str
    title: str
    description: str
    group: str | None


PRESETS: tuple[PresetDef, ...] = (
    PresetDef("all", "Весь трафик", "Весь IPv4 и IPv6 трафик через VPN (0.0.0.0/0, ::/0)", None),
    PresetDef(
        "ai",
        "AI",
        "ИИ-сервисы: ChatGPT, Claude, Gemini, DeepSeek, Perplexity, Copilot и др.",
        "ai",
    ),
    PresetDef("youtube", "YouTube", "YouTube и Google Video", "youtube"),
    PresetDef(
        "messengers",
        "Мессенджеры",
        "Telegram, WhatsApp, Signal, Viber, Messenger и др.",
        "messengers",
    ),
    PresetDef("socials", "Соцсети", "Facebook, Instagram, LinkedIn и др.", "socials"),
    PresetDef("video", "Видео", "Онлайн-кинотеатры и видеосервисы", "video"),
    PresetDef("music", "Музыка", "Spotify, SoundCloud, Deezer, Tidal и др.", "music"),
    PresetDef("games", "Игры", "Игровые сервисы и сайты", "games"),
    PresetDef("discord", "Discord", "Discord", "discord"),
    PresetDef("anime", "Аниме", "Аниме-сайты и сервисы", "anime"),
    PresetDef("torrent", "Торренты", "Торрент-трекеры", "torrent"),
    PresetDef("tools", "Инструменты", "Онлайн-инструменты и сервисы", "tools"),
    PresetDef("education", "Образование", "Образовательные сайты и сервисы", "education"),
    PresetDef("news", "Новости", "Новостные сайты и медиа", "news"),
)

PRESETS_BY_ID = {preset.id: preset for preset in PRESETS}

_cache_lock = threading.Lock()
# preset id -> (expires_at_monotonic, cidrs). Expired entries are kept so a
# temporary outage of the source can still be served from stale data.
_cache: dict[str, tuple[float, list[str]]] = {}
_failures: dict[str, tuple[float, str]] = {}
_preset_locks: dict[str, threading.Lock] = {}


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _failures.clear()
        _preset_locks.clear()


def _preset_lock(preset_id: str) -> threading.Lock:
    with _cache_lock:
        lock = _preset_locks.get(preset_id)
        if lock is None:
            lock = threading.Lock()
            _preset_locks[preset_id] = lock
        return lock


def list_presets() -> list[dict]:
    return [
        {
            "id": preset.id,
            "title": preset.title,
            "description": preset.description,
            "group": preset.group,
            "all_traffic": preset.group is None,
        }
        for preset in PRESETS
    ]


def _source_url(group: str, data: str) -> str:
    base = get_settings().iplist_base_url.strip()
    if not base.startswith(("http://", "https://")):
        raise IplistError("Некорректный адрес источника списков (IPLIST_BASE_URL)")
    query = urllib.parse.urlencode({"format": "json", "data": data, "group": group})
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}{query}"


def _fetch_url_json(url: str, timeout: float) -> object:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "wgcontrol/0.1",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise IplistError(f"Источник списков вернул HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
        raise IplistError(f"Источник списков недоступен: {str(exc)[:200]}") from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise IplistError("Ответ источника списков слишком большой")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IplistError("Источник списков вернул некорректный JSON") from exc


def _extract_cidrs(payloads: list[object]) -> list[str]:
    v4: set[ipaddress.IPv4Network] = set()
    v6: set[ipaddress.IPv6Network] = set()
    entries = 0
    saw_list = False
    for payload in payloads:
        if not isinstance(payload, dict):
            raise IplistError("Источник списков вернул неожиданный формат данных")
        for values in payload.values():
            if not isinstance(values, list):
                continue
            saw_list = True
            for item in values:
                entries += 1
                if entries > MAX_SOURCE_ENTRIES:
                    raise IplistError("Список сетей от источника слишком большой")
                if not isinstance(item, str):
                    continue
                text = item.strip()
                if not text:
                    continue
                try:
                    network = ipaddress.ip_network(text, strict=False)
                except ValueError:
                    continue
                if network.prefixlen == 0:
                    raise IplistError("Источник списков вернул маршрут по умолчанию")
                if isinstance(network, ipaddress.IPv4Network):
                    v4.add(network)
                else:
                    v6.add(network)
    if not saw_list:
        raise IplistError("Источник списков вернул неожиданный формат данных")
    collapsed = list(ipaddress.collapse_addresses(v4)) + list(ipaddress.collapse_addresses(v6))
    if any(network.prefixlen == 0 for network in collapsed):
        raise IplistError("Источник списков вернул маршрут по умолчанию")
    if not collapsed:
        raise IplistError("Источник списков вернул пустой список сетей")
    if len(collapsed) > MAX_CIDRS_PER_PRESET:
        raise IplistError("Список сетей оказался слишком большим")
    return [str(network) for network in collapsed]


def _load_preset_cidrs(group: str) -> list[str]:
    settings = get_settings()
    # Peers are allocated IPv4 addresses only (and RouterOS allows an IPv4 /32
    # per peer), so thematic presets deliberately contain IPv4 CIDRs only.
    url = _source_url(group, "cidr4")
    payload = _fetch_url_json(url, settings.iplist_timeout_s)
    return _extract_cidrs([payload])


def _serialize_preset(preset: PresetDef, cidrs: list[str], *, stale: bool) -> dict:
    return {
        "id": preset.id,
        "title": preset.title,
        "description": preset.description,
        "all_traffic": preset.group is None,
        "cidrs": list(cidrs),
        "stale": stale,
        "source": "builtin" if preset.group is None else "iplist.opencck.org",
    }


def get_preset(preset_id: str) -> dict:
    preset = PRESETS_BY_ID.get(preset_id)
    if preset is None:
        raise KeyError(preset_id)
    if preset.group is None:
        return _serialize_preset(preset, ALL_TRAFFIC_CIDRS, stale=False)

    settings = get_settings()
    with _cache_lock:
        now = time.monotonic()
        cached = _cache.get(preset_id)
        if cached is not None and cached[0] > now:
            return _serialize_preset(preset, cached[1], stale=False)
        failed = _failures.get(preset_id)
        if failed is not None and failed[0] > now:
            if cached is not None:
                return _serialize_preset(preset, cached[1], stale=True)
            raise IplistError(failed[1])

    with _preset_lock(preset_id):
        now = time.monotonic()
        with _cache_lock:
            cached = _cache.get(preset_id)
            if cached is not None and cached[0] > now:
                return _serialize_preset(preset, cached[1], stale=False)
            failed = _failures.get(preset_id)
            if failed is not None and failed[0] > now:
                if cached is not None:
                    return _serialize_preset(preset, cached[1], stale=True)
                raise IplistError(failed[1])
        try:
            cidrs = _load_preset_cidrs(preset.group)
        except Exception as exc:
            if isinstance(exc, IplistError):
                message = str(exc)
            else:  # pragma: no cover - defensive
                message = f"Не удалось загрузить список сетей: {str(exc)[:200]}"
            with _cache_lock:
                cached = _cache.get(preset_id)
                _failures[preset_id] = (now + ERROR_BACKOFF_S, message)
            if cached is not None:
                return _serialize_preset(preset, cached[1], stale=True)
            raise IplistError(message) from exc
        ttl = max(60, int(settings.iplist_cache_ttl_s))
        with _cache_lock:
            _cache[preset_id] = (now + ttl, cidrs)
            _failures.pop(preset_id, None)
        return _serialize_preset(preset, cidrs, stale=False)
