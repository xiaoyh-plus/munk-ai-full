from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from munk.runtime_distribution.build_env_downloads import (
    download_file_with_detected_proxy,
    download_first_available,
    extract_archive,
)
from munk.runtime_distribution.build_env_platform import (
    build_pinned_node_distribution_url,
    normalized_platform,
    resolve_host_target,
)
from munk.runtime_distribution.build_env_state import fingerprint_paths, run_command

SCRCPY_SERVER_VERSION = "3.3.3"
SCRCPY_SERVER_RELEASE_URL = (
    f"https://github.com/Genymobile/scrcpy/releases/download/v{SCRCPY_SERVER_VERSION}/"
    f"scrcpy-server-v{SCRCPY_SERVER_VERSION}"
)
NODE_RUNTIME_VERSION = "v24.4.1"
NODE_RUNTIME_VERSION_MARKER_FILE = ".munk-node-runtime-version"
PNPM_RUNTIME_VERSION = "10.18.3"
# nodejs.org 与 npm registry 在部分网络里取不动或取得极慢；镜像只换 host 和 registry，
# 依赖版本仍由上游的钉版与 pnpm-lock 决定，官方源留在后面兜底。
NODE_MIRROR_BASE_URL = "https://registry.npmmirror.com/-/binary/node"
NPM_REGISTRY_MIRROR_URL = "https://registry.npmmirror.com"
NPM_REGISTRY_OFFICIAL_URL = "https://registry.npmjs.org"


@dataclass(frozen=True)
class RecordingSourceAssetPaths:
    workspace_root: Path
    workspace_package_json: Path
    workspace_lockfile: Path
    workspace_manifest: Path
    workspace_node_modules: Path
    workspace_pnpm_store: Path
    recording_web_dir: Path
    recording_web_dist: Path
    recording_bridge_dir: Path
    recording_bridge_dist: Path
    recording_bridge_node_modules: Path
    recording_bridge_package_json: Path
    recording_bridge_server_bin: Path


@dataclass(frozen=True)
class RecordingRuntimeAssetPaths:
    recording_ui_dir: Path
    recording_bridge_dir: Path
    sidecars_node_modules_dir: Path
    sidecars_pnpm_store: Path
    node_dir: Path
    node_bin: Path
    node_version_marker: Path


def ensure_pnpm_available() -> str:
    pnpm_bin = shutil.which("pnpm")
    if pnpm_bin is None:
        raise RuntimeError("missing 'pnpm' executable; install pnpm before preparing recording runtime assets")
    return pnpm_bin


def resolve_node_distribution_archive(
    *,
    download_dir: Path,
    platform_name: str | None = None,
    arch: str | None = None,
) -> Path:
    download_dir.mkdir(parents=True, exist_ok=True)
    url = build_pinned_node_distribution_url(
        node_runtime_version=NODE_RUNTIME_VERSION,
        platform_name=platform_name,
        arch=arch,
    )
    destination = download_dir / Path(url).name
    if not destination.exists():
        mirror_url = f"{NODE_MIRROR_BASE_URL}/{NODE_RUNTIME_VERSION}/{destination.name}"
        print(f"downloading bundled node runtime: {mirror_url} (fallback: {url})")
        download_first_available(urls=[mirror_url, url], destination=destination)
    return destination


