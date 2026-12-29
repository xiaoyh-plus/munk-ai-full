from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from munk.runtime_distribution.build_env_state import run_command

# PyPI 在部分网络里取不动或取得极慢；镜像只换 index，版本继续由 uv.lock 钉，官方 index 留在后面兜底。
PYPI_MIRROR_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"
PYPI_OFFICIAL_INDEX_URL = "https://pypi.org/simple"

# 兜底只在抛异常时触发，所以"连得上但取不动"必须是失败而不是无限等：
# 连接 15 秒不成就换下一颗源，持续 30 秒低于 16 KiB/s 也算 stalled。
CURL_CONNECT_TIMEOUT_SECONDS = "15"
CURL_SPEED_LIMIT_BYTES_PER_SECOND = "16384"
CURL_SPEED_TIME_SECONDS = "30"
# urllib 那条腿没有"低速即断"的语义，只能给单次 socket 操作设上限；取件是流式写盘，
# 所以 30 秒读不到下一段数据就抛，落进 download_first_available 的兜底。
URLOPEN_TIMEOUT_SECONDS = 30


def run_package_command(*, command: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    """包索引按镜像先、官方兜整条重跑。

    uv 不会在一颗 index 连不上时改投另一颗（实测死 host 直接失败退出），所以次序只能我们自己试。
    `PIP_INDEX_URL` 一起给：`python -m build` 的隔离环境用 pip，不吃 uv 的 index 旗标。
    """
    failures: list[str] = []
    for index_url in (PYPI_MIRROR_INDEX_URL, PYPI_OFFICIAL_INDEX_URL):
        attempt_env = os.environ.copy() if env is None else dict(env)
        attempt_env["PIP_INDEX_URL"] = index_url
        try:
            run_command([*command, "--default-index", index_url], cwd=cwd, env=attempt_env)
            return
        except subprocess.CalledProcessError as exc:
            failures.append(f"{index_url}: exit={exc.returncode}")
    raise RuntimeError(f"every package index failed for {command[1:4]}:\n" + "\n".join(failures))


def normalize_extracted_root(extract_root: Path) -> Path:
    children = [child for child in extract_root.iterdir() if child.name != "__MACOSX"]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return extract_root


def extract_tar_archive(archive: tarfile.TarFile, destination: Path) -> None:
    # Prefer the safer filter on newer Python, while keeping compatibility with 3.10/3.11.
    try:
        archive.extractall(destination, filter="data")
    except TypeError:
        archive.extractall(destination)


def extract_archive(*, archive_path: Path, destination_dir: Path, temp_prefix: str, error_prefix: str) -> None:
    if destination_dir.exists():
        shutil.rmtree(destination_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=temp_prefix) as temp_dir:
        temp_path = Path(temp_dir)
        if archive_path.name.endswith((".tar.gz", ".tgz")):
            with tarfile.open(archive_path, mode="r:gz") as archive:
                extract_tar_archive(archive, temp_path)
        elif archive_path.name.endswith(".tar.xz"):
            with tarfile.open(archive_path, mode="r:xz") as archive:
                extract_tar_archive(archive, temp_path)
        elif archive_path.suffix == ".zip":
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(temp_path)
        else:
            raise RuntimeError(f"unsupported {error_prefix} archive format: {archive_path}")
        extracted = normalize_extracted_root(temp_path)
        for child in extracted.iterdir():
            target = destination_dir / child.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            shutil.move(str(child), str(target))


def download_with_proxy_support(*, url: str, destination: Path) -> None:
    if curl_available():
        try:
            download_with_curl(url=url, destination=destination)
            return
        except RuntimeError as exc:
            print(f"warning: curl download failed, falling back to urllib: {exc}")
    download_file_with_detected_proxy(url=url, destination=destination)


def download_first_available(*, urls: list[str], destination: Path) -> Path:
    """按给定顺序试源，第一个拿到的胜出：国内镜像排前面，官方源只做兜底。"""
    failures: list[str] = []
    for url in urls:
        try:
            download_with_proxy_support(url=url, destination=destination)
            return destination
        except RuntimeError as exc:
            destination.unlink(missing_ok=True)
            failures.append(f"{url}: {exc}")
    joined = "\n".join(failures)
    raise RuntimeError(f"every download source failed for {destination.name}:\n{joined}")


def curl_available() -> bool:
    return shutil.which("curl") is not None


def download_with_curl(*, url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f"{destination.name}.",
        suffix=".download",
        dir=destination.parent,
        delete=False,
    ) as temp_file:
        temp_path = Path(temp_file.name)
    command = [
        "curl",
        "--fail",
        "--location",
        "--silent",
        "--show-error",
        "--connect-timeout",
        CURL_CONNECT_TIMEOUT_SECONDS,
        "--speed-limit",
        CURL_SPEED_LIMIT_BYTES_PER_SECOND,
        "--speed-time",
        CURL_SPEED_TIME_SECONDS,
        "--output",
        str(temp_path),
        url,
    ]
    try:
        subprocess.run(command, check=True, env=os.environ.copy())  # noqa: S603
        temp_path.replace(destination)
    except (OSError, subprocess.CalledProcessError) as exc:
        temp_path.unlink(missing_ok=True)
        raise RuntimeError(f"url={url} error={exc}") from exc


def load_json_with_detected_proxy(url: str) -> object:
    proxies = urllib.request.getproxies_environment()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "munk-runtime-builder/1.0"},
    )
    try:
        with opener.open(request, timeout=URLOPEN_TIMEOUT_SECONDS) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        proxy_summary = format_proxy_summary(proxies)
        raise RuntimeError(f"url={url} proxies={proxy_summary} error={exc}") from exc


def download_file_with_detected_proxy(*, url: str, destination: Path) -> None:
    proxies = urllib.request.getproxies_environment()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "munk-runtime-builder/1.0"},
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f"{destination.name}.",
        suffix=".download",
        dir=destination.parent,
        delete=False,
    ) as temp_file:
        temp_path = Path(temp_file.name)
    try:
        with opener.open(request, timeout=URLOPEN_TIMEOUT_SECONDS) as response, temp_path.open("wb") as handle:  # noqa: S310
            shutil.copyfileobj(response, handle)
        temp_path.replace(destination)
    except (urllib.error.URLError, OSError) as exc:
        temp_path.unlink(missing_ok=True)
        proxy_summary = format_proxy_summary(proxies)
        raise RuntimeError(f"url={url} proxies={proxy_summary} error={exc}") from exc


def format_proxy_summary(proxies: dict[str, str]) -> str:
    if not proxies:
        return "none"
    return ",".join(f"{scheme}={value}" for scheme, value in sorted(proxies.items()))
