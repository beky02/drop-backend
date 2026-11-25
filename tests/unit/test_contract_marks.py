"""B17: the contract's marks and the implemented view (`tools/contract_marks.py`, plan §2).

The view is what the server does today: the contract minus everything marked `x-implemented: false` and
minus the enum values in `x-unimplemented-values`. `x-pending` nodes keep today's shape, so the view leaves
them alone.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from tools.contract_marks import Mark, implemented_view, mark_problems, marks, render_changelog

NEW = {"x-implemented": False, "x-task": "B19"}


def _doc() -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "paths": {
            "/drops": {
                "get": {
                    "parameters": [
                        {"name": "status", "in": "query"},
                        {"name": "order", "in": "query", **NEW},
                    ],
                    "responses": {
                        "200": {"description": "ok"},
                        "403": {"description": "NOT_REGISTERED", "x-implemented": False, "x-task": "B21"},
                    },
                },
                "post": {
                    "requestBody": {"content": {}, "x-implemented": False, "x-task": "B20"},
                    "responses": {"201": {"description": "ok"}},
                    "x-pending": [{"task": "B20", "change": "joins while LIVE"}],
                },
            },
            "/drops/by-code/{code}": {
                "parameters": [{"name": "code", "in": "path"}],
                "get": {"responses": {"200": {"description": "ok"}}, **NEW},
            },
        },
        "components": {
            "schemas": {
                "ErrorCode": {
                    "type": "string",
                    "enum": ["NOT_FOUND", "HANDLE_TAKEN", "OTP_LOCKED"],
                    "x-unimplemented-values": {"HANDLE_TAKEN": "B16", "OTP_LOCKED": "B16"},
                },
                "DropSummary": {
                    "type": "object",
                    "required": ["id", "status"],
                    "properties": {
                        "id": {"type": "string"},
                        "status": {"type": "string"},
                        "code": {"type": "string", **NEW},
                        "product": {
                            "type": "object",
                            "required": ["name"],
                            "properties": {
                                "name": {"type": "string"},
                                "imageSmall": {"type": "string", **NEW},
                            },
                        },
                        "bids": {
                            "type": "array",
                            "items": {"type": "object", "properties": {"seq": {"type": "integer", **NEW}}},
                        },
                    },
                },
                "Lobby": {"type": "object", **NEW},
            }
        },
    }


def _ws() -> dict[str, Any]:
    return {
        "$defs": {
            "ServerMessage": {
                "oneOf": [
                    {"$ref": "#/$defs/paused"},
                    {"$ref": "#/$defs/lobby", "x-implemented": False, "x-task": "B21"},
                ]
            },
            "paused": {
                "type": "object",
                "required": ["type", "reason"],
                "properties": {
                    "type": {"const": "paused"},
                    "reason": {"type": "string"},
                    "pausedAt": {"type": "string", "x-implemented": False, "x-task": "B21"},
                },
            },
            "lobby": {
                "type": "object",
                "properties": {"type": {"const": "lobby"}},
                "x-implemented": False,
                "x-task": "B21",
            },
        }
    }


def test_view_drops_a_marked_operation_and_an_emptied_path() -> None:
    view = implemented_view(_doc())
    assert "/drops/by-code/{code}" not in view["paths"]
    assert set(view["paths"]["/drops"]) == {"get", "post"}


def test_view_drops_a_marked_property_and_its_required_entry() -> None:
    doc = _doc()
    doc["components"]["schemas"]["DropSummary"]["required"].append("code")  # a bad mark: still required
    view = implemented_view(doc)
    summary = view["components"]["schemas"]["DropSummary"]
    assert "code" not in summary["properties"] and summary["required"] == ["id", "status"]
    assert set(summary["properties"]["product"]["properties"]) == {"name"}
    assert summary["properties"]["bids"]["items"]["properties"] == {}


def test_view_drops_a_marked_response() -> None:
    assert set(implemented_view(_doc())["paths"]["/drops"]["get"]["responses"]) == {"200"}


def test_view_drops_a_marked_parameter() -> None:
    params = implemented_view(_doc())["paths"]["/drops"]["get"]["parameters"]
    assert [p["name"] for p in params] == ["status"]


def test_view_drops_a_marked_request_body() -> None:
    assert "requestBody" not in implemented_view(_doc())["paths"]["/drops"]["post"]


def test_view_drops_a_marked_oneof_entry_and_def() -> None:
    view = implemented_view(_ws())
    assert view["$defs"]["ServerMessage"]["oneOf"] == [{"$ref": "#/$defs/paused"}]
    assert "lobby" not in view["$defs"]
    assert set(view["$defs"]["paused"]["properties"]) == {"type", "reason"}


def test_view_drops_unimplemented_enum_values() -> None:
    codes = implemented_view(_doc())["components"]["schemas"]["ErrorCode"]
    assert codes["enum"] == ["NOT_FOUND"] and "x-unimplemented-values" not in codes


def test_view_keeps_pending_nodes() -> None:
    post = implemented_view(_doc())["paths"]["/drops"]["post"]
    assert post["responses"] == {"201": {"description": "ok"}}
    assert post["x-pending"] == [{"task": "B20", "change": "joins while LIVE"}]


def test_view_leaves_the_input_alone() -> None:
    doc = _doc()
    before = copy.deepcopy(doc)
    implemented_view(doc)
    assert doc == before


def test_marks_have_labels_and_tasks() -> None:
    found = {(m.kind, m.label, m.task) for m in marks(_doc(), "openapi")}
    assert found == {
        ("new", "GET /drops ?order", "B19"),
        ("new", "GET /drops 403", "B21"),
        ("new", "POST /drops body", "B20"),
        ("pending", "POST /drops", "B20"),
        ("new", "GET /drops/by-code/{code}", "B19"),
        ("value", "ErrorCode HANDLE_TAKEN", "B16"),
        ("value", "ErrorCode OTP_LOCKED", "B16"),
        ("new", "DropSummary.code", "B19"),
        ("new", "DropSummary.product.imageSmall", "B19"),
        ("new", "DropSummary.bids[].seq", "B19"),
        ("new", "Lobby", "B19"),
    }
    ws = {(m.kind, m.label, m.task) for m in marks(_ws(), "ws")}
    assert ws == {
        ("new", "WS paused.pausedAt", "B21"),
        ("new", "WS lobby", "B21"),
    }  # the oneOf entry isn't listed


def test_a_good_document_has_no_mark_problems() -> None:
    assert mark_problems(_doc()) == [] and mark_problems(_ws()) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda d: d["components"]["schemas"]["DropSummary"]["required"].append("code"), "required"),
        (lambda d: d["components"]["schemas"]["DropSummary"]["properties"]["code"].pop("x-task"), "task"),
        (
            lambda d: d["components"]["schemas"]["DropSummary"]["properties"]["code"].update(
                {"x-task": "soon"}
            ),
            "task",
        ),
        (
            lambda d: d["components"]["schemas"]["DropSummary"]["properties"]["code"].update(
                {"x-implemented": True}
            ),
            "false",
        ),
        (
            lambda d: (
                d["components"]["schemas"]["DropSummary"].update(
                    {"x-implemented": False, "x-task": "B19", "type": "object"}
                )
                or None
            ),
            None,
        ),
        (lambda d: d["paths"]["/drops"]["get"]["responses"]["200"].update({"type": "string", **NEW}), None),
        (
            lambda d: d["components"]["schemas"]["DropSummary"]["properties"]["bids"]["items"].update(NEW),
            "markable",
        ),
        (
            lambda d: d["components"]["schemas"]["ErrorCode"]["x-unimplemented-values"].update(
                {"GONE": "B16"}
            ),
            "enum",
        ),
        (lambda d: d["paths"]["/drops"]["post"]["x-pending"].append({"task": "B20"}), "change"),
        (
            lambda d: d["paths"]["/drops"]["post"]["x-pending"].append({"task": "later", "change": "x"}),
            "task",
        ),
    ],
)
def test_mark_problems_are_found(change: Any, problem: str | None) -> None:
    doc = _doc()
    change(doc)
    problems = mark_problems(doc)
    if problem is None:
        assert problems == []
    else:
        assert problems and all(problem in p for p in problems), problems


def test_a_marked_oneof_entry_needs_a_marked_def() -> None:
    ws = _ws()
    ws["$defs"]["lobby"].pop("x-implemented")
    ws["$defs"]["lobby"].pop("x-task")
    assert any("lobby" in p for p in mark_problems(ws))


def test_changelog_lines_group_labels_by_task() -> None:
    lines = render_changelog([*marks(_doc(), "openapi"), *marks(_ws(), "ws")])
    assert lines[0].startswith("- **B16**: ") and "`ErrorCode HANDLE_TAKEN`" in lines[0]
    b21 = next(line for line in lines if line.startswith("- **B21**: "))
    assert "`GET /drops 403`" in b21 and "`WS lobby`" in b21
    pending = next(line for line in lines if line.startswith("- **B20** (changes later): "))
    assert "`POST /drops` (joins while LIVE)" in pending


def test_mark_is_a_value() -> None:
    assert Mark("new", "/x", "X", "B19", "openapi", None) == Mark("new", "/x", "X", "B19", "openapi", None)


def test_view_drops_a_marked_property_required_in_an_allof_sibling() -> None:
    doc = {
        "allOf": [
            {"type": "object", "required": ["a", "kind"], "properties": {"a": {"type": "string"}}},
            {"type": "object", "properties": {"kind": {"type": "string", **NEW}}},
        ]
    }
    view = implemented_view(doc)
    assert view["allOf"][0]["required"] == ["a"] and view["allOf"][1]["properties"] == {}
    assert any("kind is marked" in p for p in mark_problems(doc))


def test_a_path_level_parameter_is_labelled_by_its_path() -> None:
    doc = {"paths": {"/x/{id}": {"parameters": [{"name": "id", "in": "path", **NEW}], "get": {}}}}
    assert [m.label for m in marks(doc, "openapi")] == ["/x/{id} id (path)"]


def test_a_malformed_task_sorts_last_instead_of_crashing() -> None:
    found = [Mark("new", "/a", "A", "soon", "openapi", None), Mark("new", "/b", "B", "B19", "openapi", None)]
    assert [line.split("**")[1] for line in render_changelog(found)] == ["B19", "soon"]
