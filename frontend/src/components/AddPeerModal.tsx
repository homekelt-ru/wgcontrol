import { FormEvent, useState } from "react";
import { api } from "../api";
import { parseListInput } from "../format";
import { PeerCreateResult, RouterInfo } from "../types";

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

  async function submit(e: FormEvent) {
    e.preventDefault();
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
        <label className="field">
          <span>AllowedIPs</span>
          <input value={allowedIps} onChange={(e) => setAllowedIps(e.target.value)} placeholder="0.0.0.0/0, ::/0" />
        </label>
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
          <button className="btn primary" disabled={submitting}>
            {submitting ? "Создание…" : "Создать пир и получить конфиг"}
          </button>
        </div>
      </form>
    </div>
  );
}
