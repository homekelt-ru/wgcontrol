import { FormEvent, useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../api";
import { parseListInput } from "../format";
import { RouterInfo, TestConnectionResult } from "../types";
import { WgInterface } from "../types";

interface Props {
  router: RouterInfo | null;
  onSaved: (router: RouterInfo) => void;
  onDeleted?: () => void;
  onCancel?: () => void;
}

export default function RouterForm({ router, onSaved, onDeleted, onCancel }: Props) {
  const [name, setName] = useState(router?.name ?? "");
  const [host, setHost] = useState(router?.host ?? "");
  const [apiPort, setApiPort] = useState(String(router?.api_port ?? 8728));
  const [useTls, setUseTls] = useState(router?.use_tls ?? false);
  const [tlsVerify, setTlsVerify] = useState(router?.tls_verify ?? true);
  const [username, setUsername] = useState(router?.username ?? "wgctl");
  const [password, setPassword] = useState("");
  const [enabled, setEnabled] = useState(router?.enabled ?? true);
  const [pollInterval, setPollInterval] = useState(String(router?.poll_interval_s ?? 20));

  const [importInterfaces, setImportInterfaces] = useState<string[]>(router?.import_interfaces ?? []);
  const [importManual, setImportManual] = useState((router?.import_interfaces ?? []).join(", "));
  const [createInterface, setCreateInterface] = useState(router?.create_interface ?? "");
  const [createManual, setCreateManual] = useState(router?.create_interface ?? "");
  const [poolName, setPoolName] = useState(router?.pool_name ?? "");

  const [peerDns, setPeerDns] = useState((router?.peer_dns ?? []).join(", "));
  const [publicEndpoint, setPublicEndpoint] = useState(router?.public_endpoint ?? "");
  const [allowedIps, setAllowedIps] = useState((router?.peer_allowed_ips ?? ["0.0.0.0/0", "::/0"]).join(", "));
  const [keepalive, setKeepalive] = useState(String(router?.peer_keepalive_s ?? 25));
  const [pskEnabled, setPskEnabled] = useState(router?.psk_enabled ?? false);
  const [onlineThreshold, setOnlineThreshold] = useState(String(router?.online_threshold_s ?? 180));

  const [live, setLive] = useState<TestConnectionResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  async function runTest(useStoredPassword = false) {
    setTesting(true);
    setError(null);
    setInfo(null);
    try {
      const body: Record<string, unknown> = {
        host: host.trim(),
        api_port: Number(apiPort) || 8728,
        use_tls: useTls,
        tls_verify: tlsVerify,
        username: username.trim(),
      };
      if (router && (useStoredPassword || !password)) body.router_id = router.id;
      if (password) body.password = password;
      const res = await api.post<TestConnectionResult>("/api/routers/test", body);
      if (res.ok) {
        setLive(res);
        setInfo(
          `Подключение успешно: RouterOS ${res.version || "?"}, ${res.identity || "?"} · интерфейсов: ${res.interfaces?.length ?? 0}, пулов: ${res.pools?.length ?? 0}`
        );
      } else {
        setError(res.error || "Не удалось подключиться");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка проверки подключения");
    } finally {
      setTesting(false);
    }
  }

  useEffect(() => {
    if (router) {
      void runTest(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router?.id]);

  const interfaceNames = useMemo(() => {
    const names = new Set<string>();
    (live?.interfaces ?? []).forEach((i) => names.add(i.name));
    importInterfaces.forEach((n) => names.add(n));
    if (createInterface) names.add(createInterface);
    return Array.from(names).sort();
  }, [live, importInterfaces, createInterface]);

  const liveIfaces: WgInterface[] = live?.interfaces ?? [];
  const hasLiveInterfaces = liveIfaces.length > 0;
  const poolNames = (live?.pools ?? []).map((p) => p.name);

  function toggleImport(name: string) {
    setImportInterfaces((prev) => (prev.includes(name) ? prev.filter((n) => n !== name) : [...prev, name]));
  }

  function selectCreate(name: string) {
    setCreateInterface(name);
    if (name && !publicEndpoint) {
      const iface = liveIfaces.find((i) => i.name === name);
      if (iface && host.trim()) setPublicEndpoint(`${host.trim()}:${iface.listen_port}`);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const imports = hasLiveInterfaces ? importInterfaces : parseListInput(importManual);
      const create = hasLiveInterfaces ? createInterface : createManual.trim();
      const payload: Record<string, unknown> = {
        name: name.trim(),
        host: host.trim(),
        api_port: Number(apiPort) || 8728,
        use_tls: useTls,
        tls_verify: tlsVerify,
        username: username.trim(),
        enabled,
        poll_interval_s: Number(pollInterval) || 20,
        import_interfaces: imports,
        create_interface: create || null,
        pool_name: poolName.trim() || null,
        peer_dns: parseListInput(peerDns),
        public_endpoint: publicEndpoint.trim() || null,
        peer_allowed_ips: parseListInput(allowedIps),
        peer_keepalive_s: Number(keepalive) || 0,
        psk_enabled: pskEnabled,
        online_threshold_s: Number(onlineThreshold) || 180,
      };
      if (password) payload.password = password;
      if (!router && !password) {
        setError("Укажите пароль API-пользователя");
        setSaving(false);
        return;
      }
      const saved = router
        ? await api.put<RouterInfo>(`/api/routers/${router.id}`, payload)
        : await api.post<RouterInfo>("/api/routers", payload);
      setPassword("");
      onSaved(saved);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка сохранения");
    } finally {
      setSaving(false);
    }
  }

  async function removeRouter() {
    if (!router) return;
    if (!confirm(`Удалить роутер «${router.name}» и все его пиры/статистику из системы? На самом роутере пиры не удаляются.`)) return;
    try {
      await api.del(`/api/routers/${router.id}`);
      onDeleted?.();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        if (!confirm(`${err.message}\n\nВсё равно удалить локальную запись роутера?`)) return;
        try {
          await api.del(`/api/routers/${router.id}?force=true`);
          onDeleted?.();
        } catch (forceErr) {
          setError(forceErr instanceof Error ? forceErr.message : "Ошибка удаления");
        }
        return;
      }
      setError(err instanceof Error ? err.message : "Ошибка удаления");
    }
  }

  return (
    <form className="router-form" onSubmit={submit}>
      <div className="panel">
        <div className="panel-head">
          <h3>Подключение к роутеру</h3>
          <span className="muted small">Бинарный API RouterOS v7 (8728 / 8729 TLS)</span>
        </div>
        <div className="form-grid">
          <label className="field">
            <span>Название</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="office" required />
          </label>
          <label className="field">
            <span>Хост / IP</span>
            <input
              value={host}
              onChange={(e) => {
                setHost(e.target.value);
                setLive(null);
              }}
              placeholder="203.0.113.10"
              required
            />
          </label>
          <label className="field narrow">
            <span>Порт API</span>
            <input
              value={apiPort}
              onChange={(e) => {
                setApiPort(e.target.value);
                setLive(null);
              }}
              type="number"
            />
          </label>
          <label className="field">
            <span>Пользователь API</span>
            <input
              value={username}
              onChange={(e) => {
                setUsername(e.target.value);
                setLive(null);
              }}
              required
            />
          </label>
          <label className="field">
            <span>
              Пароль {router && <em className="muted">(пусто — не менять; при смене подключения нужен заново)</em>}
            </span>
            <input
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                setLive(null);
              }}
              type="password"
              autoComplete="new-password"
              placeholder={router?.has_password ? "••••••••" : "пароль пользователя API"}
            />
          </label>
          <label className="field narrow">
            <span>Опрос, сек</span>
            <input value={pollInterval} onChange={(e) => setPollInterval(e.target.value)} type="number" min={5} />
          </label>
        </div>
        <div className="row wrap gap align-center">
          <label className="checkbox">
            <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
            <span>Роутер включён</span>
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={useTls}
              onChange={(e) => {
                setUseTls(e.target.checked);
                setLive(null);
              }}
            />
            <span>Использовать TLS (api-ssl)</span>
          </label>
          {useTls && (
            <label className="checkbox">
              <input
                type="checkbox"
                checked={tlsVerify}
                onChange={(e) => {
                  setTlsVerify(e.target.checked);
                  setLive(null);
                }}
              />
              <span>Проверять сертификат TLS (снимите для самоподписанного)</span>
            </label>
          )}
          <button type="button" className="btn" onClick={() => runTest(false)} disabled={testing}>
            {testing ? "Проверка…" : "Проверить подключение"}
          </button>
          {live?.ok && (
            <span className="pill ok">
              RouterOS {live.version} · {live.identity}
            </span>
          )}
        </div>
        {info && <div className="alert success">{info}</div>}
        {error && <div className="alert error">{error}</div>}
      </div>

      <div className="panel">
        <div className="panel-head">
          <h3>Интерфейсы и пул адресов</h3>
          <span className="muted small">Откуда импортируем и где создаём новых пиров</span>
        </div>
        {hasLiveInterfaces ? (
          <div className="iface-grid">
            <div>
              <div className="label-line">Интерфейсы импорта и мониторинга</div>
              <div className="iface-list">
                {liveIfaces.map((iface) => (
                  <label key={iface.name} className="iface-card">
                    <input
                      type="checkbox"
                      checked={importInterfaces.includes(iface.name)}
                      onChange={() => toggleImport(iface.name)}
                    />
                    <div>
                      <div className="iface-name">{iface.name}</div>
                      <div className="muted small">
                        MTU {iface.mtu} · порт {iface.listen_port}
                        {iface.disabled ? " · disabled" : ""}
                      </div>
                    </div>
                    {createInterface === iface.name && <span className="badge accent">создание</span>}
                  </label>
                ))}
              </div>
            </div>
            <div>
              <div className="label-line">Интерфейс для создания новых пиров</div>
              <select value={createInterface} onChange={(e) => selectCreate(e.target.value)}>
                <option value="">— только просмотр, не создавать —</option>
                {interfaceNames.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
              <div className="label-line" style={{ marginTop: 16 }}>
                Пул адресов (IP pool RouterOS)
              </div>
              <input
                value={poolName}
                onChange={(e) => setPoolName(e.target.value)}
                list="pool-names"
                placeholder="wg-pool"
              />
              <datalist id="pool-names">
                {poolNames.map((p) => (
                  <option key={p} value={p} />
                ))}
              </datalist>
              {live?.pools && live.pools.length > 0 && (
                <div className="muted small" style={{ marginTop: 6 }}>
                  {live.pools.map((p) => `${p.name}: ${p.ranges_raw} (${p.available ?? "?"} своб.)`).join(" · ")}
                </div>
              )}
            </div>
          </div>
        ) : (
          <div className="form-grid">
            <label className="field">
              <span>Интерфейсы импорта (через запятую)</span>
              <input
                value={importManual}
                onChange={(e) => setImportManual(e.target.value)}
                placeholder="wg-peers, wg-guests"
              />
            </label>
            <label className="field">
              <span>Интерфейс создания</span>
              <input value={createManual} onChange={(e) => setCreateManual(e.target.value)} placeholder="wg-peers" />
            </label>
            <label className="field">
              <span>Пул адресов</span>
              <input value={poolName} onChange={(e) => setPoolName(e.target.value)} placeholder="wg-pool" />
            </label>
            <div className="field hint-field">
              <span>Подсказка</span>
              <div className="muted small">
                Нажмите «Проверить подключение», чтобы выбрать интерфейсы и пул из живого списка роутера.
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-head">
          <h3>Клиентский конфиг</h3>
          <span className="muted small">Подставляется при создании пира, можно переопределить в форме</span>
        </div>
        <div className="form-grid">
          <label className="field">
            <span>DNS для пиров</span>
            <input value={peerDns} onChange={(e) => setPeerDns(e.target.value)} placeholder="10.20.0.1, 1.1.1.1" />
          </label>
          <label className="field">
            <span>Публичный Endpoint (host:port)</span>
            <input
              value={publicEndpoint}
              onChange={(e) => setPublicEndpoint(e.target.value)}
              placeholder="203.0.113.10:51820"
            />
          </label>
          <label className="field">
            <span>AllowedIPs</span>
            <input value={allowedIps} onChange={(e) => setAllowedIps(e.target.value)} placeholder="0.0.0.0/0, ::/0" />
          </label>
          <div className="form-grid two">
            <label className="field">
              <span>PersistentKeepalive, сек</span>
              <input value={keepalive} onChange={(e) => setKeepalive(e.target.value)} type="number" min={0} />
            </label>
            <label className="field">
              <span>Порог онлайна, сек</span>
              <input
                value={onlineThreshold}
                onChange={(e) => setOnlineThreshold(e.target.value)}
                type="number"
                min={30}
              />
            </label>
          </div>
        </div>
        <label className="checkbox">
          <input type="checkbox" checked={pskEnabled} onChange={(e) => setPskEnabled(e.target.checked)} />
          <span>Генерировать PresharedKey для новых пиров</span>
        </label>
      </div>

      {error && <div className="alert error">{error}</div>}

      <div className="row gap wrap">
        <button className="btn primary" disabled={saving}>
          {saving ? "Сохранение…" : router ? "Сохранить изменения" : "Добавить роутер"}
        </button>
        {onCancel && (
          <button type="button" className="btn" onClick={onCancel}>
            Отмена
          </button>
        )}
        {router && (
          <button type="button" className="btn danger right" onClick={removeRouter}>
            Удалить роутер из системы
          </button>
        )}
      </div>
    </form>
  );
}
