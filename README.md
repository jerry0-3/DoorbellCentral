# DoorbellCentral — LAN-Only Smart Intercom Coordinator & Admin Panel

**DoorbellCentral** is a self-hosted, privacy-first central coordinator for a multi-gate smart video intercom system operating **100% inside a local area network (LAN)** with zero cloud dependencies. Built with **Python 3.12 (FastAPI)**, **SQLite (WAL)**, **LiveKit SFU (WebRTC)**, **UnifiedPush (NTFY)**, and a **React + TypeScript** Web Admin Panel, it orchestrates real-time audio/video calls, race-free gate unlocking, cascade schedules with Polish statutory holidays, multi-button intercom routing, and mailbox status tracking across embedded Linux gate units and native Android clients.

---

## System Ecosystem

| Repository | Role | Stack |
| :--- | :--- | :--- |
| **DoorbellCentral** *(this repo)* | Central FSM coordinator, WebRTC SFU orchestration, Admin SPA, SQLite DB | Python 3.12, FastAPI, aiosqlite, LiveKit SFU, React 19, TypeScript, Vite, Docker (ARM64/x86_64) |
| **Doorbell** (`gate_client` + `auth_server`) | Embedded Linux gate SBC agent & encrypted RFID authorization server | Python, libgpiod v2, OpenCV V4L2, LiveKit Python SDK, PipeWire WebRTC AEC3, AES-256-GCM TCP |
| **Android Doorbell** (`pl.home.doorbell`) | Native mobile client with zero-idle-battery push wake-up & WebRTC video | Kotlin, Jetpack Compose, Material 3, LiveKit Android SDK, UnifiedPush, CameraX + ZXing |

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Gates["Embedded Gate Units (ARM64 Linux)"]
        G1["Gate 1 (gate_client)\nGPIO • USB Camera • UART"]
        G2["Gate 2 (gate_client)\nGPIO • USB Camera • Mailbox"]
    end

    subgraph Central["DoorbellCentral Host (Docker Engine — LAN Only)"]
        API["FastAPI Backend + React SPA\nPer-Gate FSM • Lease Watchdog • SQLite"]
        LK["LiveKit SFU\nWebRTC Media Router (LAN ICE)"]
    end

    NTFY["External LAN NTFY Broker\nUnifiedPush Delivery"]
    Phones["Android Clients\n(pl.home.doorbell)"]
    Admin["Web Browser\nAdmin Panel SPA"]

    G1 <-->|"Persistent WebSocket + HTTP Snapshot"| API
    G2 <-->|"Persistent WebSocket + HTTP Snapshot"| API
    G1 <-->|"WebRTC Audio/Video (on-demand)"| LK
    G2 <-->|"WebRTC Audio/Video (on-demand)"| LK
    API -->|"Signed LiveKit JWT / Webhook"| LK
    API -->|"UnifiedPush HTTP POST"| NTFY
    NTFY -->|"Instant Push Wake-Up"| Phones
    Phones <-->|"REST API (Bearer Token)"| API
    Phones <-->|"WebRTC Audio/Video"| LK
    Admin <-->|"Admin REST API (HttpOnly JWT)"| API
```

---

## Core Engineering Highlights

### 1. Per-Gate Finite State Machine (FSM) & Concurrency Safety
Every registered gate operates its own independent FSM protected by a dedicated `asyncio.Lock`, guaranteeing that parallel rings on different gates never block each other while concurrent taps from multiple household phones are strictly serialized.

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> RINGING : Physical GPIO or UART Button Press
    IDLE --> PREVIEW : Mobile On-Demand Preview
    PREVIEW --> RINGING : Physical Visitor Preempts Preview
    PREVIEW --> IDLE : Hangup / Watchdog / LiveKit Disconnect

    RINGING --> CLAIMED : First Mobile Client Claims (Atomic Owner Token)
    RINGING --> IDLE : Background Unlock / Ring Timeout (MISSED)

    CLAIMED --> TRANSFERRING : Owner Transfers to Device or Group
    CLAIMED --> IDLE : Hangup / Auto-Hangup After Unlock / Lease Expired

    TRANSFERRING --> CLAIMED : Target Claims Call
    TRANSFERRING --> IDLE : Transfer Timeout (optional fallback to caller)
```