def activate_bundled_pnpm(*, node_dir: Path) -> None:
    """用这颗 node 自带的 npm 把 pnpm 装进它自己的 bin，并让本进程先用这颗 node。

    npm 在这里只做一件事：装 pnpm。装依赖仍然只有 pnpm 一条腿，没有 npm 兜底分支。
    `--prefix` / `--cache` / `--registry` 走命令行而不靠默认值：npm 的 cache 默认落在 `~/.npm`，
    prefix 和 registry 会被操作者自己的 `~/.npmrc` 盖掉——三个默认都指回宿主机。
    审计、fund、版本更新检查那三次额外请求与产物无关，一并关掉。
    registry 镜像先、官方兜，和 node / PBS / platform-tools 同一套次序。
    """
    windows = normalized_platform() == "windows"
    node_bin = node_dir / "node.exe" if windows else node_dir / "bin" / "node"
    npm_root = node_dir / "node_modules" if windows else node_dir / "lib" / "node_modules"
    npm_cli = npm_root / "npm" / "bin" / "npm-cli.js"
    if not node_bin.exists() or not npm_cli.exists():
        raise RuntimeError(f"bundled node cannot provide pnpm: {node_bin} / {npm_cli}")
    pnpm_bin = node_bin.parent / ("pnpm.cmd" if windows else "pnpm")
    last_error: RuntimeError | None = None
    for registry in (NPM_REGISTRY_MIRROR_URL, NPM_REGISTRY_OFFICIAL_URL):
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([str(node_bin.parent), env.get("PATH", "")])
        try:
            run_command(
                [
                    str(node_bin),
                    str(npm_cli),
                    "install",
                    "--global",
                    f"--prefix={node_dir}",
                    f"--cache={node_dir / 'npm-cache'}",
                    f"--registry={registry}",
                    "--no-audit",
                    "--no-fund",
                    "--no-update-notifier",
                    f"pnpm@{PNPM_RUNTIME_VERSION}",
                ],
                cwd=node_dir,
                env=env,
            )
        except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
            last_error = exc
            continue
        if not pnpm_bin.exists():
            last_error = RuntimeError(f"npm installed pnpm but {pnpm_bin} is missing")
            continue
        # 下载缓存只是这一次装包的过场，链路里后面再没有 npm 参与，不留进产物树。
        shutil.rmtree(node_dir / "npm-cache", ignore_errors=True)
        os.environ.update(env)
        return
    raise RuntimeError(f"bundled node failed to provide pnpm from {node_dir}: {last_error}")


def install_locked_node_dependencies(*, pnpm_bin: str, workdir: Path) -> None:
    """装依赖按镜像 registry 先、官方兜：只换 registry，版本继续由 pnpm-lock 钉。

    registry 走命令行与 `npm_config_registry` 两处而不靠默认值——后者会被操作者的 `~/.npmrc` 盖掉。
    """
    failures: list[str] = []
    for registry in (NPM_REGISTRY_MIRROR_URL, NPM_REGISTRY_OFFICIAL_URL):
        env = dict(os.environ)
        env["npm_config_registry"] = registry
        try:
            run_command(
                [pnpm_bin, "install", "--frozen-lockfile", f"--registry={registry}"],
                cwd=workdir,
                env=env,
            )
        except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
            failures.append(f"{registry}: {exc}")
            continue
        return
    raise RuntimeError("pnpm install failed from every registry:\n" + "\n".join(failures))


def install_bundled_node_runtime(*, runtime_root: Path, download_dir: Path) -> None:
    runtime_paths = resolve_recording_runtime_asset_paths(runtime_root=runtime_root)
    target = resolve_host_target()
    archive_path = resolve_node_distribution_archive(
        download_dir=download_dir,
        platform_name=target.platform,
        arch=target.arch,
    )
    extract_archive(
        archive_path=archive_path,
        destination_dir=runtime_paths.node_dir,
        temp_prefix="munk-node-runtime-",
        error_prefix="Node",
    )
    if runtime_paths.node_bin.exists() and target.platform != "windows":
        runtime_paths.node_bin.chmod(0o755)
    runtime_paths.node_version_marker.write_text(f"{NODE_RUNTIME_VERSION}\n", encoding="utf-8")
    activate_bundled_pnpm(node_dir=runtime_paths.node_dir)


