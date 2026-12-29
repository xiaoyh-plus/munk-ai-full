from __future__ import annotations

import logging
from typing import cast

from munk.adapters.shared.payload_models import (
    DeviceDescriptorData,
    DeviceDiscoveryFailureData,
    DeviceListData,
)
from munk.app import AppPlatform
from munk.device import (
    DeviceDescriptor,
    SupportsDeviceDiscovery,
    list_device_runtime_factories,
    resolve_device_runtime_factory,
)
from munk.paths import export_adb_env

_logger = logging.getLogger(__name__)


def list_devices_payload(platform: str | None = None) -> DeviceListData:
    platforms = installed_platforms()
    if platform is None:
        items, failures = discover_devices()
        return DeviceListData(
            items=[build_device_payload(item) for item in items],
            discovery_failures=failures,
            platforms=platforms,
        )
    return DeviceListData(
        items=[build_device_payload(item) for item in list_discovered_devices(platform)],
        platforms=platforms,
    )


def installed_platforms() -> list[str]:
    """The platforms this install can drive — a device runtime that isn't installed has no entry point."""
    platforms: set[str] = set()
    for factory in list_device_runtime_factories().values():
        platforms.update(factory.supported_platforms)
    return sorted(platforms)


def list_discovered_devices(platform: str | None = None) -> list[DeviceDescriptor]:
    if platform is not None:
        export_adb_env()
        resolved_platform = coerce_platform(platform)
        factory = resolve_device_runtime_factory(platform=resolved_platform)
        if not isinstance(factory, SupportsDeviceDiscovery):
            raise ValueError(f"device discovery is not available for platform '{platform}'")
        return factory.list_device_descriptors()
    return discover_devices()[0]


def discover_devices() -> tuple[list[DeviceDescriptor], list[DeviceDiscoveryFailureData]]:
    """List every platform's devices, keeping one broken device runtime from blanking the rest.

    A runtime that cannot enumerate (missing sidecar build, absent SDK) is reported as a discovery
    failure instead of aborting the request, so callers still get the platforms that do work.
    """
    export_adb_env()
    items: list[DeviceDescriptor] = []
    failures: list[DeviceDiscoveryFailureData] = []
    for name, factory in list_device_runtime_factories().items():
        if not isinstance(factory, SupportsDeviceDiscovery):
            continue
        try:
            items.extend(factory.list_device_descriptors())
        except Exception as exc:  # noqa: BLE001
            _logger.warning("device discovery failed for runtime '%s': %s", name, exc)
            failures.append(DeviceDiscoveryFailureData(runtime=name, message=str(exc)))
    devices = sorted(items, key=lambda item: (item.platform, item.kind, item.display_name.lower(), item.device_ref))
    return devices, failures


def count_connected_devices() -> int:
    return sum(1 for descriptor in list_discovered_devices() if descriptor.availability == "available")


def build_device_payload(descriptor: DeviceDescriptor) -> DeviceDescriptorData:
    return DeviceDescriptorData(
        platform=descriptor.platform,
        device_ref=descriptor.device_ref,
        display_name=descriptor.display_name,
        kind=descriptor.kind,
        availability=descriptor.availability,
        is_booted=descriptor.is_booted,
        raw=dict(descriptor.raw),
    )


def coerce_platform(platform: str) -> AppPlatform:
    if platform in {"android", "ios", "web"}:
        return cast(AppPlatform, platform)
    raise ValueError(f"unsupported platform '{platform}'")
