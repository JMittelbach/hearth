"""The Kopernikus mascot: a pixel astronomer in a violet hat and robe, holding a golden
telescope. Plain data so the terminal UI and the README art can draw it; the web UI has
the same sprite in web/mascot.js (a test keeps the two equal). One string per pixel row,
one character per pixel, "." is transparent. 16 x 16 pixels."""

# o outline   h/H hat (dark/light)   s hat star   k skin   c cheeks   e eyes
# r/R robe (dark/light)   t/T telescope (gold/brown)   g lens   b boots
PALETTE = {
    "o": "#241a45", "h": "#7c4dff", "H": "#a78bfa", "s": "#ffd166", "k": "#f6c9a4",
    "c": "#ee9f8f", "e": "#241a45", "r": "#5b34d6", "R": "#8b5cf6", "t": "#e8b86a",
    "T": "#b07a3c", "g": "#cfe8ff", "b": "#3a2a6e",
}

# The outline is what keeps the sprite crisp on white, so the light palette only
# darkens the lens, which would vanish there.
PALETTE_LIGHT = {**PALETTE, "g": "#8fc3f0"}

SPRITE = [
    ".....o..........",
    "....oHo.........",
    "....oHHo........",
    "...oHhsho.......",
    "...ohhhhho......",
    "..ohhhhhhho...oo",
    ".ooooooooooo.ogg",
    "...okkkkko..otTo",
    "...okekeko.otTo.",
    "...ockkkcoosso..",
    "....okkkootTo...",
    "...orrrrrtTo....",
    "..orRrrrtko.....",
    "..orRrrrTro.....",
    "..orrrrrrro.....",
    "...bbo.obb......",
]


def _row(rows, y, text):
    out = list(rows)
    out[y] = text
    return out


# Animation frames. "twinkle": the hat star and the lens glint while Kopernikus works
# (about 4 frames per second). "blink": the astronomer blinks (~150 ms now and then).
FRAMES = {
    "idle": [SPRITE],
    "twinkle": [
        SPRITE,
        _row(SPRITE, 3, "...oHhHho......."),
        _row(_row(SPRITE, 3, "...oHhHho......."), 6, ".ooooooooooo.ogo"),
        _row(SPRITE, 6, ".ooooooooooo.ogo"),
    ],
    "blink": [_row(SPRITE, 8, "...okkkkko.otTo.")],
}

WIDTH = len(SPRITE[0])
HEIGHT = len(SPRITE)


# ---------------------------------------------------------------- the working wizard
# While Kopernikus works, the web app shows him waving his telescope like a wand, with
# sparkles at its tip, and now and then dancing. The frames are built from the body
# without the telescope plus the telescope in one of three positions, on a 24 x 18 canvas
# (the body at x=3, y=2, as in the welcome picture). web/mascot.js has the same data in
# its ART block; tests/test_tui.py keeps the two equal.
CANVAS = (24, 18)
BODY_AT = (3, 2)
BODY = [
    ".....o..........",
    "....oHo.........",
    "....oHHo........",
    "...oHhsho.......",
    "...ohhhhho......",
    "..ohhhhhhho.....",
    ".ooooooooooo....",
    "...okkkkko......",
    "...okekeko......",
    "...ockkkco......",
    "....okkko.......",
    "...orrrrrro.....",
    "..orRrrrrko.....",
    "..orRrrrrro.....",
    "..orrrrrrro.....",
    "...bbo.obb......",
]
HAND = (9, 12)
# The telescope, pixel by pixel (x, y, color) in body coordinates; the outline is added
# around it. "rest" is the picture above, "up" raised, "forward" pointing ahead.
WAND = {
    "rest": [(8, 13, "T"), (8, 12, "t"), (9, 11, "t"), (10, 11, "T"), (10, 10, "t"), (11, 10, "T"), (11, 9, "s"),
             (12, 9, "s"), (12, 8, "t"), (13, 8, "T"), (13, 7, "t"), (14, 7, "T"), (14, 6, "g"), (15, 6, "g")],
    "up": [(8, 13, "T"), (8, 12, "t"), (9, 11, "t"), (10, 11, "T"), (9, 10, "t"), (10, 10, "T"), (10, 9, "s"), (11, 9, "s"),
           (10, 8, "t"), (11, 8, "T"), (11, 7, "t"), (12, 7, "T"), (12, 6, "t"), (13, 6, "T"), (12, 5, "t"), (13, 5, "T"),
           (13, 4, "g"), (14, 4, "g")],
    "forward": [(8, 13, "T"), (8, 12, "t"), (10, 11, "t"), (10, 12, "T"), (11, 11, "t"), (11, 12, "T"), (12, 10, "s"),
                (12, 11, "s"), (13, 10, "t"), (13, 11, "T"), (14, 9, "t"), (14, 10, "T"), (15, 9, "t"), (15, 10, "T"),
                (16, 9, "g"), (16, 10, "g")],
}
TIP = {"rest": (16, 5), "up": (14, 2), "forward": (18, 8)}
# Sparkles at the tip: a glint, a small star, a big star (dx, dy, color).
SPARKLES = [
    [(0, 0, "w")],
    [(0, 0, "w"), (1, 0, "s"), (-1, 0, "s"), (0, 1, "s"), (0, -1, "s")],
    [(0, 0, "w"), (1, 0, "y"), (-1, 0, "y"), (0, 1, "y"), (0, -1, "y"), (2, 0, "s"), (-2, 0, "s"), (0, 2, "s"),
     (0, -2, "s"), (2, -2, "y"), (-2, 2, "y"), (2, 2, "y"), (-2, -2, "y")],
]

