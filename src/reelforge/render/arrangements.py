"""Aranżacje stylów muzycznych: kto gra, co gra i jak brzmi w miksie.

Siatki perkusji: 16 szesnastek na takt, cyfra = siła uderzenia (1-9), kropka = pauza; 32 znaki = wzór dwutaktowy.
Wersje 1-3 to poziomy energii sekcji (1 = lekki rytm, 2 = groove, 3 = kulminacja).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Part:
    inst: str
    role: str  # chords | pad | arp | bass | lead | counter
    pat: str = "whole"
    vol: float = -12.0  # dB
    e: tuple[int, int] = (1, 3)  # zakres energii sekcji, w których gra
    voicing: str = "close"  # close | open | power | guitar | low | high
    octave: int = 0
    pan: float = 0.0
    rev: float = 0.2
    dly: float = 0.0
    hp: float = 0.0
    lp: float = 0.0
    duck: float = 1.0  # jak mocno reaguje na pompowanie
    bright: float = 0.6
    width: float = 1.0
    late: bool = False  # wchodzi dopiero po 4 taktach sekcji (rozwój aranżacji)
    sat: float = 0.0


@dataclass(frozen=True)
class Style:
    key: str
    label: str
    description: str
    bpm: tuple[int, int]
    mode: str  # major | minor | dorian | mixo | phrygian
    progressions: tuple[tuple[int, ...], ...]  # stopnie skali (0 = tonika)
    roots: tuple[int, ...]  # możliwe toniki (MIDI)
    parts: tuple[Part, ...]
    kit: str
    grids: dict[int, dict[str, str]] = field(hash=False)
    color: int = 0  # 0 = trójdźwięki, 1 = septymy, 2 = nony
    swing: float = 0.0  # 0-1, opóźnienie parzystych szesnastek
    swing8: float = 0.0  # swing ósemkowy (jazz, shuffle)
    feel: str = "pop"
    pump: float = 0.0
    pump_rel: float = 0.14
    human: float = 4.0  # ms
    room: float = 1.6  # długość pogłosu
    drum_rev: float = 0.06
    drum_vol: float = 0.0
    tilt: float = 0.0  # jasność masteringu
    vinyl: float = 0.0
    fills: str = "toms"  # toms | snare | hats | none | taiko
    layer: dict[str, str] = field(default_factory=dict, hash=False)  # głos perkusji -> inny zestaw


# rytmy akordów: (krok, długość, siła)
CHORDS: dict[str, tuple[tuple[int, int, float], ...]] = {
    "whole": ((0, 16, 0.8),),
    "half": ((0, 8, 0.8), (8, 8, 0.72)),
    "push": ((0, 6, 0.85), (6, 10, 0.78)),
    "quarters": ((0, 4, 0.85), (4, 4, 0.65), (8, 4, 0.78), (12, 4, 0.65)),
    "eights": ((0, 2, 0.9), (2, 2, 0.55), (4, 2, 0.72), (6, 2, 0.55), (8, 2, 0.85), (10, 2, 0.55), (12, 2, 0.72), (14, 2, 0.6)),
    "offbeat": ((2, 2, 0.85), (6, 2, 0.78), (10, 2, 0.85), (14, 2, 0.78)),
    "house": ((0, 2, 0.9), (3, 2, 0.8), (6, 2, 0.85), (10, 2, 0.8), (13, 2, 0.75)),
    "charleston": ((0, 3, 0.8), (6, 5, 0.7)),
    "lofi": ((0, 7, 0.75), (7, 3, 0.45), (10, 6, 0.62)),
    "afro": ((0, 2, 0.8), (3, 2, 0.7), (7, 2, 0.75), (10, 3, 0.7)),
    "latin": ((0, 3, 0.85), (3, 3, 0.75), (6, 2, 0.8), (8, 3, 0.85), (11, 3, 0.75), (14, 2, 0.8)),
    "montuno": ((0, 2, 0.9), (2, 1, 0.6), (3, 2, 0.8), (6, 2, 0.8), (8, 1, 0.65), (10, 2, 0.8), (13, 2, 0.8)),
    "scratch": ((0, 1, 0.9), (2, 1, 0.35), (3, 1, 0.75), (6, 1, 0.85), (8, 1, 0.4), (10, 1, 0.8), (11, 1, 0.45), (13, 1, 0.75), (14, 1, 0.5)),
    "strum": ((0, 4, 0.9), (4, 2, 0.62), (6, 2, 0.5), (8, 2, 0.35), (10, 2, 0.6), (12, 2, 0.72), (14, 2, 0.5)),
    "rock8": ((0, 2, 1.0), (2, 2, 0.72), (4, 2, 0.85), (6, 2, 0.72), (8, 2, 0.95), (10, 2, 0.72), (12, 2, 0.85), (14, 2, 0.78)),
    "rockhits": ((0, 6, 1.0), (6, 2, 0.8), (8, 6, 0.95), (14, 2, 0.85)),
    "hits": ((0, 3, 1.0), (6, 2, 0.9), (12, 3, 0.95)),
    "brass": ((3, 1, 0.85), (6, 3, 0.95), (14, 2, 0.8)),
    "ostinato": ((0, 1, 1.0), (2, 1, 0.6), (3, 1, 0.66), (4, 1, 0.85), (6, 1, 0.6), (7, 1, 0.66), (8, 1, 0.95), (10, 1, 0.6), (11, 1, 0.66), (12, 1, 0.85), (14, 1, 0.7), (15, 1, 0.7)),
    "techno": ((2, 1, 0.8), (5, 1, 0.65), (10, 1, 0.8), (14, 1, 0.6)),
}
# arpeggia: (długość kroku, kolejność składników akordu; liczby >= 10 = oktawa wyżej)
ARPS: dict[str, tuple[int, tuple[int, ...]]] = {
    "up8": (2, (0, 1, 2, 10, 2, 1, 0, 1)),
    "up16": (1, (0, 1, 2, 10, 11, 10, 2, 1)),
    "piano8": (2, (0, 2, 10, 11, 10, 2, 1, 2)),
    "roll16": (1, (0, 2, 1, 10, 2, 11, 10, 2)),
    "three": (1, (0, 1, 2, 0, 1, 2, 0, 1, 2, 0, 1, 2, 10, 2, 1, 10)),
    "pluck": (2, (2, 10, 1, 2, 10, 11, 2, 1)),
    "slow": (4, (0, 1, 2, 10)),
    "pizz": (2, (0, 2, 1, 2, 10, 2, 1, 2)),
    "fifth": (1, (0, 0, 10, 0, 0, 10, 0, 2, 0, 0, 10, 0, 0, 10, 2, 10)),
}
# bas: (krok, długość, składnik, siła); składnik: 0 pryma, 1 oktawa, 2 kwinta, 3 tercja, 9 dźwięk prowadzący do następnego akordu
BASS: dict[str, tuple[tuple[int, int, int, float], ...]] = {
    "whole": ((0, 16, 0, 0.9),),
    "half": ((0, 7, 0, 0.9), (8, 6, 0, 0.8), (14, 2, 9, 0.7)),
    "offbeat": ((2, 2, 0, 0.95), (6, 2, 0, 0.9), (10, 2, 0, 0.95), (14, 2, 1, 0.85)),
    "house": ((0, 1, 0, 0.6), (2, 2, 0, 0.95), (5, 1, 0, 0.7), (6, 2, 0, 0.9), (10, 2, 0, 0.95), (13, 1, 1, 0.75), (14, 2, 0, 0.85)),
    "deep": ((0, 3, 0, 0.9), (3, 2, 0, 0.7), (6, 3, 2, 0.8), (10, 2, 0, 0.85), (13, 2, 1, 0.7)),
    "eights": tuple((i, 2, 0, 0.95 if i % 4 == 0 else 0.78) for i in range(0, 16, 2)),
    "octaves": tuple((i, 1 if i % 4 else 2, 1 if i % 4 == 2 else 0, 0.9) for i in range(0, 16, 2)),
    "sixteen": tuple((i, 1, 0, 0.95 if i % 4 == 2 else 0.7) for i in range(16) if i % 4 != 0),
    "808": ((0, 6, 0, 1.0), (7, 2, 0, 0.8), (10, 4, 0, 0.95), (14, 2, 9, 0.8)),
    "808b": ((0, 3, 0, 1.0), (3, 3, 0, 0.85), (8, 2, 1, 0.7), (11, 5, 0, 0.95)),
    "pop": ((0, 3, 0, 0.95), (3, 3, 0, 0.8), (6, 2, 0, 0.8), (8, 3, 0, 0.9), (11, 3, 0, 0.8), (14, 2, 9, 0.8)),
    "walk": ((0, 4, 0, 0.9), (4, 4, 3, 0.8), (8, 4, 2, 0.85), (12, 4, 9, 0.82)),
    "funk": ((0, 2, 0, 1.0), (3, 1, 0, 0.6), (6, 1, 1, 0.85), (7, 1, 0, 0.5), (8, 2, 0, 0.9), (10, 1, 2, 0.7), (11, 1, 1, 0.75), (14, 2, 9, 0.85)),
    "boom": ((0, 4, 0, 0.95), (7, 2, 0, 0.7), (10, 4, 2, 0.8), (14, 2, 9, 0.75)),
    "dembow": ((0, 3, 0, 1.0), (3, 3, 0, 0.8), (8, 3, 0, 0.95), (11, 2, 2, 0.8), (14, 2, 0, 0.8)),
    "afro": ((0, 2, 0, 0.95), (3, 2, 0, 0.75), (6, 3, 2, 0.85), (10, 2, 0, 0.9), (12, 3, 1, 0.75)),
    "folk": ((0, 6, 0, 0.9), (8, 6, 2, 0.8), (14, 2, 9, 0.6)),
    "dnb": ((0, 5, 0, 1.0), (6, 4, 0, 0.85), (10, 6, 0, 0.92)),
    "acid": tuple((i, 1 if i in (3, 6, 11) else 2, (0, 0, 1, 0, 0, 2, 0, 1)[k], (1, 0.6, 0.85, 0.7, 0.95, 0.75, 0.6, 0.9)[k]) for k, i in enumerate((0, 2, 3, 5, 6, 8, 11, 14))),
}
# rytmy melodii: warianty taktu (krok, długość)
CELLS: dict[str, tuple[tuple[tuple[int, int], ...], ...]] = {
    "pop": (((0, 3), (3, 3), (6, 2), (8, 4), (12, 4)), ((0, 2), (2, 2), (4, 4), (8, 3), (11, 5)), ((2, 2), (4, 2), (6, 4), (10, 6)), ((0, 6), (6, 2), (8, 2), (10, 6))),
    "long": (((0, 8), (8, 8)), ((0, 12), (12, 4)), ((0, 6), (6, 10)), ((4, 4), (8, 8))),
    "sync": (((0, 3), (3, 3), (6, 3), (9, 3), (12, 4)), ((0, 2), (3, 2), (6, 2), (10, 2), (12, 2), (14, 2)), ((2, 2), (5, 2), (8, 3), (11, 5)), ((0, 3), (3, 3), (6, 4), (12, 2), (14, 2))),
    "riff": (((0, 1), (3, 1), (6, 2), (8, 1), (11, 1), (14, 2)), ((0, 2), (2, 1), (3, 1), (6, 2), (10, 2), (12, 2)), ((0, 1), (3, 1), (6, 1), (7, 1), (10, 2), (12, 2), (14, 2))),
    "jazz": (((0, 2), (3, 1), (4, 2), (7, 5), (12, 4)), ((2, 2), (4, 2), (7, 1), (8, 6)), ((0, 4), (6, 2), (8, 2), (11, 5)), ((3, 1), (4, 2), (6, 2), (8, 3), (11, 5))),
    "sparse": (((0, 4), (6, 10)), ((4, 2), (6, 6)), ((0, 2), (2, 6), (12, 4)), ((8, 8),)),
}

_X = "................"


def _s(key: str, label: str, desc: str, bpm: tuple[int, int], mode: str, prog: tuple[tuple[int, ...], ...], roots: tuple[int, ...], kit: str,
       grids: dict[int, dict[str, str]], parts: tuple[Part, ...], **kw: object) -> Style:
    return Style(key, label, desc, bpm, mode, prog, roots, parts, kit, grids, **kw)  # type: ignore[arg-type]


P = Part
STYLES: dict[str, Style] = {s.key: s for s in (
    _s("energy", "Energia (house)", "Taneczny house/pop - sport, moda, eventy, promocje z pazurem.", (123, 127), "minor",
       ((0, 5, 2, 6), (0, 3, 5, 4), (5, 3, 0, 6), (0, 2, 6, 5)), (57, 55, 53, 52), "house",
       {1: {"hat": "..5...5...5...5.", "shaker": "3232323232323232", "clap": "....5.......5..."},
        2: {"kick": "9...9...9...9...", "clap": "....8.......8...", "ohat": "..7...7...7...7.", "shaker": "4252425242524252"},
        3: {"kick": "9...9...9...9...", "clap": "....9.......9...", "snare": "....4.......4..4", "ohat": "..8...8...8...8.", "hat": "5353535353535355", "shaker": "4252425242524252", "perc": "...3..3....3..3."}},
       (P("sf:0", "chords", "house", -13, (1, 3), rev=0.22, hp=180, bright=0.7), P("syn:stab", "chords", "house", -13, (2, 3), rev=0.22, dly=0.16, hp=220, bright=0.72),
        P("syn:pad", "pad", "whole", -20, (0, 3), "open", rev=0.35, hp=240), P("syn:house", "bass", "house", -8.5, (2, 3), rev=0.0, sat=0.3),
        P("syn:chop", "lead", "theme", -12, (3, 3), octave=0, rev=0.32, dly=0.28, hp=260), P("syn:super", "pad", "push", -18, (3, 3), "high", rev=0.3, hp=400, late=True),
        P("syn:pluck", "arp", "up16", -20, (1, 2), rev=0.3, dly=0.3, hp=350, pan=0.25, octave=1)), pump=0.62, pump_rel=0.13, feel="sync", room=1.4, tilt=0.6),
    _s("trap", "Street / trap", "Ciężki bas 808, szybkie hi-haty - streetwear, motoryzacja, fitness, energia miasta.", (138, 148), "minor",
       ((0, 0, 5, 4), (0, 5, 6, 4), (0, 3, 5, 6), (0, 0, 5, 5)), (53, 52, 55, 50), "trap",
       {1: {"hat": "5.4.5.4.5.4.5.4.", "snap": "........6......."},
        2: {"kick": "9.....7...8.....9..7......8.....", "clap": "........9.......", "hat": "7.5.7.5.7.557.5.7.5.7.5.75557.55", "ohat": "..............4."},
        3: {"kick": "9.....7...8..7..9..7......8...7.", "clap": "........9.......", "snare": "........6.......", "hat": "75657565756575777565756577777565", "ohat": "......4.......5.", "perc": "...4......4....."}},
       (P("sf:0+52", "arp", "piano8", -14, (0, 3), rev=0.4, dly=0.16, hp=170, lp=6500), P("syn:pad", "pad", "whole", -18, (0, 3), "low", rev=0.45, hp=150, bright=0.35),
        P("syn:808", "bass", "808", -5.5, (2, 3), sat=0.4, octave=0), P("syn:bell", "lead", "theme", -15, (2, 3), octave=1, rev=0.4, dly=0.3),
        P("sf:48", "counter", "long", -20, (3, 3), rev=0.5, late=True, octave=1), P("sf:61", "chords", "hits", -21, (3, 3), "low", rev=0.3, late=True)),
       feel="riff", room=2.0, fills="hats", tilt=0.2),
    _s("phonk", "Phonk (drift)", "Przesterowany bas i cowbell - auta, siłownia, gaming, mocne cięcia.", (132, 144), "phrygian",
       ((0, 0, 1, 0), (0, 0, 5, 6), (0, 6, 5, 1)), (53, 52, 50, 55), "phonk",
       {1: {"hat": "5.5.5.5.5.5.5.5.", "snap": "....6.......6..."},
        2: {"kick": "9..8..8...9.8...", "clap": "....9.......9...", "hat": "7.6.7.6.7.6.7.66", "ohat": "......5.......5."},
        3: {"kick": "9..8..8.9.9.8..8", "clap": "....9.......9...", "snare": "....7.......7..5", "hat": "7767776777677767", "ohat": "..6...6...6...6.", "crash": "5..............."}},
       (P("syn:cowbell", "lead", "theme", -10.5, (1, 3), octave=1, rev=0.2, dly=0.12, sat=0.5), P("syn:808", "bass", "808b", -5, (2, 3), sat=1.2), P("sf:52", "pad", "whole", -20, (0, 3), "low", rev=0.5, lp=3500),
        P("syn:reese", "pad", "whole", -19, (3, 3), "low", octave=-1, hp=110, lp=2400, sat=0.6), P("syn:cowbell", "counter", "riff", -19, (3, 3), octave=2, pan=0.35, rev=0.3, late=True)),
       feel="riff", pump=0.4, pump_rel=0.12, human=1.0, room=1.2, fills="hats", tilt=0.5),
    _s("hiphop", "Boom-bap hip-hop", "Próbkowy groove lat 90 - streetwear, barber, kawa, opowieści.", (86, 94), "dorian",
       ((0, 3, 0, 4), (1, 4, 0, 5), (0, 5, 1, 4)), (50, 52, 53, 55), "0",
       {1: {"hat": "5.4.5.4.5.4.5.4.", "rim": "....5.......5..."},
        2: {"kick": "9......6..8.....9.....5...8..4..", "snare": "....9.......9..2", "hat": "7.5.7.5.7.5.7.5."},
        3: {"kick": "9......6..8..5..9.....5...8..6..", "snare": "....9..2.2..9..3", "hat": "7.5.7.557.5.7.5.", "ohat": "..............4.", "shaker": "2.3.2.3.2.3.2.3."}},
       (P("sf:4", "chords", "lofi", -12, (0, 3), "open", rev=0.2, lp=5200), P("sf:32", "bass", "boom", -7.5, (1, 3), lp=1800), P("sf:0", "arp", "slow", -20, (1, 3), octave=1, rev=0.3, lp=4200, pan=-0.2),
        P("sf:59", "lead", "theme", -16, (2, 3), octave=1, rev=0.3, dly=0.2), P("sf:48", "pad", "whole", -23, (3, 3), rev=0.35, late=True)),
       color=1, swing=0.42, feel="jazz", human=9, room=1.1, vinyl=0.5, drum_vol=1.0, tilt=-0.6, layer={"kick": "lofi"}),
    _s("chill", "Chill / lo-fi", "Ciepłe akordy jazzowe, swing, trzaski winylu - kawiarnie, rękodzieło, lifestyle.", (76, 86), "major",
       ((1, 4, 0, 5), (3, 2, 1, 0), (0, 5, 1, 4), (3, 4, 2, 5)), (53, 55, 57, 50), "lofi",
       {1: {"hat": "4.3.4.3.4.3.4.3.", "rim": "....4.......4..."},
        2: {"kick": "8......5..7.....", "snare": "....7.......7...", "hat": "5.4.5.4.5.4.5.4."},
        3: {"kick": "8......5..7..4..8..4......7.....", "snare": "....7.......7..2", "hat": "5.4.5.4.5.445.4.", "shaker": "2.2.3.2.2.2.3.2."}},
       (P("sf:4", "chords", "lofi", -11, (0, 3), "open", rev=0.28, lp=4200), P("sf:32", "bass", "half", -8, (1, 3), lp=1400), P("sf:26", "lead", "theme", -15, (1, 3), octave=1, rev=0.35, dly=0.18, lp=5200),
        P("sf:11", "arp", "slow", -21, (2, 3), octave=1, rev=0.4, pan=0.3), P("syn:pad", "pad", "whole", -22, (0, 3), rev=0.4, bright=0.3, lp=2600)),
       color=2, swing=0.5, feel="jazz", human=10, room=1.5, vinyl=0.8, tilt=-1.2, drum_rev=0.08, fills="none"),
    _s("jazz", "Jazz kawiarniany", "Trio z kontrabasem i szczotkami - restauracje, wina, elegancki luz.", (112, 128), "major",
       ((1, 4, 0, 5), (0, 5, 1, 4), (2, 5, 1, 4)), (53, 58, 55, 51), "40",
       {1: {"ride": "6...6.4.6...6.4.", "phat": "....5.......5..."},
        2: {"ride": "7...7.5.7...7.5.", "phat": "....6.......6...", "snare": "...2......3....2", "kick": "4.......3......."},
        3: {"ride": "8...8.6.8...8.6.", "phat": "....7.......7...", "snare": "...3..2...4..2.3", "kick": "5.....3.4.....3."}},
       (P("sf:0", "chords", "charleston", -11, (0, 3), "open", rev=0.2, pan=-0.2), P("sf:32", "bass", "walk", -7, (1, 3), rev=0.05), P("sf:66", "lead", "theme", -12, (2, 3), rev=0.28, octave=0),
        P("sf:26", "lead", "theme", -14, (1, 1), rev=0.25, octave=0, pan=0.25)),
       color=2, swing8=0.55, feel="jazz", human=9, room=1.2, fills="none", tilt=-0.4, drum_vol=-2),
    _s("cinematic", "Kinowy / epicki", "Smyczkowe ostinato, bębny, potężne uderzenia - premium, zapowiedzi, przemiany.", (88, 98), "minor",
       ((0, 5, 2, 6), (0, 5, 3, 4), (0, 2, 5, 6), (0, 6, 5, 4)), (50, 52, 53, 48), "48",
       {1: {"floor": "6..............."}, 2: {"floor": "8.....5.7.......", "tom2": "....4.......5.4.", "crash": "4..............."},
        3: {"floor": "9..6..7.9..6..7.", "tom2": "....7..5....7.65", "snare": "....6.......7...", "crash": "6..............."}},
       (P("sf:48^-1+42", "arp", "fifth", -13, (1, 3), rev=0.35, hp=90, width=1.2), P("sf:49+48", "pad", "whole", -14, (0, 3), "open", rev=0.5), P("sf:60+57", "chords", "half", -14, (3, 3), "low", rev=0.45),
        P("sf:43+42", "bass", "half", -10, (1, 3), rev=0.25), P("sf:52", "pad", "whole", -18, (3, 3), "high", rev=0.55), P("sf:60", "lead", "theme", -12, (3, 3), rev=0.5, octave=0), P("sf:0", "lead", "theme", -13, (0, 1), rev=0.5, octave=0),
        P("syn:sub", "bass", "whole", -13, (3, 3), octave=-1)), feel="long", human=7, room=3.2, drum_rev=0.3, fills="taiko", tilt=-0.2),
    _s("trailer", "Zwiastun filmowy", "Mroczne uderzenia, narastanie i wielki finał - premiery, zapowiedzi, sport.", (72, 82), "minor",
       ((0, 0, 5, 5), (0, 5, 0, 6), (0, 1, 5, 4)), (48, 50, 45, 47), "48",
       {1: {"floor": "7..............."}, 2: {"floor": "9.......6.......", "tom3": "......4.......54", "crash": "4..............."},
        3: {"floor": "9..7..9..7..9.7.", "tom3": ".4..5..4.5..5.55", "snare": "....8.......8...", "crash": "7.......4.......", "kick": "9.....7.9.......", "clap": "....6.......6..."}},
       (P("sf:48^-1+43", "arp", "fifth", -13, (2, 3), rev=0.3, sat=0.3), P("sf:44", "pad", "whole", -18, (1, 3), "low", rev=0.5), P("sf:57+58+60", "chords", "hits", -11, (2, 3), "low", rev=0.4, octave=-1, sat=0.4),
        P("sf:52", "pad", "whole", -16, (2, 3), "open", rev=0.55), P("syn:reese", "bass", "half", -12, (2, 3), octave=-1, sat=0.5), P("syn:sub", "bass", "whole", -9, (0, 3), octave=-1), P("sf:0", "lead", "theme", -13, (0, 2), octave=1, rev=0.6, dly=0.2),
        P("sf:49+60", "lead", "theme", -12, (3, 3), rev=0.5)), feel="sparse", human=6, room=3.6, drum_rev=0.35, fills="taiko", layer={"kick": "trap", "clap": "trap"}),
    _s("emotional", "Emocje / inspiracja", "Fortepian i smyczki narastające do kulminacji - historie, metamorfozy, podziękowania.", (70, 80), "major",
       ((5, 3, 0, 4), (0, 4, 5, 3), (3, 4, 5, 5), (3, 0, 4, 5)), (57, 60, 55, 53), "0",
       {1: {}, 2: {"kick": "7.......6.......", "shaker": "2.3.2.3.2.3.2.3."}, 3: {"kick": "8.....5.7.......", "snare": "....6.......6...", "hat": "4.3.4.3.4.3.4.3.", "crash": "4..............."}},
       (P("sf:0", "arp", "piano8", -9.5, (0, 3), rev=0.4), P("sf:49+48", "pad", "whole", -15, (1, 3), "open", rev=0.5), P("sf:42", "lead", "theme", -13, (2, 3), rev=0.45, octave=-1), P("sf:40", "counter", "long", -18, (3, 3), rev=0.5, octave=1, late=True),
        P("sf:43", "bass", "whole", -12, (2, 3), rev=0.2), P("sf:0", "lead", "theme", -14, (0, 1), octave=1, rev=0.45)), feel="long", human=9, room=2.8, drum_rev=0.2, fills="none", drum_vol=-3),
    _s("piano", "Fortepian solo", "Intymny, spokojny fortepian - beauty, śluby, wnętrza, wspomnienia.", (66, 76), "major",
       ((0, 4, 5, 3), (5, 3, 0, 4), (0, 2, 3, 4), (3, 0, 4, 5)), (60, 58, 55, 57), "0", {1: {}, 2: {}, 3: {}},
       (P("sf:0", "arp", "up8", -9, (0, 3), rev=0.4, octave=-1), P("sf:0", "lead", "theme", -7.5, (1, 3), octave=1, rev=0.4), P("sf:0", "bass", "folk", -12, (1, 3), rev=0.3), P("sf:49", "pad", "whole", -22, (2, 3), "open", rev=0.6)),
       color=1, feel="pop", human=12, room=2.6, fills="none", tilt=-0.6),
    _s("ambient", "Ambient / spa", "Przestrzeń bez rytmu - wellness, joga, natura, nieruchomości.", (64, 74), "major",
       ((0, 3, 0, 4), (3, 0, 5, 4), (0, 2, 3, 3)), (53, 55, 50, 57), "lofi", {1: {}, 2: {"shaker": "1...2...1...2..."}, 3: {"shaker": "1.1.2.1.1.1.2.1.", "kick": "4..............."}},
       (P("syn:pad", "pad", "whole", -11, (0, 3), "open", rev=0.6, bright=0.45), P("sf:49+52", "pad", "whole", -18, (1, 3), "high", rev=0.65), P("sf:46", "arp", "slow", -13, (1, 3), rev=0.6, dly=0.35, octave=1), P("syn:bell", "lead", "theme", -17, (1, 3), octave=1, rev=0.7, dly=0.4),
        P("syn:sub", "bass", "whole", -14, (1, 3), octave=-1), P("sf:73", "counter", "long", -19, (2, 3), rev=0.6, late=True, octave=1)), color=2, feel="sparse", human=14, room=4.2, fills="none", tilt=-0.8),
    _s("luxury", "Luksus / deep house", "Głęboki, elegancki groove - biżuteria, kosmetyki, nieruchomości, hotele.", (118, 122), "minor",
       ((0, 3, 6, 5), (0, 6, 5, 6), (3, 0, 5, 4), (0, 2, 3, 6)), (55, 53, 57, 52), "house",
       {1: {"hat": "..4...4...4...4.", "shaker": "2.3.2.3.2.3.2.3."},
        2: {"kick": "8...8...8...8...", "clap": "....6.......6...", "ohat": "..5...5...5...5.", "shaker": "3.4.3.4.3.4.3.43"},
        3: {"kick": "9...9...9...9...", "clap": "....7.......7...", "ohat": "..6...6...6...6.", "hat": "4.3.4.3.4.3.4.34", "shaker": "3242324232423242", "rim": "...4..4....4...."}},
       (P("sf:4", "chords", "afro", -12, (1, 3), "open", rev=0.3, dly=0.2, hp=160), P("syn:pad", "pad", "whole", -16, (0, 3), "open", rev=0.45, bright=0.4), P("syn:sub", "bass", "deep", -7, (2, 3), octave=0, sat=0.3), P("sf:0", "lead", "theme", -14, (2, 3), octave=1, rev=0.45, dly=0.3),
        P("syn:chop", "counter", "long", -20, (3, 3), rev=0.5, dly=0.35, late=True), P("sf:53", "pad", "whole", -22, (3, 3), "high", rev=0.5)), color=2, pump=0.4, pump_rel=0.16, feel="sparse", room=2.2, tilt=-0.2),
    _s("tropical", "Lato / tropical house", "Plumkające marimby i słońce - wakacje, napoje, sklepy, wyprzedaże.", (104, 112), "major",
       ((3, 4, 5, 2), (5, 3, 0, 4), (0, 4, 5, 3), (3, 0, 4, 5)), (60, 57, 62, 55), "modern",
       {1: {"shaker": "3.4.3.4.3.4.3.4.", "snap": "....6.......6..."},
        2: {"kick": "9...9...9...9...", "clap": "....7.......7...", "shaker": "4.5.4.5.4.5.4.5.", "conga": "...5..4....5..4."},
        3: {"kick": "9...9...9...9...", "clap": "....8.......8...", "ohat": "..6...6...6...6.", "shaker": "4354435443544354", "conga": "...6..5...45..6.", "conga2": "......4.......5."}},
       (P("sf:12+114", "lead", "theme", -11, (2, 3), octave=0, rev=0.25, dly=0.2), P("sf:0", "chords", "offbeat", -14, (1, 3), rev=0.2, hp=200), P("syn:pad", "pad", "whole", -19, (0, 3), "open", rev=0.35), P("syn:sub", "bass", "afro", -7.5, (2, 3), sat=0.2),
        P("sf:24", "arp", "pluck", -15, (1, 3), rev=0.25, pan=-0.3), P("syn:super", "pad", "push", -20, (3, 3), "high", hp=350, rev=0.3, late=True)), color=0, pump=0.45, feel="sync", room=1.5, tilt=0.4),
    _s("upbeat", "Pozytywny pop", "Radosny, lekki, słoneczny - jedzenie, dzieci, podróże, usługi lokalne.", (108, 118), "major",
       ((0, 4, 5, 3), (5, 3, 0, 4), (0, 5, 3, 4), (3, 4, 0, 5)), (60, 62, 57, 55), "0",
       {1: {"clap": "....6.......6...", "tamb": "..4...4...4...4."},
        2: {"kick": "9.....6.8.......", "snare": "....8.......8...", "clap": "....6.......6...", "hat": "6.5.6.5.6.5.6.5.", "tamb": "..5...5...5...5."},
        3: {"kick": "9.....7.9.7.....", "snare": "....9.......9..3", "clap": "....7.......7...", "hat": "7.5.7.5.7.5.7.55", "tamb": "4.6.4.6.4.6.4.6.", "ohat": "..............5."}},
       (P("sf:25", "chords", "strum", -13, (1, 3), "guitar", rev=0.15, pan=-0.3), P("sf:0", "chords", "quarters", -14, (2, 3), rev=0.15, pan=0.2), P("sf:33", "bass", "pop", -8, (2, 3)), P("sf:78", "lead", "theme", -15, (1, 3), octave=1, rev=0.3),
        P("sf:9", "arp", "up8", -22, (2, 3), octave=2, rev=0.35, pan=0.35), P("sf:45", "arp", "pizz", -16, (1, 3), rev=0.25), P("sf:48", "pad", "whole", -21, (3, 3), "open", rev=0.35, late=True)), feel="sync", human=6, room=1.2, tilt=0.4, layer={"clap": "modern"}),
    _s("corporate", "Biznes / technologia", "Czyste gitary z echem i optymizm - firmy, aplikacje, usługi, prezentacje.", (112, 122), "major",
       ((0, 4, 5, 3), (5, 3, 0, 4), (3, 0, 4, 5)), (57, 62, 60, 55), "modern",
       {1: {"shaker": "2.3.2.3.2.3.2.3."}, 2: {"kick": "8...8...8...8...", "clap": "....6.......6...", "hat": "..4...4...4...4.", "shaker": "3.4.3.4.3.4.3.4."},
        3: {"kick": "9...9...9...9...", "snare": "....7.......7...", "clap": "....6.......6...", "ohat": "..5...5...5...5.", "hat": "5.4.5.4.5.4.5.4.", "crash": "4..............."}},
       (P("sf:28", "arp", "roll16", -14, (1, 3), rev=0.25, dly=0.35, pan=-0.3), P("sf:27", "arp", "up8", -15, (2, 3), rev=0.3, dly=0.35, pan=0.35, octave=1), P("sf:0", "chords", "half", -12, (0, 3), "open", rev=0.3), P("sf:48", "pad", "whole", -18, (1, 3), "open", rev=0.4),
        P("sf:33", "bass", "eights", -9, (2, 3)), P("syn:bell", "lead", "theme", -18, (2, 3), octave=1, rev=0.4, dly=0.3), P("syn:super", "pad", "whole", -21, (3, 3), rev=0.35, hp=300, late=True)), pump=0.2, feel="pop", human=4, room=1.8, tilt=0.3),
    _s("acoustic", "Akustyczny / folk", "Gitary, stomp i klaskanie - rękodzieło, eko, rodzina, outdoor.", (98, 112), "major",
       ((0, 3, 5, 4), (0, 4, 5, 3), (5, 3, 0, 4)), (55, 57, 60, 50), "8",
       {1: {"tamb": "..3...3...3...3."}, 2: {"kick": "9.......8.......", "clap": "....7.......7...", "tamb": "3.5.3.5.3.5.3.5."}, 3: {"kick": "9.....6.9.......", "clap": "....8.......8...", "snare": "....5.......5...", "tamb": "4.6.4.6.4.6.4.6.", "floor": "6.......5......."}},
       (P("sf:25", "chords", "strum", -9.5, (1, 3), "guitar", rev=0.15, pan=-0.35), P("sf:24", "arp", "piano8", -12, (0, 3), rev=0.2, pan=0.35), P("sf:32", "bass", "folk", -9, (1, 3)), P("sf:78+73", "lead", "theme", -15, (2, 3), octave=1, rev=0.3), P("sf:40", "counter", "long", -20, (3, 3), rev=0.35, late=True),
        P("sf:21", "pad", "whole", -22, (2, 3), "open", rev=0.3)), feel="pop", human=9, room=1.1, drum_rev=0.12, fills="none", layer={"clap": "modern"}),
    _s("rock", "Rock", "Przesterowane gitary i żywa perkusja - auta, sport, piwo, męskie marki.", (124, 140), "minor",
       ((0, 5, 2, 6), (0, 2, 6, 3), (0, 6, 5, 6)), (52, 50, 57, 55), "16",
       {1: {"hat": "7...7...7...7...", "kick": "7.......7......."}, 2: {"kick": "9.....7.9.......", "snare": "....9.......9...", "hat": "8.6.8.6.8.6.8.6."},
        3: {"kick": "9..7..7.9..7....", "snare": "....9.......9...", "ride": "8.6.8.6.8.6.8.6.", "crash": "8..............."}},
       (P("sf:30", "chords", "rock8", -13, (2, 3), "power", pan=-0.85, rev=0.08, lp=7000, hp=90), P("sf:29", "chords", "rock8", -13, (2, 3), "power", pan=0.85, rev=0.08, lp=7000, hp=90), P("sf:28", "chords", "rock8", -12, (1, 1), "power", rev=0.1, hp=90), P("sf:34", "bass", "eights", -8, (1, 3), sat=0.5),
        P("sf:30", "lead", "theme", -14, (3, 3), octave=1, rev=0.3, dly=0.25), P("sf:27", "arp", "up8", -18, (1, 2), rev=0.3, dly=0.25, octave=0)), feel="pop", human=6, room=1.1, drum_rev=0.14, drum_vol=1, tilt=0.2),
    _s("funk", "Funk / disco", "Gitara z kaczką, dęciaki i bas - moda, imprezy, food trucki, dobra energia.", (108, 118), "dorian",
       ((0, 3, 0, 3), (0, 4, 3, 4), (1, 4, 0, 5)), (52, 57, 50, 55), "0",
       {1: {"hat": "5.4.5.4.5.4.5.4.", "clap": "....5.......5..."}, 2: {"kick": "9...9...9...9...", "snare": "....8.......8...", "ohat": "..7...7...7...7.", "hat": "5.......5......."},
        3: {"kick": "9...9...9...9...", "snare": "....9..2.2..9..2", "clap": "....6.......6...", "ohat": "..7...7...7...7.", "hat": "65..65..65..65..", "tamb": "3343334333433343"}},
       (P("sf:28", "chords", "scratch", -12, (1, 3), "high", pan=-0.4, rev=0.1, hp=300), P("sf:36", "bass", "funk", -7.5, (2, 3), sat=0.3), P("sf:4", "chords", "charleston", -14, (1, 3), "open", pan=0.3, rev=0.15), P("sf:61", "chords", "brass", -13, (3, 3), "high", rev=0.2),
        P("sf:48", "pad", "whole", -20, (3, 3), "high", rev=0.3, late=True), P("sf:65", "lead", "theme", -14, (2, 3), rev=0.25, octave=0)), color=1, swing=0.14, feel="riff", human=5, room=1.1, tilt=0.2, layer={"kick": "house"}),
    _s("latin", "Latino / reggaeton", "Dembow i gitara - taniec, kosmetyki, lato, jedzenie z charakterem.", (90, 98), "minor",
       ((0, 5, 2, 6), (0, 3, 6, 5), (5, 6, 0, 0)), (57, 55, 52, 50), "modern",
       {1: {"shaker": "3.4.3.4.3.4.3.4.", "rim": "...5..5....5..5."}, 2: {"kick": "9...9...9...9...", "snare": "...8..8....8..8.", "shaker": "4.5.4.5.4.5.4.5."},
        3: {"kick": "9...9...9...9...", "snare": "...9..9....9..9.", "clap": "...4..4....4..4.", "hat": "5.5.5.5.5.5.5.55", "timbale": "..............46", "conga": ".4..5..4.4..5..4"}},
       (P("sf:24", "arp", "pluck", -11, (0, 3), rev=0.22, pan=-0.25), P("syn:808", "bass", "dembow", -6.5, (2, 3), sat=0.4), P("syn:stab", "chords", "latin", -18, (3, 3), rev=0.2, hp=250), P("syn:pad", "pad", "whole", -19, (0, 3), "open", rev=0.35, bright=0.4),
        P("sf:73+12", "lead", "theme", -13, (2, 3), octave=1, rev=0.28, dly=0.22), P("sf:56", "counter", "riff", -20, (3, 3), rev=0.25, late=True)), pump=0.3, feel="sync", room=1.2, tilt=0.4),
    _s("afro", "Afrobeats", "Miękki, kołyszący groove - moda, taniec, lifestyle, beauty.", (100, 108), "minor",
       ((0, 5, 3, 4), (5, 3, 0, 6), (0, 2, 5, 6)), (55, 57, 53, 60), "modern",
       {1: {"shaker": "3.4.3.4.3.4.3.4.", "rim": "......5...5....."}, 2: {"kick": "9.....6.8.......", "rim": "...6..6...6..6..", "shaker": "4354435443544354", "conga": "..4..5....4..5.."},
        3: {"kick": "9.....7.8..6....", "snare": "......6.......6.", "rim": "...7..7...7..7..", "shaker": "4354435443544354", "conga": "..5..6..4.5..6.4", "ohat": "......5.......5.", "perc": "4.......4......."}},
       (P("sf:4", "chords", "afro", -12, (1, 3), "open", rev=0.25, dly=0.18), P("sf:108+12", "arp", "pluck", -14, (1, 3), rev=0.25, pan=0.3, octave=0), P("syn:sub", "bass", "afro", -6.5, (2, 3), sat=0.35), P("syn:pad", "pad", "whole", -19, (0, 3), "open", rev=0.4, bright=0.4),
        P("sf:27", "counter", "riff", -17, (2, 3), rev=0.3, dly=0.25, pan=-0.35, octave=0), P("syn:chop", "lead", "theme", -13, (2, 3), rev=0.32, dly=0.28), P("sf:61", "chords", "brass", -20, (3, 3), rev=0.25, late=True)), color=1, swing=0.16, feel="sync", human=6, room=1.5, tilt=0.1),
    _s("retro", "Retro synthwave", "Neonowe arpeggia i bramkowany werbel lat 80 - gaming, technologie, noc, auta.", (98, 112), "minor",
       ((0, 5, 2, 6), (0, 6, 5, 6), (5, 6, 0, 0)), (52, 57, 55, 50), "retro",
       {1: {"hat": "5.4.5.4.5.4.5.4."}, 2: {"kick": "9...9...9...9...", "snare": "....9.......9...", "hat": "6.5.6.5.6.5.6.5."},
        3: {"kick": "9...9...9...9...", "snare": "....9.......9...", "hat": "6555655565556555", "ohat": "..5...5...5...5.", "tom": "..............6.", "tom3": "...............7"}},
       (P("syn:arp", "arp", "up16", -14, (0, 3), rev=0.3, dly=0.25, pan=0.2, octave=0), P("syn:pad", "pad", "whole", -13, (0, 3), "open", rev=0.4, bright=0.6), P("syn:house", "bass", "octaves", -8, (1, 3), sat=0.3), P("syn:lead", "lead", "theme", -13, (3, 3), octave=0, rev=0.35, dly=0.3),
        P("syn:super", "chords", "push", -18, (3, 3), rev=0.3, hp=250, late=True), P("syn:bell", "lead", "theme", -18, (1, 2), octave=1, rev=0.4, dly=0.3)), pump=0.35, feel="pop", human=1.5, room=2.4, tilt=0.2),
    _s("techno", "Techno / klub", "Hipnotyczny, mocny puls - eventy, streetwear, gaming, nocne miasto.", (128, 136), "minor",
       ((0, 0, 0, 0), (0, 0, 5, 5), (0, 0, 6, 5)), (45, 43, 47, 48), "techno",
       {1: {"hat": "..5...5...5...5.", "shaker": "3232323232323232"}, 2: {"kick": "9...9...9...9...", "ohat": "..7...7...7...7.", "hat": "4.4.4.4.4.4.4.4."},
        3: {"kick": "9...9...9...9...", "clap": "....8.......8...", "ohat": "..8...8...8...8.", "hat": "5454545454545454", "rim": "...5..5..5..5...", "ride": "..4...4...4...4."}},
       (P("syn:acid", "bass", "acid", -11, (2, 3), octave=0, sat=0.6, dly=0.08), P("syn:sub", "bass", "sixteen", -10, (2, 3), octave=0, duck=1.0), P("syn:stab", "chords", "techno", -15, (2, 3), "low", rev=0.35, dly=0.35, hp=200, bright=0.5), P("syn:pad", "pad", "whole", -18, (0, 3), "low", rev=0.5, bright=0.35),
        P("syn:arp", "arp", "three", -18, (1, 3), rev=0.3, dly=0.3, pan=0.25, octave=1), P("syn:chop", "lead", "theme", -19, (3, 3), rev=0.45, dly=0.4, late=True)), pump=0.6, pump_rel=0.11, feel="riff", human=0.5, room=2.0, tilt=0.3, fills="snare"),
    _s("dnb", "Drum & bass", "Pędzące bębny i reese - sport, dynamiczne cięcia, technologie.", (170, 176), "minor",
       ((0, 5, 2, 6), (0, 0, 5, 6), (5, 6, 0, 2)), (53, 52, 55, 50), "dnb",
       {1: {"hat": "5.5.5.5.5.5.5.5.", "shaker": "3232323232323232"}, 2: {"kick": "9.........8.....", "snare": "....9.......9...", "hat": "7.6.7.6.7.6.7.6."},
        3: {"kick": "9.........8.....9.9.......8.....", "snare": "....9..3.3..9..3", "hat": "7675767576757675", "ride": "5.5.5.5.5.5.5.5.", "ohat": "......5.......5."}},
       (P("syn:reese", "bass", "dnb", -8, (2, 3), sat=0.5), P("syn:sub", "bass", "dnb", -9, (2, 3), octave=0), P("syn:pad", "pad", "whole", -14, (0, 3), "open", rev=0.45), P("sf:0", "arp", "up8", -14, (1, 2), rev=0.35, dly=0.3), P("syn:super", "chords", "push", -17, (3, 3), rev=0.3, hp=280),
        P("syn:chop", "lead", "theme", -13, (2, 3), rev=0.35, dly=0.3)), pump=0.25, pump_rel=0.1, feel="long", human=2, room=1.8, fills="snare", tilt=0.5),
)}
