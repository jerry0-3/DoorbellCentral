import { ChangeEvent, FormEvent, useEffect, useState } from "react";
import { Download, RefreshCw, Upload } from "lucide-react";
import { apiRequest } from "../api";
import { PasswordInput } from "../components/PasswordInput";
import { EventLogItem, GateAdminItem, SystemSettingsData } from "../types";
import { formatLocalDateTime } from "../utils";

/**
 * Global coordinator settings view for race-condition policy, lease watchdog TTL,
 * NTFY broker URL, admin password rotation, and JSON backup export/import.
 */
export function SettingsView() {
  const [settings, setSettings] = useState<SystemSettingsData | null>(null);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setError(null);
    try {
      const s = await apiRequest<SystemSettingsData>("/api/admin/settings");
      setSettings(s);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd pobierania ustawień");
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const handleSaveSettings = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!settings) return;
    setError(null);
    setFeedback(null);
    try {
      const updated = await apiRequest<SystemSettingsData>("/api/admin/settings", {
        method: "PUT",
        body: JSON.stringify({
          open_policy: settings.open_policy,
          lease_ttl_sec: settings.lease_ttl_sec,
          ntfy_broker_url: settings.ntfy_broker_url,
          central_public_url: settings.central_public_url,
        }),
      });
      setSettings(updated);
      setFeedback("Zapisano ustawienia globalne Centrali.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd zapisu ustawień");
    }
  };

  const handleChangePassword = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    setFeedback(null);

    if (newPassword !== confirmPassword) {
      setError("Nowe hasło i jego potwierdzenie nie są identyczne.");
      return;
    }

    try {
      await apiRequest("/api/admin/settings/password", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
          confirm_password: confirmPassword,
        }),
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setFeedback("Hasło administratora zostało zmienione.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd zmiany hasła");
    }
  };

  const handleExport = async () => {
    try {
      const data = await apiRequest<Record<string, unknown>>("/api/admin/backup/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `doorbell-central-backup-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd eksportu kopii zapasowej");
    }
  };

  const handleImport = async (ev: ChangeEvent<HTMLInputElement>) => {
    const file = ev.target.files?.[0];
    if (!file) return;
    setError(null);
    setFeedback(null);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as Record<string, unknown>;
      await apiRequest("/api/admin/backup/import", {
        method: "POST",
        body: JSON.stringify({ data: parsed }),
      });
      setFeedback("Zaimportowano konfigurację z pliku JSON.");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Nieprawidłowy plik kopii zapasowej");
    }
  };

  const passwordMismatch =
    confirmPassword.length > 0 && newPassword !== confirmPassword;

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Ustawienia globalne</h2>
          <p>Polityka wyścigów, dzierżawa Lease, zewnętrzny broker NTFY oraz kopia zapasowa.</p>
        </div>
      </div>

      {feedback && <div className="alert alert-success">{feedback}</div>}
      {error && <div className="alert alert-error">{error}</div>}

      {settings && (
        <form className="card" onSubmit={(e) => void handleSaveSettings(e)}>
          <h3>Parametry pracy systemu</h3>
          <div className="form-grid">
            <div className="field">
              <label>Polityka kliknięcia „Otwórz” z powiadomienia w trakcie rozmowy</label>
              <select
                value={settings.open_policy}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    open_policy: e.target.value as "strict" | "loose",
                  })
                }
              >
                <option value="strict">
                  Tryb ścisły (zalecany: 409 Conflict + info kto już rozmawia)
                </option>
                <option value="loose">
                  Tryb luźny (pozwól otworzyć i powiadom osobę rozmawiającą)
                </option>
              </select>
            </div>
            <div className="field">
              <label>Czas wygaśnięcia dzierżawy Lease / Watchdog (sek.)</label>
              <input
                type="number"
                min={5}
                max={120}
                value={settings.lease_ttl_sec}
                onChange={(e) =>
                  setSettings({ ...settings, lease_ttl_sec: Number(e.target.value) })
                }
              />
            </div>
            <div className="field">
              <label>Adres zewnętrznego brokera NTFY w LAN</label>
              <input
                type="text"
                required
                value={settings.ntfy_broker_url}
                onChange={(e) =>
                  setSettings({ ...settings, ntfy_broker_url: e.target.value })
                }
              />
            </div>
            <div className="field">
              <label>
                Nadpisanie adresu URL Centrali (puste = automatyczne:{" "}
                {settings.effective_central_url})
              </label>
              <input
                type="text"
                placeholder="http://10.47.34.48:8000"
                value={settings.central_public_url}
                onChange={(e) =>
                  setSettings({ ...settings, central_public_url: e.target.value })
                }
              />
            </div>
          </div>
          <button type="submit" className="btn btn-primary">
            Zapisz ustawienia
          </button>
        </form>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 18 }}>
        <form className="card" onSubmit={(e) => void handleChangePassword(e)}>
          <h3>Zmiana hasła administratora</h3>
          <div className="field">
            <label htmlFor="current-pw">Obecne hasło</label>
            <PasswordInput
              id="current-pw"
              required
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="new-pw">Nowe hasło (min. 6 znaków)</label>
            <PasswordInput
              id="new-pw"
              required
              minLength={6}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="confirm-pw">Powtórz nowe hasło</label>
            <PasswordInput
              id="confirm-pw"
              required
              minLength={6}
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
            />
            {passwordMismatch && (
              <span style={{ fontSize: 12, color: "var(--danger)" }}>
                Wpisane nowe hasła różnią się od siebie.
              </span>
            )}
          </div>
          <button type="submit" className="btn btn-secondary" disabled={passwordMismatch}>
            Zmień hasło
          </button>
        </form>

        <div className="card">
          <h3>Kopia zapasowa konfiguracji (JSON)</h3>
          <p style={{ fontSize: 13.5, color: "var(--text-muted)" }}>
            Eksportuje lub przywraca bramy, przyciski domofonu, grupy, dostęp do bram, harmonogramy i ustawienia.
          </p>
          <div className="btn-row">
            <button type="button" className="btn btn-secondary" onClick={() => void handleExport()}>
              <Download size={15} /> Eksportuj JSON
            </button>
            <label className="btn btn-secondary">
              <Upload size={15} /> Importuj JSON
              <input
                type="file"
                accept="application/json"
                style={{ display: "none" }}
                onChange={(e) => void handleImport(e)}
              />
            </label>
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * Filterable audit log table converting persisted UTC timestamps into local browser time.
 */
