import { FormEvent, useState } from "react";
import { api } from "../api";

export default function Login({
  onLogin,
  theme,
  onToggleTheme,
}: {
  onLogin: (user: string) => void;
  theme: "dark" | "light";
  onToggleTheme: () => void;
}) {
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await api.post<{ user: string }>("/api/auth/login", { username, password });
      onLogin(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка входа");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="login-screen">
      <button className="btn ghost sm login-theme-toggle" onClick={onToggleTheme} type="button">
        {theme === "dark" ? "☀ Светлая тема" : "☾ Тёмная тема"}
      </button>
      <form className="login-card" onSubmit={submit}>
        <div className="brand-row">
          <div className="brand-logo">WG</div>
          <div>
            <div className="brand-title">WG Control</div>
            <div className="brand-sub">Управление WireGuard на MikroTik</div>
          </div>
        </div>
        <label className="field">
          <span>Пользователь</span>
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus autoComplete="username" />
        </label>
        <label className="field">
          <span>Пароль</span>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
          />
        </label>
        {error && <div className="alert error">{error}</div>}
        <button className="btn primary wide" disabled={loading}>
          {loading ? "Вход…" : "Войти"}
        </button>
      </form>
    </div>
  );
}
