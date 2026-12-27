"""Local course materials. Callers authorize paths and own SQLite transactions."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

BEIJING = timezone(timedelta(hours=8))
MAX_TEXT = 20000
MAX_PART = 2 * 1024 * 1024
MAX_DOCUMENT = 32 * 1024 * 1024


def download_key(name):
    """Ignore only trailing copy numbers such as '讲义 (1)(2).pdf'."""
    stem, ext = os.path.splitext(name)
    return (re.sub(r"(?:\s*[(（]\d+[)）])+$", "", stem) + ext).casefold()


def complex_slide(name):
    """Restrict name-only attribution to the numbered English lecture series."""
    match = re.fullmatch(r"(\d{1,2}\.\d{1,2})[ _-]*([a-z][a-z _-]{2,145})[ _-]english"
                         r"(?:[ _-]final)?\.(?:pdf|pptx?)", download_key(name))
    if not match:
        return False
    return bool(re.search(r"(?:^|[ _-])(?:complex|analytic|laurent|riemann|residues?|cauchy|"
                          r"singularities|meromorphic|conformal|harmonic|taylor|holomorphic|"
                          r"multivalued|isolated|contour)(?:[ _-]|$)|^power[ _-]series$", match[2]))
COURSES = (
    ("计算机组成与体系结构", r"计算机组成|计组|ddcarv|sevenseg"),
    ("机器学习", r"机器学习|machine[ _-]*learning"),
    ("大学物理Ⅲ（二）", r"大学物理|大物"),
    ("离散数学", r"离散数学|离散"),
    ("复变函数Ⅰ", r"复变函数|复变"),
    ("中国近现代史纲要", r"中国近现代史|史纲"),
    ("数据结构", r"数据结构|data[ _-]*structures?"),
    ("工程创新训练", r"工程创新|工创"),
)


def _local(path):
    raw = os.fspath(path)
    if not raw or "\x00" in raw or raw.replace("\\", "/").startswith("//"):
        raise ValueError("只接受本地文件路径")
    if re.match(r"^[a-z][a-z\d+.-]+:", raw, re.I) or ":" in os.path.splitdrive(raw)[1]:
        raise ValueError("请提供本地文件，不接受网址或替代数据流")
    if os.name == "nt" and os.path.isreserved(raw):
        raise ValueError("不支持此文件名")
    return Path(os.path.abspath(raw))


def _xml(archive, name):
    info = archive.getinfo(name)
    if info.file_size > MAX_PART or info.flag_bits & 1:
        raise ValueError("文档数据过大或已加密")
    data = archive.read(info)
    if b"\0" in data or re.search(br"<!\s*(?:DOCTYPE|ENTITY)", data, re.I):
        raise ValueError("不支持嵌入实体的文档")
    return ET.fromstring(data)


def _office_text(file):
    with ZipFile(file) as archive:
        if len(archive.filelist) > 4096:
            return ""
        if file.suffix.lower() == ".docx":
            parts = ["word/document.xml"]
        elif file.suffix.lower() == ".pptx":
            slides = [s for s in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", s)]
            parts = sorted(slides, key=lambda s: int(re.search(r"\d+", s)[0]))[:12]
        else:
            parts = [s for s in ("xl/sharedStrings.xml", "xl/worksheets/sheet1.xml")
                     if s in archive.namelist()]
        total = 0
        lines = []
        for part in parts:
            total += archive.getinfo(part).file_size
            if total > 3 * MAX_PART:
                break
            root = _xml(archive, part)
            for node in root.iter():
                if node.tag.rsplit("}", 1)[-1] in {"p", "si", "is"}:
                    line = "".join(t.text or "" for t in node.findall(".//{*}t"))
                    if line.strip():
                        lines.append(line)
        return "\n".join(lines)[:MAX_TEXT]


def _pdf_text(file):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    with file.open("rb") as stream:
        try:
            pdf = PdfReader(stream, strict=False)
            if pdf.is_encrypted:
                return ""
            text = ""
            for page in pdf.pages[:6]:
                text += (page.extract_text() or "") + "\n"
                if len(text) >= MAX_TEXT:
                    break
            return text[:MAX_TEXT].strip()
        except (PyPdfError, RecursionError, IndexError, TypeError, OverflowError):
            return ""


def read_text(path) -> str:
    """Best effort, bounded text preview. No macros, shell, OCR or external links."""
    try:
        file = _local(path)
        ext = file.suffix.lower()
        if not file.is_file() or file.stat().st_size > MAX_DOCUMENT:
            return ""
        if ext in {".docx", ".pptx", ".xlsx"}:
            return _office_text(file)
        if ext == ".pdf":
            return _pdf_text(file)
        if ext in {".txt", ".md", ".csv"}:
            with file.open("rb") as stream:
                data = stream.read(MAX_TEXT * 4)
            if data.startswith((b"\xff\xfe", b"\xfe\xff")):
                return data.decode("utf-16", "replace")[:MAX_TEXT]
            if b"\0" in data:
                return ""
            try:
                return data.decode("utf-8-sig")[:MAX_TEXT]
            except UnicodeDecodeError:
                return data.decode("gb18030", "replace")[:MAX_TEXT]
    except (ValueError, OSError, BadZipFile, ET.ParseError, KeyError, EOFError, NotImplementedError):
        return ""
    return ""


def _index_rows(xlsx_path):
    with ZipFile(_local(xlsx_path)) as archive:
        sheet = _xml(archive, "xl/worksheets/sheet1.xml")
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared = ["".join(si.itertext()) for si in _xml(archive, "xl/sharedStrings.xml")]
    for row in sheet.findall(".//{*}row"):
        if row.get("r") == "1":
            continue
        fields = {}
        for cell in row.findall("{*}c"):
            column = cell.get("r", "")[:1]
            text = cell.findtext("{*}v", "")
            if cell.get("t") == "s":
                text = shared[int(text)]
            fields[column] = text
            if column == "F":
                link = re.fullmatch(r'HYPERLINK\("([^"]+)","打开原件"\)', cell.findtext("{*}f", ""), re.I)
                if not link:
                    raise ValueError("无法识别课件索引中的原件链接")
                fields[column] = link[1]
        if not fields:
            continue
        file = _local(fields["F"])
        batch = file.parent.parent.parent
        if (file.name != fields["I"] or file.parent.parent.name != fields["A"]
                or batch.name not in {"期末教师课件_20261203", "期末教师课件_20261206", "期末教师课件_20261210"}
                or not file.resolve().is_relative_to(batch.resolve())):
            raise ValueError("课件链接与文件名或课程不符")
        day = date(1899, 12, 30) + timedelta(days=int(float(fields["G"])))
        yield file, day.isoformat(), fields


def _classify(name):
    stem = Path(name).stem
    number = re.search(r"(lab(?:s|oratory)?|实验|chapter|ch|第|tutorial|作业)[\s_-]*0*(\d+(?:\.\d+)?)", stem, re.I)
    label = ""
    if number:
        key, n = number[1].lower(), number[2]
        if key in {"实验", "lab", "labs", "laboratory"}:
            label = f"实验 {n}"
        elif key in {"tutorial", "作业"}:
            label = f"习题 {n}"
        else:
            label = f"第 {n} 章"
    elif match := re.match(r"(\d+\.\d+)", stem):
        label = f"第 {match[1]} 节"
    elif match := re.match(r"(\d{1,2})[-_]", stem):
        label = f"第 {match[1]} 讲"
    if stem.casefold() == "sevenseg":
        return "测试向量", "实验 4", "七段数码管测试向量"
    types = (
        ("习题答案", r"答案|解答|answer|solution"),
        ("论文要求", r"论文|essay"),
        ("提交说明", r"提交说明|提交通知|submission"),
        ("实验指南", r"实验指南|lab[ _-]*guide|实验指导"),
        ("测试向量", r"测试向量|test[ _-]*vector"),
        ("作业要求", r"作业|homework|assignment|任务书|报告要求"),
        ("实验讲义", r"实验|lab\d|lab[ _-]"),
        ("复习资料", r"复习|review|考纲|考试范围"),
        ("习题", r"练习|试题|真题|习题|exercise|tutorial"),
        ("课堂课件", r"课件|讲义|chapter|ch\d|lecture|\.pptx?$"),
        ("图片资料", r"\.(png|jpe?g|webp|bmp)$"),
    )
    category = next((t for t, pattern in types if re.search(pattern, name, re.I)), "其他资料")
    if complex_slide(name):
        category = "课堂课件"
    return category, label, stem.replace("_", " ").strip() or name


def _fingerprint(file, previous):
    if not file or not file.is_file():
        return "", 0, 0
    stat = file.stat()
    size, stamp = stat.st_size, stat.st_mtime_ns
    if previous and (previous["size"], previous["stamp"]) == (size, stamp):
        return previous["digest"], size, stamp
    with file.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = file.stat()
    if (after.st_size, after.st_mtime_ns) != (size, stamp):
        raise OSError("文件写入中，请在落盘后重试")
    return digest, size, stamp


def _public(row):
    item = dict(row)
    item["group"] = item.pop("group_name")
    item["state"] = "pending" if not item["path"] else "missing"
    if item["path"]:
        try:
            file = Path(item["path"])
            if file.is_file() and (not item["digest"] or (
                    file.stat().st_size == item["size"] and _fingerprint(file, item)[0] == item["digest"])):
                item["state"] = "ready"
        except OSError:
            pass
    for key in ("digest", "size", "stamp"):
        del item[key]
    return item


class Library:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.execute("""CREATE TABLE IF NOT EXISTS materials(
            id TEXT PRIMARY KEY, course TEXT, category TEXT, chapter TEXT, title TEXT,
            name TEXT, path TEXT, ext TEXT, version TEXT, at TEXT, source TEXT,
            group_name TEXT, sender TEXT, task_id TEXT, digest TEXT, size INTEGER, stamp INTEGER
        )""")
        for column in ("path", "digest", "name"):
            db.execute(f"CREATE INDEX IF NOT EXISTS materials_{column} ON materials({column})")

    def get(self, id):
        row = self.db.execute("SELECT * FROM materials WHERE id=?", (id,)).fetchone()
        return _public(row) if row else None

    def items(self):
        return [_public(item) for item in self.db.execute("SELECT * FROM materials ORDER BY at DESC,rowid")]

    def link(self, id, task_id):
        self.db.execute("UPDATE materials SET task_id=? WHERE id=?", (str(task_id or ""), id))
        return self.get(id)

    def seed(self, xlsx_path):
        """Import the local, trusted workbook once per path. Return new row count."""
        added = 0
        for file, day, fields in _index_rows(xlsx_path):
            if self._path_row(str(file)):
                continue
            entry = self.add(file, course=fields["A"], at=day, source="教师课件索引")
            self.db.execute("""UPDATE materials SET category=?, chapter=?, title=?, version=?
                                WHERE id=?""", (fields["B"], fields["C"], fields["D"],
                                               fields.get("H", ""), entry["id"]))
            added += 1
        return added

    def _path_row(self, path):
        return self.db.execute("SELECT * FROM materials WHERE path=? ORDER BY rowid DESC LIMIT 1",
                               (path,)).fetchone() if path else None

    def _pending(self, name, course, group, task_id):
        candidates = self.db.execute("""SELECT * FROM materials WHERE path='' AND name=? COLLATE NOCASE
            AND (course='' OR ?='' OR course=?) AND (group_name='' OR ?='' OR group_name=?)
            AND (task_id='' OR ?='' OR task_id=?)""", (name, course, course, group, group, task_id, task_id)).fetchall()
        return candidates[0] if len(candidates) == 1 else None

    def _version(self, name, course, digest):
        if not digest:
            return ""
        variants = self.db.execute("""SELECT id FROM materials WHERE name=? COLLATE NOCASE
            AND course=? AND digest<>'' AND digest<>? ORDER BY rowid""", (name, course, digest)).fetchall()
        if not variants:
            return ""
        self.db.execute("UPDATE materials SET version='同名异版 1' WHERE id=? AND version=''",
                        (variants[0]["id"],))
        return f"同名异版 {len(variants) + 1}"

    def add(self, path, course="", group="", sender="", at="", task_id="", name="", source=""):
        file = _local(path) if path else None
        path = str(file) if file else ""
        name = os.path.basename(name or path).strip()
        if not name or name in {".", ".."}:
            raise ValueError("资料需要提供文件名")
        hints = " ".join([group, name, str(file.parent) if file else ""])
        course = course or next((c for c, pattern in COURSES if re.search(pattern, hints, re.I)), "")
        previous = self._path_row(path)
        digest, size, stamp = _fingerprint(file, previous)
        pending = self._pending(name, course, group, task_id)
        if not pending and file:
            matches = [r for r in self.db.execute("SELECT * FROM materials WHERE path=''")
                       if download_key(r["name"]) == download_key(name)
                       and (not course or not r["course"] or r["course"] == course)
                       and (not group or not r["group_name"] or r["group_name"] == group)
                       and (not task_id or not r["task_id"] or r["task_id"] == task_id)]
            if len(matches) == 1:
                pending = matches[0]
        if pending:
            course = course or pending["course"]
        same = previous if previous and (not digest or previous["digest"] in ("", digest)) else None
        if not same and digest:
            same = self.db.execute("""SELECT * FROM materials WHERE digest=?
                AND (course='' OR ?='' OR course=?) ORDER BY rowid LIMIT 1""", (digest, course, course)).fetchone()
        if same:
            if not digest or (same["path"] != path and _public(same)["state"] == "ready"):
                path, digest, size, stamp = (same[k] for k in ("path", "digest", "size", "stamp"))
            if pending:
                task_id = task_id or pending["task_id"]
                group = group or pending["group_name"]
                sender = sender or pending["sender"]
                self.db.execute("DELETE FROM materials WHERE id=?", (pending["id"],))
        existing = same or pending
        if existing:
            version = existing["version"] or self._version(existing["name"], course, digest)
            self.db.execute("""UPDATE materials SET path=?, digest=?, size=?, stamp=?,
                course=COALESCE(NULLIF(course,''),?), group_name=COALESCE(NULLIF(group_name,''),?),
                sender=COALESCE(NULLIF(sender,''),?), task_id=COALESCE(NULLIF(?,''),task_id),
                source=COALESCE(NULLIF(source,''),?), version=? WHERE id=?""",
                (path, digest, size, stamp, course, group, sender, str(task_id or ""), source, version, existing["id"]))
            return self.get(existing["id"])
        category, chapter, title = _classify(name)
        key = uuid.uuid4().hex
        if not at:
            at = datetime.now(BEIJING).isoformat(timespec="seconds")
        version = self._version(name, course, digest)
        self.db.execute("""INSERT INTO materials VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, course, category, chapter, title, name, path, Path(name).suffix[1:].lower(),
             version, str(at), source, group, sender, str(task_id or ""), digest, size, stamp))
        return self.get(key)
