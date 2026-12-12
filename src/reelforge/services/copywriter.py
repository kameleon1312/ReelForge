"""Wbudowany copywriter offline: haczyki, teksty na ekran, CTA, opisy postów i hashtagi - bez API.

Teksty składane są z bibliotek fraz dobranych do celu, struktury i emocji montażu, z danymi marki
(nazwa, oferta, CTA, hashtagi). Zasady jak u dobrego copywritera krótkich form:
- haczyk do 7 słów, działa bez dźwięku; CTA 2-4 słowa,
- żadnych klisz ("odkryj", "przenieś na wyższy poziom", "magia", "rewolucja", "niezapomniane wrażenia"…),
- żadnych zmyślonych faktów (cen, liczb, terminów, opinii) - konkret pochodzi tylko od twórcy i z opisu marki,
- frazy są gramatycznie zamknięte (bez wstawiania rzeczowników w odmianie), więc zawsze brzmią naturalnie.
Wynik jest powtarzalny dla tego samego ziarna (seed), a różny dla kolejnych wariantów.
"""

from __future__ import annotations

import random
import re
import unicodedata
from typing import Any

from ..brand import BrandKit

# --------------------------------------------------------------------------- biblioteki fraz

HOOKS_GOAL: dict[str, list[str]] = {
    "sprzedaz": [
        "Tego brakowało w Twoim dniu", "Mniej kombinowania, więcej efektu", "Zobacz, jak to działa",
        "3 powody, żeby to mieć", "Zrobione porządnie. Od początku do końca", "Tak wygląda to z bliska",
        "Sprawdzone w praktyce, nie na papierze", "Prosto. Wygodnie. Bez kompromisów",
    ],
    "zasieg": [
        "Poczekaj do końca", "Nikt o tym nie mówi", "Nie przewijaj jeszcze", "Ten detal zmienia wszystko",
        "Zrób to inaczej niż wszyscy", "Obejrzyj dwa razy", "Tego się nie spodziewasz", "Zobacz, co się stanie",
    ],
    "marka": [
        "Tak pracujemy na co dzień", "Robimy to po swojemu", "Detale, na których nam zależy",
        "Za kulisami jednego dnia", "Kim jesteśmy w 15 sekund", "Tu wszystko ma znaczenie",
    ],
    "edukacja": [
        "3 rzeczy, które warto wiedzieć", "Najczęstszy błąd i jak go uniknąć", "Zrób to w 3 krokach",
        "Zapisz, przyda się", "Tego nie uczą w poradnikach", "Szybka lekcja na dziś", "Krok po kroku, bez teorii",
    ],
    "wydarzenie": [
        "Tak to wyglądało", "Atmosfera mówi sama za siebie", "Byłeś? Oznacz się", "Zapisz datę",
        "To trzeba zobaczyć na żywo", "Kilka chwil z wydarzenia",
    ],
    "opinie": [
        "Efekt mówi sam za siebie", "Przed i po. Bez filtrów", "Tak wygląda to naprawdę",
        "Prawdziwi ludzie, prawdziwe efekty", "Zobacz bez upiększeń", "Klienci pokazują sami",
    ],
}

HOOKS_STORY: dict[str, list[str]] = {
    "problem_rozwiazanie": ["Masz dość tego problemu?", "Znasz to uczucie?", "Ten problem ma proste rozwiązanie",
                            "Koniec z tym raz na zawsze"],
    "przed_po": ["Przed i po. Bez filtrów", "Zobacz różnicę", "Tak było. Tak jest teraz", "Jedna zmiana, duży efekt"],
    "pokaz": ["Zobacz z bliska", "Każdy detal ma sens", "Tak to działa w praktyce", "Pokażemy wszystko"],
    "kulisy": ["Jak to powstaje od zera", "Zajrzyj za kulisy", "Tego zwykle nie pokazujemy", "Od surowca do efektu"],
    "lista": ["Top 3, o których mało kto wie", "3 rzeczy w 15 sekund", "Zapisz tę listę", "Lista, która oszczędza czas"],
    "nastroj": ["Zatrzymaj się na chwilę", "Tylko klimat", "Włącz dźwięk", "Chwila dla siebie"],
    "zapowiedz": ["Coś się zbliża", "Już niedługo", "Zgadnij, co szykujemy", "Bądź pierwszy"],
}