def ensure_bundled_pnpm(*, runtime_root: Path, download_dir: Path) -> None:
    """让本进程用上 `runtime_root` 下面那颗 node 的 pnpm；已经是钉住的那颗版本就不再重解一次。

    只编译前端时这颗 node 住在构建槽，发布树里不留它，所以每次发布都会走到"已经装好"这条分支。
    """
    runtime_paths = resolve_recording_runtime_asset_paths(runtime_root=runtime_root)
    marker_matches = (
        runtime_paths.node_bin.exists()
        and runtime_paths.node_version_marker.exists()
        and runtime_paths.node_version_marker.read_text(encoding="utf-8").strip() == NODE_RUNTIME_VERSION
    )
    if not marker_matches:
        install_bundled_node_runtime(runtime_root=runtime_root, download_dir=download_dir)
        return
    pnpm_name = "pnpm.cmd" if normalized_platform() == "windows" else "pnpm"
    if not (runtime_paths.node_bin.parent / pnpm_name).exists():
        activate_bundled_pnpm(node_dir=runtime_paths.node_dir)
        return
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(runtime_paths.node_bin.parent), env.get("PATH", "")])
    os.environ.update(env)


def resolve_recording_source_asset_paths(*, project_root: Path) -> RecordingSourceAssetPaths:
    workspace_root = project_root.resolve()
    recording_web_dir = workspace_root / "apps" / "web-ui"
    recording_bridge_dir = workspace_root / "sidecars" / "recording-bridge-local"
    return RecordingSourceAssetPaths(
        workspace_root=workspace_root,
        workspace_package_json=workspace_root / "package.json",
        workspace_lockfile=workspace_root / "pnpm-lock.yaml",
        workspace_manifest=workspace_root / "pnpm-workspace.yaml",
        workspace_node_modules=workspace_root / "node_modules",
        workspace_pnpm_store=workspace_root / "node_modules" / ".pnpm",
        recording_web_dir=recording_web_dir,
        recording_web_dist=recording_web_dir / "dist",
        recording_bridge_dir=recording_bridge_dir,
        recording_bridge_dist=recording_bridge_dir / "dist",
        recording_bridge_node_modules=recording_bridge_dir / "node_modules",
        recording_bridge_package_json=recording_bridge_dir / "package.json",
        recording_bridge_server_bin=(
            recording_bridge_dir / "node_modules" / "@yume-chan" / "fetch-scrcpy-server" / "server.bin"
        ),
    )


def resolve_recording_runtime_asset_paths(*, runtime_root: Path) -> RecordingRuntimeAssetPaths:
    node_dir = runtime_root / "sidecars" / "node"
    node_bin = node_dir / "node.exe" if normalized_platform() == "windows" else node_dir / "bin" / "node"
    return RecordingRuntimeAssetPaths(
        recording_ui_dir=runtime_root / "resources" / "core" / "recording-ui",
        recording_bridge_dir=runtime_root / "sidecars" / "recording-bridge",
        sidecars_node_modules_dir=runtime_root / "sidecars" / "node_modules",
        sidecars_pnpm_store=runtime_root / "sidecars" / "node_modules" / ".pnpm",
        node_dir=node_dir,
        node_bin=node_bin,
        node_version_marker=node_dir / NODE_RUNTIME_VERSION_MARKER_FILE,
    )


def recording_dependency_fingerprint(*, project_root: Path) -> str:
    paths = resolve_recording_source_asset_paths(project_root=project_root)
    return fingerprint_paths(
        [
            paths.workspace_package_json,
            paths.workspace_lockfile,
            paths.workspace_manifest,
            paths.recording_web_dir / "package.json",
            paths.recording_bridge_package_json,
        ]
    )


def recording_web_fingerprint(*, project_root: Path) -> str:
    paths = resolve_recording_source_asset_paths(project_root=project_root)
    return fingerprint_paths(
        [
            paths.recording_web_dir / "package.json",
            paths.recording_web_dir / "index.html",
            paths.recording_web_dir / "src",
            paths.recording_web_dir / "public",
            paths.recording_web_dir / "vite.config.ts",
            paths.recording_web_dir / "tsconfig.app.json",
            paths.recording_web_dir / "tsconfig.json",
            paths.recording_web_dir / "tsconfig.node.json",
        ]
    )


