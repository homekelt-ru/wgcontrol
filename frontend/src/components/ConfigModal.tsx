import { useState } from "react";
import { PeerCreateResult } from "../types";

export default function ConfigModal({
  result,
  title,
  onClose,
}: {
  result: PeerCreateResult;
  title: string;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(result.config);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  function download() {
    const name = `wg-${result.peer.allowed_address || result.peer.id.slice(0, 8)}.conf`;
    const blob = new Blob([result.config], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="modal-overlay" onMouseDown={onClose}>
      <div className="modal wide" onMouseDown={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h3>{title}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="Закрыть">
            ✕
          </button>
        </div>
        <div className="alert warning">
          Конфиг показывается один раз — сохраните его сейчас. Приватный ключ клиента не хранится в системе.
        </div>
        <div className="config-grid">
          <div className="config-text">
            <pre>{result.config}</pre>
            <div className="row gap">
              <button className="btn primary" onClick={copy}>
                {copied ? "Скопировано ✓" : "Копировать конфиг"}
              </button>
              <button className="btn" onClick={download}>
                Скачать .conf
              </button>
            </div>
          </div>
          <div className="qr-wrap">
            {result.qr ? (
              <>
                <img src={result.qr} alt="QR-код конфигурации" />
                <div className="muted small">Отсканируйте в приложении WireGuard</div>
              </>
            ) : (
              <div className="muted small qr-unavailable">
                Список AllowedIPs слишком большой для QR-кода — скопируйте конфиг или скачайте файл .conf
              </div>
            )}
            <div className="qr-meta">
              <span>Адрес: {result.peer.allowed_address || "—"}</span>
              <span>Пир: {result.peer.name || result.peer.comment || result.peer.owner || result.peer.id.slice(0, 8)}</span>
              {result.peer.comment && <span>Комментарий: {result.peer.comment}</span>}
            </div>
          </div>
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={onClose}>
            Готово
          </button>
        </div>
      </div>
    </div>
  );
}