FEELING_HOOKS: dict[str, list[str]] = {
    "energia": ["Podkręcamy tempo", "Teraz albo nigdy", "Zero nudy"],
    "luksus": ["Klasa w detalu", "Spokojnie. Starannie. Pięknie", "Jakość, którą widać"],
    "cieplo": ["Z sercem, od początku", "Coś dobrego na dziś", "Dla ludzi, nie dla statystyk"],
    "humor": ["Tego się nie odzobaczy", "Spokojnie, to tylko my", "Plan był inny"],
    "napiecie": ["Coś tu się nie zgadza", "Ostatnie sekundy są najważniejsze", "Patrz uważnie"],
    "spokoj": ["Zwolnij na chwilę", "Oddech. Spokój. Detal", "Bez pośpiechu"],
    "inspiracja": ["Zacznij od małego kroku", "Zrób to po swojemu", "Pomysł na dziś"],
    "nostalgia": ["Pamiętasz to?", "Jak dawniej, tylko lepiej", "Wracamy do korzeni"],
}

MESSAGES: dict[str, list[str]] = {
    "sprzedaz": ["Jakość, którą widać", "Zrobione porządnie", "Prosto i skutecznie", "Dla wymagających", "Sprawdź sam"],
    "zasieg": ["Teraz już wiesz", "Właśnie o to chodzi", "Zapamiętaj to", "Powtórz to u siebie"],
    "marka": ["Robimy to z pasją", "Detal ma znaczenie", "To jesteśmy my", "Tak wygląda nasza jakość"],
    "edukacja": ["Proste, gdy wiesz jak", "Teraz zrobisz to sam", "Zapisz i wróć później", "Działa w praktyce"],
    "wydarzenie": ["Do zobaczenia następnym razem", "To była noc", "Energia nie do podrobienia", "Dziękujemy, że byliście"],
    "opinie": ["Efekt mówi sam za siebie", "Prawdziwe historie", "Bez upiększeń", "Tak to wygląda naprawdę"],
}

LINES: dict[str, list[list[str]]] = {
    "problem_rozwiazanie": [["Znasz to?", "Tracisz czas i nerwy", "Jest prostszy sposób", "Tak to działa"],
                            ["Ciągle to samo?", "Szkoda Twojego czasu", "Zrób to inaczej", "Różnica od razu"]],
    "przed_po": [["Tak było", "Kilka zmian", "Tak jest teraz"], ["Punkt wyjścia", "Praca nad detalem", "Efekt"]],
    "pokaz": [["Zobacz detale", "Prosty w użyciu", "Pasuje do Ciebie"], ["Z bliska", "W akcji", "W codziennym użyciu"]],
    "kulisy": [["Zaczynamy od zera", "Każdy detal ręcznie", "Sprawdzamy wszystko", "Gotowe"],
               ["Plan", "Praca", "Poprawki", "Efekt"]],
    "lista": [["Po pierwsze", "Po drugie", "Po trzecie"], ["Numer 1", "Numer 2", "Numer 3"]],
    "nastroj": [["Zwolnij", "Poczuj klimat", "Zostań na chwilę"], ["Światło", "Ruch", "Chwila"]],
    "zapowiedz": [["Pracujemy nad czymś", "Już niedługo", "Bądź pierwszy"], ["Coś nowego", "Ostatnie szlify", "Wkrótce"]],
    "auto": [["Zobacz", "Poczuj", "Sprawdź"], ["Krok pierwszy", "Krok drugi", "Efekt"]],
}

CTAS: dict[str, list[str]] = {
    "sprzedaz": ["Zamów teraz", "Sprawdź ofertę", "Link w bio", "Napisz do nas"],
    "zasieg": ["Obserwuj po więcej", "Udostępnij znajomym", "Zostaw komentarz", "Zapisz na później"],
    "marka": ["Obserwuj nas", "Poznaj nas bliżej", "Zajrzyj do nas", "Zostań z nami"],
    "edukacja": ["Zapisz na później", "Wyślij komuś", "Obserwuj po więcej", "Zapisz i wypróbuj"],
    "wydarzenie": ["Zapisz datę", "Dołącz do nas", "Oznacz znajomych", "Do zobaczenia"],
    "opinie": ["Sprawdź sam", "Napisz do nas", "Umów się", "Zobacz więcej"],
}

