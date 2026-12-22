/* Kopernikus web UI: file icons by type, in the spirit of VS Code's default (Seti) icons:
   small colored glyphs, no folder icons. H.fileIcon(name) returns an SVG. */
(function () {
  "use strict";
  const H = window.Kopernikus;

  const C = { blue: "#519aba", yellow: "#cbcb41", orange: "#e37933", green: "#8dc149", red: "#cc3e44",
    purple: "#a074c4", pink: "#f55385", grey: "#6d8086", cyan: "#4cc2d6" };

  const T = (label, size = 7.2) =>
    `<text x="8" y="${8 + size * 0.36}" text-anchor="middle" font-size="${size}" font-weight="800" ` +
    `font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif" fill="currentColor">${label}</text>`;

  // Glyphs on a 16 x 16 grid, drawn in currentColor.
  const G = {
    doc: '<path d="M4 1.5h5.2L12.5 4.8V14a.5.5 0 0 1-.5.5H4a.5.5 0 0 1-.5-.5V2a.5.5 0 0 1 .5-.5z" fill="none" stroke="currentColor" stroke-width="1.1"/><path d="M9 1.7V5h3.3" fill="none" stroke="currentColor" stroke-width="1.1"/>',
    lines: '<path d="M4 1.5h5.2L12.5 4.8V14a.5.5 0 0 1-.5.5H4a.5.5 0 0 1-.5-.5V2a.5.5 0 0 1 .5-.5z" fill="none" stroke="currentColor" stroke-width="1.1"/><path d="M5.6 7.5h4.8M5.6 9.7h4.8M5.6 11.9h3.2" stroke="currentColor" stroke-width="1.1"/>',
    page: '<path d="M3.5 2a.5.5 0 0 1 .5-.5h5.5l3 3V14a.5.5 0 0 1-.5.5H4a.5.5 0 0 1-.5-.5z" fill="currentColor"/><path d="M9.5 1.5v3h3" fill="none" stroke="#0004" stroke-width="1"/>',
    badge: (letter) => `<rect x="1.5" y="2.5" width="13" height="11" rx="2" fill="currentColor"/>` +
      `<text x="8" y="11.3" text-anchor="middle" font-size="9" font-weight="800" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif" fill="#fff">${letter}</text>`,
    python: '<path fill="#519aba" d="M7.9 1.2c-2.5 0-3.1 1.1-3.1 2.4v1.5h3.3v.6H3.6C2.3 5.7 1.4 6.6 1.4 8.4s.9 2.8 2.2 2.8h1v-1.6c0-1.2 1-2.2 2.2-2.2h3.3c1 0 1.8-.8 1.8-1.8V3.6c0-1.3-1.1-2.4-4-2.4zM6.2 2.4a.6.6 0 1 1 0 1.2.6.6 0 0 1 0-1.2z"/><path fill="#cbcb41" d="M8.1 14.8c2.5 0 3.1-1.1 3.1-2.4v-1.5H7.9v-.6h4.5c1.3 0 2.2-.9 2.2-2.7s-.9-2.8-2.2-2.8h-1v1.6c0 1.2-1 2.2-2.2 2.2H5.9c-1 0-1.8.8-1.8 1.8v2c0 1.3 1.1 2.4 4 2.4zm1.7-1.2a.6.6 0 1 1 0-1.2.6.6 0 0 1 0 1.2z"/>',
    braces: '<path d="M5.5 2.5c-1.6 0-2 .7-2 2v1.6c0 .9-.4 1.4-1.3 1.6v.6c.9.2 1.3.7 1.3 1.6v1.6c0 1.3.4 2 2 2M10.5 2.5c1.6 0 2 .7 2 2v1.6c0 .9.4 1.4 1.3 1.6v.6c-.9.2-1.3.7-1.3 1.6v1.6c0 1.3-.4 2-2 2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
    code: '<path d="M5.5 4 1.8 8l3.7 4M10.5 4l3.7 4-3.7 4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
    hash: '<path d="M6.3 2.5 5.2 13.5M10.8 2.5 9.7 13.5M2.8 6h11M2.3 10h11" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>',
    prompt: '<path d="m2.5 4.5 4 3.5-4 3.5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M8 12.2h5.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    markdown: '<rect x="1" y="3.5" width="14" height="9" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M3.5 10.5v-5l2 2.4 2-2.4v5M11.2 5.5v4.6M9.4 8.4l1.8 2 1.8-2" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round" stroke-linecap="round"/>',
    image: '<rect x="1.5" y="2.5" width="13" height="11" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="5.3" cy="6" r="1.3" fill="currentColor"/><path d="m2.5 12.5 3.8-4 2.4 2.4 2-2 2.8 3.6z" fill="currentColor"/>',
    table: '<rect x="1.5" y="2.5" width="13" height="11" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M1.5 6.2h13M1.5 9.8h13M6.2 2.5v11" stroke="currentColor" stroke-width="1.1"/>',
    gear: '<path fill-rule="evenodd" fill="currentColor" d="M8 1.5l1.1.2.3 1.6 1 .5 1.4-.9 1.5 1.5-.9 1.4.4 1 1.7.3v2.2l-1.7.3-.4 1 .9 1.4-1.5 1.5-1.4-.9-1 .4-.3 1.7H6.9l-.3-1.7-1-.4-1.4.9-1.5-1.5.9-1.4-.4-1-1.7-.3V6.9l1.7-.3.4-1-.9-1.4 1.5-1.5 1.4.9 1-.5.3-1.6zM10.2 8a2.2 2.2 0 1 0-4.4 0 2.2 2.2 0 1 0 4.4 0z"/>',
    git: '<mask id="fi-git-cut"><rect width="16" height="16" fill="#fff"/><path d="M6 4.6 8 6.6v4.2M8 6.6l2.3 2.3" stroke="#000" stroke-width="1.1" fill="none"/><circle cx="8" cy="6.6" r="1.05" fill="#000"/><circle cx="8" cy="10.9" r="1.05" fill="#000"/><circle cx="10.4" cy="9" r="1.05" fill="#000"/></mask><path mask="url(#fi-git-cut)" d="M7.3 1.3a1 1 0 0 1 1.4 0l6 6a1 1 0 0 1 0 1.4l-6 6a1 1 0 0 1-1.4 0l-6-6a1 1 0 0 1 0-1.4z" fill="currentColor"/>',
    lock: '<rect x="3" y="7" width="10" height="7.5" rx="1.3" fill="currentColor"/><path d="M5.2 7V5.2a2.8 2.8 0 0 1 5.6 0V7" fill="none" stroke="currentColor" stroke-width="1.5"/>',
    archive: '<rect x="2.5" y="1.5" width="11" height="13" rx="1.3" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 1.5v1.4M8 4.2v1.4M8 6.9v1.4" stroke="currentColor" stroke-width="1.3"/><rect x="6.6" y="9" width="2.8" height="3" rx=".6" fill="currentColor"/>',
    db: '<ellipse cx="8" cy="3.8" rx="5" ry="2" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M3 3.8v8.4c0 1.1 2.2 2 5 2s5-.9 5-2V3.8M3 8c0 1.1 2.2 2 5 2s5-.9 5-2" fill="none" stroke="currentColor" stroke-width="1.2"/>',
    notebook: '<path d="M3 5.2a6.5 3.2 0 0 1 10 0M3 10.8a6.5 3.2 0 0 0 10 0" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><circle cx="12.6" cy="2.4" r="1" fill="currentColor"/><circle cx="3.6" cy="13.4" r="1" fill="currentColor"/>',
    gem: '<path d="M4.5 2.5h7l3 3.5L8 14 1.5 6z" fill="currentColor"/><path d="M1.5 6h13M6 2.5 5 6l3 8 3-8-1-3.5" fill="none" stroke="#0003" stroke-width=".8"/>',
    key: '<circle cx="5" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 8h6.5M12.3 8v2.4M10.4 8v1.7" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
    play: '<rect x="1.5" y="3" width="13" height="10" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="m6.5 5.6 4 2.4-4 2.4z" fill="currentColor"/>',
    note: '<path d="M6 12.2V3.4l7-1.6v8.6" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="4.5" cy="12.3" r="1.8" fill="currentColor"/><circle cx="11.5" cy="10.6" r="1.8" fill="currentColor"/>',
  };

  // extension -> [glyph, color]; a glyph may be text: ["T:JS", color]
  const EXT = {
    py: ["python"], pyi: ["python"], pyx: ["python"], ipynb: ["notebook", C.orange],
    js: ["T:JS", C.yellow], mjs: ["T:JS", C.yellow], cjs: ["T:JS", C.yellow], jsx: ["code", C.cyan],
    ts: ["T:TS", C.blue], mts: ["T:TS", C.blue], cts: ["T:TS", C.blue], tsx: ["code", C.blue],
    json: ["braces", C.yellow], jsonc: ["braces", C.yellow], json5: ["braces", C.yellow], geojson: ["braces", C.yellow],
    md: ["markdown", C.blue], mdx: ["markdown", C.blue], markdown: ["markdown", C.blue], rst: ["lines", C.blue],
    html: ["code", C.orange], htm: ["code", C.orange], xml: ["code", C.orange], svg: ["image", C.purple], vue: ["code", C.green],
    css: ["hash", C.blue], scss: ["hash", C.pink], sass: ["hash", C.pink], less: ["hash", C.blue],
    sh: ["prompt", C.green], bash: ["prompt", C.green], zsh: ["prompt", C.green], fish: ["prompt", C.green],
    ps1: ["prompt", C.blue], bat: ["prompt", C.yellow], cmd: ["prompt", C.yellow],
    toml: ["gear", C.grey], yaml: ["gear", C.purple], yml: ["gear", C.purple], ini: ["gear", C.grey],
    cfg: ["gear", C.grey], conf: ["gear", C.grey], env: ["gear", C.yellow], properties: ["gear", C.grey],
    lock: ["lock", C.grey],
    txt: ["lines", C.grey], log: ["lines", C.grey], out: ["lines", C.grey],
    csv: ["table", C.green], tsv: ["table", C.green], parquet: ["table", C.blue], feather: ["table", C.blue],
    xls: ["badge:X", "#1f8a50"], xlsx: ["badge:X", "#1f8a50"], ods: ["badge:X", "#1f8a50"],
    doc: ["badge:W", "#2f6fd1"], docx: ["badge:W", "#2f6fd1"], odt: ["badge:W", "#2f6fd1"], rtf: ["badge:W", "#2f6fd1"],
    ppt: ["badge:P", "#d2502e"], pptx: ["badge:P", "#d2502e"], odp: ["badge:P", "#d2502e"], key: ["badge:K", "#2f6fd1"],
    pdf: ["page", C.red],
    png: ["image", C.purple], jpg: ["image", C.purple], jpeg: ["image", C.purple], gif: ["image", C.purple],
    webp: ["image", C.purple], bmp: ["image", C.purple], ico: ["image", C.purple], tif: ["image", C.purple],
    tiff: ["image", C.purple], heic: ["image", C.purple], eps: ["image", C.purple],
    mp4: ["play", C.purple], mov: ["play", C.purple], webm: ["play", C.purple], mkv: ["play", C.purple],
    mp3: ["note", C.purple], wav: ["note", C.purple], flac: ["note", C.purple], ogg: ["note", C.purple],
    zip: ["archive", C.yellow], gz: ["archive", C.yellow], tgz: ["archive", C.yellow], tar: ["archive", C.yellow],
    bz2: ["archive", C.yellow], xz: ["archive", C.yellow], "7z": ["archive", C.yellow], rar: ["archive", C.yellow],
    sql: ["db", C.pink], db: ["db", C.pink], sqlite: ["db", C.pink], sqlite3: ["db", C.pink], duckdb: ["db", C.yellow],
    r: ["T:R", C.blue], rmd: ["markdown", C.blue], qmd: ["markdown", C.cyan], rds: ["db", C.blue], rdata: ["db", C.blue],
    tex: ["T:TeX", C.green], bib: ["lines", C.green], sty: ["T:TeX", C.green], cls: ["T:TeX", C.green],
    rs: ["gear", C.orange], go: ["T:GO", C.cyan], swift: ["T:S", C.orange], c: ["T:C", C.blue], h: ["T:C", C.purple],
    cpp: ["T:C+", C.blue], cc: ["T:C+", C.blue], cxx: ["T:C+", C.blue], hpp: ["T:C+", C.purple], cs: ["T:C#", C.blue],
    java: ["T:J", C.red], kt: ["T:K", C.purple], kts: ["T:K", C.purple], scala: ["T:S", C.red], rb: ["gem", C.red],
    php: ["T:php", C.purple], lua: ["T:L", C.blue], dart: ["T:D", C.cyan], zig: ["T:Z", C.orange], jl: ["T:jl", C.purple],
    m: ["T:M", C.orange], pl: ["T:pl", C.blue], ex: ["T:ex", C.purple], exs: ["T:ex", C.purple], hs: ["T:hs", C.purple],
    nf: ["T:nf", C.green], smk: ["python"], wdl: ["T:W", C.blue], cwl: ["gear", C.blue],
    fa: ["lines", C.green], fasta: ["lines", C.green], fastq: ["lines", C.green], fq: ["lines", C.green],
    bam: ["archive", C.blue], sam: ["lines", C.blue], vcf: ["table", C.blue], bed: ["table", C.blue],
    gff: ["table", C.blue], gtf: ["table", C.blue], gmt: ["table", C.blue], h5: ["db", C.blue], h5ad: ["db", C.blue],
    pem: ["key", C.yellow], crt: ["key", C.yellow], pub: ["key", C.yellow],
  };
  // whole file names
  const NAMES = {
    ".gitignore": ["git", C.orange], ".gitattributes": ["git", C.orange], ".gitmodules": ["git", C.orange],
    ".gitkeep": ["git", C.orange], ".env": ["gear", C.yellow], ".editorconfig": ["gear", C.grey],
    ".npmrc": ["gear", C.red], ".nvmrc": ["gear", C.green], ".dockerignore": ["gear", C.blue],
    makefile: ["gear", C.orange], gnumakefile: ["gear", C.orange], dockerfile: ["gear", C.blue],
    "docker-compose.yml": ["gear", C.blue], "docker-compose.yaml": ["gear", C.blue],
    "package.json": ["braces", C.red], "package-lock.json": ["lock", C.grey], "tsconfig.json": ["braces", C.blue],
    "pyproject.toml": ["gear", C.blue], "requirements.txt": ["lines", C.blue], "setup.py": ["python"],
    license: ["key", C.yellow], "license.md": ["key", C.yellow], "license.txt": ["key", C.yellow], copying: ["key", C.yellow],
    snakefile: ["python"], justfile: ["gear", C.orange], procfile: ["gear", C.grey],
  };

  function svg(inner, color) {
    return `<svg class="fi" viewBox="0 0 16 16" aria-hidden="true"${color ? ` style="color:${color}"` : ""}>${inner}</svg>`;
  }

  function draw(spec) {
    const [glyph, color] = spec;
    if (glyph.startsWith("T:")) {
      const t = glyph.slice(2);
      return svg(T(t, t.length === 1 ? 11 : t.length === 2 ? 7.6 : 5.6), color);
    }
    if (glyph.startsWith("badge:")) return svg(G.badge(glyph.slice(6)), color);
    return svg(G[glyph] || G.doc, color);
  }

  const cache = new Map();
  H.fileIcon = function fileIcon(name) {
    const lower = String(name || "").toLowerCase();
    if (cache.has(lower)) return new H.Raw(cache.get(lower));
    let spec = NAMES[lower];
    if (!spec) {
      const dot = lower.lastIndexOf(".");
      const ext = dot > 0 ? lower.slice(dot + 1) : dot === 0 ? lower.slice(1) : "";
      spec = EXT[ext] || (lower.startsWith(".env") ? NAMES[".env"] : null) ||
        (/^readme/.test(lower) ? EXT.md : null) || ["doc", C.grey];
    }
    const out = draw(spec);
    cache.set(lower, out);
    return new H.Raw(out);
  };
})();
