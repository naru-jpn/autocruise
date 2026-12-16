"""Explain validation failures using authored paths, before lowering or device access."""

from difflib import get_close_matches
from pathlib import Path

from ruamel.yaml.constructor import DuplicateKeyError

from . import documents, spec
from .diagnostics import Diagnostic, InvalidDocument, locate, problem
from .loader import reference
from .models import _VAR_RE


def syntax_issue(exc, name):
    cause = exc.__cause__ or exc
    mark = getattr(cause, "problem_mark", None)
    duplicate = isinstance(cause, (DuplicateKeyError, documents.DuplicateKey))
    return Diagnostic(
        path=name,
        code="syntax.duplicate_key" if duplicate else "syntax.invalid",
        message="Remove the duplicate key."
        if duplicate
        else getattr(cause, "problem", None)
        or getattr(cause, "msg", None)
        or "Check the document syntax and top-level mapping.",
        line=mark.line + 1 if mark else getattr(cause, "lineno", 1),
        column=mark.column + 1 if mark else getattr(cause, "colno", 1),
    )


def strings(value, field):
    if isinstance(value, str):
        for match in _VAR_RE.finditer(value):
            yield field, match[1]
    elif isinstance(value, (dict, list)):
        for k, v in value.items() if isinstance(value, dict) else enumerate(value):
            yield from strings(v, [*field, k])


class Inspection:
    def __init__(self, root: Path, config):
        self.root = root
        self.cfg = config
        self.sources = {}
        self.trails = {}
        self.issues = []
        self.dependencies = set()
        self.targets = {}
        self.definitions = {}

    def add(self, issue, trail):
        self.issues.append(issue.model_copy(update={"related": trail}))

    def inspect(self, path, data, model, trail=()):
        name = path.relative_to(self.root).as_posix()
        if name in self.sources:
            return
        self.sources[name] = data
        self.trails[name] = list(trail)
        try:
            doc = documents.validate(model, data, name)
        except InvalidDocument as exc:
            for issue in exc.issues:
                self.add(issue, list(trail))
            return
        self.definitions[path] = doc
        scope = doc.vars if model is spec.ScenarioFile else doc.inputs if model is spec.Flow else {}

        def emit(field, code, message, **kw):
            self.add(problem(data, name, field, code, message, **kw), list(trail))

        for key in ("steps", "setup", "when", "fail") if model is not spec.Handler else tuple(data):
            for field, var in strings(data.get(key), [key]):
                if var not in scope:
                    guesses = get_close_matches(var, scope, n=1, cutoff=0.72)
                    emit(
                        field,
                        "variable.undefined",
                        f"Unknown variable {var!r}.",
                        variable=var,
                        replacement=guesses[0] if guesses else None,
                    )

        def visit(kind, ref, field, arguments=None):
            folder = self.root / (self.cfg.flows_dir if kind == "flow" else self.cfg.handlers_dir)
            for ext in (".yaml", ".yml", ".json"):
                self.dependencies.add((folder / (ref + ext)).relative_to(self.root).as_posix())
            try:
                child = reference(folder, ref)
            except ValueError:
                emit(
                    field,
                    kind + ".not_found",
                    f"Expected one {kind} named {ref!r}. Check its name and extension.",
                )
                return
            target = child.relative_to(self.root).as_posix()
            if target == name or any(loc.path == target for loc in trail):
                emit(field, "flow.circular_reference", f"Circular flow reference to {ref!r}.")
                return
            if len(trail) >= 23:
                emit(field, "flow.depth", "Flow nesting exceeds 24 levels.")
                return
            next_trail = [locate(data, name, field), *trail]
            if target not in self.sources:
                try:
                    nested = documents.read(child)
                except (OSError, ValueError) as exc:
                    self.add(syntax_issue(exc, target), next_trail)
                    return
                self.inspect(child, nested, spec.Flow if kind == "flow" else spec.Handler, next_trail)
            if kind == "handler":
                self.targets[ref] = target
            else:
                inputs = self.sources[target].get("inputs", {})
                if not isinstance(inputs, dict):
                    return
                args = arguments or {}
                for k, v in inputs.items():
                    if isinstance(v, dict) and v.get("required") and k not in args:
                        emit(
                            [*field, "with", k],
                            "flow.missing_input",
                            f"Supply required input {k!r} for {ref}.",
                            argument=k,
                        )
                for k in args.keys() - inputs.keys():
                    emit([*field, "with", k], "flow.unknown_input", f"{ref} has no input {k!r}.")

        for i, step in enumerate(getattr(doc, "steps", None) or []):
            if isinstance(step, spec.IncludeStep):
                call = step.include
                visit(
                    "flow",
                    call if isinstance(call, str) else call.flow,
                    ["steps", i, "include"],
                    None if isinstance(call, str) else call.arguments,
                )
        names = getattr(doc, "handlers", None)
        if model is spec.ScenarioFile and names is None:
            names = self.cfg.handlers
        for i, handler in enumerate(names or []):
            visit("handler", handler, ["handlers", i])
        return doc

    def lint(self, scenario):
        from .lint import notices

        root = next(iter(self.sources))
        for code, message, step, handler in notices(scenario):
            name = root
            field = []
            if step:
                name = Path(step.origin).relative_to(self.root).as_posix()
                field = ["steps", step.position]
            if handler is not None:
                name = list(self.targets.values())[handler]
                field = ["when"]
            self.add(
                problem(self.sources[name], name, field, code, message, severity="warning"), self.trails[name]
            )
