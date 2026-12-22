#!/usr/bin/env python3
"""Generate the pixel-art SVGs used by the README (docs/assets/).

Dark panels with stepped pixel corners, crisp 2-6 px pixels, Arial labels and
Kopernikus's violet palette. The planet comes from the app icon (kopernikus/web/icon.svg)
and the astronomer from kopernikus/mascot.py, so the README matches the app.
Run: python3 scripts/readme_art.py
"""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "assets"

BG, TILE, TILE_EDGE = "#12151b", "#17191e", "#30343e"
CARD, CARD_EDGE, BOX = "#20252f", "#3b4352", "#2a2f3a"
LINE, ARROW, GRAY, GRAY_L, SKEL = "#788395", "#a8b2c2", "#6c7382", "#8a91a0", "#454c5a"
TEXT, MUTED = "#edf0f5", "#b9c1cf"
V_CORE, V_LIGHT, V, V_MID, V_DEEP = "#f1e9ff", "#cdb0ff", "#a78bfa", "#8b5cf6", "#6a3fe0"
V_FILL, V_GLOW = "#2d2645", "#221d33"
BLUE, BLUE_FILL = "#87AEC1", "#22303a"
GREEN, RED = "#73c991", "#f48771"

FONT_CSS = "text{font-family:Arial,Helvetica,sans-serif;fill:#edf0f5}"


def _load_mascot():
    spec = importlib.util.spec_from_file_location("kopernikus_mascot", ROOT / "kopernikus" / "mascot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MASCOT = _load_mascot()


def planet_rects():
    """The pixels of the app icon, (x, y, w, h, fill) on its 16 x 16 grid, without the
    rounded background."""
    src = (ROOT / "kopernikus" / "web" / "icon.svg").read_text()
    out = []
    for m in re.finditer(r"<rect ([^>]*)/>", src):
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(1)))
        if "rx" in a:
            continue
        out.append((float(a.get("x", 0)), float(a.get("y", 0)), float(a["width"]), float(a["height"]), a["fill"]))
    return out


def planet(x, y, px):
    return "".join(f'<rect x="{x + rx * px:g}" y="{y + ry * px:g}" width="{w * px:g}" height="{h * px:g}" fill="{fill}"/>'
                   for rx, ry, w, h, fill in planet_rects())


def astronomer(x, y, px):
    return bitmap(MASCOT.SPRITE, x, y, px, MASCOT.PALETTE)


