# Plan przebudowy systemu domofonu (Wariant B: Centrala FSM + UnifiedPush + LiveKit WebRTC)

> **Status dokumentu**: Wersja 2.2 (dodana obsługa polskich świąt ustawowych, wielu przycisków domofonu na porcie szeregowym UART + endpointy/routing per przycisk, podgląd i potwierdzenie haseł oraz czas lokalny w Panelu Admina).
> **Lokalizacja stała**: `DoorbellCentral/OVERHAUL_PLAN.md`

---

## 1. Podsumowanie uzgodnionych decyzji architektonicznych

| Obszar | Ustalona decyzja |
|---|---|
| **Repozytoria** | 1. **Nowe repo (git)**: `d:/Programowanie/Projects/Home_projects/DoorbellCentral` (Centrala + Panel Admina + Docker Compose)<br>2. **Istniejące repo (git)**: `d:/Programowanie/Projects/Home_projects/Doorbell` (przebudowa `gate_client`; `auth_server` bez zmian)<br>3. **Istniejący projekt (+ inicjalizacja git)**: `d:/Programowanie/Projects/Android/Doorbell` (przebudowa aplikacji Android) |
| **Wdrożenie** | Pełny overhaul od razu (docelowy Wariant B z WebRTC — całkowite usunięcie Linphone i `OverlayService`). |
| **Sieć i prywatność** | **Ściśle LAN-only**. Żaden komponent (Centrala, Panel Admina, LiveKit, NTFY, Bramy, Android) nie komunikuje się z internetem w runtime (brak zewnętrznego STUN/TURN, brak CDN-ów, brak Google Fonts, brak FCM). |
| **Sprzęt docelowy** | - **Centrala**: ARM64 Linux, **wyłącznie Docker Engine** (kontenery `centrala` + `livekit`, obrazy kompatybilne z `linux/arm64`).<br>- **Bramy (2+)**: ARM64 Linux, kamery USB (`/dev/videoX`), czyste ALSA → dodajemy konfigurację PipeWire + `echo-cancel` (AEC).<br>- **Broker NTFY**: **istniejąca osobna maszyna (`http://10.47.34.96:8080`)** — zostaje bez zmian, nie stawiamy kontenera NTFY w `DoorbellCentral`.<br>- **RFID `auth_server`**: osobna maszyna 32-bit ARM — **zostaje całkowicie nietknięta i niezależna**. |
| **Silnik WebRTC** | **LiveKit (self-hosted SFU)** w kontenerze Docker (LAN-only, bez zewnętrznych IP/STUN, tokeny JWT powiązane z Lease). |
| **Stack Centrali** | Backend: **Python 3.12+ / FastAPI + SQLite (`aiosqlite`) + Pydantic v2**.<br>Frontend Panelu Admina: **Node 25 (React + TypeScript + Vite)** budowany w multi-stage Dockerfile i serwowany bezpośrednio przez kontener Centrali (jeden port HTTP, zero problemów z CORS, 100% offline/LAN). |
| **Konfiguracja Centrali** | **Pełne zarządzanie z poziomu Panelu Admina** (stan w bazie SQLite na wolumenie Docker). W pliku `.env` tylko minimalne zmienne startowe (np. hasło startowe admina, klucze API LiveKit, LAN IP hosta, domyślny URL brokera NTFY `http://10.47.34.96:8080`). |
| **Dostęp i uprawnienia** | Dostęp kontrolowany **per brama przez grupy** (`group_gates`) — nie każde urządzenie ma dostęp do wszystkich bram. **Brak osobnego uprawnienia `can_preview`**: każdy użytkownik może uruchomić podgląd wideo dla każdej bramy, do której ma dostęp. |
| **Polityka wyścigów i rozmowy** | - `open` z powiadomienia podczas `CLAIMED`: **Tryb ścisły** (`409 Conflict` + informacja „`<Imię>` już rozmawia”).<br>- `open` przez aktywnego właściciela rozmowy: otwarcie zamka + **automatyczne rozłączenie** po krótkim opóźnieniu konfigurowalnym w Panelu Admina (domyślnie np. 3 s).<br>- Ekran blokady dla akcji „Otwórz” z powiadomienia: **ustawienie w aplikacji Android**, domyślnie **wyłączone** (natychmiastowe otwarcie bez odblokowania). |
| **Skrzynka na listy** | Pełna integracja przez Centralę (gdy `mailbox.enabled = true` na bramie): ciche/niskopriorytetowe powiadomienie w aplikacji Android (osobny styl/kanał niż dzwonek), auto-czyszczenie po opróżnieniu skrzynki oraz **widok statusu oczekującej poczty na ekranie głównym aplikacji**. |
| **Aplikacja Android** | **Kotlin + Jetpack Compose + Material 3**, UnifiedPush (NTFY jako dystrybutor), LiveKit Android SDK. Docelowy `applicationId`: **`pl.home.doorbell`** (zastępuje szablonowe `com.example.doorbell`, eliminując stare preferencje, uprawnienia nakładki i kanały). |
| **Standard kodu i testy** | Kod, API, klasy i testy w **języku angielskim** (opcjonalne komentarze po polsku), interfejs użytkownika (Android + Panel Admina) w **języku polskim**. Pełny zestaw testów automatycznych we wszystkich 3 repozytoriach + **narzędzie CLI (`gate-ctl`) na bramach** do zdalnego testowania wszystkich funkcji po SSH. |

