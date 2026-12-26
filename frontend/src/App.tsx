import { FormEvent, useEffect, useState } from "react";
import {
  Clock,
  DoorOpen,
  FileText,
  LayoutDashboard,
  LogOut,
  Settings,
  Smartphone,
  Users,
} from "lucide-react";
import { apiRequest } from "./api";
import { PasswordInput } from "./components/PasswordInput";
import { DashboardView } from "./views/DashboardView";
import { DevicesView } from "./views/DevicesView";
import { GatesView } from "./views/GatesView";
import { GroupsView } from "./views/GroupsView";
import { RoutingView } from "./views/RoutingView";
import { LogsView, SettingsView } from "./views/SettingsAndLogsView";

type TabId =
  | "dashboard"
  | "gates"
  | "groups"
  | "devices"
  | "routing"
  | "settings"
  | "logs";

/**
 * Root Admin Panel shell handling cookie-based administrator authentication
 * and top-level navigation between operational views.
 */
export function App() {
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  const [activeTab, setActiveTab] = useState<TabId>("dashboard");
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);

  useEffect(() => {
    apiRequest("/api/admin/me")
      .then(() => setAuthenticated(true))
      .catch(() => setAuthenticated(false));
  }, []);

  const handleLogin = async (ev: FormEvent) => {
    ev.preventDefault();
    setLoginError(null);
    try {
      await apiRequest("/api/admin/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      setPassword("");
      setAuthenticated(true);
    } catch (e) {
      setLoginError(e instanceof Error ? e.message : "Błąd logowania");
    }
  };

  const handleLogout = async () => {
    await apiRequest("/api/admin/logout", { method: "POST" }).catch(() => undefined);
    setAuthenticated(false);
  };

  if (authenticated === null) {
    return (
      <div className="login-wrap">
        <div>Ładowanie panelu Centrali...</div>
      </div>
    );
  }

  if (!authenticated) {
    return (
      <div className="login-wrap">
        <form className="card login-card" onSubmit={(e) => void handleLogin(e)}>
          <h2 style={{ marginTop: 0 }}>Centrala Domofonu</h2>
          <p style={{ color: "var(--text-muted)", fontSize: 13.5 }}>
            Zaloguj się do lokalnego Panelu Administratora (LAN).
          </p>
          {loginError && <div className="alert alert-error">{loginError}</div>}
          <div className="field">
            <label htmlFor="admin-password">Hasło administratora</label>
            <PasswordInput
              id="admin-password"
              required
              autoFocus
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" style={{ width: "100%" }}>
            Zaloguj się
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <h1>Doorbell Central</h1>
          <span>Panel Administratora LAN</span>
        </div>

        <nav className="nav-list">
          <button
            className={`nav-btn ${activeTab === "dashboard" ? "active" : ""}`}
            onClick={() => setActiveTab("dashboard")}
          >
            <LayoutDashboard size={17} /> Pulpit
          </button>
          <button
            className={`nav-btn ${activeTab === "gates" ? "active" : ""}`}
            onClick={() => setActiveTab("gates")}
          >
            <DoorOpen size={17} /> Bramy
          </button>
          <button
            className={`nav-btn ${activeTab === "groups" ? "active" : ""}`}
            onClick={() => setActiveTab("groups")}
          >
            <Users size={17} /> Grupy i dostęp
          </button>
          <button
            className={`nav-btn ${activeTab === "devices" ? "active" : ""}`}
            onClick={() => setActiveTab("devices")}
          >
            <Smartphone size={17} /> Telefony i QR
          </button>
          <button
            className={`nav-btn ${activeTab === "routing" ? "active" : ""}`}
            onClick={() => setActiveTab("routing")}
          >
            <Clock size={17} /> Harmonogramy
          </button>
          <button
            className={`nav-btn ${activeTab === "settings" ? "active" : ""}`}
            onClick={() => setActiveTab("settings")}
          >
            <Settings size={17} /> Ustawienia
          </button>
          <button
            className={`nav-btn ${activeTab === "logs" ? "active" : ""}`}
            onClick={() => setActiveTab("logs")}
          >
            <FileText size={17} /> Historia zdarzeń
          </button>
        </nav>

        <button className="nav-btn" onClick={() => void handleLogout()}>
          <LogOut size={17} /> Wyloguj
        </button>
      </aside>

      <main className="main-area">
        {activeTab === "dashboard" && <DashboardView />}
        {activeTab === "gates" && <GatesView />}
        {activeTab === "groups" && <GroupsView />}
        {activeTab === "devices" && <DevicesView />}
        {activeTab === "routing" && <RoutingView />}
        {activeTab === "settings" && <SettingsView />}
        {activeTab === "logs" && <LogsView />}
      </main>
    </div>
  );
}
