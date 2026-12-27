import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

if __package__:
    from .library import Library, MAX_TEXT, read_text
else:
    from library import Library, MAX_TEXT, read_text


class MaterialTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.folder = Path(sandbox.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.library = Library(self.db)

    def file(self, name, text):
        dest = self.folder / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_text(text, encoding="utf-8")
        return dest

    def test_pending_delivery_and_link(self):
        msg = dict(name="Lab4实验指南.pdf", course="计组", group="计组群",
                   sender="李老师", at="2026-12-24 20:15", source="QQ")
        pending = self.library.add("", **msg)
        self.assertEqual("pending", pending["state"])
        self.assertEqual(pending, self.library.add("", **msg))
        self.library.link(pending["id"], "T1")
        delivered = self.library.add(self.file(msg["name"], "mock"))
        self.assertEqual(pending["id"], delivered["id"])
        self.assertEqual("ready", delivered["state"])
        self.assertEqual("实验 4", delivered["chapter"])
        self.assertEqual("实验指南", delivered["category"])
        self.assertEqual("T1", delivered["task_id"])
        for key, value in msg.items():
            self.assertEqual(value, delivered[key])
        self.assertEqual(1, len(self.library.items()))

    def test_missing_file_reappears(self):
        path = self.folder / "分组说明.txt"
        entry = self.library.add(path)
        self.assertEqual("missing", entry["state"])
        self.file(path.name, "说明")
        self.assertEqual("ready", self.library.add(path)["state"])
        self.assertEqual(1, len(self.library.items()))
        path.unlink()
        self.assertEqual("missing", self.library.get(entry["id"])["state"])

    def test_download_renamed_by_client(self):
        pending = self.library.add("", name="作业.pdf", task_id="T1")
        ready = self.library.add(self.file("作业 (1).pdf", "mock"))
        self.assertEqual(pending["id"], ready["id"])
        self.assertEqual("T1", ready["task_id"])

    def test_same_content_same_course_and_variants(self):
        original = self.library.add(self.file("a/作业.txt", "题一"), course="大物")
        copy = self.library.add(self.file("b/作业.txt", "题一"), course="大物")
        self.assertEqual(original, copy)
        other = self.library.add(self.file("c/作业.txt", "题二"), course="大物")
        self.assertNotEqual(original["id"], other["id"])
        self.assertTrue(all("同名异版" in m["version"] for m in self.library.items()))
        self.library.add(self.file("d/作业.txt", "题一"), course="离散")
        self.assertEqual(3, len(self.library.items()))

    def test_new_pending_version_keeps_task_and_version(self):
        first = self.library.add(self.file("a/作业.txt", "题一"), course="数学")
        second = self.library.add("", name="作业.txt", course="数学", task_id="T2")
        arrived = self.library.add(self.file("b/作业.txt", "题二"), course="数学")
        self.assertEqual(second["id"], arrived["id"])
        self.assertEqual("T2", arrived["task_id"])
        self.assertIn("同名异版", arrived["version"])
        self.assertNotEqual(first["version"], arrived["version"])

    def test_same_path_new_version(self):
        former = self.library.add(self.file("作业.txt", "内容一"))
        latest = self.library.add(self.file("作业.txt", "新内容二"))
        self.assertNotEqual(former["id"], latest["id"])
        self.assertEqual("missing", self.library.get(former["id"])["state"])
        self.assertEqual("ready", latest["state"])

    def test_ambiguous_filename_stays_pending(self):
        self.library.add("", name="通知.txt", group="一班")
        self.library.add("", name="通知.txt", group="二班")
        self.library.add(self.file("通知.txt", "通知"))
        self.assertEqual(2, sum(m["state"] == "pending" for m in self.library.items()))

    def test_invalid_paths_and_filenames(self):
        for path in ("", r"\\server\share\doc.txt", "https://example.com/a.txt"):
            with self.assertRaises(ValueError):
                self.library.add(path)
            self.assertEqual("", read_text(path))
        self.assertIsNone(self.library.get("unknown"))

    def test_text_limits_and_encoding(self):
        self.assertEqual(MAX_TEXT, len(read_text(self.file("limit.txt", "中" * 100000))))
        text = self.folder / "gbk.txt"
        text.write_bytes("请周五提交实验报告".encode("gbk"))
        self.assertEqual("请周五提交实验报告", read_text(text))
        self.assertEqual("", read_text(self.file("untrusted.exe", "hello")))
        self.assertEqual("", read_text(self.file("bad.docx", "wrong format")))

    def test_office_text_and_xml_limits(self):
        doc = self.folder / "作业.docx"
        with ZipFile(doc, "w") as out:
            out.writestr("word/document.xml", "<doc><p><t>本周</t><t>交作业</t></p></doc>")
            out.writestr("word/other.xml", "<p><t>skip</t></p>")
        self.assertEqual("本周交作业", read_text(doc))
        with ZipFile(doc, "w") as out:
            out.writestr("word/document.xml", '<!DOCTYPE doc [<!ENTITY msg "no">]><doc>&msg;</doc>')
        self.assertEqual("", read_text(doc))
        with ZipFile(doc, "w") as out:
            out.writestr("word/document.xml", b" " * (2 * 1024 * 1024 + 1))
        self.assertEqual("", read_text(doc))
        slides = self.folder / "讲义.pptx"
        with ZipFile(slides, "w") as out:
            for number in [10, 2, 1]:
                out.writestr(f"ppt/slides/slide{number}.xml", f"<s><p><t>{number}</t></p></s>")
        self.assertEqual("1\n2\n10", read_text(slides))

    def test_pdf(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
        p = self.folder / "sample.pdf"
        writer = PdfWriter()
        page = writer.add_blank_page(300, 300)
        content = DecodedStreamObject()
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica"),
                                 NameObject("/Subtype"): NameObject("/Type1")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        content.set_data(b"BT /F1 12 Tf 10 20 Td (Lab assignment due Friday) Tj ET")
        page[NameObject("/Contents")] = content
        writer.write(p)
        self.assertIn("Lab assignment due Friday", read_text(p))

    @unittest.skipUnless(os.getenv("COURSEHUB_TEST_INDEX"), "Requires explicit local materials index")
    def test_existing_index(self):
        xlsx = os.environ["COURSEHUB_TEST_INDEX"]
        self.assertEqual(86, self.library.seed(xlsx))
        rows = self.library.items()
        self.assertEqual(86, len(rows))
        self.assertEqual(6, len({m["course"] for m in rows}))
        self.assertEqual(86, len({m["path"] for m in rows if m["state"] == "ready"}))
        self.assertEqual(6, sum("同名异版" in m["version"] for m in rows))
        self.assertEqual(2, sum(m["category"] == "参考题图" for m in rows))
        self.assertEqual("实验 4", next(m["chapter"] for m in rows if m["name"] == "sevenseg.txt"))
        self.library.link(rows[0]["id"], "T4")
        self.assertEqual(0, self.library.seed(xlsx))
        self.assertEqual("T4", self.library.get(rows[0]["id"])["task_id"])


if __name__ == "__main__":
    unittest.main()