- **Atomic Ownership & Race-Condition Protection**: Claiming a call issues a cryptographic `owner_token`. Subsequent claim/open attempts from other phones receive `409 Conflict` with the active owner's name (configurable `strict` vs `loose` open policy).
- **Replay Protection**: Recently ended `call_id` records are retained in a bounded LRU cache so stale notification taps return `410 Gone` instead of accidentally unlocking the gate later.
- **Lease Watchdog + LiveKit Webhooks**: Active sessions require periodic mobile heartbeats (default `15 s` TTL) and listen to signed LiveKit `participant_left` webhooks, automatically releasing gate camera/audio hardware if a phone loses Wi-Fi or battery.

### 2. Cascade Routing, Multi-Button Intercom & Polish Statutory Holidays
- **Timed Escalation Waves**: Route calls to Group A immediately (`+0 s`), escalate to Group B after `+10 s`, etc., with per-rule Android notification channels (distinct ringtones for front gate, rear gate, or office hours).
- **Multi-Button Gate Targets**: A single physical gate unit can ring either **All** (`POST /internal/gates/{gate_id}/ring`) or dedicated apartment/floor targets (`POST /internal/gates/{gate_id}/ring/{target_id}`, e.g. `pietro_1`, `pietro_2`). Targeted calls are strictly isolated to their configured recipient groups/schedules and display labels such as `Brama główna — Pierwsze piętro`.
- **Offline Polish Statutory Holiday Engine**: Built-in algorithmic calculation (Meeus/Jones/Butcher Easter algorithm, including movable feasts like Easter Monday / Corpus Christi and Christmas Eve Dec 24 from 2025+) maps statutory holidays to day code `7` (`Święta PL`), automatically overriding weekday office schedules.

### 3. Strictly LAN-Only Privacy & Security
- Zero external internet dependencies: LiveKit runs with `use_external_ip: false` (no STUN/TURN), Admin Panel bundles all assets locally (no CDNs or external fonts), and push delivery uses a self-hosted LAN NTFY broker.
- Scrypt salted password hashing for Admin credentials, HttpOnly `SameSite=Lax` Admin JWT cookies, SHA-256 hashed Bearer tokens for mobile devices and gates, constant-time secret verification (`hmac.compare_digest`), and single-use expiring QR pairing tokens.
- All audit logs are persisted in **UTC ISO-8601** in SQLite and automatically rendered in the administrator's local timezone in the browser.

---

## Project Structure

```text
DoorbellCentral/
├── backend/
│   ├── app/
│   │   ├── main.py           # FastAPI app lifespan, router mounting, static SPA serving
│   │   ├── config.py         # Environment-based bootstrap configuration
│   │   ├── db.py             # Async SQLite (WAL) schema, migrations, backup export/import
│   │   ├── fsm.py            # Per-gate CallCoordinator FSM & Lease Watchdog
│   │   ├── routing.py        # Cascade schedule & multi-button resolution engine
│   │   ├── holidays.py       # Offline Polish statutory public holiday calculator
│   │   ├── gate_hub.py       # Active gate WebSocket registry & command dispatcher
│   │   ├── push.py           # Async UnifiedPush HTTP dispatcher (LAN NTFY)
│   │   ├── webrtc.py         # LiveKit HS256 JWT issuer & webhook SHA-256 verifier
│   │   ├── security.py       # Scrypt, SHA-256 token hashing, Admin JWT, pairing codes
│   │   ├── models.py         # Pydantic v2 request/response contracts
│   │   └── api/
│   │       ├── admin.py      # Web Admin Panel REST endpoints (/api/admin/*)
│   │       ├── mobile.py     # Android client REST endpoints (/api/*)
│   │       ├── internal.py   # Gate WebSocket/HTTP & LiveKit webhook (/internal/*)
│   │       └── deps.py       # Auth & DI dependencies
│   └── tests/                # Pytest async unit & integration test suite
├── frontend/
│   └── src/
│       ├── App.tsx           # Cookie-authenticated Admin SPA shell
│       ├── api.ts            # Fetch wrapper with structured FastAPI error handling
│       ├── utils.ts          # UTC-to-local browser datetime formatting
│       ├── components/       # Reusable UI components (e.g., PasswordInput with visibility toggle)
│       └── views/            # Dashboard, Gates & Buttons, Groups, Devices & QR, Routing, Settings & Logs
├── docker-compose.yml        # 2-container LAN stack (centrala + livekit)
├── Dockerfile                # Multi-stage build (Node 22 frontend -> Python 3.12-slim backend)
├── livekit.yaml              # LAN-only LiveKit SFU configuration
└── .env.example              # Bootstrap environment template
```

