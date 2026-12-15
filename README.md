# ReelForge

**Agent AI, który produkuje i publikuje rolki, posty, karuzele i krótkie filmy sprzedażowe na Instagram, TikTok i Facebook.**

Opisujesz, czego potrzebujesz („zrób 15-sekundowy film sprzedażowy na wiosenny przegląd roweru, cena 149 zł zamiast 199 zł”), a agent:

1. przegląda Twoją bibliotekę zdjęć, klipów i muzyki (i naprawdę je *ogląda*),
2. pisze scenariusz: hook w pierwszych 2 sekundach, korzyści, dowód społeczny, cena, CTA,
3. montuje gotowe wideo 9:16 (ffmpeg) lub grafiki 4:5 / 1:1 / 9:16 w kolorach Twojej marki,
4. sam ogląda podgląd klatek, poprawia błędy kadru i tekstu,
5. pisze opisy i hashtagi osobno pod każdą platformę (z kontrolą limitów),
6. planuje publikację w kalendarzu - a Ty jednym kliknięciem akceptujesz.

Wszystko działa na Twoim komputerze lub serwerze: pliki, tokeny kont i render nigdy nie trafiają do zewnętrznego „studia”.

## Nowe w 4.0 - nowy silnik montażu, typografii i muzyki

Obraz, tekst i dźwięk powstają w całkowicie nowym silniku. Ten sam silnik rysuje gotowy film, podgląd w edytorze i miniatury w galeriach, więc to, co widzisz, jest tym, co dostajesz.

- **91 przejść** w 8 grupach (cięcia, ruch kamery z rozmyciem ruchu, światło i film, cyfrowe, kształty, 3D, płynne, klasyczne), **56 efektów sceny**, **26 filtrów**, 16 ruchów kamery, 10 kadrów (karta 3D, telefon, polaroid, klatka filmowa…), rampy prędkości i stabilizacja.
- **Pełna edycja tekstu** - 28 krojów wbudowanych plus czcionki z systemu i własne pliki TTF/OTF, 20 gotowych stylów, 18 efektów liter (neon, złoto, chrom, bryła 3D, glitch…), 9 teł, 31 animacji wejścia, 11 wyjścia, ruch w rytm muzyki, kolory, obrót, odstępy. Tekst przeciągasz wprost na podglądzie. Słowo w `*gwiazdkach*` dostaje kolor wyróżnienia.
- **15 stylów montażu** (viral, hype, streetwear, kino, luksus, reklama produktu, technologia, vlog, retro VHS, minimal, jedzenie, emocje, zabawa, wakacje, mrok) - przejścia, efekty, kolor, typografia i muzyka z jednego pomysłu. Wybierasz w *Reżyserze* albo nakładasz jednym kliknięciem na gotowy projekt w edytorze.
- **Galerie z żywymi miniaturami** - każde przejście, efekt i styl widzisz w ruchu przed wyborem.
- **Podgląd całego filmu z dźwiękiem** w edytorze, bez czekania na pełny render.
- **Nowy kompozytor** - 23 style, aranżacja na próbkach prawdziwych instrumentów i syntezatorach, temat melodyczny, zmieniające się sekcje, miks z pogłosem i sidechainem, mastering do -14 LUFS. 18 efektów dźwiękowych.
- **11 stylów napisów** z podświetlaniem słów.
- **Usuwanie** - kosz przy każdym pliku w *Bibliotece* i każdej treści, zaznaczanie wielu naraz (także z Shift), wyszukiwarka i ostrzeżenie, gdy plik jest używany. Projekt, z którego zniknął plik, nadal się otwiera.
- **Format 16:9** (YouTube, reklamy poziome) obok 9:16, 4:5 i 1:1.
- **Claude Code** - nowe narzędzia `list_styles`, `restyle_video`, `delete_items` (usuwa dopiero po potwierdzeniu).

## Nowe w 3.1 - działa offline, bez klucza API

