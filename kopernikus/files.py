"""Text from files the user attaches to a message.

The model reads text, so an attached file goes into the message as text: source code,
data (CSV, JSON, ...), Markdown and other plain text as they are; PDF, Word, Excel,
PowerPoint, RTF and Jupyter notebooks are converted. Everything works without extra
packages: Office files are zip archives of XML, PDFs are read by macOS's PDFKit (or
poppler's pdftotext on Linux, when installed). The model also gets the file's path,
so it can look further with its tools (for example, analyse a spreadsheet with Python).
"""
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

MAX_CHARS = 60_000         # per file in the message (about 15k tokens)
MAX_SHEET_ROWS = 2000

TEXT_EXTS = {
    "txt", "md", "markdown", "rst", "csv", "tsv", "json", "jsonl", "ndjson", "yaml", "yml",
    "toml", "ini", "cfg", "conf", "xml", "html", "htm", "css", "js", "mjs", "cjs", "ts", "tsx",
    "jsx", "py", "pyi", "r", "rmd", "qmd", "jl", "m", "c", "h", "cc", "cpp", "hpp", "cs", "java",
    "kt", "swift", "go", "rs", "rb", "php", "pl", "sh", "bash", "zsh", "fish", "ps1", "sql",
    "tex", "bib", "log", "diff", "patch", "env", "gitignore", "dockerfile", "makefile", "cmake",
    "gradle", "lua", "scala", "hs", "ex", "exs", "erl", "dart", "vue", "svelte", "fa", "fasta",
    "fastq", "fq", "gff", "gff3", "gtf", "bed", "vcf", "sam", "pdb", "nf", "smk", "wdl", "cwl",
    "snakefile", "srt", "vtt", "svg",
}


def extract(path: Path, name: str) -> tuple:
    """(text or None, what it is). The text is cut to MAX_CHARS with a note."""
    ext = Path(name).suffix.lower().lstrip(".") or Path(name).name.lower()
    try:
        if ext == "pdf":
            text, kind = _pdf(path), "PDF"
        elif ext == "docx":
            text, kind = _docx(path), "Word document"
        elif ext == "xlsx" or ext == "xlsm":
            text, kind = _xlsx(path), "Excel workbook (sheets as tab-separated rows)"
        elif ext == "pptx":
            text, kind = _pptx(path), "PowerPoint presentation"
        elif ext == "ipynb":
            text, kind = _notebook(path), "Jupyter notebook"
        elif ext in ("rtf", "doc", "odt", "rtfd", "wordml", "webarchive"):
            text, kind = _textutil(path), "document"
        else:
            text, kind = _plain(path, ext), "text"
    except Exception as e:  # noqa: BLE001 - a file we cannot read is still attached
        return None, f"could not be read as text ({type(e).__name__})"
    if text is None:
        return None, kind
    text = text.replace("\r\n", "\n").strip("\n")
    if len(text) > MAX_CHARS:
        cut = text.rfind("\n", 0, MAX_CHARS)
        cut = cut if cut > MAX_CHARS // 2 else MAX_CHARS
        text = (text[:cut] + f"\n[… cut: this shows the first {cut:,} of {len(text):,} characters. "
                "Read the rest from the file's path if you need it.]")
    return text, kind


def _plain(path: Path, ext: str):
    data = path.read_bytes()
    head = data[:8192]
    if b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None                       # binary
    for enc in ("utf-8-sig", "utf-16") if head.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig",):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    text = data.decode("latin-1")         # old Windows/Mac text files
    weird = sum(1 for ch in text[:8192] if ord(ch) < 32 and ch not in "\n\r\t\f")
    return None if weird > len(text[:8192]) * 0.01 and ext not in TEXT_EXTS else text


def _pdf(path: Path):
    if sys.platform == "darwin":
        script = ("ObjC.import('PDFKit');"
                  "function run(argv){var d=$.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));"
                  "if(!d||d.isNil())return '';var s=d.string;return (s&&!s.isNil())?s.js:'';}")
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", script, str(path)],
                           capture_output=True, timeout=60)
        if r.returncode == 0:
            text = r.stdout.decode("utf-8", "replace").strip()
            return text or None            # empty: a scan without a text layer
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", "-q", str(path), "-"], capture_output=True,
                           timeout=60)
        if r.returncode == 0:
            return r.stdout.decode("utf-8", "replace").strip() or None
    return None


