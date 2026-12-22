# Instrukcja Wdrożenia Systemu Domofonu (Wariant B — Krok po Kroku)

Niniejsza instrukcja przeprowadza przez uruchomienie wszystkich przebudowanych komponentów w docelowej sieci LAN.

---

## Krok 1: Istniejące serwisy LAN (bez zmian)
Upewnij się, że działają dotychczasowe niezależne usługi na swoich maszynach:
- **Broker NTFY**: `http://10.47.34.96:8080`
- **Serwer autoryzacji kart RFID (`auth_server`)**: `10.47.34.46:5005` (lub właściwy IP maszyny 32-bit ARM)

---

## Krok 2: Maszyna Centrali (`DoorbellCentral` — ARM64 Linux z Docker Engine)

1. Skopiuj katalog `DoorbellCentral` na maszynę Centrali.
2. Przygotuj plik `.env`:
   ```bash
   cp .env.example .env
   nano .env
   ```
   Upewnij się, że `CENTRAL_LAN_IP` zawiera rzeczywisty adres IP tej maszyny w sieci LAN (np. `10.47.34.46`), a `LIVEKIT_API_SECRET` ma co najmniej 32 losowe znaki.
3. Uruchom kontenery (`centrala` + `livekit`):
   ```bash
   docker compose up -d --build
   docker compose ps
   ```
4. Wejdź w przeglądarce na `http://<CENTRAL_LAN_IP>:8000` i zaloguj się hasłem z `ADMIN_INITIAL_PASSWORD` (zmień je od razu w zakładce **Ustawienia**).
5. W zakładce **Bramy**:
   - Sprawdź ustawienia bram `przod` oraz `tyl` (włącz obsługę skrzynki na listy na bramie, przy której znajduje się czujnik).
   - Kliknij **Nowy klucz LAN** przy każdej bramie i skopiuj wygenerowany blok JSON do konfiguracji odpowiedniej bramy w Kroku 3.
6. W zakładce **Grupy i dostęp** oraz **Harmonogramy**:
   - Zweryfikuj przypisanie bram do grup (`Domownicy` → `przod, tyl`; `Biuro` → `tyl`) oraz kaskadę dzwonienia (np. `0s -> Biuro`, `10s -> Domownicy` w godzinach `08:00–16:00`).
   - Przetestuj reguły w **Symulatorze harmonogramu**.

---

## Krok 3: Komputery przy bramach (`Doorbell/gate_client` — ARM64 Linux)

Wykonaj poniższe kroki na każdym z komputerów przy bramach (`przod` oraz `tyl`):

1. Zainstaluj PipeWire z modułem kasowania echa akustycznego (WebRTC AEC3):
   ```bash
   cd /home/greg/Brama
   sudo bash gate_client/scripts/setup_pipewire_aec.sh
   sudo loginctl enable-linger greg
   sudo -u greg XDG_RUNTIME_DIR=/run/user/$(id -u greg) systemctl --user enable --now pipewire pipewire-pulse wireplumber
   ```
2. Zaktualizuj wirtualne środowisko Pythona:
   ```bash
   /home/greg/Brama/venv/bin/pip install -r gate_client/requirements.txt
   ```
3. Wklej klucz wygenerowany w Panelu Admina do `gate_client/config.local.json` (oraz dopasuj piny GPIO / port RFID / ścieżki WAV danej bramy).
4. Zaktualizuj plik usługi `systemd` (`/etc/systemd/system/doorbell.service`) na podstawie `gate_client/etc_systemd_system_doorbell.service`, wyłącz starego demona Linphone i uruchom nową usługę:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now doorbell.service
   ```
5. Zweryfikuj wszystkie podsystemy zdalnie po SSH za pomocą `gate-ctl`:
   ```bash
   chmod +x gate_client/gate-ctl
   ./gate_client/gate-ctl doctor
   ./gate_client/gate-ctl status
   ./gate_client/gate-ctl test snapshot --out /tmp/test.jpg
   ./gate_client/gate-ctl test audio-loopback --seconds 4
   ./gate_client/gate-ctl test unlock --duration 2
   ```
   W Panelu Admina Centrali (zakładka **Pulpit**) obie bramy powinny świecić na zielono jako **Połączona (WS)**.

---

## Krok 4: Telefony Android (`pl.home.doorbell`)

1. Zbuduj pakiet APK (`./gradlew assembleDebug` lub `assembleRelease`) i zainstaluj go na telefonach. *(Odinstaluj wcześniej starą nakładkę `com.example.doorbell`.)*
2. Upewnij się, że oficjalna aplikacja **NTFY** na telefonie jest podłączona do `http://10.47.34.96:8080`.
3. W Panelu Admina Centrali (**Telefony i QR**) wygeneruj kod QR dla każdego domownika/pracownika (z od razu wybranymi grupami) i zeskanuj go w aplikacji **Domofon**.
4. Wywołaj z Panelu Admina przycisk **Test Push** przy telefonie, a następnie z poziomu bramy po SSH uruchom `./gate_client/gate-ctl test ring`, aby przetestować pełny przepływ dzwonienia, wygaszania powiadomień u pozostałych osób, rozmowy WebRTC, przekazywania i otwierania zamka.
