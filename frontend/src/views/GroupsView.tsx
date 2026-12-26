import { FormEvent, useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { apiRequest } from "../api";
import { GateAdminItem, GroupItem } from "../types";

/**
 * User group administration view controlling per-gate visibility, live preview access,
 * and direct-unlock privileges (`can_open_without_ring`).
 */
export function GroupsView() {
  const [groups, setGroups] = useState<GroupItem[]>([]);
  const [gates, setGates] = useState<GateAdminItem[]>([]);
  const [editing, setEditing] = useState<GroupItem | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [canOpenWithoutRing, setCanOpenWithoutRing] = useState(false);
  const [selectedGates, setSelectedGates] = useState<string[]>([]);

  const load = async () => {
    setError(null);
    try {
      const [grpList, gateList] = await Promise.all([
        apiRequest<GroupItem[]>("/api/admin/groups"),
        apiRequest<GateAdminItem[]>("/api/admin/gates"),
      ]);
      setGroups(grpList);
      setGates(gateList);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd pobierania grup");
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const toggleGate = (list: string[], gateId: string): string[] =>
    list.includes(gateId) ? list.filter((g) => g !== gateId) : [...list, gateId];

  const handleCreate = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    try {
      await apiRequest("/api/admin/groups", {
        method: "POST",
        body: JSON.stringify({
          name: name.trim(),
          description: desc.trim(),
          can_open_without_ring: canOpenWithoutRing,
          gate_ids: selectedGates,
        }),
      });
      setName("");
      setDesc("");
      setCanOpenWithoutRing(false);
      setSelectedGates([]);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Nie udało się utworzyć grupy");
    }
  };

  const handleUpdate = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!editing) return;
    setError(null);
    try {
      await apiRequest(`/api/admin/groups/${editing.id}`, {
        method: "PUT",
        body: JSON.stringify({
          name: editing.name.trim(),
          description: editing.description.trim(),
          can_open_without_ring: editing.can_open_without_ring,
          gate_ids: editing.gate_ids,
        }),
      });
      setEditing(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd zapisu grupy");
    }
  };

  const handleDelete = async (id: number, grpName: string) => {
    if (!window.confirm(`Usunąć grupę „${grpName}”?`)) return;
    try {
      await apiRequest(`/api/admin/groups/${id}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Błąd usuwania grupy");
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Grupy użytkowników i dostęp do bram</h2>
          <p>
            Przypisanie bram do grupy określa, które bramy członek widzi w aplikacji, odbiera oraz
            może podglądać na żywo po WebRTC.
          </p>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      <div className="card">
        <h3>Istniejące grupy</h3>
        <table>
          <thead>
            <tr>
              <th>Nazwa grupy</th>
              <th>Opis</th>
              <th>Dostępne bramy (w tym podgląd wideo)</th>
              <th>Otwieranie bez dzwonka</th>
              <th>Akcje</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((grp) => (
              <tr key={grp.id}>
                <td>
                  <strong>{grp.name}</strong>
                </td>
                <td>{grp.description || "—"}</td>
                <td>
                  {grp.gate_ids.length === 0 ? (
                    <span className="badge badge-danger">Brak dostępu</span>
                  ) : (
                    <div className="pill-group">
                      {grp.gate_ids.map((gid) => (
                        <span className="badge badge-info" key={gid}>
                          {gid}
                        </span>
                      ))}
                    </div>
                  )}
                </td>
                <td>
                  <span
                    className={`badge ${
                      grp.can_open_without_ring ? "badge-success" : "badge-neutral"
                    }`}
                  >
                    {grp.can_open_without_ring ? "Dozwolone" : "Tylko podczas dzwonka"}
                  </span>
                </td>
                <td>
                  <div className="btn-row">
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => setEditing({ ...grp })}
                    >
                      Edytuj
                    </button>
                    <button
                      className="btn btn-danger btn-sm"
                      onClick={() => void handleDelete(grp.id, grp.name)}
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

      {editing && (
        <form className="card" onSubmit={(e) => void handleUpdate(e)}>
          <h3>Edycja grupy: {editing.name}</h3>
          <div className="form-grid">
            <div className="field">
              <label>Nazwa grupy</label>
              <input
                type="text"
                required
                value={editing.name}
                onChange={(e) => setEditing({ ...editing, name: e.target.value })}
              />
            </div>
            <div className="field">
              <label>Opis</label>
              <input
                type="text"
                value={editing.description}
                onChange={(e) => setEditing({ ...editing, description: e.target.value })}
              />
            </div>
          </div>

          <div className="field">
            <label>Dostępne bramy (widoczność, odbiór i podgląd na żywo)</label>
            <div className="btn-row">
              {gates.map((g) => (
                <label className="checkbox-row" key={g.id} style={{ marginRight: 14 }}>
                  <input
                    type="checkbox"
                    checked={editing.gate_ids.includes(g.id)}
                    onChange={() =>
                      setEditing({
                        ...editing,
                        gate_ids: toggleGate(editing.gate_ids, g.id),
                      })
                    }
                  />
                  {g.display_name} (<code>{g.id}</code>)
                </label>
              ))}
            </div>
          </div>

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={editing.can_open_without_ring}
              onChange={(e) =>
                setEditing({ ...editing, can_open_without_ring: e.target.checked })
              }
            />
            Pozwól członkom grupy otwierać przypisane bramy z ekranu głównego bez dzwonka
          </label>

          <div className="btn-row" style={{ marginTop: 12 }}>
            <button type="submit" className="btn btn-primary">
              Zapisz grupę
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setEditing(null)}>
              Anuluj
            </button>
          </div>
        </form>
      )}

      <form className="card" onSubmit={(e) => void handleCreate(e)}>
        <h3>Utwórz nową grupę</h3>
        <div className="form-grid">
          <div className="field">
            <label>Nazwa grupy (np. Biuro, Domownicy)</label>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Opis (opcjonalnie)</label>
            <input type="text" value={desc} onChange={(e) => setDesc(e.target.value)} />
          </div>
        </div>

        <div className="field">
          <label>Przypisz dostęp do bram</label>
          <div className="btn-row">
            {gates.map((g) => (
              <label className="checkbox-row" key={g.id} style={{ marginRight: 14 }}>
                <input
                  type="checkbox"
                  checked={selectedGates.includes(g.id)}
                  onChange={() => setSelectedGates(toggleGate(selectedGates, g.id))}
                />
                {g.display_name} (<code>{g.id}</code>)
              </label>
            ))}
          </div>
        </div>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={canOpenWithoutRing}
            onChange={(e) => setCanOpenWithoutRing(e.target.checked)}
          />
          Pozwól na otwieranie przypisanych bram w dowolnym momencie (bez dzwonka)
        </label>

        <button type="submit" className="btn btn-primary" style={{ marginTop: 10 }}>
          <Plus size={15} /> Dodaj grupę
        </button>
      </form>
    </div>
  );
}
