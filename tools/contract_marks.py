"""The contract's marks for what isn't built yet, and the implemented view (B17 plan §2, contract 0.13.0).

Three marks, read by drop-backend's tests and drift tool and by drop-frontend's live mode and e2e:
- `x-implemented: false` with `x-task: B19` on an operation, a response, a parameter, a request body, a
  property, a schema or WS message (`$defs`) or a `oneOf` entry: not built yet. A marked property is never
  required.
- `x-unimplemented-values: {VALUE: B16}` on an enum: these values aren't produced or accepted yet.
- `x-pending: [{task, change}]` on something served today that changes later (a rule, a tightening, a
  removal): the schema keeps today's shape, the description says what changes, and `change` names it.

`implemented_view(doc)` is what the server does today: the document without anything marked
`x-implemented: false` (and without those names in `required`), without the `x-unimplemented-values`, and
without a path whose every operation was marked. `x-pending` nodes are left as they are. A task that builds
its part removes its marks in a patch bump, and from then on the tests hold the code to the shape.

CLI: `python -m tools.contract_marks` prints the field → task lines for the CHANGELOG (exit 1 on a bad mark).
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import yaml

ROOT: Final = Path(__file__).resolve().parent.parent
OPENAPI_PATH: Final = ROOT / "contracts" / "openapi.yaml"
WS_PATH: Final = ROOT / "contracts" / "ws-events.schema.json"

IMPLEMENTED: Final = "x-implemented"
TASK: Final = "x-task"
VALUES: Final = "x-unimplemented-values"
PENDING: Final = "x-pending"
TASK_ID: Final = re.compile(r"^B\d{2}[a-z]?$")
HTTP_METHODS: Final = frozenset({"get", "put", "post", "delete", "patch", "head", "options", "trace"})
MARKABLE_IN: Final = frozenset({"properties", "$defs", "schemas", "responses"})  # a child of these mappings
MARKABLE_LISTS: Final = frozenset({"parameters", "oneOf", "anyOf"})  # an element of these lists

Doc = dict[str, Any]
Kind = Literal["new", "value", "pending"]


@dataclass(frozen=True)
class Mark:
    kind: Kind  # new: x-implemented false; value: an enum value; pending: an x-pending entry
    pointer: str  # JSON pointer to the marked node
    label: str  # how the CHANGELOG names it, e.g. `DropSummary.code`, `GET /drops 403`, `WS lobby`
    task: str
    file: str  # openapi | ws
    change: str | None  # pending only


def is_marked(node: Any) -> bool:
    return isinstance(node, dict) and node.get(IMPLEMENTED) is False


# ---------------------------------------------------------------- the implemented view
def implemented_view(doc: Doc) -> Doc:
    view: Doc = _strip(doc, ())
    return view


def _strip(node: Any, path: tuple[str, ...]) -> Any:
    if isinstance(node, list):
        return [_strip(v, (*path, str(i))) for i, v in enumerate(node) if not is_marked(v)]
    if not isinstance(node, dict):
        return node
    out: Doc = {k: _strip(v, (*path, k)) for k, v in node.items() if k != VALUES and not is_marked(v)}
    props = node.get("properties")
    if isinstance(props, dict) and isinstance(out.get("required"), list):
        gone = {name for name, prop in props.items() if is_marked(prop)}
        out["required"] = [name for name in out["required"] if name not in gone]
    parts = node.get("allOf")
    if isinstance(parts, list) and isinstance(out.get("allOf"), list):  # a property marked in one part
        gone = {
            n
            for part in parts
            if isinstance(part, dict)
            for n, v in (part.get("properties") or {}).items()
            if is_marked(v)
        }
        for part in out["allOf"]:
            if isinstance(part, dict) and isinstance(part.get("required"), list):
                part["required"] = [n for n in part["required"] if n not in gone]
    if isinstance(node.get(VALUES), dict) and isinstance(out.get("enum"), list):
        out["enum"] = [v for v in out["enum"] if v not in node[VALUES]]
    if path == ("paths",):  # a path whose every operation is marked isn't served at all
        out = {p: item for p, item in out.items() if isinstance(item, dict) and HTTP_METHODS & set(item)}
    return out


def marked_operations(doc: Doc) -> set[tuple[str, str]]:
    """(METHOD, path) of every operation marked `x-implemented: false`."""
    return {
        (method.upper(), path)
        for path, item in (doc.get("paths") or {}).items()
        for method, op in item.items()
        if method in HTTP_METHODS and is_marked(op)
    }


# ---------------------------------------------------------------- the marks and their labels
def marks(doc: Doc, file: str) -> list[Mark]:
    """Every mark in document order. Inside a marked node nothing more is listed; a marked `oneOf` entry
    stands for its marked `$defs` entry, which is listed instead."""
    found: list[Mark] = []
    _collect(doc, doc, [], file, found, in_list=None)
    return found


def _collect(doc: Doc, node: Any, seg: list[str], file: str, found: list[Mark], in_list: str | None) -> None:
    if isinstance(node, list):
        for i, value in enumerate(node):
            _collect(doc, value, [*seg, str(i)], file, found, in_list=seg[-1] if seg else None)
        return
    if not isinstance(node, dict):
        return
    pointer = "/" + "/".join(s.replace("~", "~0").replace("/", "~1") for s in seg)
    if is_marked(node):
        if in_list not in ("oneOf", "anyOf"):
            found.append(Mark("new", pointer, _label(doc, seg, file), str(node.get(TASK, "")), file, None))
        return
    if isinstance(node.get(VALUES), dict):
        head = _label(doc, seg, file)
        found.extend(
            Mark("value", pointer, f"{head} {v}", str(t), file, None) for v, t in node[VALUES].items()
        )
    if isinstance(node.get(PENDING), list):
        head = _label(doc, seg, file)
        for entry in node[PENDING]:
            if isinstance(entry, dict):
                found.append(
                    Mark(
                        "pending",
                        pointer,
                        head,
                        str(entry.get("task", "")),
                        file,
                        str(entry.get("change", "")),
                    )
                )
    for key, value in node.items():
        if key not in (PENDING, VALUES):
            _collect(doc, value, [*seg, key], file, found, in_list=None)


def _label(doc: Doc, seg: list[str], file: str) -> str:
    if not seg:
        return "the contract" if file == "openapi" else "WS (root)"
    if file == "ws" and seg[0] == "$defs" and len(seg) > 1:
        definition = doc["$defs"].get(seg[1], {})
        const = (definition.get("properties") or {}).get("type", {}).get("const")
        return f"WS {const or seg[1]}" + _tail(seg[2:])
    if seg[0] == "paths" and len(seg) > 1:
        path = seg[1]
        if len(seg) == 2:
            return path
        method, rest = seg[2], seg[3:]
        if method == "parameters" and rest:
            param = doc["paths"][path]["parameters"][int(rest[0])]
            return f"{path} {param.get('name')} ({param.get('in')})"
        head = f"{method.upper()} {path}"
        if rest[:1] == ["parameters"] and len(rest) > 1:
            param = doc["paths"][path][method]["parameters"][int(rest[1])]
            where = "?" if param.get("in") == "query" else ""
            return f"{head} {where}{param.get('name')}" + ("" if where else f" ({param.get('in')})")
        if rest[:1] == ["responses"] and len(rest) > 1:
            return f"{head} {rest[1]}" + _tail(rest[2:])
        if rest[:1] == ["requestBody"]:
            return f"{head} body" + _tail(rest[1:])
        return head + _tail(rest)
    if seg[:2] == ["components", "schemas"] and len(seg) > 2:
        return seg[2] + _tail(seg[3:])
    return "/".join(seg)


def _tail(rest: list[str]) -> str:
    out, i = "", 0
    while i < len(rest):
        part = rest[i]
        if part == "properties" and i + 1 < len(rest):
            out += "." + rest[i + 1]
            i += 2
            continue
        if part == "content":  # content/<media type>/schema
            i += 2
            continue
        if part == "items":
            out += "[]"
        i += 1  # schema, allOf/oneOf and their indexes say nothing a reader needs
    return out


# ---------------------------------------------------------------- checks
def mark_problems(doc: Doc) -> list[str]:
    """Marks that are malformed, on a node that can't carry one, or that would leave the view inconsistent."""
    problems: list[str] = []
    _check(doc, doc, [], problems, in_list=None, under_mark=False)
    return problems


