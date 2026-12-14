export function formatBytes(bytes: number | null | undefined, digits = 1): string {
  const n = Number(bytes || 0);
  if (Math.abs(n) < 1024) return `${n.toFixed(0)} Б`;
  const units = ["КБ", "МБ", "ГБ", "ТБ", "ПБ"];
  let value = n;
  let idx = -1;
  do {
    value /= 1024;
    idx += 1;
  } while (Math.abs(value) >= 1024 && idx < units.length - 1);
  return `${value.toFixed(digits)} ${units[idx]}`;
}

export function formatBps(bps: number | null | undefined): string {
  const n = Number(bps || 0);
  if (n < 1) return "0 Б/с";
  if (n < 1024) return `${n.toFixed(0)} Б/с`;
  return `${formatBytes(n)}/с`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s} с`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} мин ${s % 60} с`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} ч ${m % 60} мин`;
  const d = Math.floor(h / 24);
  return `${d} д ${h % 24} ч`;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function timeAgo(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  const diff = (Date.now() - d.getTime()) / 1000;
  if (diff < 5) return "только что";
  if (diff < 60) return `${Math.floor(diff)} с назад`;
  if (diff < 3600) return `${Math.floor(diff / 60)} мин назад`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} ч назад`;
  return `${Math.floor(diff / 86400)} д назад`;
}

export function statusLabel(status: string): string {
  switch (status) {
    case "online":
      return "Онлайн";
    case "offline":
      return "Офлайн";
    case "disabled":
      return "Отключён";
    case "missing":
      return "Нет на роутере";
    case "revoked":
      return "Отозван";
    case "conflict":
      return "Конфликт ключа";
    case "pending":
      return "Ожидает";
    default:
      return status;
  }
}

export function handshakeLabel(peer: { last_handshake_at: string | null; last_handshake_age_s: number | null }): string {
  if (peer.last_handshake_at) return timeAgo(peer.last_handshake_at);
  if (peer.last_handshake_age_s !== null && peer.last_handshake_age_s !== undefined) {
    return `${formatDuration(peer.last_handshake_age_s)} назад`;
  }
  return "никогда";
}

export function parseListInput(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
}