GOAL_TAGS: dict[str, list[str]] = {
    "sprzedaz": ["oferta", "zakupy"], "zasieg": ["reels", "viral"], "marka": ["zakulisami", "pasja"],
    "edukacja": ["porady", "wiedza"], "wydarzenie": ["event", "relacja"], "opinie": ["opinie", "efekty"],
}

CLICHES = ("odkryj", "przenieś", "wyższy poziom", "w świecie", "magia", "magiczn", "rewolucj", "niezapomnian",
           "twoja podróż", "nie czekaj", "wyjątkow")

STOPWORDS = {"i", "oraz", "w", "z", "na", "do", "dla", "od", "po", "o", "a", "the", "and", "of", "to", "się", "jest", "są",
             "nasz", "nasza", "nasze", "który", "która", "które", "lub", "albo", "też", "jak", "przez", "ze", "we", "co"}


# --------------------------------------------------------------------------- pomocnicze


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _short(text: str, max_words: int) -> str:
    """Pierwsze zdanie, jeśli mieści się w limicie słów - inaczej pusty tekst (nie ucinamy w pół myśli)."""
    first = re.split(r"(?<=[.!?\n])\s", _clean(text), maxsplit=1)[0].strip(" .")
    return first if first and len(first.split()) <= max_words else ""


def _ok(text: str, brand: BrandKit) -> bool:
    low = text.lower()
    banned = [w.strip().lower() for w in brand.banned_words if w.strip()]
    return bool(text) and not any(c in low for c in CLICHES) and not any(w in low for w in banned)


def _pick(r: random.Random, pool: list[str], brand: BrandKit, avoid: set[str] | None = None) -> str:
    opts = [p for p in pool if _ok(p, brand) and p not in (avoid or set())]
    return r.choice(opts) if opts else ""


def hashtag(word: str) -> str:
    """Hashtag z dowolnego tekstu: bez spacji i znaków specjalnych, z zachowaniem polskich liter."""
    w = unicodedata.normalize("NFC", word.strip().lstrip("#"))
    w = re.sub(r"[^\w]", "", w, flags=re.UNICODE)
    return f"#{w.lower()}" if len(w) >= 3 else ""


def hashtags(brand: BrandKit, goal: str = "zasieg", extra_text: str = "", limit: int = 5) -> list[str]:
    """Hashtagi: stałe marki, potem słowa kluczowe branży/oferty/tekstu, na końcu tematyczne dla celu."""
    out: list[str] = []

    def add(tag: str) -> None:
        if tag and tag.lower() not in {t.lower() for t in out}:
            out.append(tag)

    for t in brand.hashtags_core:
        add(hashtag(t))
    words = re.findall(r"[\wąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{4,}", " ".join([brand.industry, extra_text, brand.offer[:200]]))
    for w in words:
        if w.lower() not in STOPWORDS:
            add(hashtag(w))
        if len(out) >= limit - 1:
            break
    for t in GOAL_TAGS.get(goal, []):
        add(hashtag(t))
    if brand.name and len(brand.name) <= 24 and brand.name != "Moja marka":
        add(hashtag(brand.name))
    return out[:limit]


# --------------------------------------------------------------------------- API modułu


def hooks(brand: BrandKit, goal: str = "zasieg", story: str = "auto", feeling: str = "energia", n: int = 5,
          seed: int = 1, own: str = "") -> list[str]:
    """Propozycje haczyków (różne podejścia: cel, struktura, emocja)."""
    r = random.Random(f"hooks:{seed}:{goal}:{story}:{feeling}")
    pools = [HOOKS_STORY.get(story, []), HOOKS_GOAL.get(goal, HOOKS_GOAL["zasieg"]), FEELING_HOOKS.get(feeling, [])]
    out: list[str] = []
    if own.strip() and _ok(own.strip(), brand):
        out.append(_clean(own)[:120])
    i = 0
    while len(out) < n and i < 40:
        pool = pools[i % len(pools)] or pools[1]
        h = _pick(r, pool, brand, set(out))
        if h:
            out.append(h)
        i += 1
    return out[:n]