def recording_bridge_fingerprint(*, project_root: Path) -> str:
    paths = resolve_recording_source_asset_paths(project_root=project_root)
    return fingerprint_paths(
        [
            paths.recording_bridge_package_json,
            paths.recording_bridge_dir / "src",
            paths.recording_bridge_dir / "test",
            paths.recording_bridge_dir / "tsconfig.json",
        ]
    )


def recording_asset_fingerprint(*, project_root: Path) -> str:
    return "|".join(
        (
            recording_dependency_fingerprint(project_root=project_root),
            recording_web_fingerprint(project_root=project_root),
            recording_bridge_fingerprint(project_root=project_root),
        )
    )


def recording_source_assets_ready(*, project_root: Path) -> bool:
    paths = resolve_recording_source_asset_paths(project_root=project_root)
    return (
        paths.workspace_package_json.exists()
        and paths.workspace_lockfile.exists()
        and paths.workspace_manifest.exists()
        and paths.recording_bridge_package_json.exists()
        and paths.workspace_node_modules.exists()
        and paths.workspace_pnpm_store.exists()
        and paths.recording_web_dist.exists()
        and paths.recording_bridge_dist.exists()
        and paths.recording_bridge_node_modules.exists()
        and paths.recording_bridge_server_bin.exists()
    )


def recording_runtime_assets_present(*, runtime_root: Path) -> bool:
    runtime_paths = resolve_recording_runtime_asset_paths(runtime_root=runtime_root)
    return (
        (runtime_paths.recording_ui_dir / "index.html").exists()
        and (runtime_paths.recording_bridge_dir / "dist" / "app.js").exists()
        and (runtime_paths.recording_bridge_dir / "dist" / "standalone_bootstrap.js").exists()
        and (runtime_paths.recording_bridge_dir / "node_modules").exists()
        and (runtime_paths.recording_bridge_dir / "node_modules" / "fastify-cli" / "cli.js").exists()
        and (
            runtime_paths.recording_bridge_dir / "node_modules" / "@yume-chan" / "fetch-scrcpy-server" / "server.bin"
        ).exists()
        and runtime_paths.sidecars_pnpm_store.exists()
        and (runtime_paths.recording_bridge_dir / "package.json").exists()
        and runtime_paths.node_bin.exists()
        and runtime_paths.node_version_marker.exists()
        and runtime_paths.node_version_marker.read_text(encoding="utf-8").strip() == NODE_RUNTIME_VERSION
    )


def recording_runtime_asset_relpaths(*, runtime_root: Path) -> dict[str, str]:
    runtime_paths = resolve_recording_runtime_asset_paths(runtime_root=runtime_root)
    if not recording_runtime_assets_present(runtime_root=runtime_root):
        raise RuntimeError(f"recording runtime assets are missing under: {runtime_root}")
    return {
        "recording_ui_relpath": os.path.relpath(runtime_paths.recording_ui_dir, runtime_root),
        "recording_bridge_relpath": os.path.relpath(runtime_paths.recording_bridge_dir, runtime_root),
        "node_relpath": os.path.relpath(runtime_paths.node_bin, runtime_root),
    }


def _require_ui_source_paths(paths: RecordingSourceAssetPaths) -> None:
    if not paths.workspace_package_json.exists():
        raise RuntimeError(f"missing workspace package.json for recording assets: {paths.workspace_package_json}")
    if not paths.workspace_lockfile.exists():
        raise RuntimeError(f"missing pnpm lockfile for recording assets: {paths.workspace_lockfile}")
    if not paths.workspace_manifest.exists():
        raise RuntimeError(f"missing pnpm workspace manifest for recording assets: {paths.workspace_manifest}")
    if not (paths.recording_web_dir / "package.json").exists():
        raise RuntimeError(f"missing recording web package.json for recording assets: {paths.recording_web_dir / 'package.json'}")