---

## Deployment (Docker Engine — ARM64 / x86_64)

DoorbellCentral is packaged as a 2-container Docker Compose stack (`centrala` + `livekit`) that connects to your existing LAN NTFY broker.

### 1. Configure Environment Variables
```bash
cp .env.example .env
```

Edit `.env` with your Docker host's LAN IP and strong generated LiveKit credentials:
```env
CENTRAL_LAN_IP=10.47.34.48
CENTRAL_PORT=8000
ADMIN_INITIAL_PASSWORD=choose_a_strong_password
LIVEKIT_API_KEY=doorbell_lk_key
LIVEKIT_API_SECRET=replace_with_32_plus_random_characters
LIVEKIT_PORT=7880
NTFY_BROKER_URL=http://10.47.34.96:8080
```

> Generate a random `LIVEKIT_API_SECRET` on Linux with `openssl rand -hex 24`.

### 2. Build & Start Services
```bash
docker compose up -d --build
```

### 3. Open the Admin Panel
Navigate to `http://<CENTRAL_LAN_IP>:8000` in any browser on your LAN and sign in with `ADMIN_INITIAL_PASSWORD` (change it immediately in **Ustawienia**, where password confirmation and visibility toggle are enforced).

All operational settings (gates, shared secrets, multi-button mappings, user groups, per-gate access, cascade schedules, mailbox routes, and JSON configuration backups) are managed directly through the browser UI and persisted in `./data/central.db`.

---

## API Overview

| Scope | Endpoint Examples | Auth Mechanism |
| :--- | :--- | :--- |
| **Gate Control** | `WS /internal/gates/{gate_id}/ws`, `POST /internal/gates/{gate_id}/ring`, `POST /internal/gates/{gate_id}/ring/{target_id}`, `POST /internal/gates/{gate_id}/mailbox`, `POST /internal/gates/{gate_id}/ping` | `X-Gate-Secret` header |
| **LiveKit SFU** | `POST /internal/livekit/webhook` | Signed LiveKit JWT + SHA-256 body checksum |
| **Mobile Client** | `POST /api/devices/register`, `GET /api/gates/status`, `POST /api/calls/{id}/claim`, `POST /api/calls/{id}/open`, `POST /api/calls/{id}/transfer`, `POST /api/calls/{id}/heartbeat`, `POST /api/calls/{id}/hangup`, `POST /api/gates/{id}/preview`, `POST /api/gates/{id}/unlock` | `Authorization: Bearer <token>` |
| **Admin Panel** | `POST /api/admin/login`, `GET /api/admin/dashboard`, CRUD `/api/admin/{gates,groups,devices,pairing-tokens,routing-rules}`, `POST /api/admin/routing/simulate`, `GET/POST /api/admin/backup/{export,import}`, `GET /api/admin/logs` | HttpOnly `doorbell_admin_session` JWT cookie |

---

## Interactive Browser-Based Testing & Diagnostics

DoorbellCentral includes built-in live verification tools directly inside the Web Admin Panel so every part of the system can be validated interactively from a browser without editing files or physically walking out to the gate.

