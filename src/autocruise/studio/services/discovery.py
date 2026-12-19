"""Friendly labels for the local Studio picker only, never execution evidence."""

import subprocess
from concurrent.futures import ThreadPoolExecutor

from autocruise.core.models import DeviceInfo


class DeviceChoice(DeviceInfo):
    name: str | None = None
    version: str | None = None
    usb: bool | None = None


def _read(*args: str) -> str | None:
    try:
        value = subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=1).decode().strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return value if value and value.isprintable() and len(value) <= 128 else None


def _choice(device: DeviceInfo) -> DeviceChoice:
    item = DeviceChoice(**device.model_dump())
    if not device.serial or device.kind not in ("", "device"):
        return item
    if device.platform == "ios":
        # Simple mode does not start a pairing handshake. USB is the default transport.
        args = ("ideviceinfo", "-s", "-u", device.serial, "-k")
        model = _read(*args, "MarketingName")
        if model:
            item.usb = True
            item.model = model
            item.name = _read(*args, "DeviceName")
            item.version = _read(*args, "ProductVersion")
    elif device.platform == "android" and device.state not in ("offline", "unauthorized"):
        args = ("adb", "-s", device.serial)
        path = _read(*args, "get-devpath")
        if path and path.startswith("usb:"):
            item.usb = True
            item.model = _read(*args, "shell", "getprop", "ro.product.model") or item.model
            item.version = _read(*args, "shell", "getprop", "ro.build.version.release")
            name = _read(*args, "shell", "settings", "get", "global", "device_name")
            item.name = None if name == "null" else name
    return item


def choices(devices: list[DeviceInfo], local: bool) -> list[DeviceChoice]:
    if not local or not devices:
        return [DeviceChoice(**device.model_dump()) for device in devices]
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(_choice, devices))
