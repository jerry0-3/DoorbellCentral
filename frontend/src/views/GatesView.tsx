import { FormEvent, useEffect, useState } from "react";
import { KeyRound, Plus, Trash2 } from "lucide-react";
import { apiRequest } from "../api";
import { GateAdminItem } from "../types";

interface SecretReveal {
  gateId: string;
  secret: string;
}

export function GatesView() {
  const [gates, setGates] = useState<GateAdminItem[]>([]);
  const [centralUrl, setCentralUrl] = useState("http://10.47.34.46:8000");
  const [secretReveal, setSecretReveal] = useState<SecretReveal | null>(null);
  const [editing, setEditing] = useState<GateAdminItem | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [newId, setNewId] = useState("");
  const [newName, setNewName] = useState("");
  const [newRingTimeout, setNewRingTimeout] = useState(45);
  const [newTransferTimeout, setNewTransferTimeout] = useState(20);
  const [newAutoHangup, setNewAutoHangup] = useState(3);
  const [newFallback, setNewFallback] = useState(true);
  const [newMailbox, setNewMailbox] = useState(false);

  const load = async () => {
    setError(null);
    try {
      const [gList, cfg] = await Promise.all([
        apiRequest<GateAdminItem[]>("/api/admin/gates"),
        apiRequest<{ effective_central_url: string }>("/api/admin/settings"),
      ]);
      setGates(gList);
      setCentralUrl(cfg.effective_central_url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd pobierania bram");
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const handleCreate = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    try {
      const res = await apiRequest<{ gate: GateAdminItem; shared_secret: string }>(
        "/api/admin/gates",
        {
          method: "POST",
          body: JSON.stringify({
            id: newId.trim().toLowerCase(),
            display_name: newName.trim(),
            ring_timeout_sec: newRingTimeout,
            transfer_timeout_sec: newTransferTimeout,
            auto_hangup_after_open_sec: newAutoHangup,
            transfer_fallback_to_caller: newFallback,
            mailbox_enabled: newMailbox,
            enabled: true,
          }),
        }
      );
      setSecretReveal({ gateId: res.gate.id, secret: res.shared_secret });
      setNewId("");
      setNewName("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Nie udało się dodać bramy");
    }
  };

  const handleSaveEdit = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!editing) return;
    setError(null);
    try {
      await apiRequest(`/api/admin/gates/${editing.id}`, {
        method: "PUT",
        body: JSON.stringify({
          display_name: editing.display_name,
          ring_timeout_sec: editing.ring_timeout_sec,
          transfer_timeout_sec: editing.transfer_timeout_sec,
          auto_hangup_after_open_sec: editing.auto_hangup_after_open_sec,
          transfer_fallback_to_caller: editing.transfer_fallback_to_caller,
          mailbox_enabled: editing.mailbox_enabled,
          enabled: editing.enabled,
        }),
      });
      setEditing(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd zapisu bramy");
    }
  };

  const handleRotateSecret = async (gateId: string) => {
    setError(null);
    try {
      const res = await apiRequest<{ gate_id: string; shared_secret: string }>(
        `/api/admin/gates/${gateId}/rotate-secret`,
        { method: "POST" }
      );
      setSecretReveal({ gateId: res.gate_id, secret: res.shared_secret });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd generowania klucza");
    }
  };

  const handleDelete = async (gateId: string) => {
    if (!window.confirm(`Usunąć bramę '${gateId}' wraz z jej regułami routingu?`)) return;
    try {
      await apiRequest(`/api/admin/gates/${gateId}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd usuwania bramy");
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Konfiguracja bram</h2>
          <p>Zarządzaj jednostkami sprzętowymi przy furtkach, kluczami LAN i czasami rozłączania.</p>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {secretReveal && (
        <div className="card" style={{ borderColor: "var(--primary)" }}>
          <h3>Nowy klucz LAN dla bramy „{secretReveal.gateId}” (zapisz teraz!)</h3>
          <p style={{ fontSize: 13.5 }}>
            Wklej poniższy fragment do pliku <code>gate_client/config.local.json</code> na komputerze tej bramy:
          </p>
          <pre className="code-block">
            {JSON.stringify(
              {
                central: {
                  gate_id: secretReveal.gateId,
                  base_url: centralUrl,
                  shared_secret: secretReveal.secret,
                },
              },
              null,
              2
            )}
          </pre>
          <button className="btn btn-secondary btn-sm" onClick={() => setSecretReveal(null)}>
            Ukryj klucz
          </button>
        </div>
      )}

      <div className="card">
        <h3>Zarejestrowane bramy</h3>
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>Nazwa</th>
              <th>Status</th>
              <th>Timeout dzwonka</th>
              <th>Auto-rozłączenie po otwarciu</th>
              <th>Skrzynka</th>
              <th>Akcje</th>
            </tr>
          </thead>
          <tbody>
            {gates.map((g) => (
              <tr key={g.id}>
                <td>
                  <code>{g.id}</code>
                </td>
                <td>{g.display_name}</td>
                <td>
                  <span className={`badge ${g.online ? "badge-success" : "badge-neutral"}`}>
                    {g.online ? "Online" : "Offline"}
                  </span>{" "}
                  {!g.enabled && <span className="badge badge-danger">Wyłączona</span>}
                </td>
                <td>{g.ring_timeout_sec} s</td>
                <td>{g.auto_hangup_after_open_sec} s</td>
                <td>{g.mailbox_enabled ? "Aktywna" : "Wył."}</td>
                <td>
                  <div className="btn-row">
                    <button className="btn btn-secondary btn-sm" onClick={() => setEditing({ ...g })}>
                      Edytuj
                    </button>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => void handleRotateSecret(g.id)}
                    >
                      <KeyRound size={13} /> Nowy klucz LAN
                    </button>
                    <button className="btn btn-danger btn-sm" onClick={() => void handleDelete(g.id)}>
                      <Trash2 size={13} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {editing && (
        <form className="card" onSubmit={(e) => void handleSaveEdit(e)}>
          <h3>Edycja bramy: {editing.id}</h3>
          <div className="form-grid">
            <div className="field">
              <label>Nazwa wyświetlana</label>
              <input
                type="text"
                required
                value={editing.display_name}
                onChange={(e) => setEditing({ ...editing, display_name: e.target.value })}
              />
            </div>
            <div className="field">
              <label>Timeout dzwonienia (sek.)</label>
              <input
                type="number"
                min={5}
                max={300}
                value={editing.ring_timeout_sec}
                onChange={(e) => setEditing({ ...editing, ring_timeout_sec: Number(e.target.value) })}
              />
            </div>
            <div className="field">
              <label>Timeout przekazania rozmowy (sek.)</label>
              <input
                type="number"
                min={5}
                max={180}
                value={editing.transfer_timeout_sec}
                onChange={(e) =>
                  setEditing({ ...editing, transfer_timeout_sec: Number(e.target.value) })
                }
              />
            </div>
            <div className="field">
              <label>Auto-rozłączenie po kliknięciu „Otwórz” (sek.)</label>
              <input
                type="number"
                step="0.5"
                min={0}
                max={60}
                value={editing.auto_hangup_after_open_sec}
                onChange={(e) =>
                  setEditing({ ...editing, auto_hangup_after_open_sec: Number(e.target.value) })
                }
              />
            </div>
          </div>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={editing.transfer_fallback_to_caller}
              onChange={(e) =>
                setEditing({ ...editing, transfer_fallback_to_caller: e.target.checked })
              }
            />
            Wróć z połączeniem do osoby przekazującej, jeśli cel nie odbierze
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={editing.mailbox_enabled}
              onChange={(e) => setEditing({ ...editing, mailbox_enabled: e.target.checked })}
            />
            Obsługa czujnika skrzynki na listy przy tej bramie
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={editing.enabled}
              onChange={(e) => setEditing({ ...editing, enabled: e.target.checked })}
            />
            Brama aktywna
          </label>
          <div className="btn-row" style={{ marginTop: 12 }}>
            <button type="submit" className="btn btn-primary">
              Zapisz zmiany
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setEditing(null)}>
              Anuluj
            </button>
          </div>
        </form>
      )}

      <form className="card" onSubmit={(e) => void handleCreate(e)}>
        <h3>Dodaj nową bramę</h3>
        <div className="form-grid">
          <div className="field">
            <label>Identyfikator techniczny (np. przod, tyl, furtka2)</label>
            <input
              type="text"
              required
              pattern="^[a-z0-9_-]{2,32}$"
              placeholder="np. garaz"
              value={newId}
              onChange={(e) => setNewId(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Nazwa wyświetlana na telefonach</label>
            <input
              type="text"
              required
              placeholder="np. Furtka garażowa"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Timeout dzwonienia (sek.)</label>
            <input
              type="number"
              min={5}
              max={300}
              value={newRingTimeout}
              onChange={(e) => setNewRingTimeout(Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label>Auto-rozłączenie po otwarciu (sek.)</label>
            <input
              type="number"
              step="0.5"
              min={0}
              max={60}
              value={newAutoHangup}
              onChange={(e) => setNewAutoHangup(Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label>Timeout przekazania (sek.)</label>
            <input
              type="number"
              min={5}
              max={180}
              value={newTransferTimeout}
              onChange={(e) => setNewTransferTimeout(Number(e.target.value))}
            />
          </div>
        </div>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={newFallback}
            onChange={(e) => setNewFallback(e.target.checked)}
          />
          Powrót rozmowy przy nieodebranym przekazaniu
        </label>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={newMailbox}
            onChange={(e) => setNewMailbox(e.target.checked)}
          />
          Włącz obsługę skrzynki na listy
        </label>
        <button type="submit" className="btn btn-primary" style={{ marginTop: 10 }}>
          <Plus size={15} /> Utwórz bramę i wygeneruj klucz
        </button>
      </form>
    </div>
  );
}