def _textutil(path: Path):
    if sys.platform != "darwin" or not shutil.which("textutil"):
        return None
    r = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(path)], capture_output=True,
                       timeout=60)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


MAX_XML = 64 << 20      # bytes of one XML part, unpacked: a small zip can unpack to gigabytes


def _xml(z: zipfile.ZipFile, name: str):
    if z.getinfo(name).file_size > MAX_XML:
        raise ValueError(f"{name} is too large to read")
    return ElementTree.fromstring(z.read(name))


def _rows(z: zipfile.ZipFile, name: str):
    """The <row> elements of a sheet, one at a time: a sheet is never held in memory whole."""
    with z.open(name) as f:
        for _, el in ElementTree.iterparse(f, events=("end",)):
            if _local(el.tag) == "row":
                yield el
                el.clear()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        root = _xml(z, "word/document.xml")
    out = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        parts = []
        for el in p.iter():
            tag = _local(el.tag)
            if tag == "t" and el.text:
                parts.append(el.text)
            elif tag == "tab":
                parts.append("\t")
            elif tag in ("br", "cr"):
                parts.append("\n")
        out.append("".join(parts))
    return "\n".join(out)


def _col_index(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xlsx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in _xml(z, "xl/sharedStrings.xml"):
                shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
        sheets = []
        if "xl/workbook.xml" in names:
            wb = _xml(z, "xl/workbook.xml")
            rels = {}
            if "xl/_rels/workbook.xml.rels" in names:
                for r in _xml(z, "xl/_rels/workbook.xml.rels"):
                    rels[r.get("Id")] = r.get("Target", "")
            for s in wb.iter():
                if _local(s.tag) == "sheet":
                    rid = next((v for k, v in s.attrib.items() if k.endswith("}id")), None)
                    target = rels.get(rid, "")
                    target = target.lstrip("/")
                    target = target if target.startswith("xl/") else "xl/" + target
                    sheets.append((s.get("name") or "Sheet", target))
        if not sheets:
            sheets = [(n.rsplit("/", 1)[-1][:-4], n) for n in sorted(names)
                      if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
        out = []
        for title, target in sheets:
            if target not in names:
                continue
            out.append(f"## Sheet: {title}")
            rows = 0
            for row in _rows(z, target):
                cells = {}
                for c in row:
                    if _local(c.tag) != "c":
                        continue
                    v = next((x for x in c if _local(x.tag) == "v"), None)
                    inline = next((x for x in c if _local(x.tag) == "is"), None)
                    if v is not None and v.text is not None:
                        val = v.text
                        if c.get("t") == "s":
                            val = shared[int(val)] if val.isdigit() and int(val) < len(shared) else val
                    elif inline is not None:
                        val = "".join(t.text or "" for t in inline.iter() if _local(t.tag) == "t")
                    else:
                        continue
                    ref = c.get("r") or ""
                    idx = _col_index(ref) if re.match(r"[A-Z]+", ref) else len(cells)
                    cells[idx] = val.replace("\t", " ").replace("\n", " ")
                if not cells:
                    continue
                width = max(cells) + 1
                out.append("\t".join(cells.get(i, "") for i in range(width)))
                rows += 1
                if rows >= MAX_SHEET_ROWS:
                    out.append(f"[… more rows: only the first {MAX_SHEET_ROWS} are shown]")
                    break
        return "\n".join(out)


def _pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        out = []
        for i, name in enumerate(slides, 1):
            texts = [t.text for t in _xml(z, name).iter() if _local(t.tag) == "t" and t.text]
            out.append(f"## Slide {i}\n" + "\n".join(texts))
        return "\n\n".join(out)


def _notebook(path: Path) -> str:
    nb = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for cell in nb.get("cells", []):
        src = cell.get("source", "")
        src = "".join(src) if isinstance(src, list) else str(src)
        kind = cell.get("cell_type", "code")
        if kind == "code":
            out.append(f"```python\n{src}\n```")
            for o in cell.get("outputs", []):
                text = o.get("text") or (o.get("data") or {}).get("text/plain")
                if text:
                    text = "".join(text) if isinstance(text, list) else str(text)
                    out.append("Output:\n" + text[:2000])
        else:
            out.append(src)
    return "\n\n".join(out)
