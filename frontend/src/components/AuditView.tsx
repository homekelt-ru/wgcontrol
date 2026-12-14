import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { formatDateTime } from "../format";
import { AuditEntry, RouterInfo } from "../types";

const ACTION_LABELS: Record<string, string> = {
  "router.create": "Роутер добавлен",
  "router.update": "Настройки роутера изменены",
  "router.delete": "Роутер удалён",
  "peer.create": "Пир создан",
  "peer.create_failed": "Ошибка создания пира",
  "peer.rotate": "Ключи пира ротированы",
  "peer.disabled": "Пир отключён",
  "peer.active": "Пир включён",
  "peer.revoked": "Пир отозван",
  "peer.delete": "Пир удалён",
  "stats.clear_peer": "Очищена статистика пира",
  "stats.clear_router": "Очищена статистика роутера",
  "stats.clear_all": "Очищена статистика всех пиров",
};

export default function AuditView({ router, refreshKey }: { router: RouterInfo; refreshKey: number }) {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.get<AuditEntry[]>(`/api/audit?router_id=${router.id}&limit=200`);
      setEntries(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка загрузки журнала");
    }
  }, [router.id]);

  useEffect(() => {
    void load();
    const t = window.setInterval(() => void load(), 10000);
    return () => window.clearInterval(t);
  }, [load, refreshKey]);

  return (
    <div className="view">
      <div className="page-head">
        <div>
          <h2>Журнал действий</h2>
          <div className="muted">Аудит изменений по роутеру {router.name}</div>
        </div>
        <button className="btn" onClick={() => void load()}>
          Обновить
        </button>
      </div>
      {error && <div className="alert error">{error}</div>}
      <div className="panel table-panel">
        <div className="table-scroll">
          <table className="peers-table compact">
            <thead>
              <tr>
                <th>Время</th>
                <th>Пользователь</th>
                <th>Действие</th>
                <th>Детали</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((e) => (
                <tr key={e.id}>
                  <td className="nowrap small">{formatDateTime(e.ts)}</td>
                  <td>{e.actor}</td>
                  <td>
                    <div>{ACTION_LABELS[e.action] || e.action}</div>
                    <div className="muted small mono">{e.action}</div>
                  </td>
                  <td className="small">
                    <code className="details-json">{JSON.stringify(e.details)}</code>
                  </td>
                </tr>
              ))}
              {entries.length === 0 && (
                <tr>
                  <td colSpan={4} className="empty-cell">Журнал пока пуст</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
