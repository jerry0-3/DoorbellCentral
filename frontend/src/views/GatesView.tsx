import { FormEvent, useEffect, useState } from "react";
import { KeyRound, Plus, Trash2 } from "lucide-react";
import { apiRequest } from "../api";
import { GateAdminItem, GateButtonItem, GroupItem } from "../types";

interface SecretReveal {
  gateId: string;
  secret: string;
}

/**
 * Gate management view for registering gate SBCs, rotating shared LAN secrets,
 * tuning call/hangup timers, and mapping multi-button UART intercom targets.
 */
export function GatesView() {
  const [gates, setGates] = useState<GateAdminItem[]>([]);
  const [groups, setGroups] = useState<GroupItem[]>([]);
  const [centralUrl, setCentralUrl] = useState("http://10.47.34.48:8000");
  const [secretReveal, setSecretReveal] = useState<SecretReveal | null>(null);
  const [editing, setEditing] = useState<GateAdminItem | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Nowa brama
  const [newId, setNewId] = useState("");
  const [newName, setNewName] = useState("");
  const [newRingTimeout, setNewRingTimeout] = useState(45);
  const [newTransferTimeout, setNewTransferTimeout] = useState(20);
  const [newAutoHangup, setNewAutoHangup] = useState(3);
  const [newFallback, setNewFallback] = useState(true);
  const [newMailbox, setNewMailbox] = useState(false);

  // Zarządzanie wieloma przyciskami na wybranej bramie
  const [btnGateId, setBtnGateId] = useState<string>("");
  const [btnId, setBtnId] = useState("");
  const [btnName, setBtnName] = useState("");
  const [btnSerialHint, setBtnSerialHint] = useState("");
  const [btnGroupIds, setBtnGroupIds] = useState<number[]>([]);
  const [editingBtn, setEditingBtn] = useState<GateButtonItem | null>(null);

  const load = async () => {
    setError(null);
    try {
      const [gList, grpList, cfg] = await Promise.all([
        apiRequest<GateAdminItem[]>("/api/admin/gates"),
        apiRequest<GroupItem[]>("/api/admin/groups"),
        apiRequest<{ effective_central_url: string }>("/api/admin/settings"),
      ]);
      setGates(gList);
      setGroups(grpList);
      setCentralUrl(cfg.effective_central_url);
      if (gList.length > 0 && !btnGateId) {
        setBtnGateId(gList[0].id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd pobierania bram");
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const toggleGroup = (list: number[], gid: number) =>
    list.includes(gid) ? list.filter((x) => x !== gid) : [...list, gid];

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

  const handleSaveButton = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!btnGateId) return;
    setError(null);
    setFeedback(null);
    try {
      if (editingBtn) {
        await apiRequest(`/api/admin/gates/${btnGateId}/buttons/${editingBtn.button_id}`, {
          method: "PUT",
          body: JSON.stringify({
            display_name: editingBtn.display_name.trim(),
            serial_code_hint: editingBtn.serial_code_hint.trim().toUpperCase(),
            group_ids: editingBtn.group_ids,
          }),
        });
        setEditingBtn(null);
        setFeedback("Zaktualizowano przycisk domofonu.");
      } else {
        await apiRequest(`/api/admin/gates/${btnGateId}/buttons`, {
          method: "POST",
          body: JSON.stringify({
            button_id: btnId.trim().toLowerCase(),
            display_name: btnName.trim(),
            serial_code_hint: btnSerialHint.trim().toUpperCase(),
            group_ids: btnGroupIds,
          }),
        });
        setBtnId("");
        setBtnName("");
        setBtnSerialHint("");
        setBtnGroupIds([]);
        setFeedback("Dodano nowy przycisk odbiorcy na bramie.");
      }
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd zapisu przycisku bramy");
    }
  };

  const handleDeleteButton = async (gateId: string, buttonId: string) => {
    if (!window.confirm(`Usunąć przycisk '${buttonId}' z bramy '${gateId}'?`)) return;
    try {
      await apiRequest(`/api/admin/gates/${gateId}/buttons/${buttonId}`, {
        method: "DELETE",
      });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd usuwania przycisku");
    }
  };

  const currentBtnGate = gates.find((g) => g.id === btnGateId);
  const currentButtons = currentBtnGate?.buttons || [];

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Konfiguracja bram i przycisków domofonu</h2>
          <p>Zarządzaj jednostkami sprzętowymi przy furtkach, kluczami LAN oraz wieloma przyciskami odbiorców.</p>
        </div>
      </div>

      {feedback && <div className="alert alert-success">{feedback}</div>}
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
              <th>Przyciski odbiorców</th>
              <th>Auto-rozłączenie</th>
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
                <td>
                  <span className="badge badge-info">Wszyscy (ogólny)</span>{" "}
                  {(g.buttons || []).map((b) => (
                    <span className="badge badge-neutral" key={b.button_id} style={{ marginRight: 4 }}>
                      {b.display_name}
                    </span>
                  ))}
                </td>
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

      {/* Sekcja konfiguracji wielu przycisków (port szeregowy / odbiorcy na bramie) */}
      {gates.length > 0 && (
        <div className="card">
          <h3>Przyciski domofonu i przypisani odbiorcy (port szeregowy UART + GPIO)</h3>
          <p style={{ fontSize: 13.5, color: "var(--text-muted)" }}>
            Każda brama posiada przycisk ogólny <strong>Wszyscy</strong> (fizyczny pin GPIO 13 oraz opcjonalny
            kod <code>all_code</code> na porcie szeregowym) oraz dowolną liczbę przycisków dedykowanych
            (np. <em>Pierwsze piętro</em>, <em>Drugie piętro</em>) wyzwalanych kodami z portu szeregowego.
            Wszystkie pozostałe kody z portu szeregowego są automatycznie weryfikowane jako karty RFID w{" "}
            <code>auth_server</code>.
          </p>

          <div className="tabs">
            {gates.map((g) => (
              <button
                type="button"
                key={g.id}
                className={`tab-btn ${btnGateId === g.id ? "active" : ""}`}
                onClick={() => {
                  setBtnGateId(g.id);
                  setEditingBtn(null);
                }}
              >
                {g.display_name} ({g.id})
              </button>
            ))}
          </div>

          <table>
            <thead>
              <tr>
                <th>ID przycisku (endpoint)</th>
                <th>Opis / komentarz</th>
                <th>Kod UART (12 HEX)</th>
                <th>Domyślne grupy odbiorców</th>
                <th>Akcje</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <code>all</code> (domyślny)
                </td>
                <td>Przycisk ogólny (Wszyscy)</td>
                <td>
                  <code>GPIO pin 13 / all_code</code>
                </td>
                <td>Wg ogólnego harmonogramu bramy</td>
                <td>—</td>
              </tr>
              {currentButtons.map((b) => (
                <tr key={b.button_id}>
                  <td>
                    <code>{b.button_id}</code>
                  </td>
                  <td>
                    <strong>{b.display_name}</strong>
                  </td>
                  <td>
                    <code>{b.serial_code_hint || "—"}</code>
                  </td>
                  <td>
                    {b.groups.length > 0 ? (
                      b.groups.map((grp) => (
                        <span className="badge badge-info" key={grp.id} style={{ marginRight: 4 }}>
                          {grp.name}
                        </span>
                      ))
                    ) : (
                      <span className="badge badge-warning">Brak grup (ustaw grupy lub regułę!)</span>
                    )}
                  </td>
                  <td>
                    <div className="btn-row">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setEditingBtn({ ...b })}
                      >
                        Edytuj
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        onClick={() => void handleDeleteButton(btnGateId, b.button_id)}
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <form onSubmit={(e) => void handleSaveButton(e)} style={{ marginTop: 18 }}>
            <h4 style={{ margin: "0 0 10px" }}>
              {editingBtn
                ? `Edycja przycisku: ${editingBtn.button_id}`
                : "Dodaj dedykowany przycisk odbiorcy"}
            </h4>
            <div className="form-grid">
              {!editingBtn && (
                <div className="field">
                  <label>Identyfikator przycisku (np. pietro_1, pietro_2)</label>
                  <input
                    type="text"
                    required
                    pattern="^[a-z0-9_-]{1,32}$"
                    placeholder="np. pietro_1"
                    value={btnId}
                    onChange={(e) => setBtnId(e.target.value)}
                  />
                </div>
              )}
              <div className="field">
                <label>Opis / komentarz odbiorcy</label>
                <input
                  type="text"
                  required
                  placeholder="np. Pierwsze piętro"
                  value={editingBtn ? editingBtn.display_name : btnName}
                  onChange={(e) =>
                    editingBtn
                      ? setEditingBtn({ ...editingBtn, display_name: e.target.value })
                      : setBtnName(e.target.value)
                  }
                />
              </div>
              <div className="field">
                <label>Kod portu szeregowego 12 HEX (informacyjnie do configu bramy)</label>
                <input
                  type="text"
                  placeholder="np. 000000000001"
                  value={editingBtn ? editingBtn.serial_code_hint : btnSerialHint}
                  onChange={(e) =>
                    editingBtn
                      ? setEditingBtn({ ...editingBtn, serial_code_hint: e.target.value })
                      : setBtnSerialHint(e.target.value)
                  }
                />
              </div>
            </div>

            <div className="field">
              <label>
                Domyślne grupy odbiorców tego przycisku (możesz też dodać dla niego osobne reguły godzinowe w zakładce Harmonogramy)
              </label>
              <div className="btn-row">
                {groups
                  .filter((grp) => grp.gate_ids.includes(btnGateId))
                  .map((grp) => {
                    const activeIds = editingBtn ? editingBtn.group_ids : btnGroupIds;
                    return (
                      <label className="checkbox-row" key={grp.id} style={{ marginRight: 14 }}>
                        <input
                          type="checkbox"
                          checked={activeIds.includes(grp.id)}
                          onChange={() =>
                            editingBtn
                              ? setEditingBtn({
                                  ...editingBtn,
                                  group_ids: toggleGroup(editingBtn.group_ids, grp.id),
                                })
                              : setBtnGroupIds(toggleGroup(btnGroupIds, grp.id))
                          }
                        />
                        {grp.name}
                      </label>
                    );
                  })}
              </div>
            </div>

            <div className="btn-row">
              <button type="submit" className="btn btn-primary btn-sm">
                <Plus size={14} /> {editingBtn ? "Zapisz przycisk" : "Dodaj przycisk"}
              </button>
              {editingBtn && (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setEditingBtn(null)}
                >
                  Anuluj
                </button>
              )}
            </div>
          </form>

          {currentButtons.length > 0 && (
            <div style={{ marginTop: 16 }}>
              <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>
                Gotowy fragment sekcji <code>serial_buttons</code> do pliku{" "}
                <code>gate_client/config.local.json</code> na bramie „{btnGateId}”:
              </div>
              <pre className="code-block">
                {JSON.stringify(
                  {
                    serial_buttons: {
                      enabled: true,
                      all_code: "WPISZ_KOD_12_HEX_DLA_WSZYSTKICH_LUB_NULL",
                      all_comment: "Przycisk ogólny (wszyscy)",
                      targets: currentButtons.map((b) => ({
                        code: b.serial_code_hint || "WPISZ_KOD_12_HEX",
                        target_id: b.button_id,
                        comment: b.display_name,
                      })),
                    },
                  },
                  null,
                  2
                )}
              </pre>
            </div>
          )}
        </div>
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
