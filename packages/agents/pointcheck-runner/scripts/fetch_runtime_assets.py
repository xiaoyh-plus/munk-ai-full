"""起服务之前，把两份"运行期才用、又不进仓"的产物取到位：`detect.onnx` 与钉版 platform-tools。

上游把下载都做成了函数，但只在**打离线包**时调它们：`pip install -e` 不带模型也不带 adb，`munk doctor --fix`
对 adb 只报不修（`scripts/doctor.py` 的 `_apply_fixes` 只装 Playwright Chromium）。于是缺件要等到 run 的
context prepare 才露出来——`[ONNXRuntimeError] 3 NO_SUCHFILE ... detect.onnx`——而那时规划那一发可能已经烧过
token。取件事属于准备阶段，就在这里做完。

两份源都是上游自己的：模型走 `packages/shared/perception-sdk-full/build_helpers.py` 的 `prepare_icon_model`，
adb 走 `munk.runtime_distribution.build_env.install_android_platform_tools`。本脚本不自己下东西、不自己算 sha，
只决定**先试哪个源**并把结论说成人话。adb 默认先试国内镜像、官方源只做兜底：正确性与顺序无关（上游照旧校
sha256 与 `source.properties` 的 `Pkg.Revision`，镜像钉又被 `assert_mirror_matches_upstream` 挡住漂移），
而 `dl.google.com` 在国内"慢但不失败"时上游那条 curl 没有任何时限，会把 setup 卡成一小时——所以把快的那个
写成默认，而不是让每台机器的操作者记一个参数。

    python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py             # 两份都取，已到位就跳过
    python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py --check     # 只量不联网（check_env 用）
    python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py --mirror  # 只用镜像：官方源慢到不能等时，连兜底那一发也不发
    python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py --embed-model  # 开着知识后处理才补这 91 MB
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
from pathlib import Path
from typing import Any

import _bootstrap

REPO = _bootstrap.repo_root()
VERSION_CONFIG = REPO / "config" / "build" / "runtime-version.json"
MIRROR_CONFIG = _bootstrap.PACKAGE / "config" / "android-platform-tools-cn.json"
PERCEPTION_PKG = REPO / "packages" / "shared" / "perception-sdk-full"
# adb 取件落点必须就是上游开发态布局找的那个目录（runtime_distribution/resolver.py 的 _default_development_adb_path），
# 它在 .gitignore 里，所以取件缓存也放这棵被忽略的树下。
ADB_ROOT = REPO / "android-adb"
DOWNLOAD_DIR = ADB_ROOT / "downloads"

# 上游的取件函数都在 munk 包里，`--check` 也要用它们，所以在没装包的机器上先把源码路径铺好。
_bootstrap.bootstrap_repo_paths()


class AssetError(RuntimeError):
    """一条能直接念给操作者听的失败：说清缺哪份、为什么、下一步敲什么。"""


def host_platform() -> str:
    return {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system()) or ""


def icon_model_path() -> Path:
    return PERCEPTION_PKG / "src" / "munk_perception_full" / "resources" / "models" / "detect" / "detect.onnx"


def layout_adb(target: str) -> Path:
    return ADB_ROOT / target / "platform-tools" / ("adb.exe" if target == "windows" else "adb")


def _fetch_hint(*extra: str) -> str:
    """把修复命令写成操作者能直接粘的一行，解释器用装好依赖的那个 venv。"""
    venv = REPO / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    script = Path(__file__).resolve().relative_to(REPO)
    return " ".join((str(venv if venv.is_file() else Path(sys.executable)), str(script), *extra))


def _pinned_icon_model() -> dict[str, Any]:
    payload = json.loads(VERSION_CONFIG.read_text(encoding="utf-8"))
    model = payload.get("icon_detect_model") if isinstance(payload, dict) else None
    if not isinstance(model, dict):
        raise AssetError(f"{VERSION_CONFIG.relative_to(REPO)} 里没有 icon_detect_model 这一段")
    return model


def _sha_matches(path: Path, expected: str) -> bool:
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected.strip().lower()


def check_icon_model() -> tuple[bool, str]:
    """件在不在，且**是不是钉的那一份**——只 `exists()` 会把半截下载当成有。"""
    pin = _pinned_icon_model()
    path = icon_model_path()
    if not path.is_file():
        return False, f"缺 {path.relative_to(REPO)}：run 会在 context prepare 报 NO_SUCHFILE"
    if not _sha_matches(path, str(pin.get("sha256", ""))):
        return False, f"{path.relative_to(REPO)} 的 sha256 与 {VERSION_CONFIG.relative_to(REPO)} 钉的不符"
    return True, f"{path.relative_to(REPO)}（{pin.get('version')}）"


def fetch_icon_model(*, force: bool) -> tuple[bool, str]:
    ok, detail = check_icon_model()
    if ok and not force:
        return True, f"已在：{detail}"
    sys.path.insert(0, str(PERCEPTION_PKG))
    import build_helpers

    try:
        build_helpers.prepare_icon_model(version_config_path=VERSION_CONFIG, force=force)
    except Exception as exc:  # noqa: BLE001
        # 上游那条链在核对本地件之前先去读远端 manifest（detect.json），所以源站不通时"件明明在"也抛错。
        # 这里用同一个 sha256 再量一次本地文件，判得出是"取不到"还是"只是核对不上远端"。
        ok, detail = check_icon_model()
        if ok:
            return True, f"已在，只是远端 manifest 没读到（{exc}）：{detail}"
        raise AssetError(f"取 detect.onnx 失败：{exc}") from exc
    return check_icon_model()


def _build_env():
    """上游的取件函数全在 `munk.runtime_distribution.build_env` 里，而那条 import 链要 pydantic。

    `--check` 走的是纯 stdlib 的路径，所以只有真要取件时才需要装好依赖的解释器；缺依赖就把话说明白，
    别让操作者读到一句 `No module named 'pydantic'`。
    """
    try:
        from munk.runtime_distribution import build_env
    except ImportError as exc:
        raise AssetError(
            f"取件需要装了 munk 依赖的解释器（{exc}）——用 {_fetch_hint()}") from exc
    return build_env


def _adb_pin(config_path: Path, target: str):
    return _build_env().load_android_platform_tools_pin(config_path=config_path, target_platform=target)


def _pinned_adb(target: str) -> tuple[str, str]:
    """上游钉的版本 + 归档文件名。用 stdlib 读同一个 JSON——`--check` 得能在没装包的解释器里跑。"""
    payload = json.loads(VERSION_CONFIG.read_text(encoding="utf-8"))
    section = payload.get("android_platform_tools") if isinstance(payload, dict) else None
    version = str(section.get("version") or "").strip() if isinstance(section, dict) else ""
    platforms = section.get("platforms") if isinstance(section, dict) else None
    url = str((platforms or {}).get(target, {}).get("url") or "").strip()
    if not version or not url:
        raise AssetError(f"{VERSION_CONFIG.relative_to(REPO)} 钉不出 {target} 的 platform-tools 版本与归档")
    return version, Path(url).name


def _installed_adb_revision(adb: Path) -> str | None:
    """装没装对，上游认的是 `source.properties` 里的 `Pkg.Revision`（`build_env_android.py:121-136`），照它读。"""
    try:
        lines = (adb.parent / "source.properties").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("Pkg.Revision="):
            return line.split("=", 1)[1].strip()
    return None


def _adb_override(adb: Path) -> str:
    """环境里那根 adb 变量指向别处时把它念出来。

    resolver.py 的 `_resolved_adb_path` 先读 `MUNK_ADB_PATH`，所以变量设过之后，取到位的钉版根本轮不到——
    "下载太慢，先用本机 adb"就是这么留下的。取件成功不等于生效，这条必须跟着结果一起说。
    """
    override = (os.environ.get("MUNK_ADB_PATH") or os.environ.get("ADBUTILS_ADB_PATH") or "").strip()
    if override and Path(override).expanduser().resolve() != adb.resolve():
        return override
    return ""


def check_adb(target: str) -> tuple[bool, str]:
    adb = layout_adb(target)
    pinned, archive = _pinned_adb(target)
    override = _adb_override(adb)
    override_note = (f"；且这份环境的 MUNK_ADB_PATH={override} 会盖过布局，要的是取到位的钉版而不是把变量指回本机 SDK"
                     if override else "")
    fetch = _fetch_hint("--only adb") + ("" if (DOWNLOAD_DIR / archive).is_file() else
                                         f"（本地还没有 {archive}，取件会先走国内镜像）")
    revision = _installed_adb_revision(adb)
    if revision is None:
        return False, (f"缺 {adb.relative_to(REPO)}（上游钉 {pinned} 的 {archive}）：/v1/devices 的 android 会落在 "
                       f"discovery_failures，且这条查找不回退 PATH。取一下：{fetch}{override_note}")
    if revision != pinned:
        return False, (f"{adb.relative_to(REPO)} 的 Pkg.Revision 是 {revision}，上游钉的是 {pinned}"
                       f"——重取：{fetch} --force{override_note}")
    if override:
        return False, (f"{adb.relative_to(REPO)} 是钉好的 {revision}，但这份环境的 MUNK_ADB_PATH={override} "
                       "会盖过它（`_resolved_adb_path` 先读变量）—— unset 它，让布局里的钉版生效")
    return True, f"{adb.relative_to(REPO)}（{revision}）"


def assert_mirror_matches_upstream(target: str) -> tuple[str, str]:
    """镜像只允许换 URL。version/sha256 与上游钉的不一致时拒用，否则它会安静装出一个旧版 adb。"""
    upstream = _adb_pin(VERSION_CONFIG, target)
    mirror = _adb_pin(MIRROR_CONFIG, target)
    if (mirror.version, mirror.sha256) != (upstream.version, upstream.sha256):
        raise AssetError(
            f"{MIRROR_CONFIG.relative_to(REPO)} 钉的是 {mirror.version} {mirror.sha256[:12]}…，"
            f"上游 {VERSION_CONFIG.relative_to(REPO)} 已是 {upstream.version} {upstream.sha256[:12]}…；"
            "镜像是默认第一源，把它改成与上游一致（这次会先兜到官方源，国内网络会很慢）")
    return upstream.version, upstream.url


def _source_label(config: Path) -> str:
    return "国内镜像" if config == MIRROR_CONFIG else "上游官方源"


def fetch_adb(*, target: str, force: bool, mirror_only: bool) -> tuple[bool, str]:
    install_android_platform_tools = _build_env().install_android_platform_tools

    # 镜像是第一源：官方源在国内"慢但不失败"，而上游那条 curl 没有任何时限，兜底那一发能等一小时。
    sources = [MIRROR_CONFIG] if mirror_only else [MIRROR_CONFIG, VERSION_CONFIG]
    failures: list[str] = []
    for index, config in enumerate(sources):
        try:
            if config == MIRROR_CONFIG:
                assert_mirror_matches_upstream(target)
            pin = _adb_pin(config, target)
            installed = install_android_platform_tools(
                pin=pin,
                target_platform=target,
                download_dir=DOWNLOAD_DIR,
                destination_root=ADB_ROOT,
                force=force,
            )
            override = _adb_override(installed)
            tried = "" if not failures else "（" + "、".join(_source_label(c) for c in sources[:index]) + "没取成）"
            return True, (f"{installed.relative_to(REPO)}（{pin.version}，源 {_source_label(config)}{tried}）"
                          + (f"；但 MUNK_ADB_PATH={override} 会让运行期用别的 adb，unset 它才算生效" if override else ""))
        except Exception as exc:  # noqa: BLE001
            failures.append(f"  {_source_label(config)} {config.name}: {exc}")
    raise AssetError(
        "取 platform-tools 失败：" + ("两个源都试过" if len(sources) > 1 else "只用国内镜像") + "\n" + "\n".join(failures) +
        f"\n  都不通就把 platform-tools_r<版本>-<系统>.zip 放进 {DOWNLOAD_DIR}（文件名照上游钉的 URL 末段），"
        "再跑一次本脚本——上游仍会校验 sha256 与 source.properties 的 Pkg.Revision，不会放过对不上的件")


def check_embed_model() -> tuple[bool, str]:
    release = _build_env().load_knowledge_embed_model_release(config_path=VERSION_CONFIG)
    from munk.runtime_distribution.build_env_knowledge import resolve_knowledge_embed_model_dir

    onnx = resolve_knowledge_embed_model_dir(project_root=REPO, release=release) / "onnx" / "model_int8.onnx"
    if onnx.is_file():
        return True, f"{onnx.relative_to(REPO)}（{release.version}）"
    return False, f"缺 {onnx.relative_to(REPO)}：只有开着 post_run.knowledge_post_action 才需要它（{release.name} {release.url}）"


def fetch_embed_model(*, force: bool) -> tuple[bool, str]:
    _build_env().prepare_knowledge_embed_model(
        project_root=REPO, download_dir=DOWNLOAD_DIR, version_config_path=VERSION_CONFIG, force=force)
    return check_embed_model()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="取点检运行期要用的产物（模型 + 钉版 platform-tools）")
    parser.add_argument("--platform", choices=("auto", "macos", "linux", "windows"), default="auto")
    parser.add_argument("--only", choices=("all", "model", "adb"), default="all")
    parser.add_argument("--check", action="store_true", help="只报现状，不联网、不写文件")
    parser.add_argument("--mirror", action="store_true",
                        help=f"adb 只走国内镜像（{MIRROR_CONFIG.relative_to(REPO)}），连官方兜底那一发也不发")
    parser.add_argument("--force", action="store_true", help="已在也重取")
    parser.add_argument("--embed-model", action="store_true", help="顺带取知识后处理要用的 embedding 模型（约 91 MB）")
    args = parser.parse_args(argv)

    target = host_platform() if args.platform == "auto" else args.platform
    if not target:
        print(f"[FAIL] 主机系统：{platform.system()} 不在上游钉的 macos/linux/windows 里")
        return 1

    failures = 0

    def report(label: str, action) -> None:
        nonlocal failures
        try:
            ok, detail = action()
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, str(exc)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}：{detail}")
        failures += 0 if ok else 1

    if args.only in ("all", "model"):
        report("detect.onnx", (lambda: check_icon_model()) if args.check else lambda: fetch_icon_model(force=args.force))
    if args.only in ("all", "adb"):
        if args.check:
            report("platform-tools", lambda: check_adb(target))
        else:
            report("platform-tools", lambda: fetch_adb(target=target, force=args.force, mirror_only=args.mirror))
    if args.embed_model:
        report("embed 模型", (lambda: check_embed_model()) if args.check else lambda: fetch_embed_model(force=args.force))

    print(f"\n还差 {failures} 项" if failures else "\n要取的都在位")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