def _check(
    doc: Doc, node: Any, seg: list[str], problems: list[str], in_list: str | None, under_mark: bool
) -> None:
    if isinstance(node, list):
        for i, value in enumerate(node):
            _check(
                doc, value, [*seg, str(i)], problems, in_list=seg[-1] if seg else None, under_mark=under_mark
            )
        return
    if not isinstance(node, dict):
        return
    pointer = "/" + "/".join(seg)
    marked = is_marked(node)
    if IMPLEMENTED in node and not marked:
        problems.append(f"{pointer}: x-implemented must be false (drop the key once it is built)")
    if marked:
        if not _markable(seg, in_list):
            problems.append(f"{pointer}: x-implemented can't go here (not a markable node)")
        if not TASK_ID.match(str(node.get(TASK, ""))):
            problems.append(f"{pointer}: x-task must name a task, such as B19")
    elif TASK in node and IMPLEMENTED not in node:
        problems.append(f"{pointer}: x-task without x-implemented: false")
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        target_marked = is_marked(_resolve(doc, ref))
        if marked and in_list in ("oneOf", "anyOf") and not target_marked:  # the entry stands for its def
            problems.append(f"{pointer}: marked, but {ref} isn't")
        if not marked and not under_mark and target_marked:
            problems.append(f"{pointer}: not marked, but {ref} is (the view would lose its target)")
    values = node.get(VALUES)
    if values is not None:
        enum = node.get("enum") or []
        if not isinstance(values, dict):
            problems.append(f"{pointer}: x-unimplemented-values must map each enum value to its task")
        else:
            for value, task in values.items():
                if value not in enum:
                    problems.append(
                        f"{pointer}: x-unimplemented-values names {value}, which isn't in its enum"
                    )
                if not TASK_ID.match(str(task)):
                    problems.append(f"{pointer}: x-unimplemented-values {value}: {task!r} is not a task id")
    entries = node.get(PENDING)
    if entries is not None:
        good = (
            isinstance(entries, list)
            and entries
            and all(
                isinstance(e, dict)
                and TASK_ID.match(str(e.get("task", "")))
                and str(e.get("change", "")).strip()
                for e in entries
            )
        )
        if not good:
            problems.append(f"{pointer}: each x-pending entry needs a task (such as B19) and a change")
    props = node.get("properties")
    if isinstance(props, dict) and isinstance(node.get("required"), list):
        problems.extend(
            f"{pointer}/properties/{name}: a marked property can't be required"
            for name in node["required"]
            if is_marked(props.get(name))
        )
    parts = node.get("allOf")
    if isinstance(parts, list):  # required in one part, marked in another
        marked_names = {
            n
            for part in parts
            if isinstance(part, dict)
            for n, v in (part.get("properties") or {}).items()
            if is_marked(v)
        }
        problems.extend(
            f"{pointer}/allOf: {name} is marked, so it can't be required"
            for part in parts
            if isinstance(part, dict)
            for name in part.get("required") or []
            if name in marked_names
        )
    for key, value in node.items():
        _check(doc, value, [*seg, key], problems, in_list=None, under_mark=under_mark or marked)


