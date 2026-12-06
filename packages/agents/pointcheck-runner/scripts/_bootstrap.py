"""所有脚本共用的路径引导，沿用 M0 的免安装形状。

不装任何 munk 包：把仓库的 src 和每个 packages/*/*/src 塞进 sys.path，改它的源码就是
运行中的代码（LOCAL_PATCHES.md 记着改动）。仓库根按"往上找同时含 src/munk 与 packages
的目录"确定，而不是写死第几层父目录——包挪位置或换机器都不用改脚本。

产物一律落 `<repo>/.munk/pointcheck/`：上游 `.gitignore` 已经忽略 `.munk/`，
所以日志和截图（像素里有附近 SSID）不会进版本库，不用改它的 gitignore。
"""
from __future__ import annotations

import glob
import os
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
SRC_DIR = PACKAGE / "src"


def repo_root() -> Path:
    override = (os.environ.get("MUNK_REPO") or "").strip()
    if override:
        return Path(override).resolve()
    for candidate in (PACKAGE, *PACKAGE.parents):
        if (candidate / "src" / "munk").is_dir() and (candidate / "packages").is_dir():
            return candidate
    raise RuntimeError("找不到 Munk 仓库根（需同时有 src/munk 与 packages），请设 MUNK_REPO")


def work_dir() -> Path:
    return repo_root() / ".munk" / "pointcheck"


def repo_pythonpath() -> str:
    return ";".join(_candidate_paths())


def bootstrap_repo_paths() -> list[str]:
    added = [p for p in _candidate_paths() if p not in sys.path]
    sys.path[:0] = added
    return added


def _candidate_paths() -> list[str]:
    paths = [str(SRC_DIR.resolve()), str((repo_root() / "src").resolve())]
    paths += [str(Path(p)) for p in glob.glob(str(repo_root() / "packages" / "*" / "*" / "src"))]
    seen: list[str] = []
    for path in paths:
        if Path(path).is_dir() and path not in seen:
            seen.append(path)
    return seen
