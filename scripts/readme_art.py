#!/usr/bin/env python3
"""Generate the pixel-art SVGs used by the README (docs/assets/).

Dark panels with stepped pixel corners, crisp 2-4 px pixels, Arial labels and
Hearth's violet palette. Run: python3 scripts/readme_art.py
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs" / "assets"

BG, TILE, TILE_EDGE = "#12151b", "#17191e", "#30343e"
CARD, CARD_EDGE, BOX = "#20252f", "#3b4352", "#2a2f3a"
LINE, ARROW, GRAY, GRAY_L, SKEL = "#788395", "#a8b2c2", "#6c7382", "#8a91a0", "#454c5a"
TEXT, MUTED = "#edf0f5", "#b9c1cf"
V_CORE, V_LIGHT, V, V_MID, V_DEEP = "#f1e9ff", "#cdb0ff", "#a78bfa", "#8b5cf6", "#6a3fe0"
V_FILL, V_GLOW = "#2d2645", "#221d33"
BLUE, BLUE_FILL = "#87AEC1", "#22303a"
GREEN, RED = "#73c991", "#f48771"

FONT_CSS = "text{font-family:Arial,Helvetica,sans-serif;fill:#edf0f5}"

# The flame from the app icon (hearth/web/icon.svg), rasterized to 14x20 pixels
# and shaded in bands like its gradient; c is the bright inner drop.
FLAME = [
    ".......a......",
    "......aa......",
    "......aa......",
    ".....aaa......",
    ".....aaaa.....",
    "....aaaaa.....",
    "...bbbbbb.....",
    "..bbbbbbb..a..",
    ".bbbbbbbb.bbb.",
    ".bbbbbbbbbbbb.",
    "dddddddddddddd",
    "dddddddcdddddd",
    "ddddddccdddddd",
    "dddddccccddddd",
    "dddddccccddddd",
    "eeeeccccccdeee",
    ".eeeccccccdee.",
    ".eeeeccccdeee.",
    "..eeeeccdeee..",
    "....eeeeee....",
]
FLAME_COLORS = {"a": V_LIGHT, "b": V, "d": V_MID, "e": V_DEEP, "c": V_CORE, "g": V_GLOW}

FONT = {
    "H": ["X...X", "X...X", "X...X", "XXXXX", "X...X", "X...X", "X...X"],
    "E": ["XXXXX", "X....", "X....", "XXXX.", "X....", "X....", "XXXXX"],
    "A": [".XXX.", "X...X", "X...X", "XXXXX", "X...X", "X...X", "X...X"],
    "R": ["XXXX.", "X...X", "X...X", "XXXX.", "X.X..", "X..X.", "X...X"],
    "T": ["XXXXX", "..X..", "..X..", "..X..", "..X..", "..X..", "..X.."],
}

ICONS = {  # 4 px pixel icons for the workflow cards
    "chat": [".XXXXX.", "XXXXXXX", "X.X.X.X", "XXXXXXX", ".XXXXX.", ".XX....", ".X....."],
    "think": ["...X...", "...X...", "..XXX..", "XXXXXXX", "..XXX..", "...X...", "...X..."],
    "shell": ["XXXXXXXX", "X......X", "X.X....X", "X..X...X", "X.X.XX.X", "X......X", "XXXXXXXX"],
    "shield": ["XXXXXXXX", "XXXXXXXX", "XXXXXX.X", "X.XXX.XX", "XX.X.XXX", "XXX.XXXX", ".XXXXXX.", "..XXXX.."],
    "funnel": ["XXXXXXX", ".XXXXX.", "..XXX..", "...X...", ".......", "..XXX..", "..XXX.."],
    "commit": ["...X...", "...X...", "..XXX..", ".XX.XX.", "..XXX..", "...X...", "...X..."],
}


def stepped(x, y, w, h, s):
    """A rectangle with two-step pixel corners of size s."""
    return (f"M{x + 2 * s} {y}h{w - 4 * s}v{s}h{s}v{s}h{s}v{h - 4 * s}h{-s}v{s}h{-s}v{s}"
            f"H{x + 2 * s}v{-s}h{-s}v{-s}H{x}V{y + 2 * s}h{s}v{-s}h{s}z")


def bitmap(rows, x, y, px, colors):
    """Draw a character bitmap; runs of one character become one rect."""
    out = []
    for j, row in enumerate(rows):
        i = 0
        while i < len(row):
            ch = row[i]
            if ch not in colors:
                i += 1
                continue
            k = i
            while k < len(row) and row[k] == ch:
                k += 1
            out.append(f'<rect x="{x + i * px}" y="{y + j * px}" width="{(k - i) * px}" height="{px}" fill="{colors[ch]}"/>')
            i = k
    return "".join(out)


def glow(rows, r=2):
    """The shape grown by r pixels, as a bitmap of 'g' (drawn behind it)."""
    h, w = len(rows), len(rows[0])
    out = []
    for j in range(-r, h + r):
        line = ""
        for i in range(-r, w + r):
            hit = any(0 <= j + dj < h and 0 <= i + di < w and rows[j + dj][i + di] != "."
                      for dj in range(-r, r + 1) for di in range(-r, r + 1) if abs(dj) + abs(di) <= r + 1)
            line += "g" if hit else "."
        out.append(line)
    return out


def pixel_text(s, x, y, px, color):
    return "".join(bitmap([r.replace("X", "t") for r in FONT[ch]], x + n * 6 * px, y, px, {"t": color})
                   for n, ch in enumerate(s))


def icon(name, x, y, color, px=4):
    return bitmap([r.replace("X", "i") for r in ICONS[name]], x, y, px, {"i": color})


def arrow_right(x, y):
    """Pixel arrowhead pointing right, tip at (x + 12, y)."""
    return f'<path fill="{ARROW}" d="M{x} {y - 8}h4v4h4v4h4v4h-4v4h-4v4h-4z"/>'


def arrow_down(x, y):
    """Pixel arrowhead pointing down, centred on x, top at y."""
    return f'<path fill="{ARROW}" d="M{x - 8} {y}h16v4h-4v4h-4v4h-4v-4h-4z"/>'


def svg(w, h, title, desc, style, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-labelledby="title desc">\n<title id="title">{title}</title>\n'
            f'<desc id="desc">{desc}</desc>\n<style>{FONT_CSS}{style}</style>\n{body}\n</svg>\n')


# ---------------------------------------------------------------- icon
def icon_tile():
    """The 96x96 Hearth tile: a violet pixel flame on hearth stones, and HEARTH."""
    stones = [
        "...sssss.sssss.sssss...",
        "...SSSSS.SSSSS.SSSSS...",
        "sssss.sssss.sssss.sssss",
        "SSSSS.SSSSS.SSSSS.SSSSS",
    ]
    return "".join([
        f'<path fill="{TILE_EDGE}" d="{stepped(2, 2, 92, 92, 4)}"/>',
        f'<path fill="{TILE}" d="{stepped(6, 6, 84, 84, 4)}"/>',
        bitmap(glow(FLAME), 30, 8, 2, FLAME_COLORS),
        bitmap(FLAME, 34, 12, 2, FLAME_COLORS),
        bitmap(stones, 25, 54, 2, {"s": GRAY_L, "S": GRAY}),
        pixel_text("HEARTH", 13, 72, 2, TEXT),
    ])


def make_icon():
    body = f'<g shape-rendering="crispEdges">{icon_tile()}</g>'
    return svg(96, 96, "Hearth", "A violet pixel flame burning on a row of grey hearth stones, above the pixel "
               "lettering HEARTH.", "", body).replace('width="96" height="96"', 'width="192" height="192"', 1)


# ---------------------------------------------------------------- banner
def make_banner():
    style = (".label{font-size:17px;font-weight:700}.small{font-size:15px;fill:#b9c1cf}"
             ".head{font-size:17px}.strong{font-weight:700}.tag{font-size:18px;font-weight:700;fill:#cdb0ff}")
    y0, h = 84, 44
    mid = y0 + h // 2
    boxes = [  # x, w, label, fill, stroke
        (190, 190, "VS Code · Browser", BOX, GRAY),
        (430, 260, "Hearth agent", V_FILL, V),
        (740, 220, "MLX model", BLUE_FILL, BLUE),
    ]
    p = [f'<path fill="{BG}" d="{stepped(0, 0, 1000, 220, 6)}"/>',
         f'<g transform="translate(24 58) scale(1.05)"><g shape-rendering="crispEdges">{icon_tile()}</g></g>',
         '<text x="160" y="30" class="head"><tspan class="strong">Hearth</tspan>'
         '<tspan class="small"> · local coding agent</tspan></text>',
         '<g shape-rendering="crispEdges">',
         # bracket over everything: "your Mac"
         f'<path d="M190 66v-8h770v8M575 58v-6" fill="none" stroke="{GRAY}" stroke-width="2"/>']
    for (x, w, *_), (nx, *_) in zip(boxes, boxes[1:]):
        p.append(f'<path d="M{x + w} {mid}h{nx - x - w - 14}" fill="none" stroke="{LINE}" stroke-width="3"/>')
        p.append(arrow_right(nx - 14, mid))
    for x, w, label, fill, stroke in boxes:
        p.append(f'<path fill="{fill}" stroke="{stroke}" stroke-width="2" d="{stepped(x, y0, w, h, 4)}"/>')
    # bracket under the agent: its tools
    p.append(f'<path d="M470 138v8h180v-8M560 146v8" fill="none" stroke="{V}" stroke-width="2"/>')
    p.append("</g>")
    p.append('<text x="575" y="46" class="small" text-anchor="middle">your Mac</text>')
    for x, w, label, *_ in boxes:
        p.append(f'<text x="{x + w // 2}" y="{mid + 6}" class="label" text-anchor="middle">{label}</text>')
    p.append(f'<text x="285" y="152" class="small" text-anchor="middle">chat · queue · review</text>')
    p.append(f'<text x="850" y="152" class="small" text-anchor="middle">Qwen3.5 · 4 bit · on the GPU</text>')
    p.append('<text x="560" y="178" class="tag" text-anchor="middle">read · edit · run · commit</text>')
    p.append('<text x="976" y="204" class="small" text-anchor="end">no cloud · no Ollama · nothing leaves your Mac</text>')
    return svg(1000, 220, "How Hearth runs on your Mac",
               "You chat with Hearth in VS Code or the browser. The Hearth agent reads, edits and runs code in "
               "your project and talks to a local MLX model on the GPU. Everything stays on your Mac: no cloud "
               "and no Ollama.", style, "\n".join(p))


# ---------------------------------------------------------------- workflow
def make_workflow():
    style = (".heading{font-size:26px;font-weight:700}.title{font-size:22px;font-weight:700}"
             ".body{font-size:18px;fill:#b9c1cf}.number{font-family:monospace;font-size:16px;fill:#b9c1cf}"
             ".tool{font-size:16px;font-weight:700}")
    accents = [V, V_LIGHT, V_DEEP]
    cards = [
        ("chat", "Ask", "VS CODE OR BROWSER", "I", ["Type a task in plain words", "Queue follow-ups anytime"]),
        ("think", "Think", "MLX · QWEN3.5", "II", ["Plans the next step", "Thinking stays folded"]),
        ("shell", "Act", "FILES · SHELL · GIT", "III", ["Reads, searches, edits", "Runs commands for you"]),
    ]
    wide = [
        ("shield", "Ask before risky steps", "IV", V_LIGHT,
         ["Deleting, discarding, pushing, sudo and writing outside the project always need your OK.",
          "Choose Ask first, Auto-edit or Full auto per chat; agents follow the same rules."]),
        ("funnel", "Keep the context in budget", "V", V_DEEP,
         ["At 80 % of the window Hearth clears old tool output first, then summarizes the chat.",
          "Recent work stays word for word, so long sessions keep going."]),
    ]
    p = [f'<g shape-rendering="crispEdges">',
         f'<path fill="{BG}" d="{stepped(0, 0, 1000, 764, 4)}"/>',
         '<text x="28" y="43" class="heading">From a prompt to a reviewed change</text>',
         '<text x="28" y="74" class="body">A local model · your safety rules · nothing leaves your Mac</text>']
    for n, (ic, title, tool, num, lines) in enumerate(cards):
        x, y = 24 + n * 336, 104
        p.append(f'<path fill="{CARD}" stroke="{CARD_EDGE}" stroke-width="2" d="{stepped(x, y, 280, 178, 4)}"/>')
        p.append(f'<rect x="{x + 8}" y="{y}" width="40" height="4" fill="{accents[n]}"/>')
        p.append(icon(ic, x + 20, y + 22, accents[n]))
        p.append(f'<text x="{x + 68}" y="{y + 47}" class="title">{title}</text>')
        p.append(f'<text x="{x + 20}" y="{y + 81}" class="tool">{tool}</text>')
        p.append(f'<text x="{x + 256}" y="{y + 81}" class="number" text-anchor="end">{num}</text>')
        for k, line in enumerate(lines):
            p.append(f'<text x="{x + 20}" y="{y + 118 + 28 * k}" class="body">{line}</text>')
        if n < 2:
            p.append(f'<path d="M{x + 282} 194h36" fill="none" stroke="{LINE}" stroke-width="3"/>')
            p.append(arrow_right(x + 314, 194))
    p.append(f'<path d="M836 284v24H500v20" fill="none" stroke="{LINE}" stroke-width="3"/>')
    p.append(arrow_down(500, 324))
    y = 340
    for ic, title, num, accent, lines in wide:
        p.append(f'<path fill="{CARD}" stroke="{CARD_EDGE}" stroke-width="2" d="{stepped(24, y, 952, 116, 4)}"/>')
        p.append(f'<rect x="32" y="{y}" width="40" height="4" fill="{accent}"/>')
        p.append(icon(ic, 44, y + 24, accent))
        p.append(f'<text x="104" y="{y + 37}" class="title">{title}</text>')
        p.append(f'<text x="952" y="{y + 37}" class="number" text-anchor="end">{num}</text>')
        for k, line in enumerate(lines):
            p.append(f'<text x="104" y="{y + 71 + 28 * k}" class="body">{line}</text>')
        p.append(f'<path d="M500 {y + 118}v38" fill="none" stroke="{LINE}" stroke-width="3"/>')
        p.append(arrow_down(500, y + 156))
        y += 172
    p.append(f'<path fill="{CARD}" stroke="{CARD_EDGE}" stroke-width="2" d="{stepped(24, y, 952, 68, 4)}"/>')
    p.append(icon("commit", 44, y + 6, V))
    p.append(f'<text x="104" y="{y + 29}" class="title">Answer · Changed files · Commit message</text>')
    p.append(f'<text x="104" y="{y + 55}" class="body">Diffs per file · Review in Source Control · '
             'A commit message written by the model</text>')
    p.append("</g>")
    return svg(1000, 764, "Hearth workflow",
               "Step I: you ask in VS Code or the browser and can queue follow-ups. Step II: the local MLX model "
               "plans the next step; its thinking stays folded away. Step III: Hearth reads, searches and edits "
               "files and runs commands. Step IV: risky steps such as deleting, discarding, pushing or sudo always "
               "need your approval; you choose how much runs without asking. Step V: at 80 percent of the context "
               "window Hearth clears old tool output and then summarizes, keeping recent work verbatim. Output: "
               "the answer, the changed files with diffs and a generated commit message.", style, "\n".join(p))


# ---------------------------------------------------------------- previews
def make_previews():
    style = (".title{font-size:20px;font-weight:700}.note{font-size:14px;fill:#b9c1cf}"
             ".ui{font-size:14px;fill:#b9c1cf}.uib{font-size:14px;font-weight:700}.tiny{font-size:12px;fill:#b9c1cf}")
    p = [f'<path fill="{BG}" d="{stepped(0, 0, 1000, 320, 6)}"/>', '<g shape-rendering="crispEdges">']
    titles = ["Compact activity", "Message queue", "Context window"]
    accents = [V, V_LIGHT, V_DEEP]
    for n in range(3):
        x = 24 + n * 324
        p.append(f'<path fill="{CARD}" stroke="{CARD_EDGE}" stroke-width="2" d="{stepped(x, 22, 304, 248, 4)}"/>')
        p.append(f'<rect x="{x + 8}" y="22" width="40" height="4" fill="{accents[n]}"/>')
    chevron = ["X..", "XX.", "XXX", "XX.", "X.."]

    # 1: a finished turn - the steps fold into one line
    x = 24
    p.append(f'<path fill="{BOX}" d="{stepped(x + 120, 76, 164, 28, 2)}"/>')
    p.append(f'<rect x="{x + 134}" y="87" width="120" height="6" fill="{GRAY}"/>')
    p.append(bitmap([r.replace("X", "v") for r in chevron], x + 20, 124, 2, {"v": V}))
    p.append(f'<rect x="{x + 20}" y="154" width="248" height="6" fill="{SKEL}"/>')
    p.append(f'<rect x="{x + 20}" y="168" width="222" height="6" fill="{SKEL}"/>')
    p.append(f'<rect x="{x + 20}" y="182" width="150" height="6" fill="{SKEL}"/>')
    p.append(f'<path fill="{TILE}" stroke="{CARD_EDGE}" stroke-width="2" d="{stepped(x + 20, 202, 264, 50, 2)}"/>')
    p.append(f'<rect x="{x + 34}" y="236" width="96" height="5" fill="{SKEL}"/>')
    p.append(f'<rect x="{x + 142}" y="236" width="64" height="5" fill="{SKEL}"/>')

    # 2: messages typed while Hearth works wait in a queue
    x = 348
    p.append(bitmap(["v.v.v"], x + 20, 80, 2, {"v": V}))
    p.append(f'<rect x="{x + 36}" y="80" width="150" height="6" fill="{SKEL}"/>')
    p.append(f'<rect x="{x + 20}" y="94" width="236" height="6" fill="{SKEL}"/>')
    p.append(f'<rect x="{x + 20}" y="108" width="120" height="6" fill="{SKEL}"/>')
    up = ["..X..", ".XXX.", "X.X.X", "..X..", "..X.."]
    for k, (yy, w) in enumerate([(146, 150), (174, 104)]):
        p.append(f'<path fill="{TILE}" stroke="{CARD_EDGE}" stroke-width="2" d="{stepped(x + 20, yy, 264, 24, 2)}"/>')
        p.append(f'<rect x="{x + 30}" y="{yy + 9}" width="6" height="6" fill="{V_LIGHT if k == 0 else GRAY}"/>')
        p.append(f'<rect x="{x + 44}" y="{yy + 10}" width="{w}" height="5" fill="{GRAY}"/>')
        p.append(bitmap([r.replace("X", "v") for r in up], x + 262, yy + 7, 2, {"v": V}))
    p.append(f'<path fill="{TILE}" stroke="{V}" stroke-width="2" d="{stepped(x + 20, 208, 264, 44, 2)}"/>')
    p.append(f'<rect x="{x + 34}" y="221" width="110" height="6" fill="{SKEL}"/>')
    p.append(f'<path fill="{V_DEEP}" d="{stepped(x + 250, 224, 24, 20, 2)}"/>')
    p.append(bitmap([r.replace("X", "w") for r in up], x + 257, 229, 2, {"w": TEXT}))

    # 3: tokens in the window over a long session, compacted at 80 %
    x = 672
    base, top = 244, 94           # y of 0 % and 100 %
    yv = lambda f: round(base - f * (base - top))  # noqa: E731
    p.append(f'<path d="M{x + 28} 84V{base}H{x + 284}" fill="none" stroke="{LINE}" stroke-width="2"/>')
    p.append(f'<path d="M{x + 30} {yv(0.8)}H{x + 280}" fill="none" stroke="{V}" stroke-width="2" stroke-dasharray="6 4"/>')
    p.append(f'<path d="M{x + 30} {yv(0.35)}H{x + 280}" fill="none" stroke="{CARD_EDGE}" stroke-width="2" stroke-dasharray="6 4"/>')
    levels = [0.08, 0.2, 0.3, 0.44, 0.55, 0.68, 0.8, 0.35, 0.47, 0.6, 0.72, 0.8, 0.35, 0.45]
    d, xx = f"M{x + 36} {yv(levels[0])}", x + 36
    drops = []
    for i, f in enumerate(levels[1:], 1):
        if f < levels[i - 1]:
            d += f"V{yv(f)}"
            drops.append((xx, yv(f)))
        else:
            xx += 18
            d += f"H{xx}V{yv(f)}"
    d += f"H{xx + 18}"
    p.append(f'<path d="{d}" fill="none" stroke="{TILE}" stroke-width="7"/>')
    p.append(f'<path d="{d}" fill="none" stroke="{V_LIGHT}" stroke-width="3"/>')
    for dx, dy in drops:
        p.append(f'<rect x="{dx - 4}" y="{dy - 4}" width="8" height="8" fill="{V_CORE}"/>')
    p.append("</g>")

    # text on top
    for n, t in enumerate(titles):
        p.append(f'<text x="{44 + n * 324}" y="58" class="title">{t}</text>')
    p.append('<text x="60" y="135" class="ui">Worked for 14 s · edited 2 files</text>')
    p.append('<text x="58" y="225" class="uib">2 files changed</text>')
    p.append(f'<text x="226" y="225" class="uib" style="fill:{GREEN}">+12</text>')
    p.append(f'<text x="262" y="225" class="uib" style="fill:{RED}">−3</text>')
    p.append('<text x="368" y="136" class="tiny">2 queued · sent when Hearth is done</text>')
    p.append(f'<text x="{672 + 282}" y="{yv(0.8) - 6}" class="tiny" text-anchor="end">80 %</text>')
    p.append(f'<text x="{672 + 282}" y="{yv(0.35) - 6}" class="tiny" text-anchor="end">35 %</text>')
    p.append(f'<text x="{drops[0][0] + 8}" y="{drops[0][1] + 22}" class="tiny">compacted</text>')
    p.append('<text x="500" y="300" class="note" text-anchor="middle">schematic previews</text>')
    return svg(1000, 320, "Hearth interface previews",
               "Three schematic previews. Compact activity: after a turn, all steps fold into one line such as "
               "worked for 14 seconds, edited 2 files, followed by the answer and a card listing the changed "
               "files. Message queue: messages typed while Hearth works wait in a short queue above the composer "
               "and can be sent right away. Context window: token use rises during a long session and drops to "
               "about 35 percent each time it reaches 80 percent and Hearth compacts the chat.",
               style, "\n".join(p))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    files = {"hearth-icon.svg": make_icon(), "banner.svg": make_banner(),
             "workflow.svg": make_workflow(), "previews.svg": make_previews()}
    for name, text in files.items():
        (OUT / name).write_text(text)
        print(OUT / name)


if __name__ == "__main__":
    main()
