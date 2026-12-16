"""Project-relative document access, draft analysis and conditional writes."""

import hashlib
import os
import re
import stat
import tempfile
from pathlib import Path
from threading import Lock

from autocruise.project.config import AutocruiseConfig, load_config, parse_config
from autocruise.scenarios import documents, spec
from autocruise.scenarios.inspection import Inspection, syntax_issue
from autocruise.scenarios.loader import load_scenario
from autocruise.scenarios.suite import Suite

from ..errors import Problem
from ..schemas import Analysis, Diagnostic, Document, Entry, Kind, ProjectInfo
from ..state import StudioSettings

MANIFEST = "autocruise.toml"
EXTENSIONS = {".json", ".yaml", ".yml"}
MODELS = {"scenario": spec.ScenarioFile, "flow": spec.Flow, "suite": Suite, "handler": spec.Handler}
INVALID = (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError)


def revision(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def check_root(root: Path, directory: Path) -> Path:
    target = directory.resolve()
    if target == root or not target.is_relative_to(root):
        raise Problem(403, "forbidden", "Directory must be inside the project.")
    return target


def diagnostic(exc: Exception, root: Path) -> Diagnostic:
    cause = exc.__cause__ or exc
    mark = getattr(cause, "problem_mark", None)
    line = mark.line + 1 if mark else getattr(cause, "lineno", None)
    col = mark.column + 1 if mark else getattr(cause, "colno", None)
    message = "Check the document structure."
    if isinstance(exc, ValueError):
        message = str(exc).replace(str(root) + os.sep, "").splitlines()[0][:500]
        location = re.search(r":(\d+):(\d+) ", message)
        if location:
            line, col = map(int, location.groups())
    return Diagnostic(severity="error", code="document_invalid", message=message, line=line, column=col)


class Documents:
    def __init__(self, settings: StudioSettings):
        self.root = settings.workspace_dir.resolve()
        self.settings = settings
        self.lock = Lock()

    def config(self) -> AutocruiseConfig:
        path = self.root / MANIFEST
        if path.is_symlink():
            raise Problem(403, "forbidden", "The project manifest cannot be a symlink.")
        try:
            return load_config(path)
        except INVALID:
            # Keep the manifest accessible for repair.
            return AutocruiseConfig()

    def project(self) -> ProjectInfo:
        cfg = self.config()
        return ProjectInfo(
            demo=self.settings.demo,
            name=self.settings.project_name or cfg.project_name or self.root.name,
            app=cfg.app,
            profile=cfg.profile,
            scenarios_dir=self.roots(cfg)["scenario"].relative_to(self.root).as_posix(),
            flows_dir=self.roots(cfg)["flow"].relative_to(self.root).as_posix(),
            handlers_dir=self.roots(cfg)["handler"].relative_to(self.root).as_posix(),
            handlers=cfg.handlers,
        )

    def roots(self, cfg: AutocruiseConfig) -> dict[Kind, Path]:
        paths: dict[Kind, Path] = {
            "scenario": self.settings.scenarios_dir,
            "flow": self.root / cfg.flows_dir,
            "handler": self.root / cfg.handlers_dir,
            "suite": self.root / cfg.suites_dir,
        }
        return {kind: check_root(self.root, folder) for kind, folder in paths.items()}

    def tree(self) -> list[Entry]:
        entries = []
        for kind, folder in self.roots(self.config()).items():
            for path in sorted(folder.rglob("*")):
                if path.suffix.lower() in EXTENSIONS and not path.is_symlink() and path.is_file():
                    entries.append(Entry(path=path.relative_to(self.root).as_posix(), kind=kind))
        manifest = self.root / MANIFEST
        if manifest.is_file():
            entries.append(Entry(path=MANIFEST, kind="config"))
        return entries

    def resolve(self, name: str, cfg: AutocruiseConfig) -> tuple[Path, Kind]:
        if not name or "\x00" in name or "\\" in name or any(p in {"", ".", ".."} for p in name.split("/")):
            raise Problem(403, "forbidden", "Invalid document path.")
        path = self.root / name
        if path.resolve() != path or path.is_symlink():
            raise Problem(403, "forbidden", "Symbolic links are not supported.")
        if name == MANIFEST:
            return path, "config"
        for kind, folder in self.roots(cfg).items():
            if folder in path.parents and path.suffix.lower() in EXTENSIONS:
                return path, kind
        raise Problem(403, "forbidden", "Unsupported document location or format.")

    def analyze(self, path: Path, kind: Kind, source: str, cfg: AutocruiseConfig) -> Analysis:
        try:
            if kind == "config":
                draft = parse_config(source, path)
                if self.settings.demo != draft.demo:
                    raise ValueError("Use a separate project to switch between Library and physical devices.")
                self.roots(draft)
                check_root(self.root, self.root / draft.scenarios_dir)
                check_root(self.root, self.root / draft.runs_dir)
                return Analysis(name=draft.project_name, step_count=None, diagnostics=[])
            self.roots(cfg)
            name = path.relative_to(self.root).as_posix()
            try:
                data = documents.parse(source, path)
            except ValueError as exc:
                return Analysis(name=None, step_count=None, diagnostics=[syntax_issue(exc, name)])
            graph = Inspection(self.root, cfg)
            doc = graph.inspect(path, data, MODELS[kind])
            if doc and not graph.issues and kind == "scenario":
                scenario = load_scenario(path, root=self.root, config=cfg, definitions=graph.definitions)
                graph.lint(scenario)
                if any(step.secret for step in scenario.steps):
                    graph.issues.append(
                        Diagnostic(
                            path=name,
                            severity="info",
                            code="secret_input",
                            message="Secret input suppresses run evidence. Disable recovery, AI checks and triage.",
                        )
                    )
            return Analysis(
                name=doc.name if doc else None,
                step_count=len(data["steps"]) if isinstance(data.get("steps"), list) else None,
                diagnostics=graph.issues,
                dependencies=sorted(graph.dependencies),
            )
        except INVALID as exc:
            issue = diagnostic(exc, self.root)
            issue.path = path.relative_to(self.root).as_posix()
            return Analysis(name=None, step_count=None, diagnostics=[issue])

    def validate(self, name: str, source: str) -> Analysis:
        cfg = self.config()
        path, kind = self.resolve(name, cfg)
        return self.analyze(path, kind, source, cfg)

    @staticmethod
    def contents(path: Path, name: str) -> bytes:
        if not path.is_file():
            raise Problem(404, "document_not_found", "Document not found.", path=name)
        return path.read_bytes()

    def document(self, name: str, path: Path, kind: Kind, raw: bytes, cfg: AutocruiseConfig) -> Document:
        try:
            source = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise Problem(422, "document_invalid", "Expected UTF-8 text.", path=name) from exc
        analysis = self.analyze(path, kind, source, cfg)
        return Document(
            path=name,
            kind=kind,
            format={".toml": "toml", ".json": "json"}.get(path.suffix.lower(), "yaml"),
            revision=revision(raw),
            source=source,
            **analysis.model_dump(),
        )

    def read(self, name: str) -> Document:
        cfg = self.config()
        path, kind = self.resolve(name, cfg)
        return self.document(name, path, kind, self.contents(path, name), cfg)

    def create(self, name: str, source: str, *, allow_invalid=False) -> Document:
        """Publish a validated new definition without replacing an existing file."""
        with self.lock:
            cfg = self.config()
            path, kind = self.resolve(name, cfg)
            if kind not in {"scenario", "flow", "handler"} or path.suffix != ".yaml":
                raise Problem(403, "forbidden", "Only YAML scenarios, flows and handlers can be created.")
            ref = path.relative_to(self.roots(cfg)[kind]).with_suffix("").as_posix()
            if not re.fullmatch(r"[\w-]+(?:/[\w-]+)*", ref):
                raise Problem(422, "document_invalid", "Use a definition name without an extension.")
            if any(path.with_suffix(ext).exists() for ext in EXTENSIONS):
                raise Problem(409, "document_conflict", "This name is already in use.", path=name)
            raw = source.encode("utf-8")
            doc = self.document(name, path, kind, raw, cfg)
            if (not allow_invalid or kind == "config") and any(
                d.severity == "error" for d in doc.diagnostics
            ):
                raise Problem(
                    422,
                    "document_invalid",
                    "Resolve validation errors before saving.",
                    path=name,
                    diagnostics=doc.diagnostics,
                )
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
                temp.write(raw)
                temp.flush()
                os.fsync(temp.fileno())
                try:
                    os.link(temp.name, path)
                except FileExistsError as exc:
                    raise Problem(
                        409, "document_conflict", "This name is already in use.", path=name
                    ) from exc
            return doc

    def save(self, name: str, source: str, match: str, *, allow_invalid=False) -> Document:
        with self.lock:
            cfg = self.config()
            path, kind = self.resolve(name, cfg)

            def check_revision():
                if f'"{revision(self.contents(path, name))}"' != match:
                    raise Problem(412, "document_conflict", "The document changed on disk.", path=name)

            check_revision()
            raw = source.encode("utf-8")
            doc = self.document(name, path, kind, raw, cfg)
            if (not allow_invalid or kind == "config") and any(
                d.severity == "error" for d in doc.diagnostics
            ):
                raise Problem(
                    422,
                    "document_invalid",
                    "Resolve validation errors before saving.",
                    path=name,
                    diagnostics=doc.diagnostics,
                )
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                temp_path = Path(temp.name)
                try:
                    temp.write(raw)
                    temp.flush()
                    os.fsync(temp.fileno())
                    temp.close()
                    temp_path.chmod(stat.S_IMODE(path.stat().st_mode) & 0o777)
                    check_revision()
                    temp_path.replace(path)
                finally:
                    temp_path.unlink(missing_ok=True)
            return doc