---

## 2. Architektura docelowa (LAN-only)

```mermaid
flowchart LR
    subgraph Gates["Bramy (ARM64 Linux - gate_client)"]
        G1["Brama Przód (przod)\nGPIO + Kamera USB + PipeWire AEC + RFID + Skrzynka + gate-ctl CLI"]
        G2["Brama Tył (tyl)\nGPIO + Kamera USB + PipeWire AEC + RFID + gate-ctl CLI"]
    end

    subgraph Hub["Maszyna Centrali (ARM64 Linux - Docker Engine)"]
        C["Kontener: centrala\nFastAPI + SQLite + WebSocket Hub + Admin UI (React/TS)"]
        LK["Kontener: livekit\nSelf-hosted SFU (LAN IP, no external STUN)"]
    end

    subgraph External["Istniejące serwisy LAN (osobne maszyny - bez zmian)"]
        NTFY["Broker NTFY\nhttp://10.47.34.96:8080 (transport UnifiedPush)"]
        RFID["auth_server (ARM 32-bit)\nTCP AES-256-GCM"]
    end

    subgraph Phones["Telefony domowników / biura (Android - LAN)"]
        NApp["Oficjalna apka NTFY\n(Dystrybutor UnifiedPush)"]
        DApp["Doorbell (pl.home.doorbell)\nJetpack Compose + LiveKit + UnifiedPush"]
        NApp -- "Android Intent (JSON ~100ms)" --> DApp
    end

    G1 -- "POST /internal/gates/{id}/ring (+JPEG)\nPOST /internal/gates/{id}/mailbox\nWS: unlock / join_call / leave_call / play_audio" --> C
    G2 -- "HTTP + WS (X-Gate-Secret)" --> C
    G1 -. "TCP AES-256-GCM" .-> RFID
    G2 -. "TCP AES-256-GCM" .-> RFID

    C -- "HTTP POST (JSON -> up_endpoint)" --> NTFY
    NTFY -- "Push w LAN" --> NApp
    DApp -- "REST API (Bearer token)" --> C
    G1 <-- "WebRTC Audio/Video (JWT)" --> LK
    G2 <-- "WebRTC Audio/Video (JWT)" --> LK
    DApp <-- "WebRTC Audio/Video (JWT)" --> LK
    C -- "Tworzenie pokoi / tokeny JWT / Webhooki" --> LK
```

---

## 3. Maszyna stanów (FSM) i mechanizm Lease (per `gate_id`)

Każda brama ma własną instancję maszyny stanów w pamięci RAM chronioną niezależnym `asyncio.Lock`, co gwarantuje pełną równoległość pracy dwóch (lub więcej) bram bez wzajemnych kolizji.

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> RINGING: "POST /internal/gates/{gate_id}/ring"
    RINGING --> CLAIMED: "POST /calls/{id}/claim (1. osoba -> 200 + owner_token + LiveKit JWT)"
    RINGING --> ENDED: "POST /calls/{id}/open (z powiadomienia)\nlub timeout dzwonienia"
    CLAIMED --> TRANSFERRING: "POST /calls/{id}/transfer (wymaga owner_token)"
    TRANSFERRING --> CLAIMED: "POST /calls/{id}/claim (docelowy użytkownik/grupa)"
    TRANSFERRING --> CLAIMED: "Timeout transferu -> opcjonalny powrót do nadawcy"
    TRANSFERRING --> ENDED: "Timeout transferu (brak powrotu) lub hangup"
    CLAIMED --> ENDED: "POST /calls/{id}/open (auto-hangup po N sek.)\nlub POST /calls/{id}/hangup\nlub wygaśnięcie Lease (Watchdog)"
    ENDED --> IDLE: "Wysłanie leave_call do bramy + push ENDED + sprzątanie"