# Kopernikus's dragon flies by now and then: wings up, level and down, and fire.
DRAGON = {
    "up": [
        "......oo..............",
        ".....oVWo.............",
        ".....oVWWo............",
        "......oVWWo.......o...",
        "......oVWWWo.....ono..",
        ".......oVWWWo...oGGGo.",
        "....oo..oVWWWooGGGeGGo",
        "...oDo..ooVWWoGGGGGGGo",
        "..oDo..oGGoWWoGGGGoooo",
        "..oDoooGGGGGGGGGLLo...",
        "...oDDDGGGGGGGGLLo....",
        "....ooooDGGGGLLLo.....",
        "........oDoooDo.......",
        ".........o...o........",
        "......................",
    ],
    "mid": [
        "......................",
        "......................",
        "......................",
        "..................o...",
        ".......oooo......ono..",
        "......oVVWWoo...oGGGo.",
        "....oo.ooWWWWooGGGeGGo",
        "...oDo..ooWWWoGGGGGGGo",
        "..oDo..oooooWoGGGGoooo",
        "..oDoooGGGGGGGGGLLo...",
        "...oDDDGGGGGGGGLLo....",
        "....ooooDGGGGLLLo.....",
        "........oDoooDo.......",
        ".........o...o........",
        "......................",
    ],
    "down": [
        "......................",
        "......................",
        "......................",
        "..................o...",
        ".................ono..",
        "................oGGGo.",
        "....oo........ooGGeGGo",
        "...oDo.......oGGGGGGGo",
        "..oDo..oooooooGGGGoooo",
        "..oDoooGGGGGGGGGLLo...",
        "...oDDDGGGGWWWWLLo....",
        "....ooooDGoWWWWVo.....",
        "........ooWWWVVo......",
        ".........oWVVoo.......",
        "..........ooo.........",
    ],
}
# Fire from the snout, drawn to the right of any dragon frame (x from 22 on).
FIRE = [(22, 7, "f"), (23, 6, "f"), (23, 7, "F"), (24, 7, "f"), (22, 8, "F"), (23, 8, "w"), (24, 8, "F"),
        (25, 8, "f"), (26, 8, "f"), (23, 9, "F"), (24, 9, "f"), (25, 7, "f"), (25, 9, "f")]

# Very rarely the dragon is golden: the same frames in these colors.
GOLD_DRAGON = {"G": "#ffd166", "D": "#c98f12", "L": "#fff3c4", "W": "#a8740a", "V": "#ffe9a3"}

# A visitor in the welcome sky now and then (click it). Lights blink between frames.
UFO = [
    [
        "......oooo......",
        ".....oQqqqo.....",
        "....oQqqqqqo....",
        "..oooooooooooo..",
        ".ouuuuuuuuuuuuo.",
        "ouupuuyuupuuyuuo",
        ".oUUUUUUUUUUUUo.",
        "..oooooooooooo..",
    ],
    [
        "......oooo......",
        ".....oQqqqo.....",
        "....oQqqqqqo....",
        "..oooooooooooo..",
        ".ouuuuuuuuuuuuo.",
        "ouuyuupuuyuupuuo",
        ".oUUUUUUUUUUUUo.",
        "..oooooooooooo..",
    ],
]

# Bats for Halloween: wings up and down.
BAT = [
    [
        "o.........o",
        "oXo.....oXo",
        "oXXo.o.oXXo",
        ".oXXoXoXXo.",
        "..oXXyXXo..",
        "...ooooo...",
    ],
    [
        "...........",
        "....o.o....",
        "...oXoXo...",
        ".ooXXyXXoo.",
        "oXXXoooXXXo",
        "oo.......oo",
    ],
]

