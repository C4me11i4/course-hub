"""Scoped, event-driven recovery for already downloaded course materials."""
import hashlib
import os
import shutil
import stat
import tempfile
from datetime import datetime
from pathlib import Path
from zipfile import is_zipfile

from .core import BJ, EXT
from .library import complex_slide, download_key
from .qqcache import KEEP, allowed, moment


def plain(info):
    return not (stat.S_ISLNK(info.st_mode) or
                getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe_folder(path):
    return path.is_absolute() and plain(path.lstat()) and path.is_dir() and path.resolve(strict=True) == path


def pending_names(data, cfg, platform=None):
    """Use only recent, still authorized file cards. Never resolve a tie by row order."""
    found = {}
    if not cfg.get('enabled'):
        return found
    with data.lock:
        rows = data.db.execute("SELECT * FROM materials WHERE path='' AND source IN ('QQ','微信')").fetchall()
    cutoff = datetime.now(BJ) - KEEP
    for record in rows:
        row = dict(record)
        row['group'] = row['group_name']
        if platform and platform != row['source']:
            continue
        if not allowed(row, cfg) or row['course'] != record['course']:
            continue
        try:
            if moment(row['at']) < cutoff:
                continue
        except (ValueError, TypeError):
            continue
        found.setdefault(download_key(row['name']), []).append(row)
    return found


def match(name, pending, cfg=None):
    if (not name or name.startswith(('~', '.')) or len(name) > 240 or
            Path(name).suffix[1:].lower() not in EXT):
        return None
    cards = pending.get(download_key(name), [])
    if cards:
        return cards[0] if len(cards) == 1 else None
    # An explicitly enabled exception for one recognizable course series.
    # A filename alone cannot prove who sent it or that it came from QQ.
    if cfg and cfg.get('enabled') and cfg.get('downloadWatch') and complex_slide(name):
        courses = {r['course'] for r in cfg['rules'] if r['source'] in ('QQ','任意')
                   and r['course'].startswith('复变函数') and not r.get('senders')}
        if len(courses) == 1:
            return dict(course=courses.pop(), source='本机下载 · 课件名匹配')


def candidates(root, pending, cfg=None):
    """One level only. Check the basename before requesting metadata or opening data."""
    if not safe_folder(root):
        raise OSError('资料目录不可用')
    with os.scandir(root) as entries:
        for entry in entries:
            candidate = match(entry.name, pending, cfg)
            if not candidate:
                continue
            try:
                # Windows DirEntry.stat can report st_nlink=0 for ordinary files.
                info = os.lstat(entry.path)
            except FileNotFoundError:
                continue
            if not plain(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                continue
            if not 0 < info.st_size <= 1024**3:
                continue
            if candidate.get('at'):
                arrival = max(info.st_mtime, getattr(info,'st_birthtime',info.st_ctime))
                if arrival < moment(candidate['at']).timestamp() - 180:
                    continue
            yield Path(entry.path), candidate


def course_files(root):
    """Only dedicated course folders are recursive. Never descend into reparse points."""
    if not safe_folder(root):
        raise OSError('课程目录不可用')
    stack = [root]
    while stack:
        folder = stack.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.startswith(('.', '~')):
                    continue
                try:
                    info = os.lstat(entry.path)
                except FileNotFoundError:
                    continue
                if not plain(info):
                    continue
                path = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    stack.append(path)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and path.suffix[1:].lower() in EXT:
                    yield path


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').digest()


def archive(file, folder):
    """Keep the download intact. Never replace a different edition in the course folder."""
    before = file.lstat()
    if (not plain(before) or before.st_nlink != 1 or file.resolve(strict=True) != file or
            not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 1024**3):
        raise OSError('请检查下载文件')
    if file.suffix.lower() == '.pdf':
        with file.open('rb') as stream:
            if not stream.read(8).startswith(b'%PDF-'):
                raise OSError('PDF 尚未下载完整')
            stream.seek(max(0, before.st_size - 4096))
            if b'%%EOF' not in stream.read():
                raise OSError('PDF 尚未下载完整')
    if file.suffix.lower() in ('.pptx', '.docx', '.xlsx', '.zip') and not is_zipfile(file):
        raise OSError('压缩文件尚未下载完整')
    if not folder:
        return file
    if not safe_folder(folder):
        raise OSError('课程归档目录不可用')
    key = digest(file)
    target = folder / file.name
    # QQ may assign a fresh "(1)" suffix to identical re-downloads.
    for existing in folder.iterdir():
        if download_key(existing.name) != download_key(file.name):
            continue
        info = existing.lstat()
        if (plain(info) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                info.st_size == before.st_size and digest(existing) == key):
            return existing
    for number in range(2, 102):
        if not target.exists():
            break
        if not plain(target.lstat()) or not target.is_file() or target.stat().st_nlink != 1:
            raise OSError('归档文件名冲突')
        target = folder / f'{file.stem} ({number}){file.suffix}'
    else:
        raise OSError('同名资料过多')
    with tempfile.NamedTemporaryFile(dir=folder, prefix='.incoming-', suffix='.part', delete=False) as out:
        temp = Path(out.name)
        try:
            with file.open('rb') as src:
                shutil.copyfileobj(src, out, 1024 * 1024)
        except BaseException:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        after = file.lstat()
        if (after.st_size != before.st_size or before.st_mtime_ns != after.st_mtime_ns
                or not os.path.samestat(before, after) or digest(temp) != key):
            raise OSError('文件仍在写入')
        if os.name == 'nt':
            temp.rename(target)  # Windows rename fails if the destination already exists.
        else:
            os.link(temp, target)
        return target
    finally:
        temp.unlink(missing_ok=True)
