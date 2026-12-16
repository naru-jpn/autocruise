"""Exercise the CLI in a clean workspace without a device or AI service."""

import subprocess
import sys


def test_init_and_lint(tmp_path):
    def invoke(*args):
        return subprocess.run(
            [sys.executable, "-m", "autocruise", *args],
            cwd=tmp_path,
            check=True,
            text=True,
            capture_output=True,
        ).stdout

    invoke("init", "sample", "--app", "com.example.tasks")
    assert (tmp_path / "sample/autocruise.toml").is_file()
    scenario = tmp_path / "sample/scenarios/open.yaml"
    scenario.write_text("name: open\nsteps:\n  - tap: {id: settings}\n  - expect: {visible: {id: page}}\n")
    assert "strong=2" in invoke("lint", str(scenario), "--strict")


def test_help_version_and_migration(tmp_path):
    def invoke(*args):
        return subprocess.run(
            [sys.executable, "-m", "autocruise", *args],
            cwd=tmp_path,
            check=False,
            text=True,
            capture_output=True,
        )

    help_text = invoke("--help").stdout
    assert "Getting started:" in help_text and "autocruise explore" in help_text
    assert invoke("-V").stdout.startswith("autocruise ")
    assert invoke("ui").returncode == 2
    assert invoke("run-suite").returncode == 2
    assert invoke("run", "--fallback", "none").returncode == 2
    empty = invoke("run")
    assert empty.returncode == 1 and "No scenarios found" in empty.stderr
    goal = invoke("run", "Open settings")
    assert goal.returncode == 1 and "autocruise explore" in goal.stderr
