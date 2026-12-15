import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { formatBps, formatBytes, formatDateTime, handshakeLabel, statusLabel, timeAgo } from "../format";
import { PeerCreateResult, PeerInfo, PeerStats, RouterInfo } from "../types";
import UPlotChart from "./UPlotChart";

const RANGE_LABELS: Record<string, string> = { "1h": "1 ч", "6h": "6 ч", "24h": "24 ч" };

export default function PeerDetail({
  peer,
  router,
  onClose,
  onRefresh,
  onShowConfig,
  onToast,
}: {
  peer: PeerInfo;
  router: RouterInfo;
  onClose: () => void;
  onRefresh: () => void;
  onShowConfig: (result: PeerCreateResult, title: string) => void;
  onToast: (message: string, kind?: "info" | "error") => void;
}) {
  const [stats, setStats] = useState<PeerStats | null>(null);
  const [range, setRange] = useState("1h");
  const [busy, setBusy] = useState<string | null>(null);
  const [statsError, setStatsError] = useState<string | null>(null);
  const activePeerRef = useRef(peer.id);
  activePeerRef.current = peer.id;

  const loadStats = useCallback(async () => {
    const requestedPeerId = peer.id;
    try {
      const data = await api.get<PeerStats>(`/api/peers/${peer.id}/stats?range=${range}`);
      if (activePeerRef.current !== requestedPeerId) return; // stale response
      setStats(data);
      setStatsError(null);
    } catch (err) {
      if (activePeerRef.current !== requestedPeerId) return;
      setStatsError(err instanceof Error ? err.message : "Ошибка загрузки статистики");
    }
  }, [peer.id, range]);

  useEffect(() => {
    setStats(null);
    void loadStats();
    const timer = window.setInterval(() => void loadStats(), 8000);
    return () => window.clearInterval(timer);
  }, [loadStats, peer.updated_at]);

  const trafficSeries = useMemo(() => {
    const pts = stats?.points ?? [];
    // Client perspective: download ↓ = router tx, upload ↑ = router rx.
    return [
      { label: "Скачано (↓)", color: "#38bdf8", points: pts.map((p) => [p.t, p.tx_bps] as [number, number]) },
      { label: "Отправлено (↑)", color: "#a78bfa", points: pts.map((p) => [p.t, p.rx_bps] as [number, number]) },
    ];
  }, [stats]);

  async function action<T = unknown>(path: string, confirmText?: string): Promise<T | null> {
    if (confirmText && !confirm(confirmText)) return null;
    setBusy(path);
    try {
      const res = await api.post<T>(`/api/peers/${peer.id}/${path}`);
      return res;
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Ошибка операции", "error");
      return null;
    } finally {
      setBusy(null);
    }
  }

  async function toggleDisabled() {
    const toDisable = peer.desired_state !== "disabled";
    const res = await action<{ peer: PeerInfo; warning: string | null }>(
      toDisable ? "disable" : "enable",
      toDisable
        ? `Отключить пир «${peer.comment || peer.allowed_address}»?`
        : `Включить пир «${peer.comment || peer.allowed_address}»?`
    );
    if (res) {
      if (res.warning) onToast(res.warning, "error");
      else onToast(toDisable ? "Пир отключён" : "Пир включён");
      onRefresh();
    }
  }

  async function revoke() {
    const res = await action<{ peer: PeerInfo; warning: string | null }>(
      "revoke",
      `Отозвать пир «${peer.comment || peer.allowed_address}»? Он будет удалён с роутера, адрес освободится.`
    );
    if (res) {
      if (res.warning) onToast(res.warning, "error");
      else onToast("Пир отозван и удалён с роутера");
      onRefresh();
    }
  }

  async function rotate() {
    const res = await action<PeerCreateResult>(
      "rotate",
      "Ротировать ключи пира? Старый конфиг перестанет работать, будет выдан новый."
    );
    if (res) {
      onShowConfig(res, "Новые ключи пира");
      onRefresh();
    }
  }

  async function clearStats() {
    if (!confirm("Очистить статистику пира? Графики за 24 часа и итоги «скачано/отправлено» будут удалены.")) return;
    setBusy("stats/clear");
    try {
      await api.post(`/api/peers/${peer.id}/stats/clear`, { reset_totals: true });
      onToast("Статистика пира очищена");
      await loadStats();
      onRefresh();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Ошибка очистки статистики", "error");
    } finally {
      setBusy(null);
    }
  }

  const points = stats?.points ?? [];
  const onlinePoints = points.slice(-360);

  return (
    <div className="drawer-overlay" onMouseDown={onClose}>
      <aside className="drawer" onMouseDown={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <div>
            <div className="eyebrow">{router.name} · {peer.interface}</div>
            <h2>{peer.name || peer.comment || peer.owner || `Пир ${peer.id.slice(0, 8)}`}</h2>
            <div className="row gap align-center" style={{ marginTop: 8 }}>
              <span className={`status-badge status-${peer.status}`}>
                <i />
                {statusLabel(peer.status)}
              </span>
              <span className={`badge ${peer.source === "managed" ? "accent" : "muted-badge"}`}>
                {peer.source === "managed" ? "создан системой" : "импортирован"}
              </span>
              {peer.owner && <span className="muted small">{peer.owner}</span>}
            </div>
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Закрыть">
            ✕
          </button>
        </div>

        {peer.status === "conflict" && (
          <div className="alert error">
            Конфликт: на роутере у пира с тем же тегом изменён публичный ключ (или тег дублируется). Автоматические
            изменения заблокированы до устранения расхождения.
          </div>
        )}
        {peer.source === "imported" && (
          <div className="alert info">
            Импортированный пир: роутер не хранит приватный ключ, поэтому исходный конфиг получить нельзя. Можно
            отключить пир, удалить его или ротировать ключи (старый конфиг перестанет работать, новый будет выдан).
          </div>
        )}
        {peer.desired_state !== peer.observed_state && peer.desired_state !== "revoked" && (
          <div className="alert warning">
            Желаемое состояние: {statusLabel(peer.desired_state === "active" ? "online" : peer.desired_state)}.
            Применится при следующей синхронизации с роутером.
          </div>
        )}

        <div className="stat-tiles">
          <div className="stat-tile">
            <div className="stat-label">Скачано всего ↓</div>
            <div className="stat-value">{formatBytes(peer.total_tx_bytes)}</div>
            <div className="muted small">сейчас {formatBps(peer.tx_bps)}</div>
          </div>
          <div className="stat-tile">
            <div className="stat-label">Отправлено всего ↑</div>
            <div className="stat-value">{formatBytes(peer.total_rx_bytes)}</div>
            <div className="muted small">сейчас {formatBps(peer.rx_bps)}</div>
          </div>
          <div className="stat-tile">
            <div className="stat-label">Последний handshake</div>
            <div className="stat-value small-value">{handshakeLabel(peer)}</div>
            <div className="muted small">{formatDateTime(peer.last_handshake_at)}</div>
          </div>
        </div>

        <div className="detail-actions row gap wrap">
          {peer.desired_state !== "revoked" && (
            <button className="btn" onClick={toggleDisabled} disabled={busy !== null}>
              {peer.desired_state === "disabled" ? "Включить" : "Отключить"}
            </button>
          )}
          <button className="btn" onClick={rotate} disabled={busy !== null || peer.desired_state === "revoked"}>
            Ротировать ключи
          </button>
          {peer.desired_state !== "revoked" && (
            <button className="btn danger" onClick={revoke} disabled={busy !== null}>
              Отозвать и удалить
            </button>
          )}
        </div>

        <div className="panel charts-panel">
          <div className="panel-head">
            <h3>Трафик</h3>
            <div className="segmented">
              {Object.entries(RANGE_LABELS).map(([key, label]) => (
                <button
                  key={key}
                  className={range === key ? "active" : ""}
                  onClick={() => setRange(key)}
                  type="button"
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          {statsError && <div className="alert error">{statsError}</div>}
          <UPlotChart series={trafficSeries} format={(v) => formatBps(v)} height={210} />
          <div className="online-strip-wrap">
            <div className="stat-label">Онлайн-активность</div>
            <div className="online-strip">
              {onlinePoints.length === 0 && <span className="muted small">нет точек</span>}
              {onlinePoints.map((p, i) => (
                <span
                  key={i}
                  className={p.online ? "strip-on" : "strip-off"}
                  title={`${new Date(p.t * 1000).toLocaleTimeString("ru-RU")} — ${p.online ? "онлайн" : "офлайн"}`}
                />
              ))}
            </div>
            <div className="muted small">История хранится 24 часа · шаг {stats?.granularity === "1m" ? "1 мин" : "опрос"}</div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <h3>Параметры</h3>
            <button className="btn ghost sm" onClick={clearStats} disabled={busy !== null}>
              Очистить статистику
            </button>
          </div>
          <dl className="kv">
            <dt>Имя пира</dt>
            <dd>{peer.name || "—"}</dd>
            <dt>Комментарий</dt>
            <dd>{peer.comment || "—"}</dd>
            {peer.owner && (
              <>
                <dt>Владелец</dt>
                <dd>{peer.owner}</dd>
              </>
            )}
            <dt>Адрес</dt>
            <dd>{peer.allowed_address || "—"}{peer.allowed_address_raw && peer.allowed_address_raw !== `${peer.allowed_address}/32` ? ` (${peer.allowed_address_raw})` : ""}</dd>
            <dt>Интерфейс</dt>
            <dd>{peer.interface}</dd>
            <dt>Публичный ключ</dt>
            <dd><code className="break">{peer.public_key}</code></dd>
            <dt>Создан</dt>
            <dd>{formatDateTime(peer.created_at)}</dd>
            <dt>Последний ответ</dt>
            <dd>{peer.last_seen_at ? timeAgo(peer.last_seen_at) : "—"}</dd>
            <dt>ID</dt>
            <dd><code>{peer.id}</code></dd>
          </dl>
        </div>
      </aside>
    </div>
  );
}
