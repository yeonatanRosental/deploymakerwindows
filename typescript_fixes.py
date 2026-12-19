"""Optional, literal TypeScript substitutions for the disposable source export."""
import hashlib
import json
import re
from pathlib import Path


def _relative(file):
    path = Path(file)
    if (path.is_absolute() or ".." in path.parts or str(path) != file
            or any(c in file for c in '\\:*?"<>|\r\n\0')
            or (path.suffix.lower() not in (".ts", ".tsx", ".mts", ".cts")
                and not re.fullmatch(r"tsconfig(?:\.[\w-]+)*\.json", path.name))):
        raise ValueError("Expected a relative TypeScript or tsconfig path in typescript-fixes.json")
    return path


def load(path, repo):
    if not path.exists():
        return []
    config = json.loads(path.read_bytes())
    if not isinstance(config, dict) or not isinstance(config.get(repo, []), list):
        raise ValueError("typescript-fixes.json must map repository names to lists of substitutions")
    rules = config.get(repo, [])
    for rule in rules:
        if (not isinstance(rule, dict) or set(rule) != {"file", "find", "replace"}
                or not all(isinstance(value, str) and value for value in rule.values())):
            raise ValueError("Each TypeScript rule needs nonempty file, find and replace strings")
        _relative(rule["file"])
    return rules


def revision(rules):
    # Preserve compatibility with old archives when no rules apply.
    if not rules:
        return 0
    return hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()


def apply_to_export(code, rules):
    if code.is_symlink():
        raise ValueError("Cannot apply TypeScript fixes through a symlink")
    root = code.resolve()
    changed = []
    for rule in rules:
        path = root / _relative(rule["file"])
        if path.resolve() != path:
            raise ValueError("Cannot apply TypeScript fixes through a symlink")
        if not path.is_file():
            continue
        source = path.read_bytes().decode("utf-8")
        before, after = rule["find"], rule["replace"]
        first = source.find(before)
        if first == -1 or source.find(before, first + 1) != -1 or after in source:
            continue
        path.write_bytes(source.replace(before, after, 1).encode("utf-8"))
        if rule["file"] not in changed:
            changed.append(rule["file"])
    return changed
