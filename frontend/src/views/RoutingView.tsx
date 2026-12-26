import { FormEvent, useEffect, useState } from "react";
import { Play, Plus, Trash2 } from "lucide-react";
import { apiRequest } from "../api";
import {
  GateAdminItem,
  GateButtonItem,
  GroupItem,
  RoutingRuleItem,
  RoutingStepItem,
  SimulationResult,
} from "../types";

// 0..6 = Pn..Nd, 7 = Święta ustawowe (PL)
const DAY_LABELS: Record<number, string> = {
  0: "Pn",
  1: "Wt",
  2: "Śr",
  3: "Cz",
  4: "Pt",
  5: "Sb",
  6: "Nd",
  7: "Święta PL",
};

const FULL_DAY_OPTIONS: { value: number; label: string }[] = [
  { value: 0, label: "Poniedziałek" },
  { value: 1, label: "Wtorek" },
  { value: 2, label: "Środa" },
  { value: 3, label: "Czwartek" },
  { value: 4, label: "Piątek" },
  { value: 5, label: "Sobota" },
  { value: 6, label: "Niedziela" },
  { value: 7, label: "Święto ustawowe (PL — dzień wolny)" },
];

/**
 * Cascade schedule editor supporting Polish statutory holidays, multi-button routing scopes,
 * mailbox recipient routes, and an interactive date/time dry-run simulator.
 */
