import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { formatBps, formatBytes } from "../format";
import { OverviewData, RouterInfo } from "../types";
import UPlotChart from "./UPlotChart";

const RANGES: Record<string, string> = { "1h": "1 ч", "6h": "6 ч", "24h": "24 ч" };

export default function OverviewView({
  router,
  refreshKey,
  onToast,
}: {
  router: RouterInfo;
  refreshKey: number;
  onToast: (message: string, kind?: "info" | "error") => void;
}) {
  const [range, setRange] = useState("24h");
  const [data, setData] = useState<OverviewData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [clearing, setClearing] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await api.get<OverviewData>(`/api/routers/${router.id}/stats/overview?range=${range}`);
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка загрузки обзора");
    }
  }, [router.id, range]);

  useEffect(() => {
    void load();
    const t = window.setInterval(() => void load(), 10000);
    return () => window.clearInterval(t);
  }, [load, refreshKey]);

  const onlineSeries = useMemo(() => {
    const pts = data?.series ?? [];
    return [
      { label: "Онлайн-пиров", color: "#22c55e", points: pts.map((p) => [p.t, p.online] as [number, number]) },
    ];
  }, [data]);

  const trafficSeries = useMemo(() => {
    const pts = data?.series ?? [];
    // Client perspective: download ↓ = router tx, upload ↑ = router rx.
    return [
      { label: "Скачано (↓)", color: "#38bdf8", points: pts.map((p) => [p.t, p.tx_bps] as [number, number]) },
      { label: "Отправлено (↑)", color: "#a78bfa", points: pts.map((p) => [p.t, p.rx_bps] as [number, number]) },
    ];
  }, [data]);

  async function clearStats() {
    if (!confirm(`Очистить статистику всех пиров роутера «${router.name}»? Графики и итоги трафика будут удалены.`)) return;
    setClearing(true);
    try {
      await api.post(`/api/routers/${router.id}/stats/clear`, { reset_totals: true });
      onToast("Статистика роутера очищена");
      await load();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Ошибка очистки", "error");
    } finally {
      setClearing(false);
    }
  }

  return (
    <div className="view">
      <div className="page-head">
        <div>
          <h2>Обзор</h2>
          <div className="muted">Активность и трафик по роутеру {router.name} · история 24 часа</div>
        </div>
        <div className="row gap align-center">
          <div className="segmented">
            {Object.entries(RANGES).map(([key, label]) => (
              <button key={key} type="button" className={range === key ? "active" : ""} onClick={() => setRange(key)}>
                {label}
              </button>
            ))}
          </div>
          <button className="btn ghost" onClick={clearStats} disabled={clearing}>
            Очистить статистику
          </button>
        </div>
      </div>

      {error && <div className="alert error">{error}</div>}

      <div className="stat-row">
        <div className="stat-tile">
          <div className="stat-label">Онлайн сейчас</div>
          <div className="stat-value">
            {data?.online_now ?? 0} <span className="stat-dim">/ {data?.total_peers ?? 0}</span>
          </div>
        </div>
        <div className="stat-tile">
          <div className="stat-label">Скачано всего ↓</div>
          <div className="stat-value small-value">{formatBytes(data?.total_tx_bytes)}</div>
        </div>
        <div className="stat-tile">
          <div className="stat-label">Отправлено всего ↑</div>
          <div className="stat-value small-value">{formatBytes(data?.total_rx_bytes)}</div>
        </div>
      </div>

      <div className="grid-2">
        <div className="panel charts-panel">
          <div className="panel-head">
            <h3>Онлайн-пиры</h3>
            <span className="muted small">среднее за интервал</span>
          </div>
          <UPlotChart series={onlineSeries} format={(v) => String(Math.round(v))} height={210} />
        </div>
        <div className="panel charts-panel">
          <div className="panel-head">
            <h3>Суммарный трафик</h3>
            <span className="muted small">сумма скоростей пиров</span>
          </div>
          <UPlotChart series={trafficSeries} format={(v) => formatBps(v)} height={210} />
        </div>
      </div>

      <div className="panel">
        <div className="panel-head">
          <h3>Топ пиров по трафику</h3>
          <span className="muted small">за всё время</span>
        </div>
        <div className="table-scroll">
          <table className="peers-table compact">
            <thead>
              <tr>
                <th>Пир</th>
                <th>Адрес</th>
                <th className="num">Сейчас ↓ / ↑</th>
                <th className="num">Всего ↓ / ↑</th>
              </tr>
            </thead>
            <tbody>
              {(data?.top_peers ?? []).map((p) => (
                <tr key={p.id}>
                  <td>
                    <span className={`dot-inline ${p.online ? "on" : "off"}`} />
                    {p.name || p.comment || p.owner || p.id.slice(0, 8)}
                  </td>
                  <td className="mono">{p.allowed_address || "—"}</td>
                  <td className="num mono">↓ {formatBps(p.tx_bps)} · ↑ {formatBps(p.rx_bps)}</td>
                  <td className="num mono">↓ {formatBytes(p.total_tx_bytes)} · ↑ {formatBytes(p.total_rx_bytes)}</td>
                </tr>
              ))}
              {(data?.top_peers ?? []).length === 0 && (
                <tr>
                  <td colSpan={4} className="empty-cell">Пока нет данных о трафике</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