```

### Reguły spójności i obsługi wyścigów
1. **Atomowy `claim`**: Pierwsze żądanie zmienia stan na `CLAIMED`, generuje losowy `owner_token` i krótkotrwały JWT do LiveKit (dla telefonu oraz dla bramy), wysyła komendę `join_call` do bramy oraz rozsyła cichy push `{"event": "CLAIMED", "call_id": "...", "gate_id": "...", "by": "Ania"}` do pozostałych powiadomionych urządzeń. Kolejni klikający dostają `409 Conflict` z JSON `{"error": "already_claimed", "claimed_by": "Ania"}`.
2. **Natychmiastowy `open` z powiadomienia**:
   - W `RINGING`: atomowo przechodzi w `ENDED`, wysyła `unlock` do bramy, rozsyła cichy push `ENDED` (z informacją, kto otworzył) — dzwonienie znika na wszystkich telefonach. Zero WebRTC.
   - W `CLAIMED` bez `owner_token` (wyścig): **tryb ścisły** odrzuca żądanie (`409 Conflict` + `claimed_by`).
   - W `CLAIMED` z ważnym `owner_token`: wysyła `unlock` do bramy, informuje aplikację o otwarciu i uruchamia timer **automatycznego rozłączenia** (np. 3 s, konfigurowalny w Panelu Admina), po czym przechodzi w `ENDED` i wysyła `leave_call`.
   - W `ENDED`: zwraca `410 Gone` (chroni przed podwójnym impulsem na elektrozaczep).
3. **Brak globalnego `cancel`**: Przycisk „Wycisz” na telefonie działa wyłącznie lokalnie (`NotificationManager.cancel`).
4. **Lease + Watchdog**: Aplikacja właściciela wysyła `POST /calls/{id}/heartbeat` (co 5 s przy TTL 15 s). Jeśli telefon straci zasięg Wi-Fi lub bateria padnie, Watchdog po upływie TTL zamyka sesję (`ENDED`), rozłącza pokój LiveKit i wysyła `leave_call` do bramy.
5. **Eskalacja kaskadowa**: W stanie `RINGING` harmonogram uruchamia kolejne fale powiadomień (np. `0s -> Biuro`, `10s -> Domownicy`). Przed każdą kolejną falą sprawdza pod lockiem, czy sesja nadal jest w stanie `RINGING`.
6. **Podgląd bez dzwonka (On-Demand Preview)**: W stanie `IDLE` każdy telefon mający dostęp do danej bramy może wywołać `POST /gates/{gate_id}/preview`, co tymczasowo zestawia pokój LiveKit z kamerą/audio bramy (z możliwością włączenia mikrofonu Push-to-Talk i kliknięcia „Otwórz bramę”). Jeśli w trakcie podglądu ktoś naciśnie dzwonek lub właściciel rozłączy się, sesja czysto przechodzi dalej bez blokowania dzwonka.

---

## 4. Moduł 1: Nowa Centrala (`DoorbellCentral`)

Repozytorium: `d:/Programowanie/Projects/Home_projects/DoorbellCentral` (nowe repo git).

### 4.1. Architektura kontenerów (Docker Compose dla ARM64)
Jeden plik `docker-compose.yml` uruchamiający kontenery Centrali na maszynie z samym Docker Engine:
1. **`centrala`** (multi-stage Dockerfile: `node:25-alpine` buduje panel React/TS -> `python:3.12-slim` uruchamia FastAPI/Uvicorn i serwuje zbudowany panel admina jako pliki statyczne na jednym porcie, np. `:8000`; wolumen `./data:/data` na bazę SQLite i logi).
2. **`livekit`** (`livekit/livekit-server:latest`, `linux/arm64`, tryb LAN z wyłączonym external IP/STUN, konfiguracja przez `livekit.yaml` + klucze ze wspólnego `.env`).

> **Uwaga (NTFY)**: Broker NTFY działa już na osobnej maszynie w sieci LAN (`http://10.47.34.96:8080`) i pozostaje bez zmian. Centrala wysyła do niego żądania HTTP POST (na adresy `up_endpoint` zarejestrowane przez urządzenia). Adres brokera jest ustawiany w `.env` jako wartość startowa i widoczny/edytowalny w ustawieniach Panelu Admina.

### 4.2. Model danych (SQLite — pełna konfiguracja bez grzebania w plikach)
Wszystkie reguły, bramy, grupy i urządzenia przechowywane są w bazie SQLite z automatycznymi migracjami przy starcie:
- `gates` — `id` (`przod`, `tyl`), `display_name`, `secret_hash`, `ring_timeout_sec`, `transfer_timeout_sec`, `auto_hangup_after_open_sec`, `transfer_fallback_to_caller` (bool), `mailbox_enabled` (bool), `mailbox_has_mail` (bool), `mailbox_updated_at`, `enabled` (bool).
- `groups` — `id`, `name` (np. `Biuro`, `Domownicy`), `description`, `can_open_without_ring` (bool). *(Brak flagi `can_preview` — każdy członek grupy ma podgląd dla bram przypisanych w `group_gates`.)*
- `group_gates` — relacja M:N (`group_id`, `gate_id`) określająca, **do których bram dana grupa ma dostęp** (urządzenie widzi na ekranie głównym, może podglądać i obsługiwać wyłącznie bramy przypisane do co najmniej jednej z jego grup).
- `devices` — `id`, `user_name`, `up_endpoint`, `auth_token_hash`, `enabled`, `created_at`, `last_seen_at`.
- `device_groups` — relacja M:N (`device_id`, `group_id`).
- `routing_rules` — `id`, `gate_id`, `name`, `priority` (kolejność dopasowania), `days_of_week` (bitmaska/JSON `mon..sun`), `start_time` (`HH:MM`), `end_time` (`HH:MM`), `notification_channel` (np. `ring_przod`, `ring_biznes`), `enabled`.
- `routing_steps` — `id`, `rule_id`, `step_order`, `delay_sec` (np. `0`, `10`, `20`), `group_id`.
- `mailbox_routes` — `gate_id`, `group_id` (które grupy dostają powiadomienia ze skrzynki dla danej bramy).
- `pairing_tokens` — `code`, `suggested_user_name`, `group_ids_json`, `expires_at`, `used_at`.
- `system_settings` — klucz-wartość dla ustawień globalnych (polityka `open`: strict/loose, domyślny Lease TTL, adres zewnętrznego brokera NTFY `http://10.47.34.96:8080`, retencja logów, hasło admina jako bcrypt/argon2 hash).
- `event_logs` — pełny dziennik zdarzeń (`timestamp`, `gate_id`, `call_id`, `event_type`, `actor_device_id`, `actor_name`, `details_json`).