def _build_ui_dist(
    *,
    paths: RecordingSourceAssetPaths,
    pnpm_bin: str,
    workdir: Path,
    force: bool,
    install_required: bool,
    build_web: bool,
) -> None:
    # 前端的类型腿吃 apps/web-ui/openapi/local-api.json，那份 JSON 是调用方在装依赖之后、
    # 用运行环境那颗 python 生成的；必须在 web build 之前刷新，否则这次构建用的还是上一版的契约。
    run_command([pnpm_bin, "--dir", str(paths.recording_web_dir), "run", "generate:local-api-types"], cwd=workdir)
    if force or install_required or build_web or not paths.recording_web_dist.exists():
        run_command([pnpm_bin, "--dir", str(paths.recording_web_dir), "run", "build"], cwd=workdir)


def prepare_ui_source_assets(
    *,
    project_root: Path,
    force: bool = False,
    install: bool = False,
    build_web: bool = False,
    cwd: Path | None = None,
) -> None:
    paths = resolve_recording_source_asset_paths(project_root=project_root)
    _require_ui_source_paths(paths)
    pnpm_bin = ensure_pnpm_available()
    workdir = cwd or paths.workspace_root
    install_required = force or install or not paths.workspace_node_modules.exists()
    if install_required:
        install_locked_node_dependencies(pnpm_bin=pnpm_bin, workdir=workdir)
    _build_ui_dist(
        paths=paths,
        pnpm_bin=pnpm_bin,
        workdir=workdir,
        force=force,
        install_required=install_required,
        build_web=build_web,
    )


def prepare_recording_source_assets(
    *,
    project_root: Path,
    force: bool = False,
    install: bool = False,
    build_web: bool = False,
    build_bridge: bool = False,
    fetch_scrcpy: bool = False,
    cwd: Path | None = None,
) -> None:
    paths = resolve_recording_source_asset_paths(project_root=project_root)
    _require_ui_source_paths(paths)
    if not paths.recording_bridge_package_json.exists():
        raise RuntimeError(
            f"missing recording bridge package.json for recording assets: {paths.recording_bridge_package_json}"
        )
    pnpm_bin = ensure_pnpm_available()
    workdir = cwd or paths.workspace_root
    install_required = (
        force
        or install
        or not paths.workspace_node_modules.exists()
        or not paths.recording_bridge_node_modules.exists()
    )
    if install_required:
        install_locked_node_dependencies(pnpm_bin=pnpm_bin, workdir=workdir)
    _build_ui_dist(
        paths=paths,
        pnpm_bin=pnpm_bin,
        workdir=workdir,
        force=force,
        install_required=install_required,
        build_web=build_web,
    )
    build_bridge_required = force or install_required or build_bridge or not paths.recording_bridge_dist.exists()
    if build_bridge_required:
        run_command([pnpm_bin, "--dir", str(paths.recording_bridge_dir), "run", "build"], cwd=workdir)
    fetch_required = force or install_required or fetch_scrcpy or not paths.recording_bridge_server_bin.exists()
    if fetch_required:
        ensure_scrcpy_server_binary(
            destination=paths.recording_bridge_server_bin,
            pnpm_bin=pnpm_bin,
            recording_bridge_dir=paths.recording_bridge_dir,
            cwd=workdir,
        )


