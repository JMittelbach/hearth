/* Kopernikus web UI: the pixel astronomer and the little orbit animations.
   Everything is drawn from the sprite below as crisp SVG rectangles, so it stays
   sharp at any size. kopernikus/mascot.py has the same sprite for the terminal and the
   README art; tests/test_tui.py checks that the two stay equal. */
(function () {
  "use strict";
  const H = (window.Kopernikus = window.Kopernikus || {});

  const PALETTE = {
    o: "#241a45", h: "#7c4dff", H: "#a78bfa", s: "#ffd166", k: "#f6c9a4", c: "#ee9f8f",
    e: "#241a45", r: "#5b34d6", R: "#8b5cf6", t: "#e8b86a", T: "#b07a3c", g: "#cfe8ff", b: "#3a2a6e",
  };
  const SPRITE = [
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
  ];

  function rects(sprite, dx = 0, dy = 0, cls = (ch) => "") {
    let out = "";
    sprite.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const ch = row[x];
        if (ch === ".") { x++; continue; }
        let n = 1;
        while (row[x + n] === ch) n++;        // one rect per run of the same color
        const c = cls(ch, x, y);
        out += `<rect x="${x + dx}" y="${y + dy}" width="${n}" height="1" fill="${PALETTE[ch]}"${c ? ` class="${c}"` : ""}/>`;
        x += n;
      }
    });
    return out;
  }

  /** The astronomer. mood: "idle" (welcome, gently bobbing), "sleep" (offline), "plain". */
  H.mascot = function mascot(size = 64, mood = "idle") {
    const stars = mood === "sleep" ? "" :
      '<rect class="m-star s1" x="20" y="1" width="1" height="1"/><rect class="m-star s2" x="23" y="6" width="1" height="1"/>' +
      '<rect class="m-star s3" x="18" y="9" width="1" height="1"/><rect class="m-star s1" x="1" y="11" width="1" height="1"/>';
    const zzz = mood === "sleep" ?
      '<g class="m-zzz"><rect x="17" y="3" width="3" height="1"/><rect x="19" y="4" width="1" height="1"/><rect x="18" y="5" width="1" height="1"/><rect x="17" y="6" width="3" height="1"/></g>' : "";
    const body = rects(SPRITE, 3, 2, (ch) => (ch === "g" ? "m-glint" : ""));
    const svg = `<svg class="mascot ${mood}" width="${size * 1.5}" height="${size * 1.125}" viewBox="0 0 24 18" shape-rendering="crispEdges" aria-hidden="true">` +
      `${stars}${zzz}<g class="m-body">${body}</g></svg>`;
    return new H.Raw(svg);
  };

  /** A small planet with a moon hopping around it: the "working" spinner. */
  H.orbit = function orbit(cls = "") {
    const moon = [[5, 0], [8, 1], [10, 4], [9, 8], [5, 10], [1, 9], [0, 5], [1, 1]]
      .map(([x, y], i) => `<rect class="o-moon" style="animation-delay:${(i * 0.1).toFixed(1)}s" x="${x}" y="${y}" width="2" height="2"/>`).join("");
    const planet = '<rect class="o-p" x="4" y="3" width="4" height="1"/><rect class="o-p" x="3" y="4" width="6" height="4"/>' +
      '<rect class="o-p" x="4" y="8" width="4" height="1"/><rect class="o-hl" x="4" y="4" width="2" height="1"/>' +
      '<rect class="o-sh" x="7" y="6" width="2" height="2"/>';
    return new H.Raw(`<svg class="orbit ${cls}" viewBox="0 0 12 12" shape-rendering="crispEdges" aria-hidden="true">${planet}${moon}</svg>`);
  };


  // ---------------------------------------------------------------- the working wizard
  // While Kopernikus works he waves his telescope like a wand, sparkles fly from its tip,
  // and now and then he dances. The pictures come from kopernikus/mascot.py (art());
  // tests/test_tui.py keeps this block equal to it.
  const ART = {
    "canvas": [24, 18],
    "bodyAt": [3, 2],
    "body": [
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
      "...bbo.obb......"
    ],
    "hand": [9, 12],
    "wand": {
      "rest": [[8, 13, "T"], [8, 12, "t"], [9, 11, "t"], [10, 11, "T"], [10, 10, "t"], [11, 10, "T"], [11, 9, "s"], [12, 9, "s"], [12, 8, "t"], [13, 8, "T"], [13, 7, "t"], [14, 7, "T"], [14, 6, "g"], [15, 6, "g"]],
      "up": [[8, 13, "T"], [8, 12, "t"], [9, 11, "t"], [10, 11, "T"], [9, 10, "t"], [10, 10, "T"], [10, 9, "s"], [11, 9, "s"], [10, 8, "t"], [11, 8, "T"], [11, 7, "t"], [12, 7, "T"], [12, 6, "t"], [13, 6, "T"], [12, 5, "t"], [13, 5, "T"], [13, 4, "g"], [14, 4, "g"]],
      "forward": [[8, 13, "T"], [8, 12, "t"], [10, 11, "t"], [10, 12, "T"], [11, 11, "t"], [11, 12, "T"], [12, 10, "s"], [12, 11, "s"], [13, 10, "t"], [13, 11, "T"], [14, 9, "t"], [14, 10, "T"], [15, 9, "t"], [15, 10, "T"], [16, 9, "g"], [16, 10, "g"]]
    },
    "tip": {
      "rest": [16, 5],
      "up": [14, 2],
      "forward": [18, 8]
    },
    "sparkles": [
      [[0, 0, "w"]],
      [[0, 0, "w"], [1, 0, "s"], [-1, 0, "s"], [0, 1, "s"], [0, -1, "s"]],
      [[0, 0, "w"], [1, 0, "y"], [-1, 0, "y"], [0, 1, "y"], [0, -1, "y"], [2, 0, "s"], [-2, 0, "s"], [0, 2, "s"], [0, -2, "s"], [2, -2, "y"], [-2, 2, "y"], [2, 2, "y"], [-2, -2, "y"]]
    ],
    "dragon": {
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
        "......................"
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
        "......................"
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
        "..........ooo........."
      ]
    },
    "fire": [[22, 7, "f"], [23, 6, "f"], [23, 7, "F"], [24, 7, "f"], [22, 8, "F"], [23, 8, "w"], [24, 8, "F"], [25, 8, "f"], [26, 8, "f"], [23, 9, "F"], [24, 9, "f"], [25, 7, "f"], [25, 9, "f"]],
    "palette": {
      "w": "#ffffff",
      "y": "#fff1a8",
      "G": "#3ddc97",
      "D": "#1f9e6e",
      "L": "#d4f8e4",
      "W": "#178a5c",
      "V": "#5ff0b0",
      "n": "#fff4d6",
      "f": "#ff8a3d",
      "F": "#ffd166",
      "u": "#a9b1d6",
      "U": "#6c74a3",
      "q": "#5cc8ff",
      "Q": "#d4f2ff",
      "p": "#ff6fb1",
      "X": "#6b5a8e",
      "j": "#ff5c8a",
      "J": "#ffc2d4"
    },
    "paletteLight": {
      "w": "#f5b400",
      "y": "#ffc93c",
      "G": "#3ddc97",
      "D": "#1f9e6e",
      "L": "#a8ebc6",
      "W": "#178a5c",
      "V": "#5ff0b0",
      "n": "#e9d9a8",
      "f": "#ff8a3d",
      "F": "#ffd166",
      "u": "#a9b1d6",
      "U": "#6c74a3",
      "q": "#5cc8ff",
      "Q": "#9fdcff",
      "p": "#ff6fb1",
      "X": "#4a3b6b",
      "j": "#ff5c8a",
      "J": "#ff9fbb"
    },
    "hats": {
      "xmas": {
        "h": "#d63b3b",
        "H": "#ff7a7a",
        "s": "#d63b3b",
        "tip": "#ffffff",
        "brim": "#f4f1ff"
      },
      "birthday": {
        "h": "#ff6fb1",
        "H": "#ffc2df",
        "s": "#ffd166",
        "tip": "#ffd166",
        "brim": null
      },
      "halloween": {
        "h": "#ff8c1a",
        "H": "#ffb35c",
        "s": "#3a2410",
        "tip": "#3ddc97",
        "brim": "#2b1a3a"
      }
    },
    "verbs": {
      "think": [
        "Stargazing",
        "Pondering the heavens",
        "Consulting the stars",
        "Measuring parallax",
        "Counting moons",
        "Retiring epicycles",
        "Doing orbital math",
        "Reading the constellations",
        "Calibrating the astrolabe",
        "Plotting a course",
        "Squinting at the sky",
        "Mulling it over",
        "Following a comet",
        "Weighing the planets"
      ],
      "write": [
        "Inking the star chart",
        "Scribbling",
        "Penning the answer",
        "Writing it up",
        "Drawing the orbits",
        "Putting it on parchment",
        "Writing in the logbook"
      ],
      "work": [
        "Conjuring",
        "Waving the wand",
        "Brewing stardust",
        "Charting orbits",
        "Juggling moons",
        "Aligning the planets",
        "Polishing the lens",
        "Tinkering",
        "Sprinkling stardust",
        "Heliocentrizing",
        "Untangling orbits",
        "Turning the telescope",
        "Casting a spell"
      ],
      "dance": [
        "Dancing the orbit waltz",
        "Doing the moonwalk",
        "Spinning like Saturn",
        "Twirling",
        "Doing the comet shuffle"
      ],
      "night": [
        "Burning the midnight oil",
        "Counting stars by night",
        "Working the night shift",
        "Watching the night sky"
      ]
    },
    "verbSeconds": 6,
    "goldDragon": {
      "G": "#ffd166",
      "D": "#c98f12",
      "L": "#fff3c4",
      "W": "#a8740a",
      "V": "#ffe9a3"
    },
    "ufo": [
      [
        "......oooo......",
        ".....oQqqqo.....",
        "....oQqqqqqo....",
        "..oooooooooooo..",
        ".ouuuuuuuuuuuuo.",
        "ouupuuyuupuuyuuo",
        ".oUUUUUUUUUUUUo.",
        "..oooooooooooo.."
      ],
      [
        "......oooo......",
        ".....oQqqqo.....",
        "....oQqqqqqo....",
        "..oooooooooooo..",
        ".ouuuuuuuuuuuuo.",
        "ouuyuupuuyuupuuo",
        ".oUUUUUUUUUUUUo.",
        "..oooooooooooo.."
      ]
    ],
    "bat": [
      [
        "o.........o",
        "oXo.....oXo",
        "oXXo.o.oXXo",
        ".oXXoXoXXo.",
        "..oXXyXXo..",
        "...ooooo..."
      ],
      [
        "...........",
        "....o.o....",
        "...oXoXo...",
        ".ooXXyXXoo.",
        "oXXXoooXXXo",
        "oo.......oo"
      ]
    ],
    "heart": [
      ".oo.oo.",
      "ojJojjo",
      "ojjjjjo",
      ".ojjjo.",
      "..ojo..",
      "...o..."
    ],
    "funLines": {
      "birthday": "Happy birthday, Nicolaus Copernicus! Born on 19 February 1473.",
      "newyear": "Happy New Year! The Earth has gone around the Sun once more.",
      "piday": "Happy π Day! 3.14159 26535 89793 23846…",
      "halloween": "Happy Halloween! Even the dragon dressed up.",
      "perseids": "The Perseids are falling tonight. Make a wish.",
      "eclipse": "A solar eclipse today! Copernicus would have loved this."
    },
    "eclipses": [
      "2026-08-12",
      "2027-08-02",
      "2028-07-22",
      "2030-11-25",
      "2031-11-14",
      "2033-03-30"
    ]
  };
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const calm = () => motion.matches;
  const light = () => !document.documentElement.classList.contains("dark");
  /** Off in Settings → Appearance: no animations, plain words, no dragon. */
  H.playful = () => !(H.S && H.S.config && H.S.config.playful === false);
  H.fun = { danceUntil: 0 };

  /** Today's occasion, as fun_day() in mascot.py: eclipse (a total solar eclipse), xmas
   *  (20 to 26 December), newyear (31 December, 1 January), birthday (Copernicus, born
   *  19 February 1473), piday (14 March), halloween (31 October), perseids (11 to 13
   *  August). ?funday=halloween tries one. */
  H.funDay = function () {
    const forced = new URLSearchParams(location.search).get("funday") || H.store.get("funday");
    if (forced) return forced === "none" ? null : forced;
    const d = new Date(), m = d.getMonth() + 1, day = d.getDate();
    const iso = `${d.getFullYear()}-${String(m).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
    if (ART.eclipses.includes(iso)) return "eclipse";
    if (m === 12 && day >= 20 && day <= 26) return "xmas";
    if ((m === 12 && day === 31) || (m === 1 && day === 1)) return "newyear";
    if (m === 2 && day === 19) return "birthday";
    if (m === 3 && day === 14) return "piday";
    if (m === 10 && day === 31) return "halloween";
    if (m === 8 && day >= 11 && day <= 13) return "perseids";
    return null;
  };
  /** The welcome screen's line for today, if any. */
  H.funLine = () => (H.playful() ? ART.funLines[H.funDay()] || null : null);
  const funHat = () => { const d = H.funDay(); return H.playful() && ART.hats[d] ? d : null; };

  // One frame as rows of palette letters, as wizard_frame() in mascot.py. A hat for the
  // day recolors only the hat: 1-3 hat, 4 its tip, 5 the brim.
  function wizardRows(o, hat) {
    const [w, hh] = ART.canvas, ox = ART.bodyAt[0], oy = ART.bodyAt[1] + (o.dy || 0);
    const grid = Array.from({ length: hh }, () => Array(w).fill("."));
    const body = ART.body.map((r) => r.split(""));
    if (o.blink) body[8] = "...okkkkko......".split("");
    if (hat) {
      for (let y = 0; y < 6; y++) body[y] = body[y].map((c) => (c === "h" ? "1" : c === "H" ? "2" : c === "s" ? "3" : c));
      body[1][5] = "4";
      if (ART.hats[hat].brim) body[6] = body[6].map((c, x) => (c === "o" && x >= 1 && x <= 11 ? "5" : c));
    }
    if (o.lean) for (let y = 0; y < 3; y++) body[y] = o.lean > 0 ? [".", ...body[y].slice(0, -1)] : [...body[y].slice(1), "."];
    body.forEach((row, y) => row.forEach((ch, x) => { if (ch !== "." && y + oy >= 0 && y + oy < hh) grid[y + oy][x + ox] = ch; }));
    const cells = new Map();
    for (const [x, y, c] of ART.wand[o.pose || "rest"]) cells.set(`${x + ox},${y + oy}`, [x + ox, y + oy, c]);
    for (const [x, y, c] of cells.values()) grid[y][x] = c;
    for (const [x, y] of cells.values()) {
      for (const [nx, ny] of [[x + 1, y], [x - 1, y], [x, y + 1], [x, y - 1]]) {
        if (nx >= 0 && nx < w && ny >= 0 && ny < hh && grid[ny][nx] === "." && !cells.has(`${nx},${ny}`)) grid[ny][nx] = "o";
      }
    }
    grid[ART.hand[1] + oy][ART.hand[0] + ox] = "k";
    if (o.sparkle) {
      const [tx, ty] = ART.tip[o.pose || "rest"];
      for (const [sx, sy, c] of ART.sparkles[o.sparkle - 1]) {
        const x = tx + ox + sx, y = ty + oy + sy;
        if (x >= 0 && x < w && y >= 0 && y < hh) grid[y][x] = c;
      }
    }
    const rows = grid.map((r) => r.join(""));
    return o.flip ? rows.map((r) => [...r].reverse().join("")) : rows;
  }

  const HAT_KEYS = { 1: "h", 2: "H", 3: "s", 4: "tip", 5: "brim" };
  function colorOf(ch, isLight, hat) {
    if (hat && HAT_KEYS[ch]) {
      const k = HAT_KEYS[ch];
      return isLight && (k === "brim" || k === "tip") && ART.hats[hat][k] === "#ffffff" ? "#e4def5" :
        isLight && k === "brim" ? "#ddd6f0" : ART.hats[hat][k];
    }
    if (isLight && ch === "g") return "#8fc3f0";
    return (isLight ? ART.paletteLight : ART.palette)[ch] || PALETTE[ch] || "#ff00ff";
  }

  function paint(rows, hat, swap) {
    const isLight = light();
    let out = "";
    rows.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const ch = row[x];
        if (ch === ".") { x++; continue; }
        let n = 1;
        while (row[x + n] === ch) n++;
        out += `<rect x="${x}" y="${y}" width="${n}" height="1" fill="${(swap && swap[ch]) || colorOf(ch, isLight, hat)}"/>`;
        x += n;
      }
    });
    return out;
  }

  // What he does, one frame every TICK ms.
  const TICK = 140;
  const F = (pose, sparkle = 0, o = {}) => Object.assign({ pose, sparkle }, o);
  const times = (n, f) => Array.from({ length: n }, () => f);
  const SEQ = {
    work: [F("rest"), F("rest"), F("rest", 0, { dy: -1 }), F("rest"), F("up"), F("up", 1), F("up", 2), F("up", 3), F("up", 2),
      F("rest"), F("rest"), F("forward"), F("forward", 1), F("forward", 2), F("forward", 3), F("forward", 1), F("rest"),
      F("rest", 0, { blink: true }), F("rest")],
    idle: [...times(8, F("rest")), ...times(8, F("rest", 0, { dy: -1 })), ...times(9, F("rest")), F("rest", 0, { blink: true }),
      ...times(8, F("rest", 0, { dy: -1 }))],
    dance: [F("up", 0, { dy: -1, lean: 1 }), F("up"), F("up", 2, { flip: true, dy: -1, lean: -1 }), F("up", 0, { flip: true }),
      F("forward", 0, { dy: -1, lean: 1 }), F("forward", 2), F("forward", 0, { flip: true, dy: -1, lean: -1 }), F("forward", 2, { flip: true }),
      F("up", 3, { dy: -2 }), F("up", 2, { dy: -1 }), F("rest"), F("rest")],
    wave: [F("up"), F("up", 1), F("up", 2), F("up", 3), F("rest"), F("forward", 1), F("forward", 2), F("forward", 3), F("forward", 2), F("rest")],
    hop: [F("rest", 0, { dy: -1 }), F("rest", 0, { dy: -2, lean: 1 }), F("rest", 0, { dy: -2, lean: -1 }), F("rest", 0, { dy: -1 }), F("rest"), F("rest", 2)],
  };

  const cache = new Map();
  const wizards = new Set();
  let timer = 0;
  function tickAll() {
    if (document.hidden) return;
    for (const z of wizards) {
      if (!z.el.isConnected) { if (++z.away > 30) wizards.delete(z); continue; }
      z.away = 0;
      z.step();
    }
    if (!wizards.size) { clearInterval(timer); timer = 0; }
  }
  function run() { if (!timer && !calm()) timer = setInterval(tickAll, TICK); }

  class Wizard {
    constructor(el, mode, hat) {
      Object.assign(this, { el, g: el.querySelector(".wz-body"), mode, hat, i: 0, loops: 0, extra: null, away: 0, key: "" });
      this.draw(SEQ[mode][0]);
      if (H.playful() && !calm()) { wizards.add(this); run(); }
    }
    play(name, n = 1) {
      if (calm() || !H.playful()) return;
      this.extra = { seq: SEQ[name], i: 0, left: n };
      if (name === "dance") H.fun.danceUntil = Date.now() + SEQ.dance.length * TICK * n;
      wizards.add(this);
      run();
    }
    step() {
      let f;
      if (this.extra) {
        const e = this.extra;
        f = e.seq[e.i++];
        if (e.i >= e.seq.length) { e.i = 0; if (--e.left <= 0) this.extra = null; }
      } else {
        const seq = SEQ[this.mode];
        f = seq[this.i % seq.length];
        this.i++;
        if (this.i % seq.length === 0 && this.mode === "work" && ++this.loops > 2 && Math.random() < 0.2) this.play("dance", 2);
      }
      this.draw(f);
    }
    draw(f) {
      const key = JSON.stringify(f) + (this.hat || "") + (light() ? "L" : "D");
      if (key === this.key) return;
      this.key = key;
      let svg = cache.get(key);
      if (!svg) { svg = paint(wizardRows(f, this.hat), this.hat); cache.set(key, svg); }
      this.g.innerHTML = svg;
    }
  }

  const STARS = '<rect class="m-star s1" x="21" y="1" width="1" height="1"/><rect class="m-star s2" x="23" y="11" width="1" height="1"/>' +
    '<rect class="m-star s3" x="1" y="4" width="1" height="1"/><rect class="m-star s1" x="1" y="12" width="1" height="1"/>';

  /** Kopernikus who moves: mode "work" (waving his wand, now and then dancing) or "idle"
   *  (breathing and blinking). Returns { el, play(name) }; scale is CSS pixels per pixel. */
  H.wizard = function (opts = {}) {
    const [w, hh] = ART.canvas, scale = opts.scale || 1.5;
    const el = document.createElement("span");
    el.className = "wizard" + (opts.cls ? " " + opts.cls : "");
    el.setAttribute("aria-hidden", "true");
    el.innerHTML = `<svg class="mascot wz" width="${w * scale}" height="${hh * scale}" viewBox="0 0 ${w} ${hh}" shape-rendering="crispEdges">` +
      `${opts.stars ? STARS : ""}<g class="wz-body"></g></svg>`;
    return new Wizard(el, opts.mode || "work", opts.hat === undefined ? funHat() : opts.hat);
  };

  // Poking him on the welcome screen: a wave, a hop or a dance; five pokes in a row call the dragon.
  let pokes = [];
  H.fun.poke = function (wiz) {
    const now = Date.now();
    pokes = pokes.filter((t) => now - t < 3000);
    pokes.push(now);
    if (pokes.length >= 5) { pokes = []; wiz.play("wave"); H.dragon.fly(); return; }
    wiz.play(["wave", "hop", "dance"][Math.floor(Math.random() * 3)]);
  };

  /** The playful word for this moment of a turn, as fun_verb() in mascot.py. */
  H.funVerb = function (kind, seed) {
    const now = Date.now() / 1000;
    if (H.fun.danceUntil > Date.now()) kind = "dance";
    let words = ART.verbs[kind] || ART.verbs.work;
    const slot = Math.floor(Math.max(0, now - seed) / ART.verbSeconds);
    if (kind !== "dance" && new Date().getHours() < 5 && slot % 3 === 2) words = ART.verbs.night;
    return words[(Math.floor(seed) + slot) % words.length];
  };

  // ---------------------------------------------------------------- the dragon
  const dragonCache = new Map();
  function dragonSvg(frame, fire, gold) {
    const key = frame + (fire ? "F" : "") + (gold ? "G" : "") + (light() ? "L" : "D");
    if (!dragonCache.has(key)) {
      const rows = ART.dragon[frame].map((r) => r + ".....");
      if (fire) for (const [x, y, c] of ART.fire) rows[y] = rows[y].slice(0, x) + c + rows[y].slice(x + 1);
      dragonCache.set(key, paint(rows, null, gold ? ART.goldDragon : null));
    }
    return dragonCache.get(key);
  }

  let flying = false, rolled = new Set();
  H.dragon = {
    /** Fly once across the window, breathing a little fire on the way. Now and then
     *  from the other side, and very rarely golden. */
    fly(opts = {}) {
      if (flying || calm() || !H.playful()) return false;
      flying = true;
      const gold = opts.gold != null ? opts.gold : Math.random() < 1 / 15;
      const back = opts.back != null ? opts.back : Math.random() < 0.3;
      const scale = opts.scale || 3, w = 27 * scale, hgt = 15 * scale;
      const el = document.createElement("div");
      el.className = "dragon-fly";
      el.setAttribute("aria-hidden", "true");
      el.innerHTML = `<svg width="${w}" height="${hgt}" viewBox="0 0 27 15" shape-rendering="crispEdges"><g></g></svg>`;
      const g = el.querySelector("g");
      el.style.top = Math.round(opts.top != null ? opts.top : 56 + Math.random() * Math.max(60, innerHeight * 0.32)) + "px";
      document.body.append(el);
      const flaps = ["up", "mid", "down", "mid"];
      let i = 0, fire = false;
      if (back) el.querySelector("svg").style.transform = "scaleX(-1)";
      const draw = () => { g.innerHTML = dragonSvg(flaps[i % 4], fire, gold); };
      draw();
      const flap = setInterval(() => { i++; draw(); }, 115);
      const dur = opts.duration || 6200, dist = innerWidth + w + 40;
      const frames = Array.from({ length: 9 }, (_, k) => {
        const x = back ? innerWidth + 20 - (dist * k) / 8 : -w - 20 + (dist * k) / 8;
        return { transform: `translate(${Math.round(x)}px, ${Math.round(Math.sin(k * 1.1) * 14)}px)` };
      });
      if (gold && H.toast) setTimeout(() => H.toast("A golden dragon! Hardly anyone sees one of those."), 900);
      const anim = el.animate(frames, { duration: dur, easing: "linear" });
      const t1 = setTimeout(() => { fire = true; draw(); }, dur * 0.46);
      const t2 = setTimeout(() => { fire = false; draw(); }, dur * 0.46 + 700);
      anim.onfinish = anim.oncancel = () => { clearInterval(flap); clearTimeout(t1); clearTimeout(t2); el.remove(); flying = false; };
      return true;
    },
    /** Now and then during a long turn: one roll per turn after 40 s, at most every 8 minutes. */
    maybe(seconds, key) {
      if (seconds < 40 || rolled.has(key)) return;
      rolled.add(key);
      const last = H.store.get("dragon-at") || 0;
      if (Date.now() - last < 8 * 60 * 1000 || Math.random() >= 0.3) return;
      if (this.fly()) H.store.set("dragon-at", Date.now());
    },
  };

  // ---------------------------------------------------------------- the welcome sky
  // Shooting stars now and then; snow at Christmas, fireworks at New Year, confetti on
  // Copernicus's birthday. Only while the welcome screen is on the page.
  const skies = new Set();
  let skyTimer = 0;
  const pick = (a) => a[Math.floor(Math.random() * a.length)];
  const CONFETTI = ["#ff6fb1", "#ffd166", "#8b5cf6", "#3ddc97", "#5cc8ff"];
  function particle(el, cls, style) {
    const p = document.createElement("i");
    p.className = cls;
    Object.assign(p.style, style);
    p.addEventListener("animationend", () => p.remove());
    el.append(p);
    return p;
  }
  function falling(el, n, colors) {
    for (let k = 0; k < n; k++) {
      const p = document.createElement("i");
      p.className = "w-flake";
      const size = 2 + Math.floor(Math.random() * 2);
      Object.assign(p.style, { left: (Math.random() * 100).toFixed(1) + "%", width: size + "px", height: size + "px",
        animationDuration: (7 + Math.random() * 7).toFixed(1) + "s", animationDelay: (-Math.random() * 14).toFixed(1) + "s",
        background: colors ? pick(colors) : "", "--drift": (Math.random() * 40 - 20).toFixed(0) + "px" });
      el.append(p);
    }
  }
  function skyStep() {
    const now = Date.now();
    for (const s of skies) {
      if (!s.el.isConnected) { skies.delete(s); continue; }
      if (document.hidden || now < s.next) continue;
      if (s.day === "newyear") {
        const x = 12 + Math.random() * 76, y = 8 + Math.random() * 34, c = pick(CONFETTI);
        for (let k = 0; k < 12; k++) {
          const a = (k / 12) * Math.PI * 2, r = 26 + Math.random() * 16;
          particle(s.el, "w-spark", { left: x + "%", top: y + "%", background: c, "--dx": Math.round(Math.cos(a) * r) + "px", "--dy": Math.round(Math.sin(a) * r) + "px" });
        }
        s.next = now + 900 + Math.random() * 1500;
      } else if (s.day === "halloween") {
        bat(s.el);
        s.next = now + 2500 + Math.random() * 4000;
      } else {
        particle(s.el, "w-shoot", { left: (35 + Math.random() * 60).toFixed(1) + "%", top: (2 + Math.random() * 30).toFixed(1) + "%" });
        s.next = now + (s.day === "perseids" ? 700 + Math.random() * 1600 : 9000 + Math.random() * 16000);
        // rarely a visitor instead (at most every 30 minutes)
        if (s.day !== "perseids" && Math.random() < 0.02 && now - (H.store.get("ufo-at") || 0) > 1800000) {
          H.store.set("ufo-at", now);
          H.ufo();
        }
      }
    }
    if (!skies.size) { clearInterval(skyTimer); skyTimer = 0; }
  }
  H.sky = function () {
    const el = document.createElement("div");
    el.className = "w-sky";
    el.setAttribute("aria-hidden", "true");
    if (!H.playful() || calm()) return el;
    const day = H.funDay();
    if (day === "xmas") falling(el, 34, null);
    if (day === "birthday") falling(el, 30, CONFETTI);
    skies.add({ el, day, next: Date.now() + (day === "newyear" ? 600 : 2500 + Math.random() * 5000) });
    if (!skyTimer) skyTimer = setInterval(skyStep, 300);
    if (day === "eclipse" && !eclipsed) { eclipsed = true; setTimeout(() => H.eclipse(), 1800); }
    return el;
  };
  let eclipsed = false;

  // ---------------------------------------------------------------- small pixel sprites
  const spriteCache = new Map();
  function spriteSvg(name, rows, scale, cls = "") {
    const key = name + (light() ? "L" : "D");
    if (!spriteCache.has(key)) spriteCache.set(key, paint(rows, null));
    const w = rows[0].length, hh = rows.length;
    return `<svg class="${cls}" width="${w * scale}" height="${hh * scale}" viewBox="0 0 ${w} ${hh}" shape-rendering="crispEdges">${spriteCache.get(key)}</svg>`;
  }

  // A bat across the welcome sky (Halloween), flapping.
  function bat(el) {
    const b = document.createElement("i");
    b.className = "w-bat";
    const y = (6 + Math.random() * 30).toFixed(1), rtl = Math.random() < 0.5;
    b.style.top = y + "%";
    b.innerHTML = spriteSvg("bat0", ART.bat[0], 2) ;
    let f = 0;
    const flap = setInterval(() => { f ^= 1; b.innerHTML = spriteSvg("bat" + f, ART.bat[f], 2); }, 160);
    el.append(b);
    const a = b.animate([{ transform: `translate(${rtl ? "110%" : "-10%"}, 0)`, left: rtl ? "100%" : "0%" },
      { transform: "translate(0, -12px)", left: "50%" }, { transform: `translate(${rtl ? "-10%" : "110%"}, 4px)`, left: rtl ? "0%" : "100%" }],
      { duration: 4200 + Math.random() * 2000, easing: "ease-in-out" });
    a.onfinish = a.oncancel = () => { clearInterval(flap); b.remove(); };
  }

  // ---------------------------------------------------------------- a visitor
  // A UFO drifts over the window. Click it: it beams the astronomer up for a moment
  // (on the welcome screen) and brings him back unharmed.
  let ufoOut = false;
  H.ufo = function () {
    if (ufoOut || calm() || !H.playful()) return false;
    ufoOut = true;
    const scale = 3, w = 16 * scale;
    const el = document.createElement("button");
    el.type = "button";
    el.className = "ufo-fly";
    el.title = "?";
    el.setAttribute("aria-label", "A visitor");
    let f = 0;
    const draw = () => { el.innerHTML = spriteSvg("ufo" + f, ART.ufo[f], scale); };
    draw();
    const blink = setInterval(() => { f ^= 1; draw(); }, 320);
    el.style.top = Math.round(48 + Math.random() * Math.max(40, innerHeight * 0.2)) + "px";
    document.body.append(el);
    const dist = innerWidth + w + 40;
    const anim = el.animate(Array.from({ length: 7 }, (_, k) => ({
      transform: `translate(${Math.round(-w - 20 + (dist * k) / 6)}px, ${Math.round(Math.sin(k * 1.7) * 10)}px)` })),
    { duration: 9000, easing: "linear" });
    const done = () => { clearInterval(blink); el.remove(); ufoOut = false; };
    anim.onfinish = anim.oncancel = done;
    el.addEventListener("click", () => { anim.pause(); abduct(el, anim); }, { once: true });
    return true;
  };
  function abduct(ufo, anim) {
    const wiz = document.querySelector("#welcome .wizard svg");
    const beam = document.createElement("i");
    beam.className = "ufo-beam";
    const u = ufo.getBoundingClientRect();
    Object.assign(beam.style, { left: u.left + u.width / 2 - 30 + "px", top: u.bottom - 4 + "px", height: "0px" });
    document.body.append(beam);
    if (H.toast) H.toast(wiz ? "Kopernikus was taken aboard for a closer look at the stars…" : "We come in peace. Carry on coding.");
    if (!wiz) { setTimeout(() => { beam.remove(); anim.play(); }, 900); beam.style.height = "60px"; return; }
    const r = wiz.getBoundingClientRect();
    // the visitor moves over him, beams him up, and puts him back
    const dx = r.left + r.width / 2 - (u.left + u.width / 2), dy = Math.max(0, r.top - 70 - u.top);
    ufo.animate([{ transform: getComputedStyle(ufo).transform }, { transform: `translate(${u.left + dx}px, ${dy}px)` }],
      { duration: 900, fill: "forwards", easing: "ease-in-out" }).onfinish = () => {
      const nu = ufo.getBoundingClientRect();
      Object.assign(beam.style, { left: nu.left + nu.width / 2 - 30 + "px", top: nu.bottom - 4 + "px", height: Math.max(20, r.bottom - nu.bottom) + "px" });
      const lift = Math.max(20, r.top - nu.bottom + 8);
      wiz.animate([{ transform: "none", opacity: 1 }, { transform: `translateY(-${lift}px) scale(.6)`, opacity: 0.2 },
        { transform: `translateY(-${lift}px) scale(.6)`, opacity: 0 }, { transform: "none", opacity: 1 }],
      { duration: 3600, easing: "ease-in-out" }).onfinish = () => {
        beam.remove();
        if (H.toast) H.toast("…and brought back unharmed. He says the view was heliocentric.");
        ufo.animate([{ transform: `translate(${nu.left}px, ${dy}px)` }, { transform: `translate(${innerWidth + 60}px, ${dy - 60}px)` }],
          { duration: 1400, easing: "ease-in", fill: "forwards" }).onfinish = () => anim.cancel();
      };
    };
  }

  // ---------------------------------------------------------------- an eclipse
  // The Moon slides over the Sun; at totality the page dims and the corona shows.
  // A pixel disc of radius r around (c, c); c defaults to r.
  function disc(r, color, c = r) {
    let out = "";
    for (let y = -r; y <= r; y++) {
      const half = Math.floor(Math.sqrt(r * r - y * y) + 0.3);
      out += `<rect x="${c - half}" y="${y + c}" width="${half * 2 + 1}" height="1" fill="${color}"/>`;
    }
    return out;
  }
  let eclipsing = false;
  H.eclipse = function () {
    if (eclipsing || calm() || !H.playful()) return false;
    eclipsing = true;
    const R = 9, scale = 4, size = (R * 2 + 1) * scale;
    const el = document.createElement("div");
    el.className = "eclipse";
    el.setAttribute("aria-hidden", "true");
    const d = R * 2 + 1;
    el.innerHTML = `<div class="ec-dim"></div><div class="ec-sky">` +
      `<svg class="ec-corona" width="${size * 1.7}" height="${size * 1.7}" viewBox="-6 -6 ${d + 12} ${d + 12}" shape-rendering="crispEdges">${disc(R + 4, "rgba(255,241,168,.18)", R)}${disc(R + 2, "rgba(255,241,168,.35)", R)}</svg>` +
      `<svg class="ec-sun" width="${size}" height="${size}" viewBox="0 0 ${d} ${d}" shape-rendering="crispEdges">${disc(R, "#ffd166")}${disc(R - 3, "#ffe9a3", R)}</svg>` +
      `<svg class="ec-moon" width="${size}" height="${size}" viewBox="0 0 ${d} ${d}" shape-rendering="crispEdges">${disc(R, "#1b1530")}</svg></div>`;
    document.body.append(el);
    const moon = el.querySelector(".ec-moon");
    const dur = 9000;
    moon.animate([{ transform: `translateX(${size * 1.3}px)` }, { transform: "translateX(0)", offset: 0.45 },
      { transform: "translateX(0)", offset: 0.6 }, { transform: `translateX(-${size * 1.3}px)` }], { duration: dur, easing: "ease-in-out" });
    el.querySelector(".ec-corona").animate([{ opacity: 0 }, { opacity: 0, offset: 0.4 }, { opacity: 1, offset: 0.47 },
      { opacity: 1, offset: 0.58 }, { opacity: 0, offset: 0.66 }, { opacity: 0 }], { duration: dur });
    el.querySelector(".ec-dim").animate([{ opacity: 0 }, { opacity: 0.55, offset: 0.47 }, { opacity: 0.55, offset: 0.58 }, { opacity: 0 }], { duration: dur });
    setTimeout(() => { el.remove(); eclipsing = false; }, dur + 100);
    if (H.toast) setTimeout(() => H.toast("Totality! The Sun's corona is out."), dur * 0.48);
    return true;
  };

  // ---------------------------------------------------------------- a meteor shower
  H.meteors = function (n = 26) {
    if (calm() || !H.playful()) return false;
    const layer = document.createElement("div");
    layer.className = "meteors";
    layer.setAttribute("aria-hidden", "true");
    document.body.append(layer);
    for (let k = 0; k < n; k++) {
      setTimeout(() => particle(layer, "w-shoot big", { left: (20 + Math.random() * 80).toFixed(1) + "%", top: (Math.random() * 45).toFixed(1) + "%" }),
        k * 160 + Math.random() * 300);
    }
    setTimeout(() => layer.remove(), n * 160 + 2000);
    return true;
  };

  // ---------------------------------------------------------------- thanks
  // Thank him and a few hearts float up from where you typed.
  H.hearts = function (from) {
    if (calm() || !H.playful() || !from) return;
    const r = from.getBoundingClientRect();
    for (let k = 0; k < 5; k++) {
      const p = document.createElement("i");
      p.className = "heart-up";
      p.innerHTML = spriteSvg("heart", ART.heart, 3);
      Object.assign(p.style, { left: r.left + r.width / 2 - 10 + (Math.random() * 60 - 30) + "px", top: r.top - 10 + "px",
        animationDelay: (k * 0.18).toFixed(2) + "s", "--drift": Math.round(Math.random() * 40 - 20) + "px" });
      p.addEventListener("animationend", () => p.remove());
      document.body.append(p);
    }
  };
  H.isThanks = (text) => /^\s*(thanks|thank you|thank u|thx|ty|danke|dankeschön|danke schön|vielen dank|merci|gracias|grazie|cheers)\b/i.test(text || "") && (text || "").length < 120;

  // ---------------------------------------------------------------- hidden commands
  // Typed in the chat box; not listed anywhere. Returns true when it was one.
  H.secret = function (text) {
    if (!H.playful()) return false;
    const cmd = (text || "").trim().toLowerCase();
    const fns = { "/dragon": () => H.dragon.fly({ top: 90 }) || true, "/party": () => { H.party(); return true; },
      "/ufo": () => H.ufo() || true, "/eclipse": () => H.eclipse() || true, "/meteors": () => H.meteors() || true };
    if (!fns[cmd]) return false;
    if (calm() && H.toast) H.toast("Your computer asks for reduced motion, so the sky stays still.");
    fns[cmd]();
    return true;
  };

  // ---------------------------------------------------------------- a party
  // ↑ ↑ ↓ ↓ ← → ← → B A (not while typing): everybody dances, confetti, and the dragon.
  const KONAMI = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"];
  let kpos = 0;
  document.addEventListener("keydown", (e) => {
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) { kpos = 0; return; }
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    kpos = k === KONAMI[kpos] ? kpos + 1 : k === KONAMI[0] ? 1 : 0;
    if (kpos === KONAMI.length) { kpos = 0; H.party(); }
  });
  H.party = function () {
    if (!H.playful()) return;
    for (const z of wizards) z.play("dance", 3);
    if (H.toast) H.toast("Party in the observatory!");
    if (calm()) return;
    const layer = document.createElement("div");
    layer.className = "party";
    layer.setAttribute("aria-hidden", "true");
    falling(layer, 60, CONFETTI);
    document.body.append(layer);
    setTimeout(() => layer.classList.add("done"), 5200);
    setTimeout(() => layer.remove(), 6200);
    H.dragon.fly({ top: 90 });
  };

  H.MASCOT = { PALETTE, SPRITE, ART };
})();