ReelForge nie potrzebuje już klucza API Claude. Montaż, napisy, lektor, muzyka, grafiki i teksty powstają na Twoim komputerze, a agentem jest **Claude Code** (na Twojej subskrypcji).

- **Tryb „Offline + Claude Code”** (domyślny) - *Ustawienia → Tryb pracy*. Żadne zapytanie nie trafia do API Claude; tryb API można włączyć z powrotem w tym samym miejscu.
- **Claude Code jako agent** - ReelForge ma wbudowany serwer MCP z 32 narzędziami (import plików, Reżyser, montaż, lektor, napisy, muzyka, grafiki, opisy, eksport, publikacja). Podłączasz go jednym kliknięciem: *Studio AI → Połącz z Claude Code* albo poleceniem:
  ```powershell
  claude mcp add --scope user reelforge -- "%LOCALAPPDATA%\Programs\ReelForge\ReelForge.exe" --mcp
  ```
  Przycisk *Utwórz folder roboczy* zakłada `Dokumenty\ReelForge Claude Code` z instrukcjami (`CLAUDE.md`), folderem `materialy` (wrzucasz pliki) i `eksport` (gotowe filmy). Otwierasz go w VS Code albo uruchamiasz w nim `claude` i piszesz np. „zrób rolkę 15 s z plików w folderze materialy”. Wszystko, co zrobi Claude Code, od razu widać w aplikacji. W *Studio AI* są gotowe polecenia do skopiowania.
- **Lektor offline** - polskie głosy Windows (Adam, Paulina) z czasami słów pod napisy karaoke. Głosy online (edge-tts) zostały jako opcja; gdy brak internetu, lektor sam przełącza się na głos offline.
- **Napisy offline od pierwszego uruchomienia** - model rozpoznawania mowy *small* jest dołączony do instalatora, nic nie trzeba pobierać.
- **Wbudowany copywriter** - haczyki, komunikaty, CTA, opisy i hashtagi pod cel, historię i emocję, bez klisz; przycisk *Napisz opis* przy każdej treści i *Podpowiedz haczyki* w Reżyserze.
- Internet jest potrzebny tylko do publikacji na Instagram/TikTok/Facebook i do głosów online.

## Nowe w 3.0 - Reżyser montażu

Wrzucasz zbiór ujęć, odpowiadasz na kilka pytań, dostajesz gotową rolkę zmontowaną tak, jak robi to doświadczony montażysta - a nie jak typowy generator.

- **Reżyser** (zakładka *Reżyser*) - kreator w 4 krokach: materiał → kierunek → słowa i muzyka → premiera. Pytania wynikają z tego, co jest w Twoich ujęciach (od którego zaczynamy, co jest kulminacją, jak pokazać poziome kadry, czy zostawić dźwięk otoczenia, co z ciemnymi ujęciami), plus cel, emocja, historia, tempo i długość.
- **Analiza ujęć** - dla każdego klipu: energia ruchu, ostrość, ekspozycja, kolorystyka, kierunek ruchu kamery, cięcia wewnątrz klipu, obecność mowy, punkt skupienia kadru. Reżyser wybiera z klipów najlepsze fragmenty (z akcją tuż po cięciu) i nie powtarza tych samych.
- **Dramaturgia montażu** - haczyk w pierwszych 0,5 s, przyspieszające budowanie, najlepsze ujęcie dokładnie na dropie muzyki, oddech, puenta z CTA. 80-90% to twarde cięcia na beat; efektowne przejście jest akcentem, nie ozdobnikiem.
- **Przejścia i efekty jak w montażowni** - whip pan z rozmyciem ruchu (w kierunku ruchu kamery), punch-in, błysk, glitch, light leak, przejście przez czerń, wstrząs, wyostrzenie, rampy prędkości ze zwolnieniem (interpolacja klatek), najazd do punktu skupienia, ziarno filmowe, kinowe pasy. Każde cięcie może mieć własne przejście.
- **Kompozytor muzyki bez licencji** - 8 stylów (energy, trap, chill, kinowy, luksus, pop, emocje, synthwave). Utwór powstaje *pod konkretny montaż*: tempo dopasowane do długości, drop z riserem i uderzeniem dokładnie na kulminacji, cisza tuż przed dropem, akord zamykający na CTA, głośność -14 LUFS. Muzykę generujesz też samodzielnie w *Bibliotece*.
- **Sound design** - whoosh, riser, impact, boom, glitch, swell dopasowywane automatycznie do przejść i efektów.
- **Warianty A/B/C** - „zgodnie z briefem”, „odważniej” i „filmowo” do porównania obok siebie, z osią czasu ról ujęć i listą decyzji reżyserskich.
- **Teksty bez klisz AI** - haczyki, komunikaty i opisy pisane według zasad copywritingu (konkret, liczba, detal, język klienta; zakaz „odkryj”, „magia”, „na wyższy poziom”). Przycisk *Podpowiedz haczyki*.
- **Agent zna Reżysera** - w Studiu AI wystarczy „zmontuj rolkę z tych ujęć”, agent przeanalizuje materiał, dopyta i użyje narzędzi `analyze_footage`, `direct_reel`, `compose_music`.
- **Nowy wygląd** - ciemny interfejs z kolorowymi akcentami; w edytorze osi czasu przejście, efekty i rampa prędkości dla każdej sceny.