### 4.3. Kontrakt API Centrali
- **Wewnętrzne dla bram** (nagłówek `X-Gate-Secret`):
  - `WS /internal/gates/{gate_id}/ws` — trwały kanał sterowania (ping/pong, status online, wysyłka komend: `unlock`, `join_call`, `leave_call`, `play_audio`, `ring_ended`, odbiór zdarzeń statusowych z bramy).
  - `POST /internal/gates/{gate_id}/ring` — wywołanie dzwonka (obsługuje `multipart/form-data` z opcjonalnym zdjęciem JPEG snapshotu).
  - `POST /internal/gates/{gate_id}/mailbox` — zgłoszenie zmiany stanu skrzynki (`{"has_mail": true|false}`).
- **Dla aplikacji Android** (nagłówek `Authorization: Bearer <device_token>`):
  - `POST /api/devices/register` — parowanie kodem jednorazowym + zapis `up_endpoint`.
  - `PUT /api/devices/me/endpoint` — aktualizacja `up_endpoint` po odświeżeniu przez NTFY.
  - `GET /api/devices/me` — profil urządzenia, przypisane grupy, lista dostępnych bram i uprawnienia.
  - `GET /api/devices` — lista aktywnych domowników i grup (do ekranu „Przekaż do…”, opcjonalnie filtrowana po `?gate_id=` pod kątem dostępu do danej bramy).
  - `GET /api/gates/status` — lista **tylko tych bram, do których urządzenie ma dostęp**, ich stan online, aktualny stan rozmowy oraz **status skrzynki na listy (`mailbox_has_mail`, `mailbox_updated_at`)**.
  - `GET /api/calls/{call_id}/snapshot` — pobranie zdjęcia JPEG gościa dla powiadomienia (wymaga dostępu do bramy).
  - `POST /api/calls/{call_id}/claim` — atomowe przejęcie rozmowy (wymaga dostępu do bramy; zwraca `owner_token`, `livekit_url`, `livekit_token`, `room_name`).
  - `POST /api/calls/{call_id}/open` — otwarcie zamka (z powiadomienia lub w trakcie rozmowy z `owner_token`).
  - `POST /api/calls/{call_id}/transfer` — przekazanie do konkretnego `target_device_id` lub `target_group_id`.
  - `POST /api/calls/{call_id}/hangup` — zakończenie rozmowy.
  - `POST /api/calls/{call_id}/heartbeat` — przedłużenie dzierżawy Lease.
  - `POST /api/gates/{gate_id}/preview` — uruchomienie podglądu na żądanie bez dzwonka (**dostępne dla każdego urządzenia mającego dostęp do `gate_id`**; `403 Forbidden` w przeciwnym razie).
  - `POST /api/gates/{gate_id}/unlock` — bezpośrednie otwarcie bramy z aplikacji (wymaga dostępu do `gate_id` oraz uprawnienia `can_open_without_ring`).
- **Dla Panelu Admina** (`/api/admin/*`, sesja cookie JWT po zalogowaniu):
  - Pełny CRUD dla: `gates`, `groups`, `devices` (w tym przypisanie do grup i testowy push), `routing_rules` + `routing_steps`, `mailbox_routes`, `pairing_tokens` (generowanie kodu + payloadu QR), `system_settings`, `event_logs`, oraz endpoint symulacji routingu (`POST /api/admin/routing/simulate`) i zdalnych akcji testowych na bramie (`POST /api/admin/gates/{gate_id}/test-unlock`, `test-ring`).
- **Webhook LiveKit**:
  - `POST /internal/livekit/webhook` — natychmiastowa detekcja opuszczenia pokoju przez telefon lub bramę.

### 4.4. Panel Administratora (React + TypeScript + Vite — 100% lokalny w LAN)
Interfejs webowy dostępny z przeglądarki w sieci LAN (`http://<IP-centrali>:8000`):
1. **Pulpit (Dashboard)**: Karty statusu każdej bramy (Online/Offline, aktywna sesja, stan skrzynki na listy, szybkie akcje diagnostyczne), podsumowanie ostatnich zdarzeń.
2. **Bramy**: Dodawanie i edycja bram, generowanie/kopiowanie `shared_secret` do wklejenia w `config.local.json` na bramie, ustawienia timeoutów (dzwonienie, przekazanie, auto-rozłączenie po otwarciu) i włącznik skrzynki na listy.
3. **Grupy użytkowników**: Tworzenie grup (`Biuro`, `Domownicy`, itd.), **wybór dostępnych bram dla grupy (`group_gates`)**, uprawnienie `otwieranie bez dzwonka` oraz zarządzanie członkami grupy. *(Podgląd wideo jest dostępny automatycznie dla wszystkich członków grupy na przypisanych bramach.)*
4. **Urządzenia i Parowanie**: Generator jednorazowego kodu parowania z **kodem QR generowanym lokalnie w przeglądarce** (zawiera adres Centrali + kod parowania + wstępne przypisanie nazwy i grup), tabela sparowanych telefonów, wysyłka testowego powiadomienia, blokowanie/usuwanie urządzenia.
5. **Routing i Harmonogramy (per brama)**:
   - Osobne zakładki dla każdej bramy (`Brama przód`, `Brama tył`, …).
   - Kreator reguł harmonogramu: dni tygodnia + przedział godzinowy + priorytet + opcjonalny kanał dźwięku.
   - Wizualny edytor kaskady: dodawanie kolejnych kroków `(opóźnienie w sekundach -> grupa docelowa)` z możliwością zmiany kolejności.
   - Sekcja **Skrzynka na listy**: wybór grup otrzymujących powiadomienia o nowej korespondencji.
   - **Symulator harmonogramu**: wybór bramy, dnia tygodnia i godziny → natychmiastowy podgląd dokładnie których grup i w jakiej kolejności dotknie dzwonek.