### 1. Live Gate Relay & Simulated Doorbell Rings (**Pulpit / Dashboard**)
Open `http://<CENTRAL_LAN_IP>:8000` → **Pulpit**:
- **Connection & FSM Telemetry**: Verify each gate shows `Połączona (WS)`, live call state (`IDLE` / `RINGING` / `CLAIMED` / `PREVIEW`), and real-time mailbox occupancy (`Pusta` vs `Nowa korespondencja`).
- **Test otwarcia zamka** (`POST /api/admin/gates/{gate_id}/test-unlock`): Sends an immediate `unlock` command over the gate's WebSocket to actuate the physical lock relay and reports whether the gate was online to receive it.
- **Symuluj dzwonek (Wszyscy)** & **Per-Button Ring Buttons** (`POST /api/admin/gates/{gate_id}/test-ring`): Triggers a real FSM `RINGING` session (either general or for any configured apartment/floor button such as `Pierwsze piętro`). Use this to test:
  - Instant UnifiedPush wake-up on target phones (and confirm excluded groups do *not* ring).
  - Cascade escalation delays (watch wave 2 phones ring after the configured delay).
  - Claiming / answering a call and observing the Dashboard badge transition `IDLE → RINGING → CLAIMED (User) → IDLE`.

### 2. Dry-Run Schedule, Escalation & Polish Holiday Simulator (**Harmonogramy**)
Navigate to **Harmonogramy** → select a gate tab → scroll to **Symulator harmonogramu i świąt** (`POST /api/admin/routing/simulate`):
1. Select the **button** to test (general `Wszyscy` or a specific multi-button target).
2. Either pick a **day of week / `Święto ustawowe (PL)`**, or enable **Sprawdź konkretną datę z kalendarza** and pick any calendar date (e.g. `2026-11-11` Independence Day, `2026-06-04` Corpus Christi, or `2026-12-24` Wigilia).
3. Enter a **time** (e.g. `10:30` or `22:15`) and click **Sprawdź kto zadzwoni**.
4. Inspect the dry-run output without sending any push notifications:
   - Detected Polish statutory holiday banner (if applicable),
   - Matched routing rule name and Android notification channel,
   - Exact escalation timeline (`+0 s → Group A`, `+10 s → Group B`) and the resolved list of paired phones eligible for each wave.

### 3. UnifiedPush Delivery & QR Pairing Verification (**Telefony i QR**)
Navigate to **Telefony i QR**:
- **Generate QR Pairing Code**: Select user groups and click **Wygeneruj kod i QR** to display a scannable offline QR code containing `central_url`, `pairing_code`, `suggested_name`, and `ntfy_url`.
- **Test Push** (`POST /api/admin/devices/{device_id}/test-push`): Click **Test Push** next to any paired phone to verify end-to-end delivery through the external LAN NTFY broker; the target Android phone immediately posts a silent `"Test UnifiedPush"` confirmation notification.

### 4. Multi-Button & Gate Secret Provisioning (**Bramy**)
Navigate to **Bramy**:
- Rotate or generate a gate's `shared_secret` and copy the ready-to-paste `central` JSON snippet for `gate_client/config.local.json`.
- Define dedicated intercom buttons (`button_id`, display label, 12-HEX UART code hint, and default recipient groups) and copy the auto-generated `serial_buttons` JSON snippet directly into the gate unit's config.

### 5. Real-Time Audit Trail & Interactive OpenAPI Explorer (**Historia zdarzeń** & `/docs`)
- **Historia zdarzeń**: Filter events by gate and event type (`RING`, `CLAIMED`, `OPENED`, `OPENED_DIRECT`, `TRANSFERRED`, `MISSED`, `LEASE_EXPIRED`, `MAILBOX_FULL`, `MAILBOX_EMPTIED`). Timestamps are displayed in local browser time with the raw UTC ISO-8601 timestamp available on hover.
- **Configuration Backup/Restore** (**Ustawienia**): Export the entire topology to JSON and re-import it to test disaster recovery.
- **Interactive Swagger UI**: Visit `http://<CENTRAL_LAN_IP>:8000/docs` to inspect and execute any REST endpoint interactively directly from the browser.
