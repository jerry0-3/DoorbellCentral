import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PasswordInput } from "../components/PasswordInput";
import { formatLocalDateTime } from "../utils";
import { DevicesView } from "../views/DevicesView";
import { RoutingView } from "../views/RoutingView";
import { SettingsView } from "../views/SettingsAndLogsView";

describe("DoorbellCentral Admin UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("toggles plain-text password visibility and validates password confirmation", async () => {
    render(<PasswordInput id="test-pw" defaultValue="tajne123" />);
    const input = document.getElementById("test-pw") as HTMLInputElement;
    expect(input.type).toBe("password");

    await userEvent.click(screen.getByRole("button", { name: /Pokaż hasło/i }));
    expect(input.type).toBe("text");

    await userEvent.click(screen.getByRole("button", { name: /Ukryj hasło/i }));
    expect(input.type).toBe("password");

    // Walidacja potwierdzenia nowego hasła w SettingsView
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            open_policy: "strict",
            lease_ttl_sec: 15,
            ntfy_broker_url: "http://10.47.34.96:8080",
            central_public_url: "",
            effective_central_url: "http://10.47.34.48:8000",
          }),
          { status: 200 }
        )
      )
    );

    render(<SettingsView />);
    const newPw = await screen.findByLabelText(/^Nowe hasło/i);
    const confirmPw = screen.getByLabelText(/^Powtórz nowe hasło/i);

    await userEvent.type(newPw, "haslo123");
    await userEvent.type(confirmPw, "innehaslo");

    expect(screen.getByText(/Wpisane nowe hasła różnią się od siebie/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Zmień hasło/i })).toBeDisabled();
  });

  it("formats UTC timestamps into local date/time strings", () => {
    const formatted = formatLocalDateTime("2026-12-22T12:30:45+00:00");
    expect(formatted).toMatch(/22\.12\.2026/);
    expect(formatLocalDateTime(null)).toBe("—");
  });

  it("generates a local QR pairing code with Centrala and external NTFY URLs", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/admin/devices") {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url === "/api/admin/groups") {
        return new Response(
          JSON.stringify([
            {
              id: 1,
              name: "Domownicy",
              description: "",
              can_open_without_ring: true,
              gate_ids: ["przod", "tyl"],
            },
          ]),
          { status: 200 }
        );
      }
      if (url === "/api/admin/pairing-tokens" && (!init || !init.method || init.method === "GET")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url === "/api/admin/pairing-tokens" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            code: "ABCD-2345",
            suggested_user_name: "Ania",
            group_ids: [1],
            created_at: "2026-12-22T12:00:00+00:00",
            expires_at: "2026-12-22T13:00:00+00:00",
            used_at: null,
            qr_payload: {
              central_url: "http://10.47.34.48:8000",
              pairing_code: "ABCD-2345",
              suggested_name: "Ania",
              ntfy_url: "http://10.47.34.96:8080",
            },
          }),
          { status: 201 }
        );
      }
      return new Response("Not Found", { status: 404 });
    });

    vi.stubGlobal("fetch", fetchMock);

    render(<DevicesView />);
    const nameInput = await screen.findByPlaceholderText("np. Ania");
    await userEvent.type(nameInput, "Ania");
    await userEvent.click(screen.getByRole("button", { name: /Wygeneruj kod i QR/i }));

    const qrBox = await screen.findByTestId("qr-pairing-box");
    expect(qrBox).toHaveTextContent("ABCD-2345");
    expect(qrBox).toHaveTextContent("http://10.47.34.96:8080");
    expect(qrBox.querySelector("svg")).not.toBeNull();
  });

  it("renders Polish Holidays button, multi-button selector, and runs schedule simulator", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/admin/gates") {
        return new Response(
          JSON.stringify([
            {
              id: "tyl",
              display_name: "Brama tył",
              ring_timeout_sec: 45,
              transfer_timeout_sec: 20,
              auto_hangup_after_open_sec: 3,
              transfer_fallback_to_caller: true,
              mailbox_enabled: false,
              mailbox_has_mail: false,
              mailbox_updated_at: null,
              enabled: true,
              created_at: "2026-12-22T12:00:00+00:00",
              online: true,
              last_seen_at: null,
              mailbox_group_ids: [],
              active_call: null,
            },
          ]),
          { status: 200 }
        );
      }
      if (url === "/api/admin/groups") {
        return new Response(
          JSON.stringify([
            { id: 1, name: "Biuro", description: "", can_open_without_ring: false, gate_ids: ["tyl"] },
            { id: 2, name: "Domownicy", description: "", can_open_without_ring: true, gate_ids: ["tyl"] },
          ]),
          { status: 200 }
        );
      }
      if (url === "/api/admin/gates/tyl/buttons") {
        return new Response(
          JSON.stringify([
            {
              gate_id: "tyl",
              button_id: "pietro_1",
              display_name: "Pierwsze piętro",
              serial_code_hint: "000000000001",
              group_ids: [2],
              groups: [{ id: 2, name: "Domownicy" }],
            },
          ]),
          { status: 200 }
        );
      }
      if (url.startsWith("/api/admin/routing-rules")) {
        return new Response(
          JSON.stringify([
            {
              id: 10,
              gate_id: "tyl",
              button_id: null,
              name: "Weekendy i Święta",
              priority: 10,
              days_of_week: [5, 6, 7],
              start_time: "00:00",
              end_time: "23:59",
              notification_channel: "ring_tyl",
              enabled: true,
              steps: [{ step_order: 0, delay_sec: 0, group_id: 2, group_name: "Domownicy" }],
            },
          ]),
          { status: 200 }
        );
      }
      if (url === "/api/admin/gates/tyl/mailbox-routes") {
        return new Response(JSON.stringify({ gate_id: "tyl", group_ids: [] }), { status: 200 });
      }
      if (url === "/api/admin/routing/simulate" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            gate_id: "tyl",
            button_id: null,
            target_display_name: null,
            effective_day: 7,
            holiday_name: "Narodowe Święto Niepodległości",
            matched_rule_id: 10,
            matched_rule_name: "Weekendy i Święta",
            notification_channel: "ring_tyl",
            waves: [
              { delay_sec: 0, group_id: 2, group_name: "Domownicy", devices: [{ device_id: "d2", user_name: "Ania" }] },
            ],
          }),
          { status: 200 }
        );
      }
      return new Response("Not Found", { status: 404 });
    });

    vi.stubGlobal("fetch", fetchMock);

    render(<RoutingView />);
    await waitFor(() => expect(screen.getByText("Weekendy i Święta")).toBeInTheDocument());

    // Przycisk polskich świąt jest widoczny i klikalny obok dni tygodnia
    const holidayBtn = screen.getByRole("button", { name: "Święta PL" });
    expect(holidayBtn).toBeInTheDocument();
    await userEvent.click(holidayBtn);
    expect(holidayBtn).toHaveClass("selected");

    await userEvent.click(screen.getByRole("button", { name: /Sprawdź kto zadzwoni/i }));
    const simBox = await screen.findByTestId("simulation-output");
    expect(simBox).toHaveTextContent("Narodowe Święto Niepodległości");
    expect(simBox).toHaveTextContent("Ania");
  });
});
