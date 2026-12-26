"""只访问启动时选定的数据根，按工程校验路径、图片版本和定稿。"""

import hashlib
import json
import ntpath
import os
import stat
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from PIL import Image

from .protocol import OperationError


def is_redirect(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def project_path(value, *, directory=False, allow_missing=False):
    """按输入逐级检查，不能先 resolve 抹去原工程或跳转点。"""
    parts = PureWindowsPath(value).parts
    if (
        len(parts) >= 2
        and parts[0] == "projects"
        and (len(parts) == 2 if directory else len(parts) >= 3)
        and not any(
            p in (".", "..")
            or ":" in p
            or p.endswith((" ", "."))
            or (
                ntpath.isreserved(p)
                if hasattr(ntpath, "isreserved")
                else PureWindowsPath(p).is_reserved()
            )
            for p in parts
        )
    ):
        path = Path.cwd().resolve()
        for part in parts:
            path /= part
            if is_redirect(path):
                break
        else:
            if directory and (not path.exists() or path.is_dir()):
                return path
            if not directory and (path.is_file() or (allow_missing and not path.exists())):
                return path
    raise OperationError(
        "invalid_path",
        "project",
        "请指定单个工程内的实际路径",
        "从 projects/片名 开始，检查文件与目录跳转",
    )


def read_record(path):
    def unique(pairs):
        fields = {}
        for name, value in pairs:
            if name in fields:
                raise ValueError(f"文件重复登记 {name}，请明确保留哪一项")
            fields[name] = value
        return fields

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def fingerprint(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def occupied(path: Path):
    return OperationError(
        "output_exists",
        "save",
        f"已有文件 {path}",
        "核对原文件，另存请指定新位置",
        file_exists=str(path),
    )


def publish_new(temp: Path, out: Path):
    try:
        if os.name == "nt":
            temp.rename(out)
        else:
            os.link(temp, out)
    except FileExistsError as exc:
        raise occupied(out) from exc


def write_record(path: Path, data: dict, *, create=False):
    with TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "record.json"
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
        if create:
            publish_new(temp, path)
        else:
            temp.replace(path)


@contextmanager
def record_lock(record: Path):
    """同一任务的写操作串行化，进程退出时由系统释放锁。"""
    import tempfile

    # 锁位于系统临时目录，任务文件可以原子替换。
    key = hashlib.sha256(os.path.normcase(str(record.resolve())).encode()).hexdigest()
    lock = Path(tempfile.gettempdir()) / f"title-cover-{key}.lock"
    if os.name == "nt":
        import msvcrt

        with open(
            lock, "a+b", opener=lambda p, flags: os.open(p, flags | os.O_TEMPORARY)
        ) as stream:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        with lock.open("a+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield


def inspect_cover(picture, expected):
    """按显示方向测量实图。通过后按原件保存，不改用户图片。"""
    try:
        with Image.open(picture, formats=["JPEG", "PNG", "WEBP"]) as image:
            image.verify()
        with Image.open(picture, formats=["JPEG", "PNG", "WEBP"]) as image:
            image.load()
            w, h = image.size
            if image.getexif().get(274, 1) in (5, 6, 7, 8):
                w, h = h, w
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise OperationError("invalid_media", "decode", f"无法解码 {picture.name}",
                             "核对原图并使用 JPEG、PNG 或 WebP") from exc
    ratio = Fraction(w, h)
    actual = f"{ratio.numerator}:{ratio.denominator}"
    if expected != actual:
        raise OperationError("invalid_media", "prepare", f"{picture.name} 登记为 {expected}，实际为 {actual}",
                             "核对封面宽高比")
    return w, h
