# DoorbellCentral — Centrala Domofonu (Wariant B)

Centralny koordynator systemu domofonu działający **w 100% lokalnie w sieci LAN** (bez połączeń z chmurą i bez zewnętrznych serwerów STUN/CDN).

Odpowiada za:
- **Niezależną maszynę stanów (FSM) i dzierżawę (Lease + Watchdog) per brama** (`przod`, `tyl`, …) — zero konfliktów przy jednoczesnym odbieraniu na wielu telefonach oraz pełna równoległość rozmów na dwóch bramach.
- **Harmonogramy i kaskadowy routing połączeń** (np. w godzinach pracy najpierw `Biuro`, po 10 s `Domownicy`; poza godzinami pracy od razu `Domownicy`).
- **Kontrolę dostępu per brama (`group_gates`)** — każde urządzenie widzi, odbiera i podgląda na żywo po WebRTC tylko bramy przypisane do jego grup.
- **Integrację z zewnętrznym brokerem NTFY (`http://10.47.34.96:8080`) w standardzie UnifiedPush** — aplikacja Android pozostaje całkowicie uśpiona, a po odebraniu rozmowy przez jedną osobę powiadomienia automatycznie znikają na pozostałych telefonach.
- **Obsługę czujników skrzynek na listy** — nienachalne powiadomienia, auto-czyszczenie po wyjęciu poczty i stały status w aplikacji mobilnej.
- **Pełny webowy Panel Administratora (React + TypeScript)** — zarządzanie bramami, kluczami LAN, grupami, parowaniem telefonów kodem QR, harmonogramami, symulatorem routingu i dziennikiem zdarzeń bez ręcznej edycji plików w kontenerze.

---

## Uruchomienie produkcyjne (ARM64 Linux z samym Docker Engine)

1. Skopiuj repozytorium na maszynę Centrali i utwórz plik `.env` na podstawie `.env.example`:
   ```bash
   cp .env.example .env
   nano .env
   ```
   Ustaw:
   - `CENTRAL_LAN_IP` — lokalny adres IP tej maszyny w sieci LAN (np. `10.47.34.46`), wymagany przez serwer WebRTC LiveKit (`--node-ip`).
   - `ADMIN_INITIAL_PASSWORD` — początkowe hasło do Panelu Administratora.
   - `LIVEKIT_API_KEY` oraz `LIVEKIT_API_SECRET` (min. 32 losowe znaki).
   - `NTFY_BROKER_URL` — adres istniejącego brokera NTFY w LAN (domyślnie `http://10.47.34.96:8080`).

2. Zbuduj i uruchom kontenery (`centrala` + `livekit`):
   ```bash
   docker compose up -d --build
   ```

3. Otwórz Panel Administratora w przeglądarce w sieci LAN:
   ```
   http://<CENTRAL_LAN_IP>:8000
   ```

4. W zakładce **Bramy** wygeneruj klucz LAN (`Nowy klucz LAN`) dla każdej bramy (`przod`, `tyl`) i wklej wygenerowany blok JSON do pliku `gate_client/config.local.json` na odpowiednim komputerze przy bramie.

5. W zakładce **Telefony i QR** wygeneruj jednorazowy kod parowania i zeskanuj kod QR w aplikacji Android **Doorbell (`pl.home.doorbell`)** (na telefonie musi być zainstalowana oficjalna aplikacja NTFY podpięta pod Twój lokalny broker).

---

## Uruchomienie testów automatycznych (lokalnie)

### Backend (`pytest`)
```bash
cd backend
python -m venv .venv
# Linux: source .venv/bin/activate | Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest -v
```

### Frontend Panelu Admina (`vitest` + produkcyjny build `vite`)
```bash
cd frontend
npm install
npm test
npm run build
```