# A heart that floats up when you thank Kopernikus.
HEART = [
    ".oo.oo.",
    "ojJojjo",
    "ojjjjjo",
    ".ojjjo.",
    "..ojo..",
    "...o...",
]

# Colors of the new pixels: sparkles, the dragon, the visitor, bats and hearts.
ART_PALETTE = {"w": "#ffffff", "y": "#fff1a8", "G": "#3ddc97", "D": "#1f9e6e", "L": "#d4f8e4", "W": "#178a5c",
               "V": "#5ff0b0", "n": "#fff4d6", "f": "#ff8a3d", "F": "#ffd166",
               "u": "#a9b1d6", "U": "#6c74a3", "q": "#5cc8ff", "Q": "#d4f2ff", "p": "#ff6fb1",
               "X": "#6b5a8e", "j": "#ff5c8a", "J": "#ffc2d4"}
# On white, white sparkles would vanish: gold instead.
ART_PALETTE_LIGHT = {**ART_PALETTE, "w": "#f5b400", "y": "#ffc93c", "L": "#a8ebc6", "n": "#e9d9a8",
                     "Q": "#9fdcff", "X": "#4a3b6b", "J": "#ff9fbb"}

# Hats for special days: colors for the hat (h, H), its star (s), the tip and the brim.
HATS = {
    "xmas": {"h": "#d63b3b", "H": "#ff7a7a", "s": "#d63b3b", "tip": "#ffffff", "brim": "#f4f1ff"},
    "birthday": {"h": "#ff6fb1", "H": "#ffc2df", "s": "#ffd166", "tip": "#ffd166", "brim": None},
    "halloween": {"h": "#ff8c1a", "H": "#ffb35c", "s": "#3a2410", "tip": "#3ddc97", "brim": "#2b1a3a"},
}

# A line on the welcome screen (and under the terminal's banner) on special days.
FUN_LINES = {
    "birthday": "Happy birthday, Nicolaus Copernicus! Born on 19 February 1473.",
    "newyear": "Happy New Year! The Earth has gone around the Sun once more.",
    "piday": "Happy π Day! 3.14159 26535 89793 23846…",
    "halloween": "Happy Halloween! Even the dragon dressed up.",
    "perseids": "The Perseids are falling tonight. Make a wish.",
    "eclipse": "A solar eclipse today! Copernicus would have loved this.",
}

# Total solar eclipses (in UTC dates): the welcome sky shows one on these days.
ECLIPSES = ("2026-08-12", "2027-08-02", "2028-07-22", "2030-11-25", "2031-11-14", "2033-03-30")

# What Kopernikus says he is doing while he thinks, writes or works (instead of a plain
# "Thinking…"); exact steps such as "Reading app.py" are always shown as they are.
VERBS = {
    "think": ["Stargazing", "Pondering the heavens", "Consulting the stars", "Measuring parallax", "Counting moons",
              "Retiring epicycles", "Doing orbital math", "Reading the constellations", "Calibrating the astrolabe",
              "Plotting a course", "Squinting at the sky", "Mulling it over", "Following a comet", "Weighing the planets"],
    "write": ["Inking the star chart", "Scribbling", "Penning the answer", "Writing it up", "Drawing the orbits",
              "Putting it on parchment", "Writing in the logbook"],
    "work": ["Conjuring", "Waving the wand", "Brewing stardust", "Charting orbits", "Juggling moons", "Aligning the planets",
             "Polishing the lens", "Tinkering", "Sprinkling stardust", "Heliocentrizing", "Untangling orbits",
             "Turning the telescope", "Casting a spell"],
    "dance": ["Dancing the orbit waltz", "Doing the moonwalk", "Spinning like Saturn", "Twirling", "Doing the comet shuffle"],
    "night": ["Burning the midnight oil", "Counting stars by night", "Working the night shift", "Watching the night sky"],
}
VERB_SECONDS = 6       # one word for this long, then the next