ICONS = {  # 4 px pixel icons for the workflow cards
    "chat": [".XXXXX.", "XXXXXXX", "X.X.X.X", "XXXXXXX", ".XXXXX.", ".XX....", ".X....."],
    "think": ["...X...", "...X...", "..XXX..", "XXXXXXX", "..XXX..", "...X...", "...X..."],
    "shell": ["XXXXXXXX", "X......X", "X.X....X", "X..X...X", "X.X.XX.X", "X......X", "XXXXXXXX"],
    "shield": ["XXXXXXXX", "XXXXXXXX", "XXXXXX.X", "X.XXX.XX", "XX.X.XXX", "XXX.XXXX", ".XXXXXX.", "..XXXX.."],
    "funnel": ["XXXXXXX", ".XXXXX.", "..XXX..", "...X...", ".......", "..XXX..", "..XXX.."],
    "commit": ["...X...", "...X...", "..XXX..", ".XX.XX.", "..XXX..", "...X...", "...X..."],
    "chip": [".X.X.X.", "XXXXXXX", ".X...X.", "XX.X.XX", ".X...X.", "XXXXXXX", ".X.X.X."],
    "down": ["..XXX..", "..XXX..", "..XXX..", "XXXXXXX", ".XXXXX.", "..XXX..", "...X..."],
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
    """The 96x96 Kopernikus tile: the app icon's violet planet with its golden ring."""
    return "".join([
        f'<path fill="{TILE_EDGE}" d="{stepped(2, 2, 92, 92, 4)}"/>',
        f'<path fill="{TILE}" d="{stepped(6, 6, 84, 84, 4)}"/>',
        planet(16, 16, 4),
    ])


def make_icon():
    body = f'<g shape-rendering="crispEdges">{icon_tile()}</g>'
    return svg(96, 96, "Kopernikus", "A violet pixel planet with a golden ring among small stars, "
               "the Kopernikus app icon.", "", body).replace('width="96" height="96"', 'width="192" height="192"', 1)


# ---------------------------------------------------------------- banner
def make_banner():
    style = (".label{font-size:17px;font-weight:700}.small{font-size:15px;fill:#b9c1cf}"
             ".head{font-size:17px}.strong{font-weight:700}.tag{font-size:18px;font-weight:700;fill:#cdb0ff}")
    y0, h = 84, 44
    mid = y0 + h // 2
    boxes = [  # x, w, label, fill, stroke
        (190, 270, "VS Code · Browser · Terminal", BOX, GRAY),
        (500, 220, "Kopernikus agent", V_FILL, V),
        (760, 200, "MLX model", BLUE_FILL, BLUE),
    ]
    p = [f'<path fill="{BG}" d="{stepped(0, 0, 1000, 220, 6)}"/>',
         f'<g shape-rendering="crispEdges">{astronomer(30, 66, 6)}</g>',
         '<text x="190" y="30" class="head"><tspan class="strong">Kopernikus</tspan>'
         '<tspan class="small"> · local coding agent</tspan></text>',
         '<g shape-rendering="crispEdges">',
         # bracket over everything: "your computer"
         f'<path d="M190 66v-8h770v8M575 58v-6" fill="none" stroke="{GRAY}" stroke-width="2"/>']
    for (x, w, *_), (nx, *_) in zip(boxes, boxes[1:]):
        p.append(f'<path d="M{x + w} {mid}h{nx - x - w - 14}" fill="none" stroke="{LINE}" stroke-width="3"/>')
        p.append(arrow_right(nx - 14, mid))
    for x, w, label, fill, stroke in boxes:
        p.append(f'<path fill="{fill}" stroke="{stroke}" stroke-width="2" d="{stepped(x, y0, w, h, 4)}"/>')
    # bracket under the agent: its tools
    p.append(f'<path d="M520 138v8h180v-8M610 146v8" fill="none" stroke="{V}" stroke-width="2"/>')
    p.append("</g>")
    p.append('<text x="575" y="46" class="small" text-anchor="middle">your Mac or Linux computer</text>')
    for x, w, label, *_ in boxes:
        p.append(f'<text x="{x + w // 2}" y="{mid + 6}" class="label" text-anchor="middle">{label}</text>')
    p.append('<text x="325" y="152" class="small" text-anchor="middle">chat · queue · paste images</text>')
    p.append('<text x="860" y="152" class="small" text-anchor="middle">Qwen3.5 · Qwen4 · on the GPU</text>')
    p.append('<text x="610" y="178" class="tag" text-anchor="middle">read · edit · run · commit</text>')
    p.append('<text x="976" y="204" class="small" text-anchor="end">no cloud · no Ollama · nothing leaves your computer</text>')
    return svg(1000, 220, "How Kopernikus runs on your computer",
               "A pixel astronomer, the Kopernikus mascot, next to a diagram: you chat with Kopernikus in VS Code, "
               "the browser or the terminal. The Kopernikus agent reads, edits and runs code in your project and "
               "talks to a local MLX model on the GPU. Everything stays on your Mac or Linux computer: no cloud "
               "and no Ollama.", style, "\n".join(p))


# ---------------------------------------------------------------- workflow
def make_workflow():
    style = (".heading{font-size:26px;font-weight:700}.title{font-size:22px;font-weight:700}"
             ".body{font-size:18px;fill:#b9c1cf}.number{font-family:monospace;font-size:16px;fill:#b9c1cf}"
             ".tool{font-size:16px;font-weight:700}")
    accents = [V, V_LIGHT, V_DEEP]
    cards = [
        ("chat", "Ask", "VS CODE · WEB · CLI", "I", ["Type a task, paste a screenshot", "Queue follow-ups anytime"]),
        ("think", "Think", "MLX · QWEN", "II", ["Plans the next step", "Effort from off to high"]),
        ("shell", "Act", "FILES · SHELL · GIT", "III", ["Reads, searches, edits", "Runs commands in a sandbox"]),
    ]
    wide = [
        ("shield", "Ask before risky steps", "IV", V_LIGHT,
         ["Deleting, discarding, pushing, sudo and writing outside the project always need your OK.",
          "Commands that run without asking are sandboxed: they can only write inside the project."]),
        ("funnel", "Context that tidies itself", "V", V_DEEP,
         ["While you read, Kopernikus clears old tool output and summarizes earlier work.",
          "Recent work stays word for word; you never have to manage the context."]),
    ]
    p = [f'<g shape-rendering="crispEdges">',
         f'<path fill="{BG}" d="{stepped(0, 0, 1000, 764, 4)}"/>',
         '<text x="28" y="43" class="heading">From a prompt to a reviewed change</text>',
         '<text x="28" y="74" class="body">A local model · your safety rules · nothing leaves your computer</text>']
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
    return svg(1000, 764, "Kopernikus workflow",
               "Step I: you ask in VS Code, the browser or the terminal, can paste screenshots and queue "
               "follow-ups. Step II: the local MLX model plans the next step, thinking as much as the effort "
               "setting allows. Step III: Kopernikus reads, searches and edits files and runs commands in a "
               "sandbox. Step IV: risky steps such as deleting, discarding, pushing, sudo or writing outside the "
               "project always need your approval; commands that run without asking can only write inside the "
               "project. Step V: while you read, Kopernikus clears old tool output and summarizes earlier work, "
               "keeping recent work verbatim, so you never manage the context. Output: the answer, the changed "
               "files with diffs and a generated commit message.", style, "\n".join(p))


# ---------------------------------------------------------------- previews
def make_previews():
    style = (".title{font-size:20px;font-weight:700}.note{font-size:14px;fill:#b9c1cf}"
             ".ui{font-size:14px;fill:#b9c1cf}.uib{font-size:14px;font-weight:700}.tiny{font-size:12px;fill:#b9c1cf}")
    p = [f'<path fill="{BG}" d="{stepped(0, 0, 1000, 320, 6)}"/>', '<g shape-rendering="crispEdges">']
    titles = ["Compact activity", "Message queue", "Self-tidying context"]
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

    # 2: messages typed while Kopernikus works wait in a queue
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

    # 3: tokens in the window over a long session, tidied in the background above 50 %
    x = 672
    base, top = 244, 94           # y of 0 % and 100 %
    yv = lambda f: round(base - f * (base - top))  # noqa: E731
    p.append(f'<path d="M{x + 28} 84V{base}H{x + 284}" fill="none" stroke="{LINE}" stroke-width="2"/>')
    p.append(f'<path d="M{x + 30} {yv(0.5)}H{x + 280}" fill="none" stroke="{V}" stroke-width="2" stroke-dasharray="6 4"/>')
    p.append(f'<path d="M{x + 30} {yv(0.35)}H{x + 280}" fill="none" stroke="{CARD_EDGE}" stroke-width="2" stroke-dasharray="6 4"/>')
    levels = [0.08, 0.2, 0.31, 0.43, 0.56, 0.35, 0.46, 0.58, 0.35, 0.47, 0.57, 0.35, 0.44]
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
    p.append('<text x="368" y="136" class="tiny">2 queued · sent when Kopernikus is done</text>')
    p.append(f'<text x="{672 + 282}" y="{yv(0.5) - 6}" class="tiny" text-anchor="end">50 %</text>')
    p.append(f'<text x="{672 + 282}" y="{yv(0.35) - 6}" class="tiny" text-anchor="end">35 %</text>')
    p.append(f'<text x="{drops[0][0] - 12}" y="{base - 10}" class="tiny">tidied while you read</text>')
    p.append('<text x="500" y="300" class="note" text-anchor="middle">schematic previews</text>')
    return svg(1000, 320, "Kopernikus interface previews",
               "Three schematic previews. Compact activity: after a turn, all steps fold into one line such as "
               "worked for 14 seconds, edited 2 files, followed by the answer and a card listing the changed "
               "files. Message queue: messages typed while Kopernikus works wait in a short queue above the composer "
               "and can be sent right away. Self-tidying context: token use rises during a long session; "
               "whenever it is above half the window after a turn, Kopernikus tidies the chat in the background "
               "while you read, back to about 35 percent.",
               style, "\n".join(p))


# ---------------------------------------------------------------- models
def make_models():
    """The model catalog as pixel cards, and the same in the terminal."""
    style = (".heading{font-size:24px;font-weight:700}.body{font-size:16px;fill:#b9c1cf}"
             ".name{font-size:17px;font-weight:700}.meta{font-size:14px;fill:#b9c1cf}"
             ".tag{font-size:12px;font-weight:700;letter-spacing:.04em}"
             ".mono{font-family:Menlo,Consolas,monospace;font-size:13.5px;fill:#d7dbe3}"
             ".dim{fill:#8a91a0}.prompt{fill:#cdb0ff}.ok{fill:#73c991}.note{font-size:14px;fill:#b9c1cf}")
    cards = [  # name, meta, state
        ("Qwen3.5 9B", "4-bit · 6.0 GB · 16 GB memory", "in use"),
        ("Qwen4 35B-A3B", "3-bit · 25.2 GB · 48 GB memory", "download"),
        ("Qwen3.5 35B-A3B", "4-bit · 20.4 GB · 36 GB memory", ""),
        ("Qwen3 Coder 30B-A3B", "4-bit · 17.2 GB · 32 GB memory", ""),
        ("Qwen3.5 4B", "4-bit · 3.1 GB · 8 GB memory", ""),
        ("Qwen3.5 2B", "4-bit · 1.8 GB · 8 GB memory", ""),
    ]
    W, H = 1000, 440
    p = [f'<path fill="{BG}" d="{stepped(0, 0, W, H, 6)}"/>', '<g shape-rendering="crispEdges">']
    text = []
    cw, ch = 296, 84
    for n, (name, meta, state) in enumerate(cards):
        x, y = 24 + (n % 2) * (cw + 12), 100 + (n // 2) * (ch + 12)
        edge = V if state == "in use" else V_LIGHT if state == "download" else CARD_EDGE
        p.append(f'<path fill="{CARD}" stroke="{edge}" stroke-width="2" d="{stepped(x, y, cw, ch, 4)}"/>')
        p.append(icon("chip", x + 16, y + 16, V if state else GRAY_L, px=3))
        text.append(f'<text x="{x + 50}" y="{y + 30}" class="name">{name}</text>')
        text.append(f'<text x="{x + 50}" y="{y + 52}" class="meta">{meta}</text>')
        if state == "in use":
            p.append(f'<path fill="{V_FILL}" d="{stepped(x + cw - 76, y + 12, 62, 20, 2)}"/>')
            text.append(f'<text x="{x + cw - 45}" y="{y + 26}" class="tag" text-anchor="middle" style="fill:{V_LIGHT}">IN USE</text>')
            text.append(f'<text x="{x + 50}" y="{y + 72}" class="meta" style="fill:{GREEN}">fits this computer · the default</text>')
        elif state == "download":
            p.append(f'<path fill="{V_FILL}" d="{stepped(x + cw - 60, y + 12, 46, 20, 2)}"/>')
            text.append(f'<text x="{x + cw - 37}" y="{y + 26}" class="tag" text-anchor="middle" style="fill:{V_LIGHT}">NEW</text>')
            for k in range(20):   # a pixel progress bar, 60 % done
                p.append(f'<rect x="{x + 50 + k * 9}" y="{y + 64}" width="7" height="8" fill="{V if k < 12 else SKEL}"/>')
            text.append(f'<text x="{x + 234}" y="{y + 73}" class="meta" style="fill:{V_LIGHT}">60 %</text>')
        else:
            p.append(icon("down", x + cw - 34, y + 14, GRAY, px=2))
            text.append(f'<text x="{x + 50}" y="{y + 72}" class="meta dim">download</text>')
    # the terminal
    tx, ty, tw, th = 648, 100, 328, 276
    p.append(f'<path fill="{TILE}" stroke="{CARD_EDGE}" stroke-width="2" d="{stepped(tx, ty, tw, th, 4)}"/>')
    p.append(f'<rect x="{tx + 2}" y="{ty + 2}" width="{tw - 4}" height="26" fill="{BOX}"/>')
    for k, c in enumerate(("#f48771", "#e5ba7d", "#73c991")):
        p.append(f'<rect x="{tx + 14 + k * 14}" y="{ty + 11}" width="8" height="8" fill="{c}"/>')
    lines = [
        ('<tspan class="prompt">$</tspan> kop pull qwen4', 0),
        ('Downloading Qwen4 35B-A3B 3-bit', 0),
        ('', 1),   # bar
        ('<tspan class="dim">60 % · 15 GB of 25 GB · 6 min left</tspan>', 0),
        ('', 0),
        ('<tspan class="prompt">$</tspan> kop models', 0),
        ('<tspan class="prompt">●</tspan> Qwen3.5 9B        6.0 GB', 0),
        ('  Qwen4 35B-A3B    25.2 GB <tspan class="ok">new</tspan>', 0),
        ('  Qwen3.5 35B-A3B  20.4 GB', 0),
    ]
    for k, (line, bar) in enumerate(lines):
        yy = ty + 54 + k * 24
        if bar:
            for j in range(24):
                p.append(f'<rect x="{tx + 16 + j * 12}" y="{yy - 11}" width="10" height="10" fill="{V if j < 14 else SKEL}"/>')
        elif line:
            text.append(f'<text x="{tx + 16}" y="{yy}" class="mono" xml:space="preserve">{line}</text>')
    p.append(astronomer(920, 384, 3))
    p.append("</g>")
    text.insert(0, '<text x="28" y="44" class="heading">Pick a model, Kopernikus downloads it</text>')
    text.insert(1, '<text x="28" y="74" class="body">Qwen3.5 and Qwen4 from Hugging Face. '
                   'Kopernikus checks what fits the memory of your computer.</text>')
    text.append(f'<text x="24" y="{H - 18}" class="note">In the app: model menu → Get more models · '
                'in the terminal: /model or kop pull</text>')
    return svg(W, H, "Models in Kopernikus",
               "Six model cards: Qwen3.5 9B, 4 bit, 6 GB, needs 16 GB of memory, in use and the default; "
               "Qwen4 35B-A3B, 3 bit, 25.2 GB, needs 48 GB of memory, new and downloading at 60 percent; "
               "Qwen3.5 35B-A3B, 20.4 GB, 36 GB of memory; Qwen3 Coder 30B-A3B, 17.2 GB, 32 GB of memory; "
               "Qwen3.5 4B and 2B for 8 GB of memory. Next to them a terminal runs kop pull qwen4 with a "
               "pixel progress bar and kop models lists the models. In the app the model menu has Get more "
               "models; in the terminal there are /model and kop pull.", style, "\n".join(p + text))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    files = {"kopernikus-icon.svg": make_icon(), "banner.svg": make_banner(),
             "workflow.svg": make_workflow(), "previews.svg": make_previews(), "models.svg": make_models()}
    for name, text in files.items():
        (OUT / name).write_text(text)
        print(OUT / name)


if __name__ == "__main__":
    main()
