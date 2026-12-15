import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { formatBps, formatBytes, handshakeLabel, statusLabel } from "../format";
import { PeerCreateResult, PeerInfo, RouterInfo } from "../types";
import AddPeerModal from "./AddPeerModal";
import ConfigModal from "./ConfigModal";
import PeerDetail from "./PeerDetail";
import Sparkline from "./Sparkline";

export default function PeersView({
  router,
  refreshKey,
  onToast,
}: {
  router: RouterInfo;
  refreshKey: number;
  onToast: (message: string, kind?: "info" | "error") => void;
}) {
  const [peers, setPeers] = useState<PeerInfo[]>([]);
  const [sparklines, setSparklines] = useState<Record<string, [number, number][]>>({});
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [interfaceFilter, setInterfaceFilter] = useState("");
  const [addOpen, setAddOpen] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [configModal, setConfigModal] = useState<{ result: PeerCreateResult; title: string } | null>(null);

  const loadPeers = useCallback(async () => {
    try {
      const data = await api.get<PeerInfo[]>(`/api/routers/${router.id}/peers`);
      setPeers(data);
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Ошибка загрузки пиров");
    } finally {
      setLoading(false);
    }
  }, [router.id]);

  const loadSparklines = useCallback(async () => {
    try {
      const data = await api.get<Record<string, [number, number][]>>(
        `/api/routers/${router.id}/peers/sparklines?range=1h`
      );
      setSparklines(data);
    } catch {
      /* sparklines are cosmetic */
    }
  }, [router.id]);

  useEffect(() => {
    setPeers([]);
    setSparklines({});
    setSelectedId(null);
    setLoading(true);
    void loadPeers();
    void loadSparklines();
    const t1 = window.setInterval(() => void loadPeers(), 4000);
    const t2 = window.setInterval(() => void loadSparklines(), 15000);
    return () => {
      window.clearInterval(t1);
      window.clearInterval(t2);
    };
  }, [loadPeers, loadSparklines, refreshKey]);

  useEffect(() => {
    if (selectedId && !peers.some((p) => p.id === selectedId)) {
      setSelectedId(null);
    }
  }, [peers, selectedId]);

  const selectedPeer = useMemo(() => peers.find((p) => p.id === selectedId) || null, [peers, selectedId]);

  const interfaces = useMemo(() => {
    const set = new Set<string>();
    peers.forEach((p) => set.add(p.interface));
    (router.import_interfaces || []).forEach((i) => set.add(i));
    if (router.create_interface) set.add(router.create_interface);
    return Array.from(set).sort();
  }, [peers, router]);

  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return peers.filter((p) => {
      if (statusFilter && p.status !== statusFilter) return false;
      if (sourceFilter && p.source !== sourceFilter) return false;
      if (interfaceFilter && p.interface !== interfaceFilter) return false;
      if (needle) {
        const hay = `${p.name || ""} ${p.comment || ""} ${p.owner || ""} ${p.allowed_address || ""} ${p.public_key}`.toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
  }, [peers, search, statusFilter, sourceFilter, interfaceFilter]);

  const onlineCount = peers.filter((p) => p.online && p.status === "online").length;
  // RouterOS rx/tx are router-side counters:
  // router tx = sent to client (download ↓), router rx = received from client (upload ↑).
  const totalDown = peers.reduce((sum, p) => sum + p.tx_bps, 0);
  const totalUp = peers.reduce((sum, p) => sum + p.rx_bps, 0);
  const allDown = peers.reduce((sum, p) => sum + p.total_tx_bytes, 0);
  const allUp = peers.reduce((sum, p) => sum + p.total_rx_bytes, 0);
  const canCreate = Boolean(router.create_interface && router.pool_name && router.public_endpoint && router.enabled);
  const createHint = !router.enabled
    ? "Роутер отключён"
    : !router.create_interface
      ? "Не задан интерфейс создания в настройках роутера"
      : !router.pool_name
        ? "Не задан пул адресов в настройках роутера"
        : !router.public_endpoint
          ? "Не задан публичный endpoint в настройках роутера"
          : "";

  return (
    <div className="view">
      <div className="page-head">
        <div>
          <h2>Пиры</h2>
          <div className="muted">
            {router.name} · создание на <b>{router.create_interface || "—"}</b> · пул <b>{router.pool_name || "—"}</b>
          </div>
        </div>
        <div className="row gap align-center">
          <button
            className="btn primary"
            disabled={!canCreate}
            title={createHint || "Создать нового пира и получить конфиг"}
            onClick={() => setAddOpen(true)}
          >
            + Добавить пир
          </button>
        </div>
      </div>
      {!canCreate && <div className="alert warning">Создание пиров недоступно: {createHint}.</div>}

      <div className="stat-row">
        <div className="stat-tile">
          <div className="stat-label">Онлайн сейчас</div>
          <div className="stat-value">
            {onlineCount} <span className="stat-dim">/ {peers.length}</span>
          </div>
          <div className="muted small">активных handshake или трафик</div>
        </div>
        <div className="stat-tile">
          <div className="stat-label">Текущая скорость</div>
          <div className="stat-value small-value">
            ↓ {formatBps(totalDown)} <span className="stat-dim">↑ {formatBps(totalUp)}</span>
          </div>
          <div className="muted small">суммарно по всем пирам (глазами клиента)</div>
        </div>
        <div className="stat-tile">
          <div className="stat-label">Скачано всего</div>
          <div className="stat-value small-value">{formatBytes(allDown)}</div>
          <div className="muted small">клиентами из туннеля</div>
        </div>
        <div className="stat-tile">
          <div className="stat-label">Отправлено всего</div>
          <div className="stat-value small-value">{formatBytes(allUp)}</div>
          <div className="muted small">клиентами в туннель</div>
        </div>
      </div>

      <div className="toolbar">
        <div className="search-box">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.2-3.2" />
          </svg>
          <input
            className="search-input"
            placeholder="Поиск по имени, владельцу, адресу или ключу…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Поиск пиров"
          />
          {search && (
            <button
              type="button"
              className="search-clear"
              onClick={() => setSearch("")}
              aria-label="Очистить поиск"
              title="Очистить"
            >
              ✕
            </button>
          )}
        </div>
        <div className="filter-group">
          <span className={`select-wrap ${statusFilter ? "active" : ""}`}>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Фильтр по статусу"
            >
              <option value="">Все статусы</option>
              <option value="online">Онлайн</option>
              <option value="offline">Офлайн</option>
              <option value="disabled">Отключён</option>
              <option value="missing">Нет на роутере</option>
              <option value="conflict">Конфликт ключа</option>
            </select>
          </span>
          <span className={`select-wrap ${sourceFilter ? "active" : ""}`}>
            <select
              value={sourceFilter}
              onChange={(e) => setSourceFilter(e.target.value)}
              aria-label="Фильтр по источнику"
            >
              <option value="">Все источники</option>
              <option value="managed">Создан системой</option>
              <option value="imported">Импортирован</option>
            </select>
          </span>
          <span className={`select-wrap ${interfaceFilter ? "active" : ""}`}>
            <select
              value={interfaceFilter}
              onChange={(e) => setInterfaceFilter(e.target.value)}
              aria-label="Фильтр по интерфейсу"
            >
              <option value="">Все интерфейсы</option>
              {interfaces.map((i) => (
                <option key={i} value={i}>
                  {i}
                </option>
              ))}
            </select>
          </span>
        </div>
        <span className="results-count">
          Показано <b>{filtered.length}</b> из {peers.length}
        </span>
      </div>

      {loadError && <div className="alert error">{loadError}</div>}

      <div className="panel table-panel">
        <div className="table-scroll">
          <table className="peers-table">
            <thead>
              <tr>
                <th>Статус</th>
                <th>Пир</th>
                <th>Адрес</th>
                <th>Интерфейс</th>
                <th>Handshake</th>
                <th className="num">Скорость ↓ / ↑</th>
                <th className="num">Всего ↓ / ↑</th>
                <th>За час</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr>
                  <td colSpan={8} className="empty-cell">Загрузка…</td>
                </tr>
              )}
              {!loading && filtered.length === 0 && (
                <tr>
                  <td colSpan={8} className="empty-cell">
                    {peers.length === 0 ? (
                      <>
                        Пиров пока нет. Нажмите «Добавить пир» или «Синхронизировать» в шапке, чтобы импортировать
                        существующих.
                      </>
                    ) : (
                      "Ничего не найдено по выбранным фильтрам."
                    )}
                  </td>
                </tr>
              )}
              {filtered.map((peer) => (
                <tr key={peer.id} className="clickable" onClick={() => setSelectedId(peer.id)}>
                  <td>
                    <span className={`status-badge status-${peer.status}`}>
                      <i />
                      {statusLabel(peer.status)}
                    </span>
                  </td>
                  <td>
                    <div className="peer-name">{peer.name || peer.comment || peer.owner || "Без названия"}</div>
                    <div className="peer-sub">
                      {[peer.comment, peer.owner].filter(Boolean).map((part) => (
                        <span key={part as string}>{part}</span>
                      ))}
                      <span className={`badge ${peer.source === "managed" ? "accent" : "muted-badge"}`}>
                        {peer.source === "managed" ? "managed" : "imported"}
                      </span>
                    </div>
                  </td>
                  <td className="mono">{peer.allowed_address || "—"}</td>
                  <td className="small">{peer.interface}</td>
                  <td>
                    <div>{handshakeLabel(peer)}</div>
                    {peer.last_handshake_at && (
                      <div className="muted small">{new Date(peer.last_handshake_at).toLocaleTimeString("ru-RU")}</div>
                    )}
                  </td>
                  <td className="num mono">
                    <div className="rx">↓ {formatBps(peer.tx_bps)}</div>
                    <div className="tx">↑ {formatBps(peer.rx_bps)}</div>
                  </td>
                  <td className="num mono">
                    <div className="rx">{formatBytes(peer.total_tx_bytes)}</div>
                    <div className="tx">{formatBytes(peer.total_rx_bytes)}</div>
                  </td>
                  <td>
                    <Sparkline points={sparklines[peer.id] || []} color={peer.online ? "#38bdf8" : "#64748b"} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {addOpen && (
        <AddPeerModal
          router={router}
          onClose={() => setAddOpen(false)}
          onCreated={(result) => {
            setAddOpen(false);
            setConfigModal({ result, title: "Пир создан" });
            void loadPeers();
            onToast("Пир добавлен на роутер");
          }}
        />
      )}

      {selectedPeer && (
        <PeerDetail
          peer={selectedPeer}
          router={router}
          onClose={() => setSelectedId(null)}
          onRefresh={() => void loadPeers()}
          onShowConfig={(result, title) => setConfigModal({ result, title })}
          onToast={onToast}
        />
      )}

      {configModal && (
        <ConfigModal
          result={configModal.result}
          title={configModal.title}
          onClose={() => {
            setConfigModal(null);
            void loadPeers();
          }}
        />
      )}
    </div>
  );
}
