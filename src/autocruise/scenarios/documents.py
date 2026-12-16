"""Round-trip YAML 1.2 and JSON, with strict keys and source diagnostics."""

import io
import json
from pathlib import Path

from pydantic import ValidationError
from ruamel.yaml import YAML, YAMLError
from ruamel.yaml.comments import CommentedMap

from .diagnostics import InvalidDocument, schema_issues


def codec():
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 110
    yaml.allow_duplicate_keys = False
    return yaml


class DuplicateKey(ValueError):
    pass


def unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise DuplicateKey(f"Duplicate key {k!r}")
        result[k] = v
    return result


def read(path: Path):
    return parse(path.read_text(encoding="utf-8"), path)


def parse(text, path):
    try:
        data = (
            json.loads(text, object_pairs_hook=unique)
            if path.suffix.lower() == ".json"
            else codec().load(text)
        )
    except (YAMLError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping.")  # noqa: TRY004 - malformed file
    return data


def validate(model, data, path):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise InvalidDocument(schema_issues(model, data, path, exc)) from exc


def merge(old, new):
    if old == new and type(old) is not bool:
        return old
    if isinstance(new, dict):
        obj = old if isinstance(old, CommentedMap) else CommentedMap()
        for key in list(obj):
            if key not in new:
                del obj[key]
        for key, value in new.items():
            obj[key] = merge(obj.get(key), value)
        if set(obj) <= {"id", "text", "contains", "role", "index", "selector", "x", "y"} and len(obj) <= 3:
            obj.fa.set_flow_style()
        return obj
    if isinstance(new, list):
        out = old if isinstance(old, list) else []
        out[:] = [merge(out[i] if i < len(out) else None, v) for i, v in enumerate(new)]
        return out
    return new


def render(data, path, old=None):
    if path.suffix.lower() == ".json":
        return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    stream = io.StringIO()
    codec().dump(merge(old, data), stream)
    return stream.getvalue()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    old = read(path) if path.is_file() else None
    if old == data:
        return
    text = render(data, path, old)
    if parse(text, path) != data:
        raise ValueError(f"{path}: cannot preserve the document safely.")
    path.write_text(text, encoding="utf-8")