## Nowe w 2.0

- **Aplikacja na Windows z instalatorem** - skrót na pulpicie, własne okno, bez wiersza poleceń.
- **Edytor wideo z osią czasu** - sceny przeciągasz, przycinasz, dzielisz (✂), podgląd klatki na żywo, cofanie zmian, skróty klawiszowe.
- **Automatyczne napisy z mowy** (Whisper, offline) w stylach **karaoke** (podświetlane słowo) i **bold** (duże słowa).
- **Lektor AI** - naturalne głosy neuronowe (polskie: Zofia, Marek i 10 innych), z czasami słów pod napisy.
- **Wycinanie pauz** z nagrań mówionych (jump cut) jednym kliknięciem.
- **Rolka z nagrania** - wgrywasz klip „do kamery”, dostajesz gotową rolkę: bez pauz, z haczykiem, napisami, filtrem i muzyką.
- **Cięcia na beat** muzyki (automatyczne wykrywanie tempa), **filtry kolorystyczne** (10 looków), **rozmyte tło** dla poziomych nagrań, **prędkość klipu** (0,25-4×), oryginalny dźwięk klipów z automatycznym ściszaniem muzyki, **pasek postępu**.
- **Ustawienia w aplikacji** - klucze API i połączenia wpisujesz w panelu, bez edycji plików.

---

## Co potrafi

