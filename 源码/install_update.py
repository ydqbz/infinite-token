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


def cleanup_finished(directory):
    """Remove only the two known leftovers of a completed, recovered transaction."""
    directory = Path(directory)
    for stage in directory.glob(STAGE_PREFIX + "*"):
        try:
            if stage.is_symlink() or stage.resolve().parent != directory.resolve():
                continue
            names = {file.name for file in stage.iterdir()}
            if "finished" in names and names <= {WORKER, "finished"}:
                (stage / WORKER).unlink(missing_ok=True)
                (stage / "finished").unlink()
                stage.rmdir()
        except OSError:
            pass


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
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=exe.parent))
    proc = None
    try:
        _extract(archive, expected_sha256, stage)
        worker = Path(__file__).resolve().parent / "native-host" / WORKER
        shutil.copyfile(worker, stage / WORKER)
        job = dict(target=exe.name, version=version, data=str(Path(data_dir).resolve()),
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
