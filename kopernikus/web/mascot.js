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
    "sparkles": [[[0, 0, "w"]], [[0, 0, "w"], [1, 0, "s"], [-1, 0, "s"], [0, 1, "s"], [0, -1, "s"]], [[0, 0, "w"], [1, 0, "y"], [-1, 0, "y"], [0, 1, "y"], [0, -1, "y"], [2, 0, "s"], [-2, 0, "s"], [0, 2, "s"], [0, -2, "s"], [2, -2, "y"], [-2, 2, "y"], [2, 2, "y"], [-2, -2, "y"]]],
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
      "F": "#ffd166"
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
      "F": "#ffd166"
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
    "verbSeconds": 6
  };
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const calm = () => motion.matches;
  const light = () => !document.documentElement.classList.contains("dark");
  /** Off in Settings → Appearance: no animations, plain words, no dragon. */
  H.playful = () => !(H.S && H.S.config && H.S.config.playful === false);
  H.fun = { danceUntil: 0 };

  /** Today's occasion, if any: xmas (20 to 26 December), newyear (31 December and
   *  1 January) or birthday (Copernicus, born 19 February 1473). ?funday=xmas tries one. */
  H.funDay = function () {
    const forced = new URLSearchParams(location.search).get("funday") || H.store.get("funday");
    if (forced) return forced === "none" ? null : forced;
    const d = new Date(), m = d.getMonth() + 1, day = d.getDate();
    if (m === 12 && day >= 20 && day <= 26) return "xmas";
    if ((m === 12 && day === 31) || (m === 1 && day === 1)) return "newyear";
    if (m === 2 && day === 19) return "birthday";
    return null;
  };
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

  function paint(rows, hat) {
    const isLight = light();
    let out = "";
    rows.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const ch = row[x];
        if (ch === ".") { x++; continue; }
        let n = 1;
        while (row[x + n] === ch) n++;
        out += `<rect x="${x}" y="${y}" width="${n}" height="1" fill="${colorOf(ch, isLight, hat)}"/>`;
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
  function dragonSvg(frame, fire) {
    const key = frame + (fire ? "F" : "") + (light() ? "L" : "D");
    if (!dragonCache.has(key)) {
      const rows = ART.dragon[frame].map((r) => r + ".....");
      if (fire) for (const [x, y, c] of ART.fire) rows[y] = rows[y].slice(0, x) + c + rows[y].slice(x + 1);
      dragonCache.set(key, paint(rows, null));
    }
    return dragonCache.get(key);
  }

  let flying = false, rolled = new Set();
  H.dragon = {
    /** Fly once across the window, breathing a little fire on the way. */
    fly(opts = {}) {
      if (flying || calm() || !H.playful()) return false;
      flying = true;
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
      const draw = () => { g.innerHTML = dragonSvg(flaps[i % 4], fire); };
      draw();
      const flap = setInterval(() => { i++; draw(); }, 115);
      const dur = opts.duration || 6200, dist = innerWidth + w + 40;
      const frames = Array.from({ length: 9 }, (_, k) => ({ transform: `translate(${Math.round(-w - 20 + (dist * k) / 8)}px, ${Math.round(Math.sin(k * 1.1) * 14)}px)` }));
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
      } else {
        particle(s.el, "w-shoot", { left: (35 + Math.random() * 60).toFixed(1) + "%", top: (2 + Math.random() * 30).toFixed(1) + "%" });
        s.next = now + 9000 + Math.random() * 16000;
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
    return el;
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