def ensure_scrcpy_server_binary(
    *,
    destination: Path,
    pnpm_bin: str,
    recording_bridge_dir: Path,
    cwd: Path,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        download_file_with_detected_proxy(
            url=SCRCPY_SERVER_RELEASE_URL,
            destination=destination,
        )
        return
    except RuntimeError as exc:
        print(f"warning: python download failed for scrcpy-server, falling back to node fetch: {exc}")
    run_command(
        [pnpm_bin, "--dir", str(recording_bridge_dir), "exec", "fetch-scrcpy-server", SCRCPY_SERVER_VERSION],
        cwd=cwd,
    )


def copy_ui_runtime_assets(*, project_root: Path, runtime_root: Path) -> dict[str, str]:
    source_paths = resolve_recording_source_asset_paths(project_root=project_root)
    if not source_paths.recording_web_dist.exists():
        raise RuntimeError(
            "web-ui build output is missing; run prepare_ui_source_assets() before copying it "
            f"from {source_paths.recording_web_dist}"
        )
    runtime_paths = resolve_recording_runtime_asset_paths(runtime_root=runtime_root)
    if runtime_paths.recording_ui_dir.exists():
        shutil.rmtree(runtime_paths.recording_ui_dir)
    shutil.copytree(source_paths.recording_web_dist, runtime_paths.recording_ui_dir)
    return {"recording_ui_relpath": os.path.relpath(runtime_paths.recording_ui_dir, runtime_root)}


def ui_runtime_asset_relpaths(*, runtime_root: Path) -> dict[str, str]:
    runtime_paths = resolve_recording_runtime_asset_paths(runtime_root=runtime_root)
    if not (runtime_paths.recording_ui_dir / "index.html").exists():
        raise RuntimeError(f"recording UI is missing under: {runtime_paths.recording_ui_dir}")
    return {"recording_ui_relpath": os.path.relpath(runtime_paths.recording_ui_dir, runtime_root)}


def copy_recording_runtime_assets(*, project_root: Path, runtime_root: Path, download_dir: Path) -> dict[str, str]:
    source_paths = resolve_recording_source_asset_paths(project_root=project_root)
    if not recording_source_assets_ready(project_root=project_root):
        raise RuntimeError(
            "recording source assets are not ready; run prepare_recording_source_assets() before copying them "
            f"from {project_root}"
        )
    runtime_paths = resolve_recording_runtime_asset_paths(runtime_root=runtime_root)
    preserve_symlinks = normalized_platform() != "windows"
    copy_ui_runtime_assets(project_root=project_root, runtime_root=runtime_root)
    if runtime_paths.recording_bridge_dir.exists():
        shutil.rmtree(runtime_paths.recording_bridge_dir)
    if runtime_paths.sidecars_node_modules_dir.exists():
        shutil.rmtree(runtime_paths.sidecars_node_modules_dir)
    runtime_paths.recording_bridge_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_paths.recording_bridge_dist, runtime_paths.recording_bridge_dir / "dist")
    runtime_paths.sidecars_pnpm_store.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_paths.workspace_pnpm_store, runtime_paths.sidecars_pnpm_store, symlinks=preserve_symlinks)
    shutil.copytree(
        source_paths.recording_bridge_node_modules,
        runtime_paths.recording_bridge_dir / "node_modules",
        symlinks=preserve_symlinks,
    )
    shutil.copy2(source_paths.recording_bridge_package_json, runtime_paths.recording_bridge_dir / "package.json")
    if preserve_symlinks:
        rewrite_runtime_bridge_node_module_symlinks(
            source_node_modules=source_paths.recording_bridge_node_modules,
            runtime_node_modules=runtime_paths.recording_bridge_dir / "node_modules",
            source_pnpm_store=source_paths.workspace_pnpm_store,
            runtime_pnpm_store=runtime_paths.sidecars_pnpm_store,
        )
    install_bundled_node_runtime(runtime_root=runtime_root, download_dir=download_dir)
    return recording_runtime_asset_relpaths(runtime_root=runtime_root)


def rewrite_runtime_bridge_node_module_symlinks(
    *,
    source_node_modules: Path,
    runtime_node_modules: Path,
    source_pnpm_store: Path,
    runtime_pnpm_store: Path,
) -> None:
    source_pnpm_store_resolved = source_pnpm_store.resolve()
    for runtime_link in runtime_node_modules.rglob("*"):
        if not runtime_link.is_symlink():
            continue
        source_link = source_node_modules / runtime_link.relative_to(runtime_node_modules)
        if not source_link.is_symlink():
            continue
        source_target = source_link.resolve()
        try:
            relpath_in_store = source_target.relative_to(source_pnpm_store_resolved)
        except ValueError:
            continue
        runtime_target = runtime_pnpm_store / relpath_in_store
        runtime_link.unlink()
        runtime_link.symlink_to(Path(os.path.relpath(runtime_target, start=runtime_link.parent)))
