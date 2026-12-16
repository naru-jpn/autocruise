"""Library sample project. Only local demo sessions load the rendering dependencies."""

from pathlib import Path
from shutil import copytree

from autocruise.project.config import load_config


def open_demo(root: Path) -> Path:
    manifest = root / "autocruise.toml"
    if root.is_symlink() or manifest.is_symlink():
        raise ValueError("Choose a local directory for the demo.")
    if not root.exists():
        copytree(Path(__file__).with_name("example"), root)
        (root / ".gitignore").write_text(".autocruise/\n.env\n")
    if not manifest.is_file() or not load_config(manifest).demo:
        raise ValueError("Choose a new directory or an existing Library demo with --dir.")
    return root.resolve()
