"""Style montażu - gotowe "charaktery" filmu, jakimi posługują się montażyści reklam i rolek.

Każdy styl to spójny zestaw decyzji: kolor, rodzaj przejść, ruch kamery, efekty na drop i w środku, typografia, kadrowanie i muzyka.
Dzięki temu film wygląda jak zrobiony przez jedną osobę z pomysłem, a nie jak losowy zbiór efektów.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EditStyle:
    key: str
    label: str
    hint: str
    color: str  # kolor kafelka w panelu
    music: tuple[str, ...]
    look: str
    impact: tuple[str, ...]  # przejścia na drop
    section: tuple[str, ...]  # przejścia na granicach sekcji
    accent: tuple[str, ...] = ()  # okazjonalne przejścia w środku sekcji
    accent_rate: float = 0.12
    section_rate: float = 0.35
    final: tuple[str, ...] = ("whip", "zoom_in_blur")  # wejście planszy CTA
    calm: bool = False  # płynne przenikania, spokojniejszy dźwięk
    motions: tuple[str, ...] = ("push_fast", "pan_right", "zoom_out", "orbit_left", "pan_up", "zoom_in", "orbit_right")
    fits: tuple[str, ...] = ()  # kadry w ramce / podzielony ekran jako urozmaicenie
    fit_rate: float = 0.0
    hook_fx: tuple[str, ...] = ("punch_in",)
    drop_fx: tuple[str, ...] = ("shake",)
    hero_fx: tuple[str, ...] = ()  # nastrój na ujęciu-bohaterze
    in_fx: tuple[str, ...] = ()  # wejścia ujęć po cięciu twardym
    in_rate: float = 0.0
    beat_fx: tuple[str, ...] = ()  # puls w rytm muzyki na dłuższych ujęciach
    beat_rate: float = 0.0
    cta_fx: tuple[str, ...] = ()
    fx_strength: float = 1.0
    ramp: str = "none"  # rampa prędkości ujęcia-bohatera
    flow_ramp: str = "none"  # rampa na pojedynczych dłuższych klipach
    grain: float = 0.0
    letterbox: bool = False
    hook_text: str = "viral"
    title_text: str = "viral"
    line_text: str = "minimal"
    cta_font: str = "montserrat"
    cta_loop: str = "pulse"
    subtitles: str = "karaoke"


def _all(*items: EditStyle) -> dict[str, EditStyle]:
    return {s.key: s for s in items}


EDIT_STYLES: dict[str, EditStyle] = _all(
    EditStyle(
        "viral", "Viral", "Szybkie najazdy, mocne napisy, cięcia na beat - styl najczęściej oglądanych rolek", "#ff3d6e",
        ("energy", "phonk", "trap"), "vivid",
        impact=("flash_zoom", "zoom_in_blur", "shake_cut"), section=("whip", "zoom_in_blur", "spin_cw", "stretch"), accent=("whip", "zoom_out_blur", "diagonal"),
        accent_rate=0.2, fits=("split3", "card"), fit_rate=0.12, in_fx=("punch_in", "zoom_blur_in"), in_rate=0.35,
        beat_fx=("beat_zoom",), beat_rate=0.3, ramp="fast_slow", flow_ramp="velocity", hook_text="viral", title_text="viral", line_text="marker",
        cta_font="kanit", subtitles="viral"),
    EditStyle(
        "hype", "Hype / sport", "Maksymalna energia: stroboskop, wstrząsy, zwolnienia na akcji", "#ff5b1f",
        ("phonk", "dnb", "trap"), "bleach",
        impact=("shake_cut", "strobe", "flash_zoom"), section=("shake_cut", "spin_ccw", "whip", "zoom_in_blur", "glitch"), accent=("whip", "roll_left", "rgb_slices"),
        accent_rate=0.24, fits=("split3", "split2"), fit_rate=0.12, hook_fx=("zoom_blur_in",), drop_fx=("shake", "beat_flash"),
        in_fx=("punch_in", "shake", "flash_in"), in_rate=0.4, beat_fx=("beat_shake", "beat_rgb", "beat_zoom"), beat_rate=0.4, ramp="fast_slow",
        flow_ramp="velocity", grain=0.12, hook_text="impact", title_text="impact", line_text="outline", cta_font="anton", cta_loop="beat", subtitles="anton"),
    EditStyle(
        "street", "Streetwear", "Surowy miejski klimat: glitch, paski, pochylone litery 3D", "#c8ff00",
        ("trap", "hiphop", "phonk"), "y2k",
        impact=("glitch", "rgb_slices", "flash_zoom"), section=("stripes", "rgb_slices", "whip", "split_slide"), accent=("glitch", "whip", "zigzag"),
        accent_rate=0.2, motions=("push_fast", "diagonal", "handheld", "pull_fast", "roll", "pan_left"), fits=("split3", "filmstrip", "split2"), fit_rate=0.2,
        drop_fx=("shake", "rgb_split"), in_fx=("punch_in", "glitch_in"), in_rate=0.3, beat_fx=("beat_rgb", "beat_zoom"), beat_rate=0.3, ramp="fast_slow",
        flow_ramp="velocity", grain=0.25, hook_text="street", title_text="street", line_text="outline", cta_font="kanit_italic", cta_loop="beat", subtitles="bold"),
    EditStyle(
        "cinematic", "Kino / zwiastun", "Filmowy kolor, pasy, powolne najazdy i potężne uderzenie na kulminacji", "#e2a04a",
        ("cinematic", "trailer", "emotional"), "blockbuster",
        impact=("flash", "light_sweep", "film_burn"), section=("dip", "luma_fade", "leak", "glow_dissolve"), accent=("dissolve",), accent_rate=0.06,
        final=("dip", "luma_fade"), calm=True, motions=("zoom_in", "rise", "orbit_left", "zoom_out", "orbit_right", "float"), hook_fx=("zoom_drift",),
        drop_fx=("zoom_drift", "halation"), ramp="fast_slow", grain=0.22, letterbox=True, hook_text="cinema", title_text="cinema", line_text="cinema",
        cta_font="oswald", cta_loop="none", subtitles="clean"),
    EditStyle(
        "luxury", "Luksus", "Złoto, miękkie światło, długie ujęcia - perfumy, biżuteria, beauty", "#d4b26a",
        ("luxury", "piano", "ambient"), "luxe",
        impact=("light_sweep", "glow_dissolve"), section=("glow_dissolve", "luma_fade", "light_sweep", "dissolve"), accent=("dissolve",), accent_rate=0.08,
        final=("dip", "glow_dissolve"), calm=True, motions=("zoom_in", "orbit_left", "rise", "zoom_out", "orbit_right", "float"), hook_fx=("zoom_drift",),
        drop_fx=("zoom_drift", "glow"), hero_fx=("sparkles",), cta_fx=("bokeh",), fx_strength=0.8, ramp="fast_slow", grain=0.1, hook_text="luxury",
        title_text="luxury", line_text="editorial", cta_font="cormorant", cta_loop="shimmer", subtitles="serif"),
    EditStyle(
        "product", "Reklama produktu", "Czysto i precyzyjnie jak w reklamach technologii: płynne ruchy 3D, minimum słów", "#5aa8ff",
        ("corporate", "luxury", "energy"), "commercial",
        impact=("light_sweep", "zoom_in_blur"), section=("parallax_left", "parallax_right", "morph_blur", "light_sweep", "cube_left"), accent=("whip", "morph_blur"),
        accent_rate=0.14, final=("zoom_in_blur", "parallax_left"), motions=("orbit_left", "push_fast", "orbit_right", "rise", "zoom_in"),
        fits=("card", "phone"), fit_rate=0.2, hook_fx=("zoom_drift",), drop_fx=("zoom_drift",), in_fx=("punch_in",), in_rate=0.15, ramp="fast_slow",
        hook_text="minimal", title_text="minimal", line_text="glass", cta_font="outfit", subtitles="clean"),
    EditStyle(
        "tech", "Technologia", "Neonowe światło, cyfrowe zakłócenia, kod i interfejsy", "#22d3ee",
        ("techno", "corporate", "retro"), "neon",
        impact=("glitch", "rgb_slices", "flash_zoom"), section=("pixelize", "rgb_slices", "cube_left", "tunnel", "doors"), accent=("glitch", "whip"),
        accent_rate=0.16, fits=("phone", "card"), fit_rate=0.22, hook_fx=("glitch_in",), drop_fx=("rgb_split", "shake"), in_fx=("glitch_in", "pixel_in"), in_rate=0.2,
        beat_fx=("beat_rgb",), beat_rate=0.25, ramp="fast_slow", hook_text="cyber", title_text="tech", line_text="tech", cta_font="space", subtitles="box"),
    EditStyle(
        "vlog", "Vlog / lifestyle", "Naturalne światło, kamera z ręki, polaroidy - jak dobry film z podróży", "#ff9a3d",
        ("acoustic", "upbeat", "chill"), "portra",
        impact=("film_burn", "leak", "flash"), section=("leak", "film_burn", "parallax_left", "brush"), accent=("whip", "smoothleft"), accent_rate=0.12,
        final=("leak", "dissolve"), motions=("handheld", "zoom_in", "pan_right", "float", "pan_left", "zoom_out"), fits=("polaroid", "filmstrip"), fit_rate=0.22,
        hook_fx=("handheld",), drop_fx=("zoom_drift",), hero_fx=("light_leak",), in_fx=("flash_in",), in_rate=0.12, grain=0.15, hook_text="marker",
        title_text="handwritten", line_text="handwritten", cta_font="poppins", subtitles="panel"),
    EditStyle(
        "retro", "Retro VHS", "Taśma, ziarno, syntezatory - nostalgia lat 80. i 90.", "#e07a5f",
        ("retro", "funk", "hiphop"), "vintage",
        impact=("vhs", "flash", "film_burn"), section=("vhs", "static", "film_burn", "tv_off"), accent=("vhs", "leak"), accent_rate=0.12,
        final=("tv_off", "film_burn"), motions=("zoom_in", "pan_right", "handheld", "zoom_out"), fits=("polaroid", "filmstrip", "split2"), fit_rate=0.2,
        hook_fx=("vhs",), drop_fx=("old_film",), hero_fx=("light_leak",), cta_fx=("vhs",), fx_strength=0.75, grain=0.4, hook_text="retro", title_text="retro",
        line_text="retro", cta_font="righteous", subtitles="box"),
    EditStyle(
        "minimal", "Minimal / magazyn", "Dużo oddechu, elegancka typografia, spokojny rytm", "#cfd3da",
        ("jazz", "piano", "chill"), "matte",
        impact=("luma_fade", "dissolve"), section=("dissolve", "smoothup", "luma_fade", "coverleft"), accent_rate=0.0, final=("dissolve", "smoothup"), calm=True,
        motions=("zoom_in", "float", "zoom_out", "rise"), fits=("card",), fit_rate=0.12, hook_fx=("zoom_drift",), drop_fx=("zoom_drift",), grain=0.08,
        hook_text="editorial", title_text="editorial", line_text="minimal", cta_font="outfit", cta_loop="none", subtitles="serif"),
    EditStyle(
        "food", "Jedzenie", "Soczyste kolory, zbliżenia i zwolnienia - restauracje, kawiarnie, przepisy", "#ff7a45",
        ("funk", "jazz", "latin"), "food",
        impact=("zoom_in_blur", "flash"), section=("smoke", "whip", "circleopen", "liquid"), accent=("whip", "zoom_in_blur"), accent_rate=0.16,
        final=("smoke", "circleopen"), motions=("push_fast", "zoom_in", "orbit_left", "pan_right", "zoom_out"), fits=("split3", "polaroid"), fit_rate=0.12,
        drop_fx=("zoom_drift",), hero_fx=("glow",), in_fx=("punch_in",), in_rate=0.25, beat_fx=("beat_zoom",), beat_rate=0.15, fx_strength=0.8, ramp="fast_slow",
        hook_text="marker", title_text="handwritten", line_text="marker", cta_font="poppins", subtitles="panel"),
    EditStyle(
        "romantic", "Emocje", "Złota godzina, miękkie przenikania i bokeh - śluby, rodzina, historie ludzi", "#ff8fab",
        ("emotional", "piano", "acoustic"), "golden",
        impact=("leak", "glow_dissolve"), section=("ink", "glow_dissolve", "leak", "dissolve"), accent=("dissolve",), accent_rate=0.08, final=("glow_dissolve", "dissolve"),
        calm=True, motions=("zoom_in", "float", "zoom_out", "rise", "pan_right"), fits=("polaroid",), fit_rate=0.12, hook_fx=("zoom_drift",),
        drop_fx=("zoom_drift", "dream"), hero_fx=("bokeh",), cta_fx=("bokeh",), fx_strength=0.75, ramp="slow_middle", grain=0.1, hook_text="editorial",
        title_text="handwritten", line_text="handwritten", cta_font="playfair", cta_loop="none", subtitles="serif"),
    EditStyle(
        "fun", "Zabawnie", "Komiksowe napisy, sprężyste przejścia, konfetti", "#ffd23f",
        ("funk", "upbeat", "latin"), "bright",
        impact=("elastic_up", "star", "zoom_in_blur"), section=("elastic_left", "swirl", "cube_left", "heart", "flip_h", "star"), accent=("whip", "elastic_left", "zigzag"),
        accent_rate=0.24, final=("elastic_up", "swing_in"), fits=("polaroid", "split2", "circle"), fit_rate=0.2, hook_fx=("drop_in",), drop_fx=("shake",),
        in_fx=("punch_in", "drop_in", "spin_in"), in_rate=0.35, beat_fx=("beat_zoom", "dutch"), beat_rate=0.3, cta_fx=("confetti",), hook_text="comic",
        title_text="comic", line_text="ransom", cta_font="bangers", cta_loop="wiggle", subtitles="viral"),
    EditStyle(
        "summer", "Wakacje", "Słońce, woda, luz - podróże, plaża, festiwale", "#3dd6c8",
        ("tropical", "afro", "latin"), "summer",
        impact=("flash", "ripple", "leak"), section=("liquid", "ripple", "leak", "parallax_right", "whip"), accent=("whip", "smoothleft"), accent_rate=0.16,
        final=("ripple", "leak"), motions=("pan_right", "push_fast", "handheld", "zoom_out", "orbit_left"), fits=("polaroid", "split3"), fit_rate=0.16,
        drop_fx=("zoom_drift",), hero_fx=("sun_rays",), in_fx=("punch_in", "flash_in"), in_rate=0.22, beat_fx=("beat_zoom",), beat_rate=0.2, ramp="fast_slow",
        fx_strength=0.85, hook_text="gradient", title_text="gradient", line_text="marker", cta_font="outfit", subtitles="viral"),
    EditStyle(
        "dark", "Mrok / napięcie", "Głębokie cienie, dym, zakłócenia - tajemnica przed premierą", "#8b5cf6",
        ("trailer", "techno", "phonk"), "moody",
        impact=("shatter", "glitch", "flash"), section=("smoke", "ink", "glitch", "dip", "static"), accent=("glitch", "whip"), accent_rate=0.14, final=("dip", "smoke"),
        motions=("zoom_in", "push_fast", "rise", "handheld", "zoom_out"), hook_fx=("blur_in",), drop_fx=("shake", "rgb_split"), hero_fx=("embers",),
        in_fx=("flash_in",), in_rate=0.15, beat_fx=("beat_shake",), beat_rate=0.2, ramp="fast_slow", grain=0.3, fx_strength=0.85, hook_text="cyber",
        title_text="impact", line_text="cinema", cta_font="anton", cta_loop="none", subtitles="glow"),
)

# emocja z briefu -> style dla wariantów A / B / C (każdy wariant to inny pomysł na ten sam materiał)
FEELING_STYLES: dict[str, tuple[str, str, str]] = {
    "energia": ("viral", "hype", "street"),
    "luksus": ("luxury", "product", "cinematic"),
    "cieplo": ("vlog", "summer", "romantic"),
    "humor": ("fun", "viral", "retro"),
    "napiecie": ("dark", "hype", "cinematic"),
    "spokoj": ("minimal", "romantic", "cinematic"),
    "inspiracja": ("cinematic", "vlog", "product"),
    "nostalgia": ("retro", "vlog", "minimal"),
}


def pick(style: str | None, feeling: str, variant: int = 0) -> EditStyle:
    if style and style in EDIT_STYLES:
        return EDIT_STYLES[style]
    return EDIT_STYLES[FEELING_STYLES[feeling][variant % 3]]


def options() -> list[dict[str, str]]:
    return [{"key": s.key, "label": s.label, "hint": s.hint, "color": s.color} for s in EDIT_STYLES.values()]


# --------------------------------------------------------------------------- zmiana stylu gotowego projektu

_TEXT_LOOK = ("preset", "font", "weight", "size", "color", "color2", "accent_color", "box_color", "effect", "box", "uppercase", "letter_spacing",
              "line_spacing", "align", "rotation", "animation", "animation_out", "animation_speed", "loop")


def restyle(spec: dict[str, Any], key: str, seed: int = 1) -> dict[str, Any]:
    """Nakłada styl montażu na istniejący scenariusz. Treść, ujęcia, kolejność, długości i dźwięk zostają bez zmian."""
    st = EDIT_STYLES[key]
    r = random.Random(f"{key}-{seed}")
    out = copy.deepcopy(spec)
    scenes = out["scenes"]
    n = len(scenes)
    # ujęcie-bohater: najdłuższa scena ze środka filmu
    hero = max(range(1, n - 1), key=lambda i: scenes[i]["duration"]) if n > 2 else -1
    prev_tr, last_fit, used = "cut", -9, []
    for i, sc in enumerate(scenes):
        bg = sc["background"]
        first, last = i == 0, i == n - 1 and n > 1
        pool = st.impact if i == hero else st.final if last else st.section
        tr = "cut"
        room = min(sc["duration"], scenes[i - 1]["duration"]) if i else 0.0
        if i and (i == hero or last or (prev_tr == "cut" and r.random() < 0.55)) and room >= 0.8:
            fresh = [x for x in pool if x not in used[-2:]] or list(pool)
            tr = r.choice(fresh)
            used.append(tr)
        sc["transition"] = ("whip_left" if r.random() < 0.5 else "whip_right") if tr == "whip" else tr
        sc["transition_duration"] = None
        prev_tr = tr
        fx = list(st.hook_fx) if first else [*st.drop_fx, *st.hero_fx] if i == hero else list(st.cta_fx) if last else []
        if not fx and tr == "cut" and st.in_fx and r.random() < st.in_rate:
            fx = [r.choice(st.in_fx)]
        if not first and not last and i != hero and st.beat_fx and sc["duration"] >= 0.9 and r.random() < st.beat_rate:
            fx.append(r.choice(st.beat_fx))
        sc["effects"], sc["fx_strength"] = list(dict.fromkeys(fx)), st.fx_strength
        bg["look"] = None
        if bg["type"] == "asset":
            if bg["fit"] not in ("cover", "contain_blur", "contain"):  # ramka z poprzedniego stylu
                bg["fit"] = "cover"
            if st.fits and not first and not last and i != hero and i - last_fit > 2 and sc["duration"] >= 0.7 and r.random() < st.fit_rate * 1.6:
                bg["fit"], last_fit = r.choice(st.fits), i
        if bg["motion"] != "none":  # zdjęcia mają ruch kamery, klipy ruszają się same
            bg["motion"] = st.motions[i % len(st.motions)]
        for tx in sc["texts"]:
            role = tx.get("style", "title")
            for name in _TEXT_LOOK:
                tx.pop(name, None)
            if role in ("cta", "price", "badge"):  # plakietki zachowują kształt, zmieniają krój i ruch
                tx.update(font=st.cta_font, animation="blur_in" if st.calm else "elastic", loop=st.cta_loop if role == "cta" else "none")
            else:
                tx["preset"] = st.hook_text if first or role == "hook" else st.line_text if role in ("body", "caption", "small") else st.title_text
    out.update(transition="cut", look=st.look, look_strength=1.0, grain=st.grain, letterbox=st.letterbox and out["format"] in ("9:16", "16:9"),
               auto_grade=max(0.6, out.get("auto_grade") or 0), auto_sfx=True, subtitle_style=st.subtitles)
    for name in ("subtitle_font", "subtitle_color", "subtitle_accent", "subtitle_uppercase"):
        out[name] = None
    return out
