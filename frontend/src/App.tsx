import { useCallback, useEffect, useState } from "react";
import { api, setUnauthorizedHandler } from "./api";
import AuditView from "./components/AuditView";
import KeyToolsView from "./components/KeyToolsView";
import Login from "./components/Login";
import OverviewView from "./components/OverviewView";
import PeersView from "./components/PeersView";
import RouterForm from "./components/RouterForm";
import { RouterInfo } from "./types";
import { timeAgo } from "./format";

type Theme = "dark" | "light";
type Tab = "peers" | "overview" | "audit" | "settings" | "keys";

function initialTheme(): Theme {
  try {
    return localStorage.getItem("wgctl.theme") === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

interface Toast {
  id: number;
  message: string;
  kind: "info" | "error";
}

export default function App() {
  const [user, setUser] = useState<string | null | undefined>(undefined);
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const toggleTheme = useCallback(() => setTheme((t) => (t === "dark" ? "light" : "dark")), []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("wgctl.theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    api
      .get<{ user: string }>("/api/auth/me")
      .then((d) => setUser(d.user))
      .catch(() => setUser(null));
    return () => setUnauthorizedHandler(null);
  }, []);

  if (user === undefined) {
    return <div className="center-screen">Загрузка…</div>;
  }
  if (!user) {
    return <Login onLogin={setUser} theme={theme} onToggleTheme={toggleTheme} />;
  }
  return (
    <Shell
      user={user}
      theme={theme}
      onToggleTheme={toggleTheme}
      onLogout={async () => {
        try {
          await api.post("/api/auth/logout");
        } catch {
          /* ignore */
        }
        setUser(null);
      }}
    />
  );
}

function Shell({
  user,
  theme,
  onToggleTheme,
  onLogout,
}: {
  user: string;
  theme: Theme;
  onToggleTheme: () => void;
  onLogout: () => void;
}) {
  const [routers, setRouters] = useState<RouterInfo[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [selectedId, setSelectedId] = useState<string>(() => localStorage.getItem("wgctl.router") || "");
  const [tab, setTab] = useState<Tab>("peers");
  const [adding, setAdding] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const toast = useCallback((message: string, kind: "info" | "error" = "info") => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, message, kind }]);
    window.setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 4500);
  }, []);

  const loadRouters = useCallback(async () => {
    try {
      const data = await api.get<RouterInfo[]>("/api/routers");
      setRouters(data);
      setLoaded(true);
      setSelectedId((current) => {
        if (current && data.some((r) => r.id === current)) return current;
        const next = data[0]?.id || "";
        if (next) localStorage.setItem("wgctl.router", next);
        return next;
      });
    } catch (err) {
      setLoaded(true);
      toast(err instanceof Error ? err.message : "Ошибка загрузки роутеров", "error");
    }
  }, [toast]);

  useEffect(() => {
    void loadRouters();
    const t = window.setInterval(() => void loadRouters(), 8000);
    return () => window.clearInterval(t);
  }, [loadRouters]);

  const selected = routers.find((r) => r.id === selectedId) || null;

  function selectRouter(id: string) {
    setSelectedId(id);
    localStorage.setItem("wgctl.router", id);
    setAdding(false);
    setTab("peers");
  }

  async function syncNow() {
    if (!selected) return;
    setSyncing(true);
    try {
      const res = await api.post<{ ok: boolean; summary: { imported: number; recreated: number; removed: number; updated: number; errors: string[] }; router: RouterInfo }>(
        `/api/routers/${selected.id}/sync`
      );
      const s = res.summary;
      const parts: string[] = [];
      if (s.imported) parts.push(`импортировано: ${s.imported}`);
      if (s.recreated) parts.push(`пересоздано: ${s.recreated}`);
      if (s.updated) parts.push(`обновлено: ${s.updated}`);
      if (s.removed) parts.push(`удалено: ${s.removed}`);
      toast(
        `Синхронизация завершена${parts.length ? " · " + parts.join(" · ") : ""}${s.errors.length ? " · ошибки: " + s.errors.join("; ") : ""}`,
        s.errors.length ? "error" : "info"
      );
      await loadRouters();
      setRefreshKey((k) => k + 1);
    } catch (err) {
      toast(err instanceof Error ? err.message : "Ошибка синхронизации", "error");
      await loadRouters();
    } finally {
      setSyncing(false);
    }
  }

  const statusClass = selected?.status === "ok" ? "ok" : selected?.status === "error" ? "error" : "unknown";
  const statusText =
    selected?.status === "ok" ? "подключение OK" : selected?.status === "error" ? "ошибка" : "не проверен";

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand-row">
            <div className="brand-logo small">WG</div>
            <div className="brand-title">WG Control</div>
          </div>
          <div className="router-switcher">
            <span className="muted small">Роутер</span>
            <select
              value={selectedId}
              onChange={(e) => selectRouter(e.target.value)}
              disabled={routers.length === 0}
              aria-label="Выбор роутера"
            >
              {routers.length === 0 && <option value="">нет роутеров</option>}
              {routers.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} {r.status === "error" ? "⚠" : ""}
                </option>
              ))}
            </select>
            <button className="btn ghost sm" onClick={() => setAdding(true)} title="Добавить роутер">
              + Роутер
            </button>
          </div>
          {selected && (
            <div className="router-status">
              <span className={`pill ${statusClass}`}>
                <i />
                {statusText}
              </span>
              <span className="muted small hide-sm" title={selected.last_error || ""}>
                {selected.identity || selected.host}
                {selected.last_sync_at ? ` · синхр. ${timeAgo(selected.last_sync_at)}` : ""}
              </span>
              <button className="btn sm" onClick={syncNow} disabled={syncing}>
                {syncing ? "Синхронизация…" : "Синхронизировать"}
              </button>
            </div>
          )}
          <div className="topbar-right">
            <button
              className="btn ghost sm theme-toggle"
              onClick={onToggleTheme}
              title={theme === "dark" ? "Переключить на светлую тему" : "Переключить на тёмную тему"}
            >
              {theme === "dark" ? "☀ Светлая" : "☾ Тёмная"}
            </button>
            <span className="muted small hide-sm">{user}</span>
            <button className="btn ghost sm" onClick={onLogout}>
              Выйти
            </button>
          </div>
        </div>
        {!adding && (
          <nav className="tabs">
            {selected &&
              (
                [
                  ["peers", "Пиры"],
                  ["overview", "Обзор"],
                  ["audit", "Журнал"],
                  ["settings", "Настройки"],
                ] as [Tab, string][]
              ).map(([key, label]) => (
                <button key={key} className={tab === key ? "tab active" : "tab"} onClick={() => setTab(key)}>
                  {label}
                </button>
              ))}
            <button className={tab === "keys" ? "tab active" : "tab"} onClick={() => setTab("keys")}>
              Ключи
            </button>
          </nav>
        )}
      </header>

      <main className="content">
        {selected?.status === "error" && selected.last_error && (
          <div className="alert error">
            <b>Роутер {selected.name}:</b> {selected.last_error}
          </div>
        )}
        {adding ? (
          <div className="view">
            <div className="page-head">
              <div>
                <h2>Новый роутер</h2>
                <div className="muted">Подключение по API RouterOS и выбор интерфейсов WireGuard</div>
              </div>
            </div>
            <RouterForm
              router={null}
              onSaved={(saved) => {
                setAdding(false);
                localStorage.setItem("wgctl.router", saved.id);
                setSelectedId(saved.id);
                setTab("peers");
                toast("Роутер добавлен");
                void loadRouters();
                setRefreshKey((k) => k + 1);
              }}
              onCancel={() => setAdding(false)}
            />
          </div>
        ) : tab === "keys" ? (
          <KeyToolsView onToast={toast} />
        ) : !loaded ? (
          <div className="center-screen">Загрузка…</div>
        ) : !selected ? (
          <div className="empty-hero">
            <div className="brand-logo large">WG</div>
            <h2>Подключите первый роутер MikroTik</h2>
            <p className="muted">
              Укажите адрес API и учётные данные, выберите интерфейсы для импорта и создания WireGuard-пиров. После
              этого система импортирует существующих пиров и начнёт показывать онлайн-статус.
            </p>
            <div className="row gap wrap" style={{ justifyContent: "center" }}>
              <button className="btn primary" onClick={() => setAdding(true)}>
                + Добавить роутер
              </button>
              <button className="btn" onClick={() => setTab("keys")}>
                Генератор ключей
              </button>
            </div>
          </div>
        ) : tab === "peers" ? (
          <PeersView key={selected.id} router={selected} refreshKey={refreshKey} onToast={toast} />
        ) : tab === "overview" ? (
          <OverviewView key={selected.id} router={selected} refreshKey={refreshKey} onToast={toast} />
        ) : tab === "audit" ? (
          <AuditView key={selected.id} router={selected} refreshKey={refreshKey} />
        ) : (
          <div className="view">
            <div className="page-head">
              <div>
                <h2>Настройки роутера</h2>
                <div className="muted">{selected.name} · {selected.host}:{selected.api_port}</div>
              </div>
            </div>
            <RouterForm
              key={selected.id}
              router={selected}
              onSaved={(saved) => {
                toast("Настройки сохранены");
                void loadRouters();
                setRefreshKey((k) => k + 1);
                void saved;
              }}
              onDeleted={() => {
                toast("Роутер удалён из системы");
                localStorage.removeItem("wgctl.router");
                setSelectedId("");
                void loadRouters();
              }}
            />
          </div>
        )}
      </main>

      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`}>
            {t.message}
          </div>
        ))}
      </div>
    </div>
  );
}