6. **Ustawienia globalne**: Polityka trybu ścisłego/luźnego, Lease TTL, adres zewnętrznego brokera NTFY (domyślnie `http://10.47.34.96:8080`), zmiana hasła administratora, eksport/import backupu konfiguracji (JSON).
7. **Historia zdarzeń (Logi)**: Filtrowana tabela otwarć, połączeń, nieodebranych dzwonków i zdarzeń skrzynki.

---

## 5. Moduł 2: Przebudowa agenta bramy (`Doorbell/gate_client`)

Repozytorium: `d:/Programowanie/Projects/Home_projects/Doorbell` (modyfikacje wyłącznie w `gate_client/`; **`auth_server/` pozostaje nietknięty**).

### 5.1. Sprzęt, Audio AEC i Kamera USB (ARM64 Linux)
- **Redukcja echa (AEC) nad czystym ALSA**: Ponieważ bramy mają dziś czyste ALSA, przygotujemy gotowy skrypt instalacyjny (`gate_client/scripts/setup_pipewire_aec.sh`) oraz plik konfiguracyjny PipeWire (`libpipewire-module-echo-cancel` z WebRTC AEC3), który nadpisuje warstwę audio wirtualnym mikrofonem (`doorbell_aec_source`) i głośnikiem (`doorbell_aec_sink`).
- **Odtwarzanie lokalnych komunikatów WAV**: `hardware.py` używa `pw-play` / `paplay` (z fallbackiem na `aplay`), dzięki czemu dźwięk dzwonka, otwarcia bramy i komunikatu przekazania („Proszę czekać, przełączam”) miksuje się bez kolizji z aktywnym strumieniem WebRTC.
- **Kamera USB (`/dev/video0`)**:
  - Przy dzwonku: szybki zrzut pojedynczej klatki JPEG (np. 640×480) wysyłany razem z `POST /internal/gates/{gate_id}/ring` (opcjonalnie z krótkim buforem/warmupem lub otwarciem on-demand, tak aby kamera nie pobierała zasobów w spoczynku).
  - Podczas rozmowy (`join_call`): `media_bridge.py` publikuje wideo z kamery USB (konfigurowalna rozdzielczość/FPS, domyślnie `640x480@15fps`) oraz dwukierunkowe audio 48 kHz przez oficjalne Python SDK `livekit` (`aarch64`) podpięte do wirtualnych urządzeń AEC.

