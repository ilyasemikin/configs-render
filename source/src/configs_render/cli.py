import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import tomllib

import tomli_w


NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


class RenderError(Exception):
    pass


def load_json(text):
    def reject_constant(value):
        raise ValueError("non-finite JSON number")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    return json.loads(text.removeprefix("\ufeff"), parse_constant=reject_constant, object_pairs_hook=unique_object)


def names(value, field):
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not NAME.fullmatch(item) for item in value
    ):
        raise RenderError(f"{field} must be a list of environment variable names")
    if len(set(value)) != len(value):
        raise RenderError(f"{field} contains duplicate names")
    return set(value)


def substitute(value, variables, environment):
    if isinstance(value, str):
        return PLACEHOLDER.sub(
            lambda match: environment[match[1] or match[2]]
            if (match[1] or match[2]) in variables else match[0],
            value,
        )
    if isinstance(value, list):
        return [substitute(item, variables, environment) for item in value]
    if isinstance(value, dict):
        return {key: substitute(item, variables, environment) for key, item in value.items()}
    return value


def render(template, format_name, variables, environment):
    try:
        if format_name == "json":
            document = load_json(template)
            result = substitute(document, variables, environment)
            return json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if format_name == "toml":
            document = tomllib.loads(template.removeprefix("\ufeff"))
            result = tomli_w.dumps(substitute(document, variables, environment))
            tomllib.loads(result)
            return result
        return substitute(template, variables, environment)
    except (ValueError, TypeError, OverflowError) as error:
        raise RenderError(f"invalid {format_name} template or rendered document") from error


def prepare(manifest_path, environment):
    try:
        manifest = load_json(manifest_path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as error:
        raise RenderError("invalid JSON manifest") from error
    if not isinstance(manifest, dict) or set(manifest) != {"version", "files"}:
        raise RenderError("manifest must contain only version and files")
    if type(manifest["version"]) is not int or manifest["version"] != 1:
        raise RenderError("unsupported manifest version")
    if not isinstance(manifest["files"], list) or not manifest["files"]:
        raise RenderError("files must be a non-empty list")
    prepared = []
    sources = set()
    targets = set()
    for index, job in enumerate(manifest["files"], 1):
        try:
            required = {"template", "output", "format", "variables"}
            if not isinstance(job, dict) or not required <= job.keys() or (
                job.keys() - required - {"allow_empty"}
            ):
                raise RenderError("file must contain template, output, format, variables and optional allow_empty")
            if job["format"] not in ("json", "toml", "text"):
                raise RenderError("format must be json, toml or text")
            for field in ("template", "output"):
                if not isinstance(job[field], str) or not job[field]:
                    raise RenderError(f"{field} must be a non-empty path")
            variables = names(job["variables"], "variables")
            allow_empty = names(job.get("allow_empty", []), "allow_empty")
            if not allow_empty <= variables:
                raise RenderError("allow_empty must be a subset of variables")
            for name in sorted(variables):
                if name not in environment:
                    raise RenderError(f"missing environment variable: {name}")
                if not environment[name] and name not in allow_empty:
                    raise RenderError(f"empty environment variable: {name}")
            source = (manifest_path.parent / job["template"]).resolve()
            target = (manifest_path.parent / job["output"]).resolve()
            if target in targets:
                raise RenderError("duplicate output path")
            targets.add(target)
            sources.add(source)
            content = render(source.read_text(encoding="utf-8"), job["format"], variables, environment)
            prepared.append((target, content))
        except RenderError as error:
            raise RenderError(f"file {index}: {error}") from error
    if sources & targets:
        raise RenderError("output paths must not overwrite templates")
    if manifest_path.resolve() in targets:
        raise RenderError("output paths must not overwrite the manifest")
    return prepared


def write_atomic(target, content):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=target.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(manifest_path, environment):
    prepared = prepare(manifest_path, environment)
    for target, content in prepared:
        write_atomic(target, content)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Render configuration from environment variables")
    parser.add_argument("manifest", type=Path, help="JSON manifest; paths are relative to its directory")
    args = parser.parse_args(argv)
    try:
        run(args.manifest, os.environ)
    except RenderError as error:
        print(f"configs-render: {error}", file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as error:
        print(f"configs-render: cannot read or write configuration ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0
