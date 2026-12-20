"""Release defaults must work without development archives or Git."""

import re

import pytest

from autocruise.tools import install


@pytest.mark.parametrize("system", ["darwin", "linux"])
@pytest.mark.parametrize("cpu", ["arm64", "x86_64", "aarch64"])
def test_host_has_pinned_release(system, cpu, monkeypatch):
    monkeypatch.setattr(install.sys, "platform", system)
    monkeypatch.setattr(install.platform, "machine", lambda: cpu)
    assert install.REIN_VERSION != "dev"
    arch = "amd64" if cpu == "x86_64" else "arm64"
    name = install.archive_name()
    assert name == f"rein_{install.REIN_VERSION}_{system}_{arch}.tar.gz"
    assert re.fullmatch("[0-9a-f]{64}", install.REIN_SHA256[name])


def test_managed_ai_uses_published_wheel():
    requirement = install.weigh_requirement()
    assert requirement.startswith("weigh @ https://files.pythonhosted.org/packages/")
    assert f"/weigh-{install.WEIGH_VERSION}-py3-none-any.whl#sha256=" in requirement