### 5.2. Struktura modułów `gate_client`
- **Zachowane i ulepszone**:
  - [hardware.py](file:///d:/Programowanie/Projects/Home_projects/Doorbell/gate_client/hardware.py): GPIO `libgpiod` v2, diody LED, brzęczyk, przekaźnik bramy, obsługa dźwięku `transfer` oraz odtwarzania przez PipeWire/ALSA.
  - [rfid_reader.py](file:///d:/Programowanie/Projects/Home_projects/Doorbell/gate_client/rfid_reader.py): bez zmian protokołu TCP AES-256-GCM z `auth_server`; usunięcie importu `lin_phone.set_linphone_mute` (zastąpienie callbackiem wyciszenia mikrofonu w `media_bridge`, gdy rozmowa trwa).
  - [mailbox_monitor.py](file:///d:/Programowanie/Projects/Home_projects/Doorbell/gate_client/mailbox_monitor.py): naprawa istniejącego błędu logowania (`mb_cfg.line_sensor` → `mb_cfg.sensor.line`, `mb_cfg.line_led` → `mb_cfg.led.line`); raportowanie **zarówno napełnienia jak i opróżnienia skrzynki** do Centrali (`POST /internal/gates/{gate_id}/mailbox`) oraz synchronizacja bieżącego stanu przy każdym nawiązaniu połączenia z Centralą.
  - [config.py](file:///d:/Programowanie/Projects/Home_projects/Doorbell/gate_client/config.py) & [config.default.json](file:///d:/Programowanie/Projects/Home_projects/Doorbell/gate_client/config.default.json): zachowanie hot-reloadu + `config.local.json`, nowe sekcje `central` (`gate_id`, `base_url`, `shared_secret`), `media` (`camera_device`, `width`, `height`, `fps`, `audio_input_device`, `audio_output_device`), `control_socket` (`/run/doorbell/gate-ctl.sock`).
- **Usunięte**: `server.py`, `token_store.py`, `lin_phone.py`, `notifier.py`.
- **Nowe moduły**:
  - `central_client.py`: asynchroniczny klient WebSocket z automatycznym reconnectem + HTTP klient dla `ring` i `mailbox`.
  - `media_bridge.py`: obsługa snapshotów JPEG i sesji LiveKit WebRTC (uruchamiana tylko na czas rozmowy/podglądu, z pełnym zwalnianiem kamery i audio po `leave_call`).
  - `doorbell_loop.py`: obsługa fizycznego przycisku (debouncing + zatrzask + `update_status_led`) w czystej pętli zdarzeń bez zależności od logów Linphone.
  - `control_server.py` + `cli.py` (**zdalne testy po SSH!**): patrz punkt 5.3.

### 5.3. Narzędzie CLI do zdalnych testów po SSH (`gate-ctl`)
Dedykowane narzędzie konsolowe uruchamiane bezpośrednio na bramie po SSH (np. `python -m gate_client.cli ...` lub zainstalowany wrapper `gate-ctl`).
Aby uniknąć błędów `Device or resource busy` (gdy usługa `systemd` już trzyma linie GPIO lub port UART), działający demon `gate_client` wystawia **lokalne gniazdo Unix Domain Socket** (`/run/doorbell/gate-ctl.sock`, brak ekspozycji sieciowej), przez które `gate-ctl` wykonuje polecenia na żywo — oraz wspiera tryb `--standalone` (gdy usługa jest zatrzymana):

- `gate-ctl doctor` — pełny przegląd zdrowia: walidacja konfiguracji, dostępność `gpiochip`, kamery USB (`/dev/videoX`), urządzeń audio PipeWire/ALSA, portu UART RFID, połączenia z Centralą (HTTP + WS) oraz dostępności `auth_server`.
- `gate-ctl status` — bieżący stan demona (połączenie z Centralą, aktywna sesja WebRTC, stan przycisku, stan skrzynki, status wątków).
- `gate-ctl test unlock [--duration 3.0]` — testowe otwarcie przekaźnika zamka + diody + dźwięk.
- `gate-ctl test leds [--mode normal|waiting|rfid-ok|rfid-fail]` — przetestowanie wzorców świecenia diod LED.
- `gate-ctl test buzzer [--count 2]` — test impulsów brzęczyka.
- `gate-ctl test button [--timeout 15]` — podgląd w czasie rzeczywistym wciśnięć i zwolnień fizycznego przycisku dzwonka.
- `gate-ctl test mailbox [read|led-on|led-off|sim-full|sim-empty]` — odczyt fizycznego czujnika, test diody oraz symulacja zdarzenia skrzynki wysłanego do Centrali.
- `gate-ctl test audio <confirm|reject|gate_open|doorbell|transfer>` — odtworzenie wybranego komunikatu WAV.
- `gate-ctl test audio-loopback [--seconds 5]` — nagranie próbki z mikrofonu (przez AEC) i odtworzenie na głośniku w celu weryfikacji toru audio.
- `gate-ctl test snapshot [--out /tmp/snap.jpg]` — wykonanie zdjęcia z kamery USB z raportem rozdzielczości, rozmiaru i czasu przechwycenia.
- `gate-ctl test rfid-verify <TAG_HEX>` — wysłanie zaszyfrowanego testowego zapytania o podany tag do `auth_server` i wyświetlenie werdyktu.
- `gate-ctl test rfid-listen [--timeout 15]` — (tryb standalone lub podgląd z demona) nasłuch ramek UART z czytnika kart.
- `gate-ctl test ring [--no-snapshot]` — symulacja pełnego wciśnięcia dzwonka (wysyła prawdziwe `RING` do Centrali i budzi telefony).
- `gate-ctl test webrtc [--room test-gate] [--seconds 15]` — testowe dołączenie kamery i audio do pokoju LiveKit z diagnostyką klatek/audio.

---

## 6. Moduł 3: Przebudowa aplikacji Android (`Android/Doorbell`)

Repozytorium: `d:/Programowanie/Projects/Android/Doorbell` (zostanie zainicjalizowane jako repo git przed zmianami).

### 6.1. Architektura, zależności i identyfikator
- **`applicationId` / namespace**: **`pl.home.doorbell`** (czysta instalacja obok/zamiast starego `com.example.doorbell`, bez pozostałości po uprawnieniu nakładki).
- **UI**: **Jetpack Compose + Material 3 + Navigation Compose + ViewModel / StateFlow**.
- **Sieć LAN**: `network_security_config.xml` zezwalający na ruch cleartext HTTP/WS w sieci lokalnej + OkHttp + Retrofit/Ktor + `kotlinx.serialization`.
- **Push**: `org.unifiedpush.android:connector` (NTFY jako dystrybutor; aplikacja w spoczynku całkowicie uśpiona).
- **WebRTC**: `io.livekit:livekit-android` + `livekit-android-compose-components` (natywny podgląd wideo + dwukierunkowe audio).
- **Skaner QR**: CameraX + lokalny dekoder kodów QR (ZXing — zero usług Google/Play Services i 100% offline w LAN!).
- **Usunięcie**: `OverlayService`, `SYSTEM_ALERT_WINDOW`, deeplink `doorbell://call`, stare XML layouty.

### 6.2. Powiadomienia: Dzwonek vs Skrzynka na listy (3 rozdzielne ścieżki akcji)
1. **Odbiornik UnifiedPush (`DoorbellPushReceiver`)**:
   - Obsługuje 4 zdarzenia JSON z Centrali:
     - `RING`: pobiera miniaturę JPEG z `snapshot_url` (timeout 1.5 s, fallback bez zdjęcia) i pokazuje powiadomienie dzwonka na kanale przypisanym do `gate_id` / harmonogramu (np. `ring_przod`, `ring_tyl`, `ring_biznes`).
     - `CLAIMED`: natychmiast zdejmuje powiadomienie dzwonka (`cancel(gateNotificationId)`) i opcjonalnie pokazuje ciche info „Ania rozmawia – Brama tylna”.
     - `ENDED`: natychmiast zdejmuje powiadomienie dzwonka (oraz ciche info o otwarciu).
     - `MAILBOX_UPDATE`: jeśli `has_mail == true`, wyświetla **osobne, nienachalne powiadomienie** na dedykowanym kanale `mailbox` (niski/domyślny priorytet, delikatny dźwięk lub cisza, bez wyskakiwania na pełny ekran, bez dzwonka alarmowego); jeśli `has_mail == false` (skrzynka opróżniona), **automatycznie usuwa** powiadomienie ze skrzynki.
2. **Wygląd i akcje powiadomienia dzwonka**:
   - *Ważny detal Androida*: standardowy `NotificationCompat.CallStyle` nie obsługuje jednocześnie dużego zdjęcia `BigPictureStyle` ani 3 równorzędnych przycisków na każdym nakładkowym Androidzie. Dlatego zastosujemy najlepsze hybrydowe rozwiązanie:
     - **Na ekranie blokady**: `FullScreenIntent` otwiera pełnoekranowy ekran `IncomingCallActivity` (Compose) nad blokadą ze **zdjęciem z kamery**, nazwą bramy i 3 dużymi przyciskami: **Odbierz**, **Otwórz**, **Wycisz**.
     - **Na pasku powiadomień (odblokowany ekran)**: powiadomienie wysokiego priorytetu (`CATEGORY_CALL`) z miniaturą zdjęcia (`BigPictureStyle`), dzwonkiem przypisanym do kanału bramy oraz 3 przyciskami akcji:
       - **Otwórz** (`NotificationActionReceiver` — działa wyłącznie w tle bez otwierania UI i bez WebRTC, wysyła `POST /api/calls/{id}/open`; opcjonalnie wymusza biometrię/odblokowanie zgodnie z ustawieniem w aplikacji, domyślnie bez blokady; przy `409 Conflict` pokazuje krótką informację „`<Imię>` już rozmawia”).
       - **Odbierz** (uruchamia `CallActivity`, wysyła `POST /api/calls/{id}/claim` i zestawia WebRTC).
       - **Wycisz** (`NotificationActionReceiver` — wyłącznie lokalne `NotificationManager.cancel(id)`, zero ruchu do serwera).

### 6.3. Ekrany aplikacji (Jetpack Compose)
1. **Ekran Parowania (`PairingScreen`)**:
   - Przycisk **„Zeskanuj kod QR z Panelu Admina”** (automatycznie wypełnia adres Centrali i kod parowania) lub ręczne wpisanie danych.
   - Automatyczne wykrycie aplikacji NTFY jako dystrybutora UnifiedPush + rejestracja + kreator wymaganych uprawnień (`POST_NOTIFICATIONS`, `RECORD_AUDIO`, `USE_FULL_SCREEN_INTENT`, wyłączenie agresywnej optymalizacji baterii dla NTFY).
2. **Ekran Główny (`HomeScreen`) — centrum domownika**:
   - **Karta Skrzynki na listy** (widoczna wyraźnie u góry, gdy na dowolnej bramie `mailbox_has_mail == true`, np. *„Masz nową pocztę — Brama przód (od 11:42)”*, plus delikatny stan „Brak nowej korespondencji” lub ukrycie po opróżnieniu — odświeżane przy otwarciu aplikacji przez `GET /api/gates/status` i aktualizowane przez push).
   - **Karty Bram** (wyłącznie bramy, do których urządzenie ma dostęp przez swoje grupy, np. *Brama przód*, *Brama tył*): status online/offline, aktualny stan (wolna / trwa rozmowa z X), przycisk **Podgląd wideo** (dostępny dla każdej widocznej bramy) oraz **Otwórz** (jeśli grupa ma uprawnienie).
   - Status połączenia z Centralą i UnifiedPush + przycisk **Ustawienia**.
3. **Ekran Przychodzącego Dzwonka (`IncomingCallActivity`)**:
   - Działa nad ekranem blokady (`setShowWhenLocked(true)`, `setTurnScreenOn(true)`).
   - Duże zdjęcie snapshotu z kamery, nazwa bramy, zegar i 3 wyraźne przyciski: **Odbierz**, **Otwórz**, **Wycisz**.
4. **Ekran Rozmowy (`CallActivity` + `CallForegroundService`)**:
   - Pełnoekranowy strumień wideo LiveKit z bramy + dwukierunkowe audio (przełącznik głośnomówiący/słuchawka, przycisk wyciszenia mikrofonu).
   - Dolny pasek sterowania: **Otwórz zamek** (po kliknięciu komunikat „Brama otwarta — rozłączanie za 3 s…” z możliwością natychmiastowego zakończenia), **Przekaż do…** (BottomSheet z listą innych domowników i grup z `GET /api/devices`), **Zakończ**.
   - Pętla `heartbeat` w tle utrzymująca dzierżawę Lease oraz automatyczne zamknięcie ekranu po zdarzeniu `ENDED` lub rozłączeniu pokoju.
5. **Ekran Ustawień (`SettingsScreen`)**:
   - Przełącznik: **„Wymagaj odblokowania ekranu przy otwieraniu z powiadomienia”** (domyślnie: **WYŁĄCZONY**; na Androidzie 12+ mapuje się na `setAuthenticationRequired`).
   - Szybkie skróty do systemowych ustawień kanałów powiadomień Androida (osobno: *Brama przód*, *Brama tył*, *Skrzynka na listy*) — zmiana dzwonka, wibracji, obejścia *Nie przeszkadzać*.
   - Informacje diagnostyczne (adres Centrali, przypisane grupy, status endpointu UnifiedPush) + przycisk **Wyrejestruj urządzenie**.

---

## 7. Plan testów automatycznych (wszystkie 3 repozytoria)

1. **`DoorbellCentral` — Backend (`pytest` + `pytest-asyncio` + `httpx`)**:
   - Testy maszyny stanów FSM: wyścig 2 równoczesnych `claim` (dokładnie jedno `200`, drugie `409` z imieniem), `open` w `RINGING` vs `CLAIMED` (tryb ścisły `409`, tryb luźny `200`, z `owner_token` + auto-hangup) vs `ENDED` (`410`), `transfer` (do osoby i do grupy + timeout + fallback), wygaśnięcie Lease Watchdoga, niezależne równoległe sesje na 2 bramach.
   - Testy harmonogramów i kaskady eskalacji (dni tygodnia, przedziały godzinowe, priorytety reguł, anulowanie eskalacji po `claim`/`open`).
   - Testy API parowania, dostępu per brama (`group_gates` → urządzenie z dostępem tylko do `przod` nie widzi `tyl` i dostaje `403` na `preview`/`claim`/`open`), CRUD Panelu Admina, autoryzacji, logów zdarzeń, skrzynki na listy (`has_mail` true/false) oraz komunikacji WebSocket z bramami (z zamockowanym LiveKit i zewnętrznym UnifiedPush/NTFY).
2. **`DoorbellCentral` — Frontend Panelu Admina (`vitest` + Testing Library)**:
   - Testy kluczowych komponentów (kreator reguł routingu, symulator harmonogramu, generator QR parowania, walidacja formularzy).
3. **`Doorbell/gate_client` (`pytest`)**:
   - Testy z zamockowanym GPIO, kamerą, audio i serwerem WS: obsługa komend `unlock`/`join_call`/`leave_call`/`play_audio`/`ring_ended`, reconnect WebSocket, hot-reload konfiguracji, poprawiony `mailbox_monitor`, `rfid_reader`, oraz testy narzędzia `gate-ctl` (komunikacja po Unix socket + tryb standalone).
4. **`Android/Doorbell` (`./gradlew testDebugUnitTest assembleDebug`)**:
   - Testy jednostkowe (JUnit + Kotlin Coroutines Test + MockWebServer): parsowanie zdarzeń UnifiedPush (`RING`, `CLAIMED`, `ENDED`, `MAILBOX_UPDATE`), logika klienta API i obsługi kodów `200`/`409`/`410`, logika stanu ekranów (ViewModel), konfiguracja flagi `setAuthenticationRequired`.
   - Pełna weryfikacja budowania pakietu APK (`assembleDebug`).

---

## 8. Kolejność prac wdrożeniowych (po akceptacji planu)

1. **Inicjalizacja repozytoriów**: `git init` w `DoorbellCentral` oraz `Android/Doorbell` (z poprawnymi `.gitignore` i początkowym commitem obecnego stanu Androida przed przebudową).
2. **Moduł 1 — `DoorbellCentral`**:
   - Backend FastAPI + SQLite + FSM + Routing + Gate WS Hub + LiveKit JWT + UnifiedPush + API Admina.
   - Frontend Panelu Admina (React + TypeScript + Vite).
   - `Dockerfile` (multi-stage ARM64) + `docker-compose.yml` (`centrala`, `livekit`; integracja z zewnętrznym NTFY `http://10.47.34.96:8080`) + `livekit.yaml` + `.env.example` + `README.md`.
   - Zestaw testów automatycznych (`pytest` + `vitest`) i weryfikacja.
3. **Moduł 2 — `Doorbell/gate_client`**:
   - Przebudowa konfiguracji, `doorbell_loop`, `central_client`, `media_bridge`, `hardware`, `mailbox_monitor`, `rfid_reader` + usunięcie starych modułów Linphone/Flask/NTFY.
   - Implementacja `control_server` + `gate-ctl` CLI do testów po SSH.
   - Skrypt konfiguracji PipeWire AEC (`setup_pipewire_aec.sh`) + aktualizacja `doorbell.service` + `README.md`.
   - Zestaw testów automatycznych (`pytest`) i weryfikacja.
4. **Moduł 3 — `Android/Doorbell`**:
   - Migracja Gradle na Jetpack Compose + Material 3 + UnifiedPush + LiveKit + ZXing QR + zmiana `applicationId` na `pl.home.doorbell`.
   - Implementacja warstwy sieciowej, odbiornika UnifiedPush, systemu powiadomień (dzwonek + skrzynka na listy + 3 ścieżki akcji), ekranów Compose (`Pairing`, `Home` z kartą skrzynki, `IncomingCall`, `Call`, `Settings`).
   - Testy jednostkowe + kompilacja APK (`./gradlew testDebugUnitTest assembleDebug`).
5. **Dokumentacja wdrożeniowa**: Krótka instrukcja krok po kroku uruchomienia na Twojej maszynie Centrali (Docker), obu bramach (PipeWire AEC + `gate-ctl doctor`) i telefonach (NTFY + skan QR).
