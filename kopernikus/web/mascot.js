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

  H.MASCOT = { PALETTE, SPRITE };
})();
