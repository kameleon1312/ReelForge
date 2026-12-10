# ReelForge

**Agent AI, który produkuje i publikuje rolki, posty, karuzele i krótkie filmy sprzedażowe na Instagram, TikTok i Facebook.**

Opisujesz, czego potrzebujesz („zrób 15-sekundowy film sprzedażowy na wiosenny przegląd roweru, cena 149 zł zamiast 199 zł”), a agent:

1. przegląda Twoją bibliotekę zdjęć, klipów i muzyki (i naprawdę je *ogląda*),
2. pisze scenariusz: hook w pierwszych 2 sekundach, korzyści, dowód społeczny, cena, CTA,
3. montuje gotowe wideo 9:16 (ffmpeg) lub grafiki 4:5 / 1:1 / 9:16 w kolorach Twojej marki,
4. sam ogląda podgląd klatek, poprawia błędy kadru i tekstu,
5. pisze opisy i hashtagi osobno pod każdą platformę (z kontrolą limitów),
6. planuje publikację w kalendarzu - a Ty jednym kliknięciem akceptujesz.

Wszystko działa na Twoim serwerze/komputerze: pliki, tokeny kont i render nigdy nie trafiają do zewnętrznego „studia”.

---

## Co potrafi

| Obszar | Funkcje |
|---|---|
| **Studio AI** | Czat z agentem, strumieniowane odpowiedzi, podgląd na żywo każdego kroku (montaż, grafiki, opisy), karty gotowych treści w rozmowie, historia rozmów |
| **Wideo** | Rolki i filmy sprzedażowe 9:16 / 1:1 / 4:5 / 16:9, Ken Burns na zdjęciach, kadrowanie klipów, przejścia (xfade), animacje tekstu (fade, slide, pop, maszyna do pisania), napisy, muzyka z automatycznym wyciszaniem pod lektora, znak wodny z logo, okładka, strefy bezpieczne pod interfejs aplikacji |
| **Grafiki** | Posty, karuzele (do 20 slajdów), story; układy: okładka, tekst, lista, cytat, oferta z ceną (przekreślona stara cena), CTA, zdjęcie; licznik slajdów i strzałka „przesuń” |
| **Szybki start** | Szablony bez AI: film sprzedażowy, rolka ze zdjęć, karuzela z poradami - formularz → gotowa treść |
| **Publikacja** | Instagram (Reels, posty, karuzele, Stories), Facebook (Reels, zdjęcia, posty wielozdjęciowe, Stories), TikTok (wideo bezpośrednio lub jako szkic do skrzynki, karuzele zdjęć) |
| **Kalendarz** | Widok miesiąca, plan treści od agenta, akceptacja/odrzucanie, zmiana terminu, „opublikuj teraz” |
| **Niezawodność** | Harmonogram w tle, ponawianie z wycofaniem (2→5→15→30→60 min), rozróżnienie błędów chwilowych i autoryzacji, śledzenie przetwarzania po stronie platformy, odzyskiwanie po restarcie, odświeżanie tokenów TikTok |
| **Wyniki** | Zasięgi, wyświetlenia, polubienia, komentarze, udostępnienia, zapisy - agent korzysta z nich przy kolejnych pomysłach |
| **Marka** | Profil marki (oferta, odbiorcy, ton, zakazane słowa, stałe hashtagi, kolory, logo) - agent stosuje go w każdej treści |
| **Bezpieczeństwo** | Hasło do panelu, tokeny kont szyfrowane (Fernet), podpisane publiczne adresy plików, ochrona OAuth `state`, domyślnie każda publikacja agenta czeka na akceptację (autopilot do włączenia) |

---

## Szybki start

### 1. Wymagania

