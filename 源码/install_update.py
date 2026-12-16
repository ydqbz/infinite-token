"""Prepare a verified portable release on the program volume before handing off."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

STAGE_PREFIX = ".infinite-token-update-"
PROGRAM = "Infinite Token.exe"
NOTICES = ("LICENSE", "第三方许可.txt", "版本说明.md", "使用说明.md")
WORKER = "InfiniteToken.Update.exe"
MAX_ARCHIVE = 128 * 1024 * 1024
MAX_PROGRAM = 256 * 1024 * 1024
VERSION_FOLDER = re.compile(r"V[0-9]+\.[0-9]+\.[0-9]+")


def cleanup_previous(data_dir, version):
    """After a verified upgrade, discard only recognizable older updater files."""
    from updates import RELEASES, version_key

    def ordinary(path, directory):
        info = path.lstat()
        if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return None
        if directory:
            return info if stat.S_ISDIR(info.st_mode) else None
        return info if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else None

    def known_notes(path, previous):
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or set(doc) != {"version", "notes"} or doc["version"] != previous:
            return False
        notes = doc["notes"]
        return (isinstance(notes, list) and bool(notes)
                and all(isinstance(note, dict) and set(note) == {"version", "body", "url"}
                        and isinstance(note["body"], str) and isinstance(note["version"], str)
                        and version_key(note["version"]) <= version_key(previous)
                        and note["url"] == RELEASES + "/tag/v" + note["version"] for note in notes)
                and notes[0]["version"] == previous)

    def known_archive(path, previous):
        with zipfile.ZipFile(path) as package:
            files = package.infolist()
            if len(files) != 4 or set(package.namelist()) != {PROGRAM, "LICENSE", "第三方许可.txt", "版本说明.md"}:
                return False
            for item in files:
                limit = MAX_PROGRAM if item.filename == PROGRAM else 4 * 1024 * 1024
                if (stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG) or item.flag_bits & 1
                        or not 0 < item.file_size <= limit):
                    return False
            # Match the embedded Windows resource, never execute or extract this old package.
            with package.open(PROGRAM) as exe:
                header = exe.read(2 * 1024 * 1024)
            pe = int.from_bytes(header[60:64], "little")
            return (header.startswith(b"MZ") and header[pe:pe + 4] == b"PE\0\0"
                    and "ProductName\0\0Infinite Token\0".encode("utf-16le") in header
                    and ("ProductVersion\0" + previous + "\0").encode("utf-16le") in header
                    and package.testzip() is None)

    removed = []
    try:
        root, current = Path(data_dir), version_key(version)
        if not ordinary(root, True):
            return []
    except (TypeError, ValueError, OSError):
        return []
    for name, pattern, limit, validate in (
            ("更新缓存", r"Infinite-Token-v([0-9.]+)-Windows-x64\.zip", MAX_ARCHIVE, known_archive),
            ("更新说明", r"([0-9.]+)\.json", 4 * 1024 * 1024, known_notes)):
        folder = root / name
        try:
            if not ordinary(folder, True):
                continue
            for path in folder.iterdir():
                match = re.fullmatch(pattern, path.name)
                if not match:
                    continue
                try:
                    info = ordinary(path, False)
                    if not info or not 0 < info.st_size <= limit or version_key(match[1]) >= current:
                        continue
                    if not validate(path, match[1]):
                        continue
                    # A concurrent download or replacement is not the file we checked.
                    now = ordinary(path, False)
                    if (now and os.path.samestat(info, now) and info.st_size == now.st_size
                            and info.st_mtime_ns == now.st_mtime_ns and ordinary(folder, True) and ordinary(root, True)):
                        path.unlink()
                        removed.append(path.relative_to(root).as_posix())
                except Exception:
                    # Corrupt, unfamiliar or locked caches never prevent a working version from starting.
                    continue
        except OSError:
            continue
    return removed


def cleanup_finished(directory):
    """Remove only the two known leftovers of a completed, recovered transaction."""
    directory = Path(directory)
    _clean_stages(directory, "")
    if VERSION_FOLDER.fullmatch(directory.name):
        _clean_stages(directory.parent, directory.name)


def _clean_stages(directory, owner):
    for stage in directory.glob(STAGE_PREFIX + ("V*.*.*-*" if owner else "*")):
        try:
            if (stage.is_symlink() or stage.is_junction() or not stage.is_dir()
                    or stage.resolve().parent != directory.resolve()):
                continue
            names = {file.name for file in stage.iterdir()}
            if "finished" in names and names <= {WORKER, "finished"}:
                marker = stage / "finished"
                if (marker.is_symlink() or (stage / WORKER).is_symlink() or marker.stat().st_size > 128
                        or marker.read_text("utf-8") not in ((owner,) if owner else ("", "1"))):
                    continue
                (stage / WORKER).unlink(missing_ok=True)
                marker.unlink()
                stage.rmdir()
        except (OSError, ValueError):
            pass


def stage_location(exe, data_dir, version):
    """Only the default portable layout in a version-named folder follows the version."""
    root = exe.parent
    name = "V" + version
    if (exe.name == PROGRAM and VERSION_FOLDER.fullmatch(root.name) and root.name != name
            and Path(data_dir).resolve() == root / "数据"):
        if not VERSION_FOLDER.fullmatch(name):
            raise ValueError("目标版本号无效")
        if os.path.lexists(root.with_name(name)):
            raise FileExistsError("目标目录" + name + "已存在，未覆盖已有文件")
        # A running Windows worker inside the old folder prevents renaming it.
        return root.parent, STAGE_PREFIX + name + "-", root.name
    return root, STAGE_PREFIX, ""


def _extract(archive, digest, stage):
    if not re.fullmatch(r"[a-fA-F0-9]{64}", digest or ""):
        raise ValueError("缺少有效的安装包校验值")
    with Path(archive).open("rb") as source:
        if os.fstat(source.fileno()).st_size > MAX_ARCHIVE:
            raise ValueError("安装包过大")
        if not hmac.compare_digest(hashlib.file_digest(source, "sha256").hexdigest(), digest.lower()):
            raise ValueError("安装包SHA-256校验未通过")
        source.seek(0)
        with zipfile.ZipFile(source) as package:
            entries = package.infolist()
            names = [entry.filename for entry in entries]
            if (PROGRAM not in names or len(names) != len(set(names))
                    or not set(names) <= {PROGRAM, *NOTICES}):
                raise ValueError("安装包文件清单不匹配")
            for entry in entries:
                name = entry.filename
                limit = MAX_PROGRAM if name == PROGRAM else 4 * 1024 * 1024
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (mode not in (0, stat.S_IFREG) or entry.flag_bits & 1
                        or not 0 < entry.file_size <= limit):
                    raise ValueError("安装包内文件不符合要求")
                with package.open(entry) as src, (stage / name).open("xb") as target:
                    shutil.copyfileobj(src, target, length=1024 * 1024)
                    target.flush()
                    os.fsync(target.fileno())
    with (stage / PROGRAM).open("rb") as binary:
        if binary.read(2) != b"MZ":
            raise ValueError("安装包未包含Windows可执行程序")


def start_install(archive, expected_sha256, version, data_dir, restart_args=None):
    """Returns only after the independent worker is waiting for this process to exit."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise RuntimeError("自动安装需要Windows便携版")
    version = version.removeprefix("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("目标版本号无效")
    exe = Path(sys.executable).resolve()
    cleanup_finished(exe.parent)
    parent, prefix, folder = stage_location(exe, data_dir, version)
    stage = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    proc = None
    try:
        _extract(archive, expected_sha256, stage)
        worker = Path(__file__).resolve().parent / "native-host" / WORKER
        shutil.copyfile(worker, stage / WORKER)
        job = dict(target=exe.name, version=version, folder=folder, data=str(Path(data_dir).resolve()),
                   parent=os.getpid(), cwd=os.getcwd(),
                   args=list(sys.argv[1:] if restart_args is None else restart_args))
        (stage / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf8")
        proc = subprocess.Popen([str(stage / WORKER)], cwd=stage,
                                env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(120):
            if (stage / "ready").is_file():
                return
            if proc.poll() is not None:
                break
            time.sleep(.1)
        raise RuntimeError("更新器未取得安装锁，请关闭其他实例后重试")
    except Exception:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        shutil.rmtree(stage, ignore_errors=True)
        raise