def wizard_frame(pose: str = "rest", sparkle: int = 0, flip: bool = False, dy: int = 0, lean: int = 0,
                 blink: bool = False) -> list[str]:
    """One frame of the working wizard as rows of palette letters (24 x 18). sparkle 0-3
    at the tip, flip mirrors him (dancing), dy moves him up (hops), lean tilts the hat tip."""
    w, h = CANVAS
    ox, oy = BODY_AT
    oy += dy
    grid = [["."] * w for _ in range(h)]
    body = [list(r) for r in BODY]
    if blink:
        body[8] = list("...okkkkko......")
    if lean:
        for y in range(3):
            body[y] = (["."] + body[y][:-1]) if lean > 0 else (body[y][1:] + ["."])
    for y, row in enumerate(body):
        for x, ch in enumerate(row):
            if ch != "." and 0 <= y + oy < h:
                grid[y + oy][x + ox] = ch
    cells = {(x + ox, y + oy): c for x, y, c in WAND[pose]}
    for (x, y), c in cells.items():
        grid[y][x] = c
    for (x, y) in cells:
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < w and 0 <= ny < h and grid[ny][nx] == "." and (nx, ny) not in cells:
                grid[ny][nx] = "o"
    grid[HAND[1] + oy][HAND[0] + ox] = "k"
    if sparkle:
        tx, ty = TIP[pose]
        for sx, sy, c in SPARKLES[sparkle - 1]:
            x, y = tx + ox + sx, ty + oy + sy
            if 0 <= x < w and 0 <= y < h:
                grid[y][x] = c
    rows = ["".join(r) for r in grid]
    return [r[::-1] for r in rows] if flip else rows


def fun_verb(kind: str, seed: float, now: float, night: bool = False) -> str:
    """The playful word for this moment of a turn: the same for VERB_SECONDS, then the next,
    starting at a place that depends on the turn (seed)."""
    words = VERBS.get(kind) or VERBS["work"]
    slot = int(max(0.0, now - seed) // VERB_SECONDS)
    if night and slot % 3 == 2:
        words = VERBS["night"]
    return words[(int(seed) + slot) % len(words)]


def art() -> dict:
    """Everything web/mascot.js draws from, in the shape of its ART block."""
    return {"canvas": list(CANVAS), "bodyAt": list(BODY_AT), "body": BODY, "hand": list(HAND),
            "wand": {k: [list(p) for p in v] for k, v in WAND.items()}, "tip": {k: list(v) for k, v in TIP.items()},
            "sparkles": [[list(p) for p in s] for s in SPARKLES], "dragon": DRAGON, "fire": [list(p) for p in FIRE],
            "palette": ART_PALETTE, "paletteLight": ART_PALETTE_LIGHT, "hats": HATS, "verbs": VERBS,
            "verbSeconds": VERB_SECONDS, "goldDragon": GOLD_DRAGON, "ufo": UFO, "bat": BAT, "heart": HEART,
            "funLines": FUN_LINES, "eclipses": list(ECLIPSES)}


def fun_day(today=None):
    """Today's occasion, as in the web app: "xmas" (20 to 26 December), "newyear"
    (31 December and 1 January), "birthday" (Copernicus, born 19 February 1473),
    "eclipse" (a total solar eclipse), "piday" (14 March), "halloween" (31 October),
    "perseids" (11 to 13 August) or None."""
    import datetime
    d = today or datetime.date.today()
    if d.isoformat() in ECLIPSES:
        return "eclipse"
    if d.month == 12 and 20 <= d.day <= 26:
        return "xmas"
    if (d.month, d.day) in ((12, 31), (1, 1)):
        return "newyear"
    if (d.month, d.day) == (2, 19):
        return "birthday"
    if (d.month, d.day) == (3, 14):
        return "piday"
    if (d.month, d.day) == (10, 31):
        return "halloween"
    if d.month == 8 and 11 <= d.day <= 13:
        return "perseids"
    return None


def dressed(day, palette: dict, light: bool = False, sprite=None) -> tuple:
    """The astronomer in the hat for the day, and the palette for it (unchanged on other days)."""
    sprite = list(sprite or SPRITE)
    hat = HATS.get(day or "")
    if not hat:
        return sprite, palette
    rows = [list(r) for r in sprite]
    for y in range(6):
        rows[y] = [{"h": "1", "H": "2", "s": "3"}.get(c, c) for c in rows[y]]
    rows[1][5] = "4"
    if hat["brim"]:
        rows[6] = ["5" if c == "o" and 1 <= x <= 11 else c for x, c in enumerate(rows[6])]
    tip, brim = hat["tip"], hat["brim"] or palette["o"]
    if light:       # white would vanish on a light terminal
        tip = "#e4def5" if tip == "#ffffff" else tip
        brim = "#ddd6f0" if hat["brim"] else brim
    return ["".join(r) for r in rows], {**palette, "1": hat["h"], "2": hat["H"], "3": hat["s"], "4": tip, "5": brim}
