# Konfiguracja ReelForge - krok po kroku

Ten dokument prowadzi przez wszystko, co jest potrzebne do **automatycznej publikacji** na Instagramie, Facebooku i TikToku. Tworzenie treści działa bez tego - w całości offline, bez klucza API.

> **Aplikacja desktopowa:** wszystkie klucze opisane niżej wpisujesz w aplikacji: **Ustawienia → Konfiguracja** (działają od razu). Plik `.env` jest potrzebny tylko przy instalacji na serwerze.

Spis treści:

1. [Agent: Claude Code (offline) albo klucz API](#1-agent-claude-code-offline-albo-klucz-api)
2. [Publiczny adres HTTPS](#2-publiczny-adres-https)
3. [Instagram + Facebook (aplikacja Meta)](#3-instagram--facebook-aplikacja-meta)
4. [TikTok](#4-tiktok)
5. [Praca na serwerze](#5-praca-na-serwerze)
6. [Rozwiązywanie problemów](#6-rozwiązywanie-problemów)

---

## 1. Agent: Claude Code (offline) albo klucz API

Domyślnie ReelForge pracuje w trybie **Offline + Claude Code** (`REELFORGE_OFFLINE=1`): montaż, lektor, napisy, muzyka, grafiki i teksty powstają lokalnie, a agentem jest Claude Code na Twojej subskrypcji - bez klucza API.

**Podłączenie Claude Code (raz):**

1. W aplikacji: **Studio AI → Połącz z Claude Code** (albo Ustawienia → karta *Claude Code*). Dodaje to serwer `reelforge` do konfiguracji Claude Code dla wszystkich projektów.
2. Albo ręcznie w terminalu:
   ```powershell
   claude mcp add --scope user reelforge -- "%LOCALAPPDATA%\Programs\ReelForge\ReelForge.exe" --mcp
   ```
   (instalacja z kodu: `claude mcp add --scope user reelforge -- python -m reelforge.mcp_server`).
3. **Utwórz folder roboczy** - `Dokumenty\ReelForge Claude Code` z plikami `.mcp.json` i `CLAUDE.md` oraz folderami `materialy` i `eksport`. Otwórz go w VS Code albo uruchom w nim `claude`, wrzuć pliki do `materialy` i napisz, co ma powstać. Gotowe filmy trafiają do `eksport` i do biblioteki aplikacji.
4. Sprawdzenie: w Claude Code `/mcp` - serwer `reelforge` powinien być „connected”.

**Tryb API (opcjonalny):** Ustawienia → *Tryb pracy → API Claude* (`REELFORGE_OFFLINE=0`) i klucz z [Claude Console](https://console.anthropic.com/) w `ANTHROPIC_API_KEY`. Wtedy działa też czat w Studiu AI wewnątrz aplikacji.

Opcje trybu API:

- `REELFORGE_AI_EFFORT` - `medium` jest szybsze i tańsze, `high` (domyślnie) staranniej dopracowuje scenariusze, `xhigh`/`max` do najbardziej wymagających kampanii.
- `REELFORGE_AI_MAX_TURNS` - maksymalna liczba kroków agenta na jedno polecenie (domyślnie 40).

---

## 2. Publiczny adres HTTPS

Potrzebny, bo:

- Meta i TikTok po zalogowaniu wracają na adres `…/oauth/meta/callback` i `…/oauth/tiktok/callback`,
- Instagram (grafiki) i TikTok (zdjęcia) **same pobierają pliki** spod adresu publicznego.

Wideo na Instagram, Facebook i TikTok jest wysyłane bezpośrednio z serwera - adres publiczny nie musi być stale dostępny, ale grafiki tak (w chwili publikacji).

### Opcja A - serwer z domeną

Postaw ReelForge na VPS (np. Docker, sekcja 5) za reverse proxy z certyfikatem (Caddy, nginx + Let's Encrypt):

```
REELFORGE_PUBLIC_BASE_URL=https://reelforge.twojadomena.pl
```

Przykład Caddy (`/etc/caddy/Caddyfile`):

```
reelforge.twojadomena.pl {
    reverse_proxy 127.0.0.1:8000
}
```

### Opcja B - tunel z własnego komputera

[Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) (stały adres, darmowy) albo ngrok:

```bash
cloudflared tunnel --url http://localhost:8000
# lub
ngrok http 8000
```

Skopiuj adres `https://…` do `REELFORGE_PUBLIC_BASE_URL` i zrestartuj ReelForge. Przy darmowym ngroku adres zmienia się po każdym uruchomieniu - trzeba go wtedy zaktualizować także w aplikacjach Meta i TikTok, dlatego do stałej pracy polecamy stałą domenę lub nazwany tunel Cloudflare.

> **Ustaw hasło** (`REELFORGE_ADMIN_PASSWORD`), gdy panel jest dostępny z internetu. Publiczne są wyłącznie podpisane adresy gotowych plików (`/public/<podpis>/…`) - nie da się ich odgadnąć ani przeglądać.

---

## 3. Instagram + Facebook (aplikacja Meta)

### Wymagania po stronie kont

- **Strona na Facebooku**, którą zarządzasz.
- **Konto Instagram profesjonalne** (firmowe lub twórcy) **połączone z tą stroną**
  (Instagram → Ustawienia → Konto → Udostępnianie innym aplikacjom / lub w Meta Business Suite → Ustawienia → Konta → Konta na Instagramie).

### Tworzenie aplikacji

1. Wejdź na [developers.facebook.com/apps](https://developers.facebook.com/apps) → **Utwórz aplikację**.
2. Typ / przypadek użycia: **Inne → Firmowa (Business)** (lub przypadki użycia: *Zarządzaj wszystkim na swojej stronie* oraz *Zarządzaj wiadomościami i treściami na Instagramie*).
3. Dodaj produkt **Facebook Login** (dla firm lub klasyczny).
4. *Facebook Login → Ustawienia → Prawidłowe identyfikatory URI przekierowania OAuth*:
   ```
   https://TWOJ-ADRES/oauth/meta/callback
   ```
5. *Ustawienia aplikacji → Podstawowe*: skopiuj **Identyfikator aplikacji** i **Klucz tajny aplikacji** do `.env`:
   ```
   META_APP_ID=...
   META_APP_SECRET=...
   ```
6. W tym samym miejscu uzupełnij: domena aplikacji, adres polityki prywatności (może być prosta strona na Twojej domenie).

### Uprawnienia, o które prosi ReelForge

| Uprawnienie | Po co |
|---|---|
| `pages_show_list`, `business_management` | lista Twoich stron i powiązanych kont IG |
| `pages_manage_posts`, `pages_read_engagement`, `pages_read_user_content` | publikacja na stronie (Reels, zdjęcia, Stories) |
| `read_insights` | statystyki postów na Facebooku |
| `instagram_basic`, `instagram_content_publish` | publikacja na Instagramie (Reels, posty, karuzele, Stories) |
| `instagram_manage_insights` | statystyki na Instagramie |

### Tryb deweloperski vs. publiczny

- **Na własne potrzeby** (Twoje konta) aplikacja może zostać w **trybie deweloperskim** - wszystkie uprawnienia działają dla osób z rolą w aplikacji (administrator / deweloper / tester). Nie potrzebujesz przeglądu aplikacji (App Review).
- **Dla klientów** (np. agencja obsługująca cudze konta) potrzebny jest **przegląd aplikacji** z dostępem zaawansowanym do powyższych uprawnień oraz **weryfikacja firmy**. Wtedy dodaj osoby klientów jako testerów na czas wdrożenia lub przejdź przegląd.

### Połączenie w ReelForge

Panel → **Konta** → **Połącz Instagram i Facebook** → zaloguj się, zaznacz strony i konta IG → gotowe. ReelForge zapisze osobno każdą stronę i każde konto IG (tokeny stron nie wygasają, dopóki nie zmienisz hasła ani nie odbierzesz uprawnień).

Przycisk **Testuj** przy koncie sprawdza token i pokazuje dzienny limit publikacji Instagrama.

---

## 4. TikTok

1. Wejdź na [developers.tiktok.com](https://developers.tiktok.com/) → **Manage apps → Connect an app**.
2. Dodaj produkty: **Login Kit** i **Content Posting API**.
3. **Login Kit → Redirect URI** (Web):
   ```
   https://TWOJ-ADRES/oauth/tiktok/callback
   ```
4. Zakresy (scopes): `user.info.basic`, `user.info.stats`, `video.upload`, `video.publish`, `video.list`.
5. **Content Posting API**:
   - włącz *Direct Post* (jeśli chcesz publikować bez szkicu),
   - **zweryfikuj domenę / prefiks URL** swojego `REELFORGE_PUBLIC_BASE_URL` - bez tego TikTok nie pobierze zdjęć do karuzel (filmy są wysyłane bezpośrednio i weryfikacji nie wymagają).
6. Skopiuj **Client key** i **Client secret** do `.env`:
   ```
   TIKTOK_CLIENT_KEY=...
   TIKTOK_CLIENT_SECRET=...
   ```
7. Wyślij aplikację do przeglądu (*Submit for review*) - opis: „Narzędzie do publikacji własnych materiałów marketingowych firmy”, nagranie ekranu z procesem: logowanie → wybór filmu → ustawienia prywatności → publikacja.

### Tryby publikacji (`TIKTOK_POST_MODE`)

| Tryb | Działanie | Kiedy |
|---|---|---|
| `inbox` (domyślny) | Film trafia do skrzynki w aplikacji TikTok jako szkic; publikujesz jednym tapnięciem (możesz dodać dźwięk z biblioteki TikToka) | od razu, dla nowej aplikacji |
| `direct` | Film publikowany od razu na profilu z wybraną widocznością | po audycie aplikacji przez TikTok - przed audytem TikTok dopuszcza tylko widoczność prywatną |

Tryb można też zmienić dla każdego konta osobno: **Konta → TikTok → tryb publikacji**.

W trybie `direct` panel pobiera z TikToka aktualne opcje twórcy (dozwolone poziomy widoczności, czy wyłączone są komentarze/duety/stitch, maksymalna długość filmu) i pokazuje je przy planowaniu - zgodnie z wytycznymi TikTok.

Tokeny TikTok (24 h) ReelForge odświeża automatycznie; token odświeżający jest ważny rok - potem wystarczy ponownie kliknąć **Połącz TikTok**.

---

## 4a. Studio: napisy i lektor

- **Automatyczne napisy** działają offline (model Whisper). Model `small` (dobra polszczyzna) jest dołączony do instalatora - działa od pierwszego uruchomienia, bez internetu. Pozostałe pobierają się raz, przy pierwszym użyciu, `base` ≈ 150 MB (szybszy), `medium`/`large-v3` - najdokładniejsze, ale wolne na zwykłym procesorze. Zmiana: Ustawienia → Rozpoznawanie mowy (`REELFORGE_WHISPER_MODEL`).
- **Lektor** - głosy oznaczone „offline” to głosy Windows (polskie: Adam, Paulina), działają bez internetu i podają czasy słów pod napisy. Głosy „online” (edge-tts) wymagają internetu; gdy go brak, lektor sam użyje głosu offline w tym samym języku. Domyślnie `auto` (najlepszy głos offline). Zmiana: Ustawienia → Domyślny głos lektora (`REELFORGE_TTS_VOICE`). Brak polskiego głosu? *Ustawienia Windows → Czas i język → Mowa → Dodaj głosy*.

## 5. Praca na serwerze

### Docker (zalecane)

```bash
git clone https://github.com/kameleon1312/reelforge.git && cd reelforge
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f
```

Aktualizacja: `git pull && docker compose up -d --build`. Kopia zapasowa: katalog `data/` (baza `reelforge.db` + pliki).

### systemd (bez Dockera)

```ini
# /etc/systemd/system/reelforge.service
[Unit]
Description=ReelForge
After=network-online.target

[Service]
WorkingDirectory=/opt/reelforge
EnvironmentFile=/opt/reelforge/.env
ExecStart=/opt/reelforge/.venv/bin/reelforge serve --host 127.0.0.1 --port 8000
Restart=always
User=reelforge

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now reelforge
```

> ReelForge uruchamiaj jako **jeden proces** - harmonogram publikacji i przebiegi agenta działają w jego wątkach. Nie używaj wielu workerów uvicorn.

### Harmonogram z crona (opcjonalnie)

Jeśli panel nie działa stale, publikacje może wypychać cron:

```cron
* * * * * cd /opt/reelforge && .venv/bin/reelforge tick
```

---

## 6. Rozwiązywanie problemów

| Objaw | Przyczyna i rozwiązanie |
|---|---|
| „Brak klucza ANTHROPIC_API_KEY” w Studiu | Program jest w trybie API - przełącz *Ustawienia → Tryb pracy* na Offline + Claude Code albo uzupełnij klucz |
| Claude Code nie widzi narzędzi ReelForge | `/mcp` w Claude Code; jeśli brak `reelforge` - kliknij *Połącz z Claude Code* i uruchom Claude Code ponownie. Dziennik: `%LOCALAPPDATA%\ReelForge\logs\mcp.log` |
| Meta: „URL blocked” / „Can't load URL” przy logowaniu | Adres powrotu w ustawieniach Facebook Login musi być identyczny z `REELFORGE_PUBLIC_BASE_URL/oauth/meta/callback` |
| Po zalogowaniu Meta brak konta Instagram | Konto IG nie jest profesjonalne lub nie jest połączone ze stroną; przy logowaniu zaznacz także konto IG |
| Instagram: „Media download has failed” | Instagram nie może pobrać grafiki - sprawdź, czy `REELFORGE_PUBLIC_BASE_URL` działa z internetu (otwórz go w telefonie na danych komórkowych) |
| TikTok: `url_ownership_unverified` | Zweryfikuj domenę w Content Posting API (pkt 4.5) |
| TikTok: `unaudited_client_can_only_post_to_private_accounts` | Aplikacja przed audytem - użyj trybu `inbox` lub widoczności prywatnej |
| Konto oznaczone jako „wymaga ponownego połączenia” | Token wygasł lub odebrano uprawnienia - kliknij **Połącz** ponownie |
| Publikacja „nieudana” | W kalendarzu / szczegółach treści widać treść błędu z platformy; błędy chwilowe ReelForge ponawia sam (do 5 prób), po poprawce kliknij **Opublikuj teraz** |
| Render trwa długo | Typowo 15-40 s na film 15-30 s; skróć klipy źródłowe lub zmniejsz liczbę scen |

Logi: konsola `reelforge serve` lub `docker compose logs -f`.
