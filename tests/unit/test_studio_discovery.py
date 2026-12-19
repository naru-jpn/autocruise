from autocruise.core.models import DeviceInfo
from autocruise.studio.services import discovery


def test_labels_only_enrich_the_local_picker(monkeypatch):
    phone = DeviceInfo(serial="test", platform="ios", kind="device")
    keys = {"MarketingName": "iPhone", "DeviceName": "Lab", "ProductVersion": "26"}
    calls = []

    def read(*args):
        calls.append(args)
        return keys[args[-1]]

    monkeypatch.setattr(discovery, "_read", read)
    assert discovery.choices([phone], False)[0].name is None
    assert not calls
    item = discovery.choices([phone], True)[0]
    assert (item.model, item.name, item.version, item.usb) == ("iPhone", "Lab", "26", True)
    assert all(args[:5] == ("ideviceinfo", "-s", "-u", "test", "-k") for args in calls)
    assert not phone.model


def test_android_discovery_only_queries_usb(monkeypatch):
    phone = DeviceInfo(serial="test", platform="android", model="Original")
    calls = []

    def read(*args):
        calls.append(args)
        return "local"

    monkeypatch.setattr(discovery, "_read", read)
    assert discovery.choices([phone], True)[0].model == "Original"
    assert calls == [("adb", "-s", "test", "get-devpath")]


def test_missing_tools_preserve_selection(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(discovery.subprocess, "check_output", missing)
    phone = DeviceInfo(serial="test", platform="ios", kind="device")
    assert discovery.choices([phone], True)[0].model_dump(exclude_none=True) == phone.model_dump()
