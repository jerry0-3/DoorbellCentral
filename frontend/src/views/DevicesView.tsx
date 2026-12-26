import { FormEvent, useEffect, useState } from "react";
import { QrCode, Send, Trash2 } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { apiRequest } from "../api";
import { DeviceItem, GroupItem, PairingTokenItem } from "../types";
import { formatLocalDateTime } from "../utils";

/**
 * Mobile device directory and QR pairing generator with on-demand UnifiedPush testing.
 */
export function DevicesView() {
  const [devices, setDevices] = useState<DeviceItem[]>([]);
  const [groups, setGroups] = useState<GroupItem[]>([]);
  const [tokens, setTokens] = useState<PairingTokenItem[]>([]);
  const [activeQr, setActiveQr] = useState<PairingTokenItem | null>(null);
  const [editingDev, setEditingDev] = useState<DeviceItem | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [suggestedName, setSuggestedName] = useState("");
  const [selectedGroups, setSelectedGroups] = useState<number[]>([]);
  const [ttlMinutes, setTtlMinutes] = useState(60);

  const load = async () => {
    setError(null);
    try {
      const [dList, gList, tList] = await Promise.all([
        apiRequest<DeviceItem[]>("/api/admin/devices"),
        apiRequest<GroupItem[]>("/api/admin/groups"),
        apiRequest<PairingTokenItem[]>("/api/admin/pairing-tokens"),
      ]);
      setDevices(dList);
      setGroups(gList);
      setTokens(tList);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd pobierania urządzeń");
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const toggleGroup = (list: number[], id: number): number[] =>
    list.includes(id) ? list.filter((x) => x !== id) : [...list, id];

  const handleGenerateQr = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    setFeedback(null);
    try {
      const created = await apiRequest<PairingTokenItem>("/api/admin/pairing-tokens", {
        method: "POST",
        body: JSON.stringify({
          suggested_user_name: suggestedName.trim(),
          group_ids: selectedGroups,
          ttl_minutes: ttlMinutes,
        }),
      });
      setActiveQr(created);
      setSuggestedName("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd generowania kodu parowania");
    }
  };

  const handleSaveDevice = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!editingDev) return;
    setError(null);
    try {
      await apiRequest(`/api/admin/devices/${editingDev.device_id}`, {
        method: "PUT",
        body: JSON.stringify({
          user_name: editingDev.user_name.trim(),
          enabled: editingDev.enabled,
          group_ids: editingDev.group_ids,
        }),
      });
      setEditingDev(null);
      setFeedback("Zaktualizowano uprawnienia urządzenia.");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd aktualizacji urządzenia");
    }
  };

  const handleTestPush = async (dev: DeviceItem) => {
    setError(null);
    setFeedback(null);
    try {
      const res = await apiRequest<{ delivered: boolean }>(
        `/api/admin/devices/${dev.device_id}/test-push`,
        { method: "POST" }
      );
      setFeedback(
        res.delivered
          ? `Wysłano testowy sygnał UnifiedPush do „${dev.user_name}”.`
          : `Broker NTFY odrzucił wysyłkę dla „${dev.user_name}”.`
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd wysyłki testowego powiadomienia");
    }
  };

  const handleDeleteDevice = async (dev: DeviceItem) => {
    if (!window.confirm(`Wyrejestrować telefon „${dev.user_name}”?`)) return;
    try {
      await apiRequest(`/api/admin/devices/${dev.device_id}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd usuwania urządzenia");
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Urządzenia i Parowanie QR</h2>
          <p>Dodawaj nowe telefony Android skanem kodu QR i przypisuj je do grup.</p>
        </div>
      </div>

      {feedback && <div className="alert alert-success">{feedback}</div>}
      {error && <div className="alert alert-error">{error}</div>}

      <div style={{ display: "grid", gridTemplateColumns: activeQr ? "1.3fr 1fr" : "1fr", gap: 18 }}>
        <form className="card" onSubmit={(e) => void handleGenerateQr(e)}>
          <h3>Wygeneruj jednorazowy kod parowania telefonu</h3>
          <div className="form-grid">
            <div className="field">
              <label>Imię domownika / nazwa telefonu</label>
              <input
                type="text"
                required
                placeholder="np. Ania"
                value={suggestedName}
                onChange={(e) => setSuggestedName(e.target.value)}
              />
            </div>
            <div className="field">
              <label>Ważność kodu (minuty)</label>
              <input
                type="number"
                min={5}
                max={10080}
                value={ttlMinutes}
                onChange={(e) => setTtlMinutes(Number(e.target.value))}
              />
            </div>
          </div>

          <div className="field">
            <label>Przypisz telefon do grup</label>
            <div className="btn-row">
              {groups.map((grp) => (
                <label className="checkbox-row" key={grp.id} style={{ marginRight: 14 }}>
                  <input
                    type="checkbox"
                    checked={selectedGroups.includes(grp.id)}
                    onChange={() => setSelectedGroups(toggleGroup(selectedGroups, grp.id))}
                  />
                  {grp.name} ({grp.gate_ids.join(", ") || "brak bram"})
                </label>
              ))}
            </div>
          </div>

          <button type="submit" className="btn btn-primary">
            <QrCode size={15} /> Wygeneruj kod i QR
          </button>
        </form>

        {activeQr && (
          <div className="card">
            <h3>Zeskanuj w aplikacji Doorbell</h3>
            <div className="qr-box" data-testid="qr-pairing-box">
              <QRCodeSVG value={JSON.stringify(activeQr.qr_payload)} size={196} level="M" />
              <div style={{ fontSize: 20, fontWeight: 700, letterSpacing: "0.08em" }}>
                {activeQr.code}
              </div>
              <div style={{ fontSize: 12.5, color: "var(--text-muted)", textAlign: "center" }}>
                Imię: <strong>{activeQr.suggested_user_name}</strong>
                <br />
                Centrala: <code>{activeQr.qr_payload.central_url}</code>
                <br />
                NTFY: <code>{activeQr.qr_payload.ntfy_url}</code>
              </div>
              <button className="btn btn-secondary btn-sm" onClick={() => setActiveQr(null)}>
                Zamknij podgląd QR
              </button>
            </div>
          </div>
        )}
      </div>

      {editingDev && (
        <form className="card" onSubmit={(e) => void handleSaveDevice(e)}>
          <h3>Edycja telefonu: {editingDev.user_name}</h3>
          <div className="field">
            <label>Imię / nazwa wyświetlana</label>
            <input
              type="text"
              required
              value={editingDev.user_name}
              onChange={(e) => setEditingDev({ ...editingDev, user_name: e.target.value })}
            />
          </div>
          <div className="field">
            <label>Grupy użytkownika</label>
            <div className="btn-row">
              {groups.map((grp) => (
                <label className="checkbox-row" key={grp.id} style={{ marginRight: 14 }}>
                  <input
                    type="checkbox"
                    checked={editingDev.group_ids.includes(grp.id)}
                    onChange={() =>
                      setEditingDev({
                        ...editingDev,
                        group_ids: toggleGroup(editingDev.group_ids, grp.id),
                      })
                    }
                  />
                  {grp.name}
                </label>
              ))}
            </div>
          </div>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={editingDev.enabled}
              onChange={(e) => setEditingDev({ ...editingDev, enabled: e.target.checked })}
            />
            Urządzenie aktywne
          </label>
          <div className="btn-row" style={{ marginTop: 10 }}>
            <button type="submit" className="btn btn-primary">
              Zapisz
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setEditingDev(null)}>
              Anuluj
            </button>
          </div>
        </form>
      )}

      <div className="card">
        <h3>Sparowane telefony ({devices.length})</h3>
        {devices.length === 0 ? (
          <p style={{ color: "var(--text-muted)", fontSize: 14 }}>Brak sparowanych telefonów.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Użytkownik</th>
                <th>Grupy</th>
                <th>Dostępne bramy</th>
                <th>Status</th>
                <th>Ostatni kontakt</th>
                <th>Akcje</th>
              </tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.device_id}>
                  <td>
                    <strong>{d.user_name}</strong>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                      {d.up_endpoint}
                    </div>
                  </td>
                  <td>
                    {d.groups.map((g) => (
                      <span className="badge badge-neutral" key={g.id} style={{ marginRight: 4 }}>
                        {g.name}
                      </span>
                    ))}
                  </td>
                  <td>{d.accessible_gate_ids.join(", ") || "—"}</td>
                  <td>
                    <span className={`badge ${d.enabled ? "badge-success" : "badge-danger"}`}>
                      {d.enabled ? "Aktywny" : "Zablokowany"}
                    </span>
                  </td>
                  <td title={d.last_seen_at ?? undefined}>
                    {formatLocalDateTime(d.last_seen_at)}
                  </td>
                  <td>
                    <div className="btn-row">
                      <button
                        className="btn btn-secondary btn-sm"
                        onClick={() => setEditingDev({ ...d })}
                      >
                        Edytuj
                      </button>
                      <button
                        className="btn btn-secondary btn-sm"
                        onClick={() => void handleTestPush(d)}
                      >
                        <Send size={13} /> Test Push
                      </button>
                      <button
                        className="btn btn-danger btn-sm"
                        onClick={() => void handleDeleteDevice(d)}
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {tokens.filter((t) => !t.used_at).length > 0 && (
        <div className="card">
          <h3>Aktywne nieużyte kody parowania</h3>
          <table>
            <thead>
              <tr>
                <th>Kod</th>
                <th>Dla użytkownika</th>
                <th>Wygasa (czas lokalny)</th>
                <th>Akcje</th>
              </tr>
            </thead>
            <tbody>
              {tokens
                .filter((t) => !t.used_at)
                .map((t) => (
                  <tr key={t.code}>
                    <td>
                      <code>{t.code}</code>
                    </td>
                    <td>{t.suggested_user_name}</td>
                    <td title={t.expires_at}>{formatLocalDateTime(t.expires_at)}</td>
                    <td>
                      <div className="btn-row">
                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => setActiveQr(t)}
                        >
                          <QrCode size={13} /> Pokaż QR
                        </button>
                        <button
                          className="btn btn-danger btn-sm"
                          onClick={() =>
                            void apiRequest(`/api/admin/pairing-tokens/${t.code}`, {
                              method: "DELETE",
                            }).then(load)
                          }
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