export function LogsView() {
  const [logs, setLogs] = useState<EventLogItem[]>([]);
  const [gates, setGates] = useState<GateAdminItem[]>([]);
  const [gateFilter, setGateFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setError(null);
    const qs = new URLSearchParams({ limit: "150" });
    if (gateFilter) qs.set("gate_id", gateFilter);
    if (typeFilter) qs.set("event_type", typeFilter);
    try {
      const [logItems, gateItems] = await Promise.all([
        apiRequest<EventLogItem[]>(`/api/admin/logs?${qs.toString()}`),
        apiRequest<GateAdminItem[]>("/api/admin/gates"),
      ]);
      setLogs(logItems);
      setGates(gateItems);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd ładowania dziennika zdarzeń");
    }
  };

  useEffect(() => {
    void load();
  }, [gateFilter, typeFilter]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Historia zdarzeń</h2>
          <p>
            Pełny audyt dzwonków, odebranych rozmów, otwarć zamków i zdarzeń skrzynki (zapis w UTC,
            wyświetlany w czasie lokalnym przeglądarki).
          </p>
        </div>
        <button className="btn btn-secondary" onClick={() => void load()}>
          <RefreshCw size={15} /> Odśwież
        </button>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      <div className="card">
        <div className="form-grid" style={{ marginBottom: 14 }}>
          <div className="field">
            <label>Filtruj po bramie</label>
            <select value={gateFilter} onChange={(e) => setGateFilter(e.target.value)}>
              <option value="">Wszystkie bramy</option>
              {gates.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.display_name} ({g.id})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Typ zdarzenia</label>
            <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
              <option value="">Wszystkie typy</option>
              <option value="RING">RING (Dzwonek)</option>
              <option value="CLAIMED">CLAIMED (Odebrano)</option>
              <option value="OPENED">OPENED (Otwarto w sesji)</option>
              <option value="OPENED_DIRECT">OPENED_DIRECT (Otwarto z aplikacji)</option>
              <option value="TRANSFERRED">TRANSFERRED (Przekazano)</option>
              <option value="MISSED">MISSED (Nieodebrane)</option>
              <option value="LEASE_EXPIRED">LEASE_EXPIRED (Watchdog)</option>
              <option value="MAILBOX_FULL">MAILBOX_FULL (Nowe listy)</option>
              <option value="MAILBOX_EMPTIED">MAILBOX_EMPTIED (Opróżniono skrzynkę)</option>
            </select>
          </div>
        </div>

        <table>
          <thead>
            <tr>
              <th>Czas (lokalny)</th>
              <th>Brama</th>
              <th>Zdarzenie</th>
              <th>Użytkownik</th>
              <th>Szczegóły</th>
            </tr>
          </thead>
          <tbody>
            {logs.map((l) => (
              <tr key={l.id}>
                <td title={l.timestamp}>{formatLocalDateTime(l.timestamp)}</td>
                <td>{l.gate_id ?? "—"}</td>
                <td>
                  <span className="badge badge-neutral">{l.event_type}</span>
                </td>
                <td>{l.actor_name ?? "—"}</td>
                <td style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  {Object.keys(l.details).length > 0 ? JSON.stringify(l.details) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
