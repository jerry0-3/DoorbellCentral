import { useEffect, useState } from "react";
import { Bell, Mail, RefreshCw, Unlock } from "lucide-react";
import { apiRequest } from "../api";
import { DashboardData } from "../types";
import { formatLocalDateTime } from "../utils";

/**
 * Live system dashboard displaying gate connectivity, active FSM sessions,
 * mailbox indicators, one-click unlock/ring diagnostics, and recent audit logs.
 */
export function DashboardView() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiRequest<DashboardData>("/api/admin/dashboard");
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd ładowania pulpitu");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), 6000);
    return () => window.clearInterval(id);
  }, []);

  const triggerTestUnlock = async (gateId: string) => {
    setFeedback(null);
    setError(null);
    try {
      const res = await apiRequest<{ gate_online: boolean }>(
        `/api/admin/gates/${gateId}/test-unlock`,
        { method: "POST" }
      );
      setFeedback(
        res.gate_online
          ? `Wysłano komendę otwarcia do bramy '${gateId}'.`
          : `Brama '${gateId}' jest offline — komenda nie dotarła do przekaźnika.`
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd otwierania bramy");
    }
  };

  const triggerTestRing = async (gateId: string, buttonId?: string) => {
    setFeedback(null);
    setError(null);
    try {
      const res = await apiRequest<{ call_id: string; target_name?: string | null }>(
        `/api/admin/gates/${gateId}/test-ring`,
        {
          method: "POST",
          body: JSON.stringify({ button_id: buttonId ?? null }),
        }
      );
      const label = res.target_name ? ` → ${res.target_name}` : " (Wszyscy)";
      setFeedback(
        `Uruchomiono symulowany dzwonek na bramie '${gateId}'${label} (sesja ${res.call_id.slice(0, 8)}).`
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd symulacji dzwonka");
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Pulpit systemu (LAN)</h2>
          <p>
            Centrala: <strong>{data?.central_base_url ?? "..."}</strong> | Zewnętrzny broker NTFY:{" "}
            <strong>{data?.ntfy_broker_url ?? "..."}</strong>
          </p>
        </div>
        <button className="btn btn-secondary" onClick={() => void load()} disabled={loading}>
          <RefreshCw size={15} /> Odśwież
        </button>
      </div>

      {feedback && <div className="alert alert-success">{feedback}</div>}
      {error && <div className="alert alert-error">{error}</div>}

      {data && (
        <>
          <div className="grid-stats">
            <div className="stat-box">
              <div className="stat-label">Bramy online</div>
              <div className="stat-value">
                {data.stats.online_gates} / {data.stats.total_gates}
              </div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Sparowane telefony</div>
              <div className="stat-value">
                {data.stats.active_devices} / {data.stats.total_devices}
              </div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Grupy użytkowników</div>
              <div className="stat-value">{data.stats.total_groups}</div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Skrzynki z pocztą</div>
              <div className="stat-value">{data.stats.gates_with_mail}</div>
            </div>
          </div>

          <div className="grid-cards">
            {data.gates.map((g) => (
              <div className="card" key={g.id} style={{ marginBottom: 0 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div>
                    <h3 style={{ margin: 0 }}>{g.display_name}</h3>
                    <span style={{ fontSize: 12, color: "var(--text-muted)" }}>ID: {g.id}</span>
                  </div>
                  <span className={`badge ${g.online ? "badge-success" : "badge-danger"}`}>
                    {g.online ? "Połączona (WS)" : "Offline"}
                  </span>
                </div>

                <div style={{ margin: "14px 0", display: "flex", flexDirection: "column", gap: 8, fontSize: 13.5 }}>
                  <div>
                    <strong>Stan rozmowy: </strong>
                    {g.active_call ? (
                      <span className="badge badge-warning">
                        {g.active_call.state}
                        {g.active_call.target_name ? ` → ${g.active_call.target_name}` : ""}
                        {g.active_call.owner_name ? ` (${g.active_call.owner_name})` : ""}
                      </span>
                    ) : (
                      <span className="badge badge-neutral">IDLE (wolna)</span>
                    )}
                  </div>
                  <div>
                    <strong>Skrzynka na listy: </strong>
                    {!g.mailbox_enabled ? (
                      <span className="badge badge-neutral">Wyłączona</span>
                    ) : g.mailbox_has_mail ? (
                      <span className="badge badge-info">
                        <Mail size={13} /> Nowa korespondencja
                      </span>
                    ) : (
                      <span className="badge badge-success">Pusta</span>
                    )}
                  </div>
                </div>

                <div className="btn-row">
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() => void triggerTestUnlock(g.id)}
                  >
                    <Unlock size={14} /> Test otwarcia zamka
                  </button>
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() => void triggerTestRing(g.id)}
                  >
                    <Bell size={14} /> Symuluj dzwonek (Wszyscy)
                  </button>
                  {(g.buttons || []).map((b) => (
                    <button
                      key={b.button_id}
                      className="btn btn-secondary btn-sm"
                      onClick={() => void triggerTestRing(g.id, b.button_id)}
                    >
                      <Bell size={13} /> {b.display_name}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>

          <div className="card">
            <h3>Ostatnie zdarzenia</h3>
            {data.recent_logs.length === 0 ? (
              <p style={{ color: "var(--text-muted)", fontSize: 14 }}>Brak zarejestrowanych zdarzeń.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Czas (lokalny)</th>
                    <th>Brama</th>
                    <th>Zdarzenie</th>
                    <th>Użytkownik</th>
                  </tr>
                </thead>
                <tbody>
                  {data.recent_logs.map((log) => (
                    <tr key={log.id}>
                      <td title={log.timestamp}>{formatLocalDateTime(log.timestamp)}</td>
                      <td>{log.gate_id ?? "—"}</td>
                      <td>
                        <span className="badge badge-neutral">{log.event_type}</span>
                      </td>
                      <td>{log.actor_name ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </div>
  );
}