| Obszar | Funkcje |
|---|---|
| **Reżyser** | Kreator montażu ze zbioru ujęć: analiza materiału, pytania naprowadzające, plan dramaturgii, cięcia na beat, dobór najlepszych fragmentów, przejścia i efekty do emocji, oryginalna muzyka pod montaż, sound design, warianty A/B/C |
| **Edytor wideo** | Oś czasu ze ścieżkami (wideo, teksty, napisy, lektor, muzyka), przeciąganie i przycinanie scen, dzielenie w miejscu głowicy, podgląd na żywo, inspektor sceny/tekstów/projektu, cofnij/ponów, skróty (spacja, S, Ctrl+Z/S/D, Delete) |
| **Studio AI** | Czat z agentem, strumieniowane odpowiedzi, podgląd na żywo każdego kroku (montaż, grafiki, opisy), karty gotowych treści w rozmowie, historia rozmów |
| **Wideo** | Rolki i filmy sprzedażowe 9:16 / 4:5 / 1:1 / 16:9, 91 przejść, 56 efektów, 26 filtrów, 15 stylów montażu, edycja krojów i efektów tekstu, prędkość i stabilizacja klipów, cięcia na beat, 11 stylów napisów, lektor AI, wycinanie pauz, ruch kamery na zdjęciach, muzyka z automatycznym wyciszaniem pod lektora, znak wodny z logo, okładka, strefy bezpieczne pod interfejs aplikacji |
| **Grafiki** | Posty, karuzele (do 20 slajdów), story; układy: okładka, tekst, lista, cytat, oferta z ceną (przekreślona stara cena), CTA, zdjęcie; licznik slajdów i strzałka „przesuń” |
| **Szybki start** | Szablony bez AI: film sprzedażowy, rolka ze zdjęć, karuzela z poradami - formularz → gotowa treść |
| **Publikacja** | Instagram (Reels, posty, karuzele, Stories), Facebook (Reels, zdjęcia, posty wielozdjęciowe, Stories), TikTok (wideo bezpośrednio lub jako szkic do skrzynki, karuzele zdjęć) |
| **Kalendarz** | Widok miesiąca, plan treści od agenta, akceptacja/odrzucanie, zmiana terminu, „opublikuj teraz” |
| **Niezawodność** | Harmonogram w tle, ponawianie z wycofaniem (2→5→15→30→60 min), rozróżnienie błędów chwilowych i autoryzacji, śledzenie przetwarzania po stronie platformy, odzyskiwanie po restarcie, odświeżanie tokenów TikTok |
| **Wyniki** | Zasięgi, wyświetlenia, polubienia, komentarze, udostępnienia, zapisy - agent korzysta z nich przy kolejnych pomysłach |
| **Marka** | Profil marki (oferta, odbiorcy, ton, zakazane słowa, stałe hashtagi, kolory, logo) - agent stosuje go w każdej treści |
| **Bezpieczeństwo** | Hasło do panelu, tokeny kont szyfrowane (Fernet), podpisane publiczne adresy plików, ochrona OAuth `state`, domyślnie każda publikacja agenta czeka na akceptację (autopilot do włączenia) |

---

## Instalacja na Windows (zalecana)

1. Pobierz **`ReelForge-Setup-4.0.0.exe`** (lub zbuduj go sam - niżej).
2. Uruchom go dwuklikiem z Eksploratora plików - instalator nie wymaga uprawnień administratora. Zostawia skrót na pulpicie i w menu Start.
3. Otwórz ReelForge → **Studio AI** → **Połącz z Claude Code** (jeśli używasz Claude Code). Klucz API nie jest potrzebny - program działa offline.

Projekty, materiały i ustawienia trafiają do `%LOCALAPPDATA%\ReelForge` (zostają po aktualizacji - nowszy instalator po prostu aktualizuje program). Odinstalowanie: *Ustawienia systemu → Aplikacje* albo „Odinstaluj ReelForge” w folderze programu.

**Jeśli coś nie działa:**
- *Windows SmartScreen* („System Windows ochronił ten komputer”) - plik nie ma płatnego podpisu cyfrowego: **Więcej informacji → Uruchom mimo to**.
- *Antywirus* (np. Avast/AVG „CyberCapture”, „Piaskownica”) może zatrzymać nowy, nieznany plik .exe. Pozwól na uruchomienie lub dodaj wyjątek dla instalatora i folderu `%LOCALAPPDATA%\Programs\ReelForge`.
- Dziennik instalatora: `%TEMP%\ReelForge-Setup.log`, dziennik aplikacji: `%LOCALAPPDATA%\ReelForge\logs`.
- Autotest wszystkich funkcji: `"%LOCALAPPDATA%\Programs\ReelForge\ReelForge.exe" --selftest raport.txt` (raport w pliku).
- Połączenia HTTPS korzystają z certyfikatów Windows, więc działają także z antywirusem skanującym HTTPS i za firmowym proxy.

### Budowanie instalatora

```powershell
python -m venv .venv; .venv\Scripts\activate
pip install -e ".[desktop,speech,build]"
python packaging/build.py
```

