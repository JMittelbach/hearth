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
