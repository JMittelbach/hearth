"""Attached files: text extraction (files.py) and how files reach the model."""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from kopernikus import config, files

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def zipped(path: Path, parts: dict) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return path


def tiny_pdf(text: str) -> bytes:
    """A one-page PDF with a line of text, built by hand."""
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, data):
        p = self.dir / name
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        return p

    def test_plain_text_and_data(self):
        p = self.file("data.csv", "gene,count\nvar1,12\nvar2,7\n")
        self.assertEqual(files.extract(p, "data.csv"), ("gene,count\nvar1,12\nvar2,7", "text"))
        p = self.file("notes.txt", "caf\u00e9".encode("utf-16"))
        self.assertEqual(files.extract(p, "notes.txt")[0], "caf\u00e9")
        p = self.file("old.txt", "na\u00efve r\u00e9sum\u00e9".encode("latin-1"))
        self.assertEqual(files.extract(p, "old.txt")[0], "na\u00efve r\u00e9sum\u00e9")

    def test_binary_files_are_not_text(self):
        p = self.file("blob.bin", bytes(range(256)) * 10)
        self.assertEqual(files.extract(p, "blob.bin"), (None, "text"))

    def test_long_text_is_cut_with_a_note(self):
        p = self.file("big.log", "".join(f"line {i}\n" for i in range(20000)))
        text, _ = files.extract(p, "big.log")
        self.assertLess(len(text), files.MAX_CHARS + 300)
        self.assertIn("characters. Read the rest from the file's path", text)
        self.assertTrue(text.startswith("line 0\nline 1\n"))

    def test_word(self):
        p = zipped(self.dir / "report.docx", {"word/document.xml": (
            f'<w:document xmlns:w="{W}"><w:body>'
            '<w:p><w:r><w:t>Results</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Mean</w:t></w:r><w:r><w:tab/><w:t xml:space="preserve"> 4.2 </w:t></w:r></w:p>'
            '</w:body></w:document>')})
        self.assertEqual(files.extract(p, "report.docx"), ("Results\nMean\t 4.2 ", "Word document"))

    def test_excel(self):
        p = zipped(self.dir / "counts.xlsx", {
            "xl/workbook.xml": f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets>'
                               '<sheet name="Counts" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/'
                                          'package/2006/relationships"><Relationship Id="rId1" '
                                          'Target="worksheets/sheet1.xml" Type="x"/></Relationships>',
            "xl/sharedStrings.xml": f'<sst xmlns="{S}"><si><t>gene</t></si><si><t>count</t></si>'
                                    '<si><t>var1</t></si></sst>',
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{S}"><sheetData>'
                                        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                                        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="C2"><v>12.5</v></c></row>'
                                        '</sheetData></worksheet>'})
        text, kind = files.extract(p, "counts.xlsx")
        self.assertEqual(text, "## Sheet: Counts\ngene\tcount\nvar1\t\t12.5")
        self.assertIn("Excel", kind)

    def test_powerpoint(self):
        slide = (f'<p:sld xmlns:p="x" xmlns:a="{A}"><a:p><a:r><a:t>' + "{}" + '</a:t></a:r></a:p></p:sld>')
        p = zipped(self.dir / "talk.pptx", {"ppt/slides/slide2.xml": slide.format("Methods"),
                                             "ppt/slides/slide1.xml": slide.format("Title"),
                                             "ppt/slides/slide10.xml": slide.format("End")})
        self.assertEqual(files.extract(p, "talk.pptx")[0],
                         "## Slide 1\nTitle\n\n## Slide 2\nMethods\n\n## Slide 3\nEnd")

    def test_notebook(self):
        nb = {"cells": [{"cell_type": "markdown", "source": ["# Analysis"]},
                        {"cell_type": "code", "source": ["print(1 + 1)"],
                         "outputs": [{"output_type": "stream", "text": ["2\n"]}]}]}
        p = self.file("a.ipynb", json.dumps(nb))
        text, kind = files.extract(p, "a.ipynb")
        self.assertEqual(text, "# Analysis\n\n```python\nprint(1 + 1)\n```\n\nOutput:\n2")
        self.assertEqual(kind, "Jupyter notebook")

    @unittest.skipUnless(sys.platform == "darwin" or shutil.which("pdftotext"), "needs PDFKit or pdftotext")
    def test_pdf(self):
        p = self.file("paper.pdf", tiny_pdf("Hello from a PDF"))
        text, kind = files.extract(p, "paper.pdf")
        self.assertEqual(kind, "PDF")
        self.assertIn("Hello from a PDF", text or "")

    def test_a_broken_office_file_is_still_attached(self):
        p = self.file("broken.docx", b"not a zip")
        text, kind = files.extract(p, "broken.docx")
        self.assertIsNone(text)
        self.assertIn("could not be read", kind)