Wynik: `dist\ReelForge-Setup-4.0.0.exe` - jeden plik z aplikacją, ffmpeg, fontami i deinstalatorem. Brzmienia instrumentów ([GeneralUser GS](https://schristiancollins.com/generaluser.php), S. Christian Collins) umieść przed budowaniem w `packaging/vendor/soundfont/` (`GeneralUser-GS.sf2` i licencja jako `GeneralUser-LICENSE.txt`); bez nich uruchomiony z kodu program komponuje na samych syntezatorach. ffmpeg brany jest z `packaging/vendor/ffmpeg/` (ffmpeg.exe + ffprobe.exe), z `PATH` albo z pakietu `imageio-ffmpeg`.
Skrypt pobiera i dołącza model rozpoznawania mowy *small* (`packaging/vendor/models`) i sam sprawdza wynik: autotest zbudowanej aplikacji (render, napisy, lektor offline, rozpoznawanie mowy, copywriter, serwer MCP, okno), a potem próbna instalacja z porównaniem każdego pliku i deinstalacja. Instalator powstaje tylko, gdy wszystko przejdzie.

Aplikację desktopową możesz też uruchomić bez instalatora: `reelforge-desktop`.

## Instalacja na serwerze / z kodu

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

Uzupełnij w `.env` co najmniej `REELFORGE_SECRET_KEY` (`ANTHROPIC_API_KEY` tylko przy `REELFORGE_OFFLINE=0`; agentem w trybie offline jest Claude Code - `reelforge mcp`):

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

**Z Reżyserem** - zakładka *Reżyser*: zaznacz ujęcia (albo przeciągnij nowe), kliknij *Analizuj materiał*, odpowiedz na pytania i kliknij *Montuj*. Po 1-3 minutach na wariant masz gotowe filmy do porównania, z przyciskiem *Dopracuj w edytorze*.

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
├── render/       silnik montażu klatka po klatce (engine), przejścia, efekty, typografia (typo), filtry, grafiki, napisy, rytm,
│                 analiza ujęć (analysis), kompozytor muzyki (music), efekty dźwiękowe (sound), podgląd
├── platforms/    klienci API: Instagram, Facebook (Graph API), TikTok (Content Posting API)
├── services/     biblioteka, treści, szablony, publikacje, harmonogram, konta, mowa, lektor, montaż,
│                 Reżyser (director), analiza materiału (footage), muzyka (music)
├── desktop.py    aplikacja okienkowa (serwer w tle + okno WebView2)
├── web/          panel FastAPI + szablony + statyczne pliki
├── brand.py      profil marki
├── db.py         modele SQLite (SQLAlchemy)
└── cli.py        komendy reelforge
```

- **Agent** działa w pętli z narzędziami uruchamianymi lokalnie (montaż, pliki, tokeny kont). Publikacja zawsze przechodzi przez bramkę akceptacji, chyba że włączysz autopilota.
- **Render** to deterministyczny scenariusz (JSON) → klatki (NumPy/OpenCV) → ffmpeg (dekodowanie i kodowanie); te same scenariusze tworzy agent, szablony i Ty.
- **Publikacje** obsługuje wątek harmonogramu: atomowe przejęcie zadania, ponawianie, śledzenie przetwarzania i odzyskiwanie zawieszonych zadań po restarcie.

## Testy

```bash
pip install -e ".[dev,speech]"
pytest
```

Testy obejmują render (prawdziwy ffmpeg), Reżysera (analiza, plan, pełny montaż), kompozytora muzyki i efekty dźwiękowe, klientów API platform (odpowiedzi zamockowane zgodnie z dokumentacją), harmonogram publikacji, pętlę agenta i panel webowy.

## Fonty

W `assets/fonts` znajduje się Montserrat i rodziny z Google Fonts (SIL Open Font License, pliki `OFL.txt` i `OFL-fonts.txt`). Własne czcionki dodasz w edytorze. Własne fonty możesz wskazać zmienną `REELFORGE_FONTS_DIR`.

---

© Szymon Pochopień. Wszelkie prawa zastrzeżone.
