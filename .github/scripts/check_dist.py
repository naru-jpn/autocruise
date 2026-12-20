"""Check release archives against the checkout without extracting them."""

from pathlib import Path
from tarfile import open as open_tar
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "dist"


def check_paths(names: set[str]) -> None:
    private = {".development", ".autocruise", ".venv", ".git", "__pycache__", "node_modules", "experiments"}
    for name in names:
        path = Path(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or private.intersection(path.parts)
            or path.name in {".DS_Store", "trace.jsonl", "events.jsonl", "session.json"}
            or path.name.startswith(".env")
            or path.suffix
            in {".pyc", ".pem", ".p12", ".mobileprovision", ".apk", ".ipa", ".safetensors", ".key"}
        ):
            raise ValueError(f"Unexpected distribution file: {name}")


def main() -> None:
    (source,) = DIST.glob("*.tar.gz")
    (binary,) = DIST.glob("*.whl")
    with open_tar(source) as archive, ZipFile(binary) as wheel:
        files = {m.name.split("/", 1)[1]: m for m in archive if m.isfile()}
        check_paths(set(files))
        check_paths(set(wheel.namelist()))
        documents = [
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / "docs").rglob("*")
            if p.is_file() and p.suffix in {".md", ".png", ".svg", ".yaml", ".yml"}
        ]
        for path in (
            "uv.lock",
            "LICENSE",
            "README.md",
            "CONTRIBUTING.md",
            "studio/package-lock.json",
            "studio/tools/api/package-lock.json",
            "src/autocruise/studio/workbench/THIRD_PARTY_LICENSES.md",
            *documents,
        ):
            if archive.extractfile(files[path]).read() != (ROOT / path).read_bytes():
                raise ValueError(f"Source archive differs from checkout: {path}")
        (license_path,) = [n for n in wheel.namelist() if n.endswith(".dist-info/licenses/LICENSE")]
        if wheel.read(license_path) != (ROOT / "LICENSE").read_bytes():
            raise ValueError("Wheel license differs from checkout")
        for folder in ("studio/workbench", "studio/static", "devices/capture/native/ios", "demo/example"):
            assets = {
                f.relative_to(ROOT / "src").as_posix(): f
                for f in (ROOT / "src/autocruise" / folder).rglob("*")
                if f.is_file() and f.name != ".DS_Store"
            }
            if not assets:
                raise ValueError(f"No assets in {folder}")
            for name, path in assets.items():
                if wheel.read(name) != path.read_bytes():
                    raise ValueError(f"Wheel asset differs from checkout: {name}")


if __name__ == "__main__":
    main()
