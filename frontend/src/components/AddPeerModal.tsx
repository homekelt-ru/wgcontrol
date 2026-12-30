import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { parseListInput } from "../format";
import { AllowedIpsPreset, AllowedIpsPresetData, PeerCreateResult, RouterInfo } from "../types";

const ALL_TRAFFIC_CIDRS = ["0.0.0.0/0", "::/0"];

function dedupeList(values: string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const value of values) {
    const item = value.trim();
    if (item && !seen.has(item)) {
      seen.add(item);
      out.push(item);
    }
  }
  return out;
}

function hasDefaultRoute(values: string[]): boolean {
  return values.some((cidr) => ALL_TRAFFIC_CIDRS.includes(cidr));
}

export default function AddPeerModal({
  router,
  onClose,
  onCreated,
}: {
  router: RouterInfo;
  onClose: () => void;
  onCreated: (result: PeerCreateResult) => void;
}) {
  const [name, setName] = useState("");
  const [comment, setComment] = useState("");
  const [owner, setOwner] = useState("");
  const [psk, setPsk] = useState(router.psk_enabled);
  const [dns, setDns] = useState(router.peer_dns.join(", "));
  const [allowedIps, setAllowedIps] = useState(router.peer_allowed_ips.join(", "));
  const [keepalive, setKeepalive] = useState(String(router.peer_keepalive_s));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [presets, setPresets] = useState<AllowedIpsPreset[]>([]);
  const [presetsError, setPresetsError] = useState<string | null>(null);
  const [presetError, setPresetError] = useState<string | null>(null);
  const [selectedPresets, setSelectedPresets] = useState<string[]>([]);
  const [allTraffic, setAllTraffic] = useState(() => hasDefaultRoute(parseListInput(router.peer_allowed_ips.join(", "))));
  const [manualIps, setManualIps] = useState<string[]>(() =>
    dedupeList(parseListInput(router.peer_allowed_ips.join(", "))),
  );
  const [presetCidrs, setPresetCidrs] = useState<Record<string, string[]>>({});
  const [stalePresets, setStalePresets] = useState<string[]>([]);
  const [loadingPresets, setLoadingPresets] = useState<string[]>([]);
  const lastSelective = useRef<{ ips: string; selected: string[] } | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .get<{ presets: AllowedIpsPreset[] }>("/api/allowed-ips/presets")
      .then((data) => {
        if (!cancelled) setPresets(data.presets);
      })
      .catch((err) => {
        if (!cancelled) setPresetsError(err instanceof Error ? err.message : "Ошибка загрузки пресетов");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const allowedCount = useMemo(() => parseListInput(allowedIps).length, [allowedIps]);

  async function ensurePresetCidrs(presetId: string): Promise<string[]> {
    if (presetId === "all") return ALL_TRAFFIC_CIDRS;
    const cached = presetCidrs[presetId];
    if (cached) return cached;
    setLoadingPresets((prev) => (prev.includes(presetId) ? prev : [...prev, presetId]));
    try {
      const data = await api.get<AllowedIpsPresetData>(`/api/allowed-ips/presets/${presetId}`);
      setPresetCidrs((prev) => ({ ...prev, [presetId]: data.cidrs }));
      setStalePresets((prev) =>
        data.stale ? (prev.includes(presetId) ? prev : [...prev, presetId]) : prev.filter((id) => id !== presetId),
      );
      return data.cidrs;
    } finally {
      setLoadingPresets((prev) => prev.filter((id) => id !== presetId));
    }
  }

  function handleAllowedIpsChange(nextValue: string) {
    const prevList = parseListInput(allowedIps);
    const nextList = parseListInput(nextValue);
    const hasDefault = hasDefaultRoute(nextList);
    setAllowedIps(nextValue);
    setAllTraffic(hasDefault);
    if (hasDefault) {
      setSelectedPresets([]);
      setManualIps(dedupeList(nextList));
      return;
    }
    const prevSet = new Set(prevList);
    const nextSet = new Set(nextList);
    setManualIps((prev) => {
      const updated = new Set(prev.filter((item) => !prevSet.has(item) || nextSet.has(item)));
      for (const item of nextList) {
        if (!prevSet.has(item)) updated.add(item);
      }
      return Array.from(updated);
    });
    setSelectedPresets((prev) =>
      prev.filter((id) => {
        const cidrs = presetCidrs[id];
        return !cidrs || cidrs.every((cidr) => nextSet.has(cidr));
      }),
    );
  }

  function toggleAllTraffic(checked: boolean) {
    setPresetError(null);
    if (checked) {
      const current = parseListInput(allowedIps);
      if (!hasDefaultRoute(current)) {
        lastSelective.current = { ips: allowedIps, selected: [...selectedPresets] };
      }
      setAllTraffic(true);
      setSelectedPresets([]);
      setAllowedIps(ALL_TRAFFIC_CIDRS.join(", "));
      return;
    }
    setAllTraffic(false);
    const restore = lastSelective.current;
    if (restore) {
      setAllowedIps(restore.ips);
      setSelectedPresets(restore.selected);
      lastSelective.current = null;
    } else {
      const remaining = parseListInput(allowedIps).filter((cidr) => !ALL_TRAFFIC_CIDRS.includes(cidr));
      setAllowedIps(dedupeList(remaining).join(", "));
      setManualIps((prev) => prev.filter((cidr) => !ALL_TRAFFIC_CIDRS.includes(cidr)));
    }
  }

  async function togglePreset(presetId: string, checked: boolean) {
    setPresetError(null);
    if (presetId === "all") {
      toggleAllTraffic(checked);
      return;
    }
    if (!checked) {
      const cidrs = presetCidrs[presetId] ?? [];
      const nextSelected = selectedPresets.filter((id) => id !== presetId);
      const keep = new Set<string>(manualIps);
      for (const other of nextSelected) {
        for (const cidr of presetCidrs[other] ?? []) keep.add(cidr);
      }
      const toRemove = new Set(cidrs.filter((cidr) => !keep.has(cidr)));
      const nextList = parseListInput(allowedIps).filter((cidr) => !toRemove.has(cidr));
      setSelectedPresets(nextSelected);
      setAllowedIps(dedupeList(nextList).join(", "));
      return;
    }
    let cidrs: string[];
    try {
      cidrs = await ensurePresetCidrs(presetId);
    } catch (err) {
      setPresetError(err instanceof Error ? err.message : "Не удалось загрузить список сетей");
      return;
    }
    setAllowedIps((prev) => {
      const base = parseListInput(prev).filter((cidr) => !ALL_TRAFFIC_CIDRS.includes(cidr));
      return dedupeList([...base, ...cidrs]).join(", ");
    });
    setManualIps((prev) => prev.filter((cidr) => !ALL_TRAFFIC_CIDRS.includes(cidr)));
    setAllTraffic(false);
    setSelectedPresets((prev) => (prev.includes(presetId) ? prev : [...prev, presetId]));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (loadingPresets.length > 0) return;
    if (parseListInput(allowedIps).length === 0) {
      setError("Укажите AllowedIPs: выберите пресет или введите сети вручную");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await api.post<PeerCreateResult>(`/api/routers/${router.id}/peers`, {
        name: name.trim() || null,
        comment: comment.trim() || null,
        owner: owner.trim() || null,
        psk,
        dns: parseListInput(dns),
        allowed_ips: parseListInput(allowedIps),
        keepalive_s: Number(keepalive) || 0,
      });
      onCreated(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось создать пир");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-overlay" onMouseDown={onClose}>
      <form className="modal" onMouseDown={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="modal-head">
          <h3>Новый WireGuard-пир</h3>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Закрыть">
            ✕
          </button>
        </div>
        <div className="hint-box">
          Роутер: <b>{router.name}</b> · интерфейс: <b>{router.create_interface}</b> · пул: <b>{router.pool_name}</b>
        </div>
        <div className="form-grid two">
          <label className="field">
            <span>Имя пира</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="ivan-laptop (пусто — сгенерируем)" autoFocus />
          </label>
          <label className="field">
            <span>Владелец</span>
            <input value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="Иван" />
          </label>
        </div>
        <label className="field">
          <span>Комментарий</span>
          <input
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Например: ноутбук Ивана (пусто — сгенерируем)"
          />
        </label>
        <label className="field">
          <span>DNS</span>
          <input value={dns} onChange={(e) => setDns(e.target.value)} placeholder="10.20.0.1, 1.1.1.1" />
        </label>
        <div className="field">
          <span>AllowedIPs — какие сети пустить через VPN</span>
          <div className="preset-box">
            {presets.length > 0 && (
              <div className="preset-grid">
                {presets.map((preset) => {
                  const checked = preset.all_traffic ? allTraffic : selectedPresets.includes(preset.id);
                  const loading = loadingPresets.includes(preset.id);
                  return (
                    <label
                      key={preset.id}
                      className={`preset-item${preset.all_traffic ? " preset-all" : ""}${checked ? " checked" : ""}`}
                      title={preset.description}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={loadingPresets.length > 0}
                        onChange={(e) => void togglePreset(preset.id, e.target.checked)}
                      />
                      <span>{preset.title}</span>
                      {loading && <span className="muted small">…</span>}
                    </label>
                  );
                })}
              </div>
            )}
            {presets.length === 0 && !presetsError && <div className="muted small">Загрузка пресетов…</div>}
            {presetsError && <div className="alert error">Не удалось загрузить пресеты: {presetsError}</div>}
            {presetError && <div className="alert error">{presetError}</div>}
            {selectedPresets.some((id) => stalePresets.includes(id)) && (
              <div className="alert warning">
                Источник iplist.opencck.org временно недоступен — для отмеченных пресетов использованы данные из кэша.
              </div>
            )}
            <div className="muted small">
              Тематические пресеты подставляют IPv4 CIDR-сети в AllowedIPs. Списки берутся с iplist.opencck.org и
              кэшируются на сервере.
            </div>
          </div>
          <textarea
            className="mono allowed-ips-text"
            value={allowedIps}
            onChange={(e) => handleAllowedIpsChange(e.target.value)}
            placeholder="0.0.0.0/0, ::/0"
            rows={3}
          />
          <div className="muted small">Сетей в AllowedIPs: {allowedCount}</div>
        </div>
        <div className="form-grid two">
          <label className="field">
            <span>PersistentKeepalive, сек</span>
            <input value={keepalive} onChange={(e) => setKeepalive(e.target.value)} type="number" min={0} />
          </label>
          <label className="checkbox psk-check">
            <input type="checkbox" checked={psk} onChange={(e) => setPsk(e.target.checked)} />
            <span>PresharedKey</span>
          </label>
        </div>
        {error && <div className="alert error">{error}</div>}
        <div className="modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            Отмена
          </button>
          <button className="btn primary" disabled={submitting || loadingPresets.length > 0}>
            {submitting ? "Создание…" : "Создать пир и получить конфиг"}
          </button>
        </div>
      </form>
    </div>
  );
}
