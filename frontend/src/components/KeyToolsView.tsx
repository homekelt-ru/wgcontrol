import { useCallback, useEffect, useState } from "react";
import { api } from "../api";

interface WgKeys {
  private_key: string;
  public_key: string;
  preshared_key: string;
}

type KeyField = "private_key" | "public_key" | "preshared_key";

const FIELDS: { key: KeyField; label: string; hint: string }[] = [
  { key: "private_key", label: "PrivateKey", hint: "Приватный ключ — только для клиента, никому не передавайте" },
  { key: "public_key", label: "PublicKey", hint: "Публичный ключ — его добавляют на роутер (peer Public Key)" },
  { key: "preshared_key", label: "PresharedKey", hint: "Необязательный общий ключ для дополнительной защиты (PSK)" },
];

export default function KeyToolsView({ onToast }: { onToast: (message: string, kind?: "info" | "error") => void }) {
  const [keys, setKeys] = useState<WgKeys | null>(null);
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState<KeyField | null>(null);
  const [showPrivate, setShowPrivate] = useState(false);

  const generate = useCallback(async () => {
    setLoading(true);
    setCopied(null);
    try {
      const res = await api.post<WgKeys>("/api/tools/wireguard-keys");
      setKeys(res);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Не удалось сгенерировать ключи", "error");
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    void generate();
  }, [generate]);

  async function copy(field: KeyField) {
    if (!keys) return;
    try {
      await navigator.clipboard.writeText(keys[field]);
      setCopied(field);
      window.setTimeout(() => setCopied((c) => (c === field ? null : c)), 1800);
    } catch {
      onToast("Не удалось скопировать в буфер обмена", "error");
    }
  }

  async function copyAll() {
    if (!keys) return;
    const text = `[Interface]\nPrivateKey = ${keys.private_key}\n\n# PublicKey: ${keys.public_key}\n# PresharedKey: ${keys.preshared_key}\n`;
    try {
      await navigator.clipboard.writeText(text);
      onToast("Все ключи скопированы в буфер обмена");
    } catch {
      onToast("Не удалось скопировать в буфер обмена", "error");
    }
  }

  return (
    <div className="view">
      <div className="page-head">
        <div>
          <h2>Генератор ключей WireGuard</h2>
          <div className="muted">
            Пара X25519 + PresharedKey. Ключи генерируются по запросу и нигде не сохраняются.
          </div>
        </div>
        <div className="row gap align-center">
          <button className="btn" onClick={copyAll} disabled={!keys}>
            Копировать всё
          </button>
          <button className="btn primary" onClick={() => void generate()} disabled={loading}>
            {loading ? "Генерация…" : "Сгенерировать ещё"}
          </button>
        </div>
      </div>

      <div className="panel key-panel">
        {!keys && loading && <div className="chart-empty">Генерация ключей…</div>}
        {keys && (
          <div className="key-list">
            {FIELDS.map(({ key, label, hint }) => {
              const hidden = key === "private_key" && !showPrivate;
              return (
                <div className="key-row" key={key}>
                  <div className="key-meta">
                    <div className="key-label">{label}</div>
                    <div className="muted small">{hint}</div>
                  </div>
                  <div className="key-actions">
                    <code className={`key-value ${hidden ? "blurred" : ""}`} title={hidden ? "Нажмите «Показать», чтобы увидеть ключ" : undefined}>
                      {hidden ? "•".repeat(44) : keys[key]}
                    </code>
                    {key === "private_key" && (
                      <button type="button" className="btn sm" onClick={() => setShowPrivate((v) => !v)}>
                        {showPrivate ? "Скрыть" : "Показать"}
                      </button>
                    )}
                    <button type="button" className="btn sm" onClick={() => void copy(key)}>
                      {copied === key ? "Скопировано ✓" : "Копировать"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
        <div className="alert info" style={{ marginTop: 16 }}>
          Приватный ключ и PSK — секреты. Передавайте их только владельцу конфига; после закрытия страницы
          сгенерированные значения восстановить нельзя.
        </div>
      </div>
    </div>
  );
}