- Python 3.11+ (zalecany 3.13)
- **ffmpeg** i ffprobe w `PATH` (`sudo apt install ffmpeg` / `brew install ffmpeg` / [ffmpeg.org](https://ffmpeg.org/download.html))

### 2. Instalacja

```bash
git clone https://github.com/kameleon1312/reelforge.git
cd reelforge
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e .
cp .env.example .env
```

Uzupełnij w `.env` co najmniej `REELFORGE_SECRET_KEY` i `ANTHROPIC_API_KEY`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"   # -> REELFORGE_SECRET_KEY
```

### 3. Uruchomienie

```bash
reelforge serve
```

Panel: **http://localhost:8000**. Pulpit prowadzi przez pierwsze kroki: klucz AI → profil marki → materiały → konta.

### Docker

```bash
cp .env.example .env    # uzupełnij
docker compose up -d --build
```

Dane (baza, biblioteka, rendery) trafiają do `./data`.

---

## Podłączenie Instagrama, Facebooka i TikToka

Publikacja przez oficjalne API wymaga **własnej aplikacji** w Meta for Developers i TikTok for Developers oraz **publicznego adresu HTTPS** panelu (domena albo darmowy tunel). Krok po kroku: **[docs/KONFIGURACJA.md](docs/KONFIGURACJA.md)**.

W skrócie:

| Platforma | Co potrzebne | Uwagi |
|---|---|---|
| Instagram | Konto profesjonalne (firmowe lub twórcy) połączone ze stroną na Facebooku, aplikacja Meta | Rolki wysyłane bezpośrednio z serwera; grafiki Instagram pobiera spod publicznego adresu |
| Facebook | Strona na Facebooku, ta sama aplikacja Meta | Wszystko wysyłane bezpośrednio z serwera |
| TikTok | Aplikacja z Login Kit + Content Posting API | Tryb `inbox` (szkic w aplikacji TikTok) lub `direct` (po audycie aplikacji przez TikTok) |

Bez podłączonych kont ReelForge nadal tworzy treści - pobierzesz je przyciskiem **Pobierz** i opublikujesz ręcznie.

---

## Jak pracować

**Ze Studiem AI** - przykładowe polecenia:

- „Zrób rolkę z ostatnich 5 zdjęć realizacji, dynamiczną, z muzyką, CTA: umów wycenę”
- „Przygotuj karuzelę: 7 błędów przy wyborze roweru dla początkujących”
- „Zaplanuj na przyszły tydzień 3 posty i 2 rolki pod promocję -20% na serwis, publikacje wt/czw/sob o 18:00”
- „Które treści z ostatniego miesiąca działały najlepiej? Zrób 3 kolejne w tym stylu”

**Bez AI** - zakładka *Szybki start*: wypełniasz formularz, dostajesz gotową treść w barwach marki.

**Każdą treść możesz poprawić**: opisy dla każdej platformy osobno, scenariusz JSON (dla zaawansowanych), ponowny render, duplikat do testów A/B.

### Wiersz poleceń

```bash
reelforge serve --host 0.0.0.0 --port 8000   # panel + harmonogram
reelforge chat                                # rozmowa z agentem w terminalu
reelforge import ~/zdjecia/*.jpg muzyka.mp3   # import do biblioteki
reelforge render scenariusz.json              # render ze scenariusza, bez AI
reelforge tick                                # jednorazowy przebieg harmonogramu (np. z crona)
```

---

## Architektura

```
src/reelforge/
├── agent/        pętla agenta (Claude API, strumieniowanie, narzędzia, prompt systemowy)
├── render/       silnik montażu: scenariusz → ffmpeg, typografia, grafiki, podglądy
├── platforms/    klienci API: Instagram, Facebook (Graph API), TikTok (Content Posting API)
├── services/     biblioteka, treści, szablony, publikacje, harmonogram, konta
├── web/          panel FastAPI + szablony + statyczne pliki
├── brand.py      profil marki
├── db.py         modele SQLite (SQLAlchemy)
└── cli.py        komendy reelforge
```

- **Agent** działa w pętli z narzędziami uruchamianymi lokalnie (montaż, pliki, tokeny kont). Publikacja zawsze przechodzi przez bramkę akceptacji, chyba że włączysz autopilota.
- **Render** to deterministyczny scenariusz (JSON) → ffmpeg; te same scenariusze tworzy agent, szablony i Ty.
- **Publikacje** obsługuje wątek harmonogramu: atomowe przejęcie zadania, ponawianie, śledzenie przetwarzania i odzyskiwanie zawieszonych zadań po restarcie.

## Testy

```bash
pip install -e ".[dev]"
pytest
```

Testy obejmują render (prawdziwy ffmpeg), klientów API platform (odpowiedzi zamockowane zgodnie z dokumentacją), harmonogram publikacji, pętlę agenta i panel webowy.

## Fonty

W `assets/fonts` znajduje się rodzina Montserrat (SIL Open Font License, plik `OFL.txt`). Własne fonty możesz wskazać zmienną `REELFORGE_FONTS_DIR`.

---

© Szymon Pochopień. Wszelkie prawa zastrzeżone.