export function RoutingView() {
  const [gates, setGates] = useState<GateAdminItem[]>([]);
  const [groups, setGroups] = useState<GroupItem[]>([]);
  const [selectedGateId, setSelectedGateId] = useState<string>("");
  const [gateButtons, setGateButtons] = useState<GateButtonItem[]>([]);
  const [rules, setRules] = useState<RoutingRuleItem[]>([]);
  const [mailboxGroups, setMailboxGroups] = useState<number[]>([]);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Formularz reguły (nowa lub edytowana)
  const [editingRuleId, setEditingRuleId] = useState<number | null>(null);
  const [ruleButtonId, setRuleButtonId] = useState<string>("");
  const [ruleName, setRuleName] = useState("");
  const [priority, setPriority] = useState(10);
  const [days, setDays] = useState<number[]>([0, 1, 2, 3, 4]);
  const [startTime, setStartTime] = useState("08:00");
  const [endTime, setEndTime] = useState("16:00");
  const [channel, setChannel] = useState("");
  const [ruleEnabled, setRuleEnabled] = useState(true);
  const [steps, setSteps] = useState<RoutingStepItem[]>([]);

  // Symulator harmonogramu
  const [simButtonId, setSimButtonId] = useState<string>("");
  const [simUseDate, setSimUseDate] = useState(false);
  const [simDay, setSimDay] = useState(1);
  const [simDateIso, setSimDateIso] = useState("2026-11-11");
  const [simTime, setSimTime] = useState("10:30");
  const [simResult, setSimResult] = useState<SimulationResult | null>(null);

  const loadBase = async () => {
    setError(null);
    try {
      const [gList, grpList] = await Promise.all([
        apiRequest<GateAdminItem[]>("/api/admin/gates"),
        apiRequest<GroupItem[]>("/api/admin/groups"),
      ]);
      setGates(gList);
      setGroups(grpList);
      if (gList.length > 0 && !selectedGateId) {
        setSelectedGateId(gList[0].id);
      }
      if (grpList.length > 0 && steps.length === 0) {
        setSteps([{ delay_sec: 0, group_id: grpList[0].id }]);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd ładowania konfiguracji routingu");
    }
  };

  const loadGateRouting = async (gateId: string) => {
    if (!gateId) return;
    try {
      const [rList, mbRoutes, btnList] = await Promise.all([
        apiRequest<RoutingRuleItem[]>(`/api/admin/routing-rules?gate_id=${gateId}`),
        apiRequest<{ group_ids: number[] }>(`/api/admin/gates/${gateId}/mailbox-routes`),
        apiRequest<GateButtonItem[]>(`/api/admin/gates/${gateId}/buttons`).catch(() => []),
      ]);
      setRules(rList);
      setMailboxGroups(mbRoutes.group_ids);
      setGateButtons(btnList);
      setSimResult(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd pobierania reguł bramy");
    }
  };

  useEffect(() => {
    void loadBase();
  }, []);

  useEffect(() => {
    if (selectedGateId) {
      void loadGateRouting(selectedGateId);
    }
  }, [selectedGateId]);

  const resetRuleForm = () => {
    setEditingRuleId(null);
    setRuleButtonId("");
    setRuleName("");
    setPriority(10);
    setDays([0, 1, 2, 3, 4]);
    setStartTime("08:00");
    setEndTime("16:00");
    setChannel(`ring_${selectedGateId}`);
    setRuleEnabled(true);
    setSteps(groups.length > 0 ? [{ delay_sec: 0, group_id: groups[0].id }] : []);
  };

  const startEditRule = (r: RoutingRuleItem) => {
    setEditingRuleId(r.id);
    setRuleButtonId(r.button_id ?? "");
    setRuleName(r.name);
    setPriority(r.priority);
    setDays([...r.days_of_week]);
    setStartTime(r.start_time);
    setEndTime(r.end_time);
    setChannel(r.notification_channel);
    setRuleEnabled(r.enabled);
    setSteps(r.steps.map((s) => ({ delay_sec: s.delay_sec, group_id: s.group_id })));
  };

  const toggleDay = (d: number) => {
    setDays((prev) =>
      prev.includes(d) ? prev.filter((x) => x !== d) : [...prev, d].sort((a, b) => a - b)
    );
  };

  const formatButtonBadge = (buttonId: string | null) => {
    if (!buttonId) return "Ogólny (Wszyscy)";
    if (buttonId === "*") return "Wszystkie przyciski (*)";
    const found = gateButtons.find((b) => b.button_id === buttonId);
    return found ? `${found.display_name} (${buttonId})` : buttonId;
  };

  const handleSaveRule = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!selectedGateId || days.length === 0 || steps.length === 0) {
      setError("Wybierz co najmniej jeden dzień/święto oraz jeden krok kaskady.");
      return;
    }
    setError(null);
    setFeedback(null);
    const payload = {
      gate_id: selectedGateId,
      button_id: ruleButtonId || null,
      name: ruleName.trim(),
      priority,
      days_of_week: days,
      start_time: startTime,
      end_time: endTime,
      notification_channel: channel.trim(),
      enabled: ruleEnabled,
      steps: steps.map((s) => ({ delay_sec: Number(s.delay_sec), group_id: Number(s.group_id) })),
    };

    try {
      if (editingRuleId !== null) {
        await apiRequest(`/api/admin/routing-rules/${editingRuleId}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        setFeedback("Zaktualizowano regułę harmonogramu.");
      } else {
        await apiRequest("/api/admin/routing-rules", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        setFeedback("Dodano nową regułę harmonogramu.");
      }
      resetRuleForm();
      await loadGateRouting(selectedGateId);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd zapisu reguły");
    }
  };

  const handleSaveMailboxRoutes = async () => {
    if (!selectedGateId) return;
    setError(null);
    try {
      await apiRequest(`/api/admin/gates/${selectedGateId}/mailbox-routes`, {
        method: "PUT",
        body: JSON.stringify({ group_ids: mailboxGroups }),
      });
      setFeedback("Zapisano odbiorców powiadomień ze skrzynki na listy.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd zapisu odbiorców skrzynki");
    }
  };

  const handleSimulate = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!selectedGateId) return;
    setError(null);
    try {
      const res = await apiRequest<SimulationResult>("/api/admin/routing/simulate", {
        method: "POST",
        body: JSON.stringify({
          gate_id: selectedGateId,
          button_id: simButtonId || null,
          day_of_week: simDay,
          date_iso: simUseDate ? simDateIso : null,
          time_hhmm: simTime,
        }),
      });
      setSimResult(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd symulacji harmonogramu");
    }
  };

  const selectedGate = gates.find((g) => g.id === selectedGateId);

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Routing połączeń, przyciski i harmonogramy</h2>
          <p>
            Ustal kaskadę dzwonienia (grupa 1 → grupa 2 po N sek.) z obsługą polskich świąt
            ustawowych oraz wielu przycisków na jednej bramie.
          </p>
        </div>
      </div>

      {feedback && <div className="alert alert-success">{feedback}</div>}
      {error && <div className="alert alert-error">{error}</div>}

      <div className="tabs">
        {gates.map((g) => (
          <button
            key={g.id}
            type="button"
            className={`tab-btn ${selectedGateId === g.id ? "active" : ""}`}
            onClick={() => {
              setSelectedGateId(g.id);
              setEditingRuleId(null);
            }}
          >
            {g.display_name} ({g.id})
          </button>
        ))}
      </div>

      {selectedGate && (
        <>
          <div className="card">
            <h3>Aktywne reguły dla „{selectedGate.display_name}” (wg priorytetu)</h3>
            {rules.length === 0 ? (
              <p style={{ color: "var(--text-muted)", fontSize: 14 }}>
                Brak reguł czasowych — przycisk ogólny powiadomi wszystkie grupy z dostępem do bramy,
                a przyciski dedykowane swoje przypisane grupy z zakładki Bramy.
              </p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Priorytet</th>
                    <th>Przycisk</th>
                    <th>Nazwa reguły</th>
                    <th>Dni / Święta i godziny</th>
                    <th>Kaskada eskalacji</th>
                    <th>Kanał dźwięku</th>
                    <th>Akcje</th>
                  </tr>
                </thead>
                <tbody>
                  {rules.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <strong>#{r.priority}</strong>{" "}
                        {!r.enabled && <span className="badge badge-danger">Wył.</span>}
                      </td>
                      <td>
                        <span className="badge badge-info">{formatButtonBadge(r.button_id)}</span>
                      </td>
                      <td>{r.name}</td>
                      <td>
                        {r.days_of_week.map((d) => DAY_LABELS[d] ?? String(d)).join(", ")} <br />
                        <code>
                          {r.start_time} – {r.end_time}
                        </code>
                      </td>
                      <td>
                        {r.steps.map((s, idx) => (
                          <div key={idx} style={{ fontSize: 13 }}>
                            +{s.delay_sec}s → <strong>{s.group_name}</strong>
                          </div>
                        ))}
                      </td>
                      <td>
                        <code>{r.notification_channel || `ring_${r.gate_id}`}</code>
                      </td>
                      <td>
                        <div className="btn-row">
                          <button
                            className="btn btn-secondary btn-sm"
                            onClick={() => startEditRule(r)}
                          >
                            Edytuj
                          </button>
                          <button
                            className="btn btn-danger btn-sm"
                            onClick={() =>
                              void apiRequest(`/api/admin/routing-rules/${r.id}`, {
                                method: "DELETE",
                              }).then(() => loadGateRouting(selectedGateId))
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
            )}
          </div>

          <form className="card" onSubmit={(e) => void handleSaveRule(e)}>
            <h3>
              {editingRuleId !== null
                ? "Edytuj regułę harmonogramu"
                : "Dodaj regułę harmonogramu i kaskady"}
            </h3>
            <div className="form-grid">
              <div className="field">
                <label>Przycisk domofonu / odbiorca</label>
                <select
                  aria-label="Przycisk domofonu"
                  value={ruleButtonId}
                  onChange={(e) => setRuleButtonId(e.target.value)}
                >
                  <option value="">Dzwonek ogólny — Wszyscy (pin 13 / all_code)</option>
                  {gateButtons.map((b) => (
                    <option key={b.button_id} value={b.button_id}>
                      Przycisk: {b.display_name} ({b.button_id})
                    </option>
                  ))}
                  <option value="*">Wszystkie przyciski na tej bramie (*)</option>
                </select>
              </div>
              <div className="field">
                <label>Nazwa reguły (np. Godziny pracy biura)</label>
                <input
                  type="text"
                  required
                  value={ruleName}
                  onChange={(e) => setRuleName(e.target.value)}
                />
              </div>
              <div className="field">
                <label>Priorytet (mniejsza liczba = sprawdzana wcześniej)</label>
                <input
                  type="number"
                  min={0}
                  max={1000}
                  value={priority}
                  onChange={(e) => setPriority(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label>Od godziny</label>
                <input
                  type="time"
                  required
                  value={startTime}
                  onChange={(e) => setStartTime(e.target.value)}
                />
              </div>
              <div className="field">
                <label>Do godziny</label>
                <input
                  type="time"
                  required
                  value={endTime}
                  onChange={(e) => setEndTime(e.target.value)}
                />
              </div>
              <div className="field">
                <label>Kanał powiadomień Android (inny dzwonek)</label>
                <input
                  type="text"
                  placeholder={`ring_${selectedGateId}`}
                  value={channel}
                  onChange={(e) => setChannel(e.target.value)}
                />
              </div>
            </div>

            <div className="field">
              <label>Dni tygodnia oraz polskie święta ustawowe (dni wolne od pracy)</label>
              <div className="btn-row">
                <div className="pill-group">
                  {[0, 1, 2, 3, 4, 5, 6, 7].map((idx) => (
                    <button
                      type="button"
                      key={idx}
                      className={`day-pill ${idx === 7 ? "holiday-pill" : ""} ${
                        days.includes(idx) ? "selected" : ""
                      }`}
                      onClick={() => toggleDay(idx)}
                    >
                      {DAY_LABELS[idx]}
                    </button>
                  ))}
                </div>
              </div>
              <div className="btn-row" style={{ marginTop: 6 }}>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setDays([0, 1, 2, 3, 4])}
                >
                  Pn–Pt (robocze)
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setDays([5, 6])}
                >
                  Weekend
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setDays([5, 6, 7])}
                >
                  Weekend + Święta PL
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setDays([7])}
                >
                  Tylko Święta PL
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setDays([0, 1, 2, 3, 4, 5, 6, 7])}
                >
                  Cały tydzień (+ Święta)
                </button>
              </div>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                W polskie święta ustawowo wolne od pracy (w tym święta ruchome jak Wielkanoc/Boże Ciało
                oraz Wigilię 24.12) system traktuje dzień jako „Święta PL” zamiast zwykłego dnia roboczego.
              </span>
            </div>

            <div className="field">
              <label>Kaskada dzwonienia (kolejne grupy i opóźnienia w sekundach)</label>
              {steps.map((step, idx) => (
                <div className="step-row" key={idx}>
                  <span>Krok {idx + 1}: po</span>
                  <input
                    type="number"
                    min={0}
                    max={300}
                    style={{ width: 80 }}
                    aria-label={`Opóźnienie kroku ${idx + 1}`}
                    value={step.delay_sec}
                    onChange={(e) => {
                      const copy = [...steps];
                      copy[idx] = { ...copy[idx], delay_sec: Number(e.target.value) };
                      setSteps(copy);
                    }}
                  />
                  <span>sek. dzwoń do grupy:</span>
                  <select
                    aria-label={`Grupa kroku ${idx + 1}`}
                    value={step.group_id}
                    onChange={(e) => {
                      const copy = [...steps];
                      copy[idx] = { ...copy[idx], group_id: Number(e.target.value) };
                      setSteps(copy);
                    }}
                  >
                    {groups.map((grp) => (
                      <option key={grp.id} value={grp.id}>
                        {grp.name}
                      </option>
                    ))}
                  </select>
                  {steps.length > 1 && (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={() => setSteps(steps.filter((_, i) => i !== idx))}
                    >
                      Usuń krok
                    </button>
                  )}
                </div>
              ))}
              <div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    if (groups.length === 0) return;
                    const lastDelay = steps.length > 0 ? steps[steps.length - 1].delay_sec : -10;
                    setSteps([
                      ...steps,
                      { delay_sec: Math.max(0, lastDelay + 10), group_id: groups[0].id },
                    ]);
                  }}
                >
                  <Plus size={13} /> Dodaj kolejny krok eskalacji
                </button>
              </div>
            </div>

            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={ruleEnabled}
                onChange={(e) => setRuleEnabled(e.target.checked)}
              />
              Reguła aktywna
            </label>

            <div className="btn-row" style={{ marginTop: 12 }}>
              <button type="submit" className="btn btn-primary">
                {editingRuleId !== null ? "Zapisz zmiany w regule" : "Dodaj regułę"}
              </button>
              {editingRuleId !== null && (
                <button type="button" className="btn btn-secondary" onClick={resetRuleForm}>
                  Anuluj edycję
                </button>
              )}
            </div>
          </form>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 18 }}>
            <div className="card">
              <h3>Powiadomienia ze skrzynki na listy ({selectedGate.display_name})</h3>
              <p style={{ fontSize: 13.5, color: "var(--text-muted)" }}>
                Wybierz grupy, które otrzymają ciche powiadomienie i status poczty w aplikacji:
              </p>
              {groups.map((grp) => (
                <label className="checkbox-row" key={grp.id}>
                  <input
                    type="checkbox"
                    checked={mailboxGroups.includes(grp.id)}
                    onChange={() =>
                      setMailboxGroups((prev) =>
                        prev.includes(grp.id)
                          ? prev.filter((x) => x !== grp.id)
                          : [...prev, grp.id]
                      )
                    }
                  />
                  {grp.name}
                </label>
              ))}
              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ marginTop: 10 }}
                onClick={() => void handleSaveMailboxRoutes()}
              >
                Zapisz odbiorców skrzynki
              </button>
            </div>

            <form className="card" onSubmit={(e) => void handleSimulate(e)}>
              <h3>Symulator harmonogramu i świąt</h3>
              <div className="field">
                <label>Testowany przycisk na bramie</label>
                <select
                  value={simButtonId}
                  onChange={(e) => setSimButtonId(e.target.value)}
                >
                  <option value="">Dzwonek ogólny — Wszyscy</option>
                  {gateButtons.map((b) => (
                    <option key={b.button_id} value={b.button_id}>
                      {b.display_name} ({b.button_id})
                    </option>
                  ))}
                </select>
              </div>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={simUseDate}
                  onChange={(e) => setSimUseDate(e.target.checked)}
                />
                Sprawdź konkretną datę z kalendarza (automatyczne wykrywanie świąt PL)
              </label>

              <div className="form-grid">
                {simUseDate ? (
                  <div className="field">
                    <label>Data kalendarzowa</label>
                    <input
                      type="date"
                      value={simDateIso}
                      onChange={(e) => setSimDateIso(e.target.value)}
                    />
                  </div>
                ) : (
                  <div className="field">
                    <label>Dzień / Święto</label>
                    <select value={simDay} onChange={(e) => setSimDay(Number(e.target.value))}>
                      {FULL_DAY_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
                <div className="field">
                  <label>Godzina</label>
                  <input
                    type="time"
                    value={simTime}
                    onChange={(e) => setSimTime(e.target.value)}
                  />
                </div>
              </div>
              <button type="submit" className="btn btn-secondary btn-sm">
                <Play size={13} /> Sprawdź kto zadzwoni
              </button>

              {simResult && (
                <div
                  data-testid="simulation-output"
                  style={{
                    marginTop: 14,
                    padding: 12,
                    background: "var(--surface-alt)",
                    borderRadius: 8,
                    fontSize: 13.5,
                  }}
                >
                  {simResult.holiday_name && (
                    <div style={{ color: "#b91c1c", fontWeight: 600, marginBottom: 4 }}>
                      Święto ustawowe PL: {simResult.holiday_name}
                    </div>
                  )}
                  <div>
                    Dopasowana reguła: <strong>{simResult.matched_rule_name}</strong>
                  </div>
                  <div>
                    Kanał powiadomień: <code>{simResult.notification_channel}</code>
                  </div>
                  <div style={{ marginTop: 8 }}>
                    {simResult.waves.map((w, idx) => (
                      <div key={idx}>
                        • Po <strong>{w.delay_sec} s</strong> → grupa{" "}
                        <strong>{w.group_name}</strong> (telefony:{" "}
                        {w.devices.length > 0
                          ? w.devices.map((d) => d.user_name).join(", ")
                          : "brak aktywnych telefonów z dostępem do tej bramy"}
                        )
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </form>
          </div>
        </>
      )}
    </div>
  );
}