def write(brief: Any, brand: BrandKit, footage_desc: list[str] | None = None, n_lines: int = 4, seed: int = 1) -> dict[str, Any]:
    """Komplet tekstów do montażu - ta sama struktura co odpowiedź modelu AI w reżyserze."""
    goal, story, feeling = getattr(brief, "goal", "zasieg"), getattr(brief, "story", "auto"), getattr(brief, "feeling", "energia")
    r = random.Random(f"copy:{seed}:{goal}:{story}:{feeling}")
    own_hook, own_msg, own_cta = (_clean(getattr(brief, k, "")) for k in ("hook", "message", "cta"))

    hook_list = hooks(brand, goal, story, feeling, n=3, seed=seed, own=own_hook)
    hook = hook_list[0] if hook_list else ""

    message = own_msg or _short(brand.offer, 6) or _pick(r, MESSAGES.get(goal, MESSAGES["zasieg"]), brand, {hook})
    cta = own_cta or (brand.cta_default if goal == "sprzedaz" and brand.cta_default else "") \
        or _pick(r, CTAS.get(goal, CTAS["zasieg"]), brand)

    lines: list[str] = []
    if getattr(brief, "text_amount", "minimum") == "narracja" and n_lines > 0:
        sets = LINES.get(story) or LINES["auto"]
        lines = [x for x in r.choice(sets) if _ok(x, brand)][:n_lines]

    title = _clean(own_hook or hook or message)[:60] or "Rolka"
    body = [hook]
    if message and message.lower() != hook.lower():
        body.append(message + ("." if message[-1:] not in ".!?" else ""))
    offer_line = _short(brand.offer, 14)
    if offer_line and offer_line != message:
        body.append(offer_line + "." if offer_line[-1:] not in ".!?" else offer_line)
    caption = "\n\n".join([body[0], " ".join(body[1:])] if len(body) > 1 else body)
    caption += f"\n\n👉 {cta}" if cta else ""
    tags = hashtags(brand, goal, " ".join([own_hook, own_msg] + (footage_desc or [])[:3]))
    if tags:
        caption += "\n\n" + " ".join(tags)
    return {"hooks": hook_list, "hook": hook, "message": message, "lines": lines, "cta": cta,
            "caption": caption.strip(), "title": title, "source": "offline"}


def caption_for(brand: BrandKit, title: str = "", texts: list[str] | None = None, kind: str = "reel",
                goal: str | None = None, seed: int = 1) -> str:
    """Opis posta do gotowej treści: haczyk z tytułu/tekstów na ekranie, wartość, CTA i hashtagi."""
    texts = [_clean(t) for t in (texts or []) if _clean(t)]
    goal = goal or ("sprzedaz" if kind == "sales_video" else ("edukacja" if kind == "carousel" else "zasieg"))
    r = random.Random(f"caption:{seed}:{title}:{kind}")
    first = texts[0] if texts else (_clean(title) or _pick(r, HOOKS_GOAL[goal], brand))
    middle = [t for t in texts[1:-1] if t.lower() != first.lower()][:4]
    cta = (texts[-1] if len(texts) > 1 and len(texts[-1].split()) <= 5 else "") or brand.cta_default \
        or _pick(r, CTAS[goal], brand)
    parts = [first]
    if middle:
        parts.append("\n".join(f"✔ {m}" for m in middle) if kind in ("carousel", "sales_video") else " ".join(middle))
    offer_line = _short(brand.offer, 14)
    if offer_line and kind == "sales_video":
        parts.append(offer_line)
    if kind == "carousel":
        parts.append("Przesuń, żeby zobaczyć wszystko →")
    parts.append(f"👉 {cta}")
    tags = hashtags(brand, goal, " ".join([title] + texts[:4]))
    if tags:
        parts.append(" ".join(tags))
    return "\n\n".join(p for p in parts if p).strip()


def texts_from_spec(spec: dict[str, Any]) -> list[str]:
    """Teksty widoczne na ekranie (kolejność montażu) - podstawa opisu posta."""
    out: list[str] = []
    for sc in spec.get("scenes", []) or []:
        for t in sc.get("texts", []) or []:
            if t.get("text"):
                out.append(str(t["text"]))
    for sl in spec.get("slides", []) or []:  # karuzele/grafiki
        if not isinstance(sl, dict):
            continue
        for k in ("headline", "body"):
            if sl.get(k):
                out.append(str(sl[k]).split("\n")[0])
        out.extend(str(x) for x in (sl.get("items") or [])[:3])
        if sl.get("cta"):
            out.append(str(sl["cta"]))
    return out