def _markable(seg: list[str], in_list: str | None) -> bool:
    if in_list is not None:
        return in_list in MARKABLE_LISTS
    if len(seg) < 2:
        return False
    if seg[-2] in MARKABLE_IN or seg[-1] == "requestBody":
        return True
    return len(seg) == 3 and seg[0] == "paths" and seg[2] in HTTP_METHODS


def _resolve(doc: Doc, ref: str) -> Any:
    node: Any = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


# ---------------------------------------------------------------- the CHANGELOG's field → task lines
def _task_key(task: str) -> tuple[int, str]:
    return (int(task[1:3]), task[3:]) if TASK_ID.match(task) else (10**6, task)


def render_changelog(found: list[Mark]) -> list[str]:
    """One line per task for what isn't built (`- **B19**: `a`, `b``), then one per task for what changes
    later (`- **B20** (changes later): `x` (what)`), labels in document order."""
    new: dict[str, list[str]] = defaultdict(list)
    later: dict[str, list[str]] = defaultdict(list)
    for mark in found:
        if mark.kind == "pending":
            later[mark.task].append(f"`{mark.label}` ({mark.change})")
        else:
            new[mark.task].append(f"`{mark.label}`")
    lines = [f"- **{t}**: " + ", ".join(dict.fromkeys(new[t])) for t in sorted(new, key=_task_key)]
    lines += [
        f"- **{t}** (changes later): " + "; ".join(dict.fromkeys(later[t]))
        for t in sorted(later, key=_task_key)
    ]
    return lines


def load_openapi(path: Path = OPENAPI_PATH) -> Doc:
    data: Doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def load_ws(path: Path = WS_PATH) -> Doc:
    data: Doc = json.loads(path.read_text(encoding="utf-8"))
    return data


def all_marks() -> list[Mark]:
    return [*marks(load_openapi(), "openapi"), *marks(load_ws(), "ws")]


def main() -> int:
    problems = [f"openapi.yaml {p}" for p in mark_problems(load_openapi())]
    problems += [f"ws-events.schema.json {p}" for p in mark_problems(load_ws())]
    for problem in problems:
        print(f"MARK: {problem}", file=sys.stderr)
    if problems:
        return 1
    for line in render_changelog(all_marks()):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