class AttachedFileTest(unittest.TestCase):
    def setUp(self):
        from kopernikus import agent as agent_mod
        from kopernikus.agents import AgentStore
        from tests.test_features import FakeEngine
        self.agent_mod = agent_mod
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._old = (config.SESSIONS_DIR, config.ATTACH_DIR)
        config.SESSIONS_DIR, config.ATTACH_DIR = base / "sessions", base / "att"
        self.ws = base / "project"
        self.ws.mkdir()
        self.engine = FakeEngine(["Thanks, I read it."])
        cfg = dict(config.DEFAULTS, notify=False, auto_title=False)
        self.hub = agent_mod.Hub(self.engine, cfg, AgentStore(base / "agents.json"))

    def tearDown(self):
        config.SESSIONS_DIR, config.ATTACH_DIR = self._old
        self.tmp.cleanup()

    def wait(self, sid):
        t0 = time.time()
        while sid in self.hub._runs and time.time() - t0 < 5:
            time.sleep(0.02)

    def test_a_file_goes_to_the_model_as_text_with_its_path(self):
        s = self.hub.create(str(self.ws))
        att = self.hub.save_attachment(s.id, b"gene,count\nvar1,12\n", "text/csv", "counts.csv")
        self.assertEqual(att["kind"], "file")
        self.hub.send(s.id, "What is in this table?", attachments=[att["id"]])
        self.wait(s.id)
        msg = self.engine.calls[0]["messages"][1]["content"]
        self.assertIn("What is in this table?", msg)
        self.assertIn('<file name="counts.csv" path="', msg)
        self.assertIn("gene,count\nvar1,12", msg)
        user = s.items[0]
        self.assertEqual(user["files"][0]["name"], "counts.csv")
        self.assertNotIn("images", user)
        self.assertEqual(self.hub.attachment_path(s.id, att["id"]).suffix, ".csv")

    def test_images_and_files_together(self):
        from tests.test_features import PNG
        s = self.hub.create(str(self.ws))
        img = self.hub.save_attachment(s.id, PNG, "", "shot.png")      # type sniffed
        doc = self.hub.save_attachment(s.id, b"\x00\x01binary", "application/octet-stream", "x.dat")
        self.assertEqual((img["kind"], doc["kind"]), ("image", "file"))
        self.hub.send(s.id, "", attachments=[img["id"], doc["id"]])
        self.wait(s.id)
        msg = self.engine.calls[0]["messages"][1]["content"]
        self.assertIn("ZeroDivisionError", msg)                       # the image was described
        self.assertIn('<file name="x.dat"', msg)
        self.assertIn("cannot be shown as text", msg)

    def test_a_file_can_be_attached_by_path(self):
        s = self.hub.create(str(self.ws))
        src = self.ws / "notes.md"
        src.write_text("# Notes\n")
        att = self.hub.attach_path(s.id, str(src))
        self.assertEqual((att["name"], att["kind"]), ("notes.md", "file"))
        with self.assertRaises(ValueError):
            self.hub.attach_path(s.id, str(self.ws))                   # a folder
        with self.assertRaises(ValueError):
            self.hub.attach_path(s.id, "relative/path.txt")

    def test_a_claimed_image_that_is_not_one_is_refused(self):
        s = self.hub.create(str(self.ws))
        with self.assertRaises(ValueError):
            self.hub.save_attachment(s.id, b"<svg onload=alert(1)>", "image/png", "x.png")
        att = self.hub.save_attachment(s.id, b"<svg></svg>", "image/svg+xml", "x.svg")
        self.assertEqual(att["kind"], "file")                         # never shown as an image


if __name__ == "__main__":
    unittest.main()
