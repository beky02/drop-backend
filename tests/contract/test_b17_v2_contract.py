"""B17: the V2 contract 0.13.0 holds every phase-1 shape with its mark and task (plan §3, items C1–C50).

Each item names where its shape lives and the mark it must carry: `new` (`x-implemented: false` with
its `x-task`), `value` (an enum value in `x-unimplemented-values`), `pending` (an `x-pending` entry for that
task) or `here` (built today, so unmarked). A task that builds its part removes its marks; it then changes its
rows here from `new`/`pending` to `here` in the same patch.
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any, Final

import pytest
import yaml

from tests.conftest import CONTRACTS, ROOT
from tools.contract_marks import PENDING, TASK, VALUES, all_marks, is_marked

Doc = dict[str, Any]
Check = tuple[str, tuple[str, ...], str, str | None]  # (file, path, mark kind, task)

S: Final = ("components", "schemas")
P: Final = "paths"


def _op(path: str, method: str, *rest: str) -> tuple[str, ...]:
    return (P, path, method, *rest)


def _prop(schema: str, *names: str) -> tuple[str, ...]:
    out: tuple[str, ...] = (*S, schema)
    for name in names:
        out = (*out, "properties", name)
    return out


def _ws(defn: str, *names: str) -> tuple[str, ...]:
    out: tuple[str, ...] = ("$defs", defn)
    for name in names:
        out = (*out, "properties", name)
    return out


def _new(path: tuple[str, ...], task: str, file: str = "openapi") -> Check:
    return (file, path, "new", task)


def _pending(path: tuple[str, ...], task: str, file: str = "openapi") -> Check:
    return (file, path, "pending", task)


def _here(path: tuple[str, ...], file: str = "openapi") -> Check:
    return (file, path, "here", None)


def _codes(task: str | None, *codes: str) -> list[Check]:
    """`task` None: built (the value is in no `x-unimplemented-values`)."""
    return [("openapi", (*S, "ErrorCode", code), "value", task) for code in codes]


BIDS, REG, CLAIM = "/drops/{dropId}/bids", "/drops/{dropId}/registrations", "/awards/{dropId}/claim"
SHARE: Final = "/drops/{dropId}/share"
ITEMS: Final[dict[str, list[Check]]] = {
    "C1": [_here(_op("/config", "get")), _here((*S, "Config"))],  # built by B18 (0.13.1)
    "C2": [_here(_op("/auth/otp/request", "post"))],  # built by B16 (0.13.3)
    "C3": [_here(_op("/auth/otp/verify", "post")), _here((*S, "OtpVerifyResult"))],  # B16 (0.13.3)
    "C4": [_here(_op("/auth/signup", "post"))],  # built by B16c (0.13.4), its demo credit by B16a (0.13.5)
    "C5": [_here(_op("/handles/check", "get"))],  # B16c (0.13.4)
    "C6": [
        _here(_op("/handles/suggest", "get")),  # B16c (0.13.4)
        ("openapi", ("components", "securitySchemes", "signupToken"), "here", None),
    ],
    "C7": [_here(_op("/me/handle", "patch"))],  # built by B16e (0.13.8), after B16c's and B16d's splits
    "C8": [_here(_op("/auth/logout", "post"))],  # built by B16 (0.13.3)
    "C9": [_here(_op("/admin/users/{userId}/sessions/revoke", "post"))],  # built by B16d (0.13.6)
    "C10": [  # built by B16a (0.13.5)
        _here(_op("/admin/users/search", "post")),
        _here(_op("/admin/users/{userId}/test-credit", "post")),
    ],
    "C11": [
        *_codes(None, "SIGNUP_TOKEN_INVALID", "HANDLE_TAKEN", "HANDLE_INVALID"),  # B16c (0.13.4)
        *_codes(None, "HANDLE_CHANGE_TOO_SOON", "HANDLE_LOCKED_LIVE"),  # B16e (0.13.8)
        *_codes(None, "CHANNEL_UNAVAILABLE", "OTP_LOCKED", "INVALID_CODE", "CODE_EXPIRED"),  # B16 (0.13.3)
        *[_here(_prop("Problem", f)) for f in ("triesLeft", "lockedUntil")],  # B16 (0.13.3)
        _here(_prop("Problem", "nextChangeAt")),  # B16e (0.13.8)
        *[
            ("openapi", (*_prop("Problem", "reason"), v), "value", None)  # B16c (0.13.4)
            for v in ("TOO_SHORT", "TOO_LONG", "BAD_CHARACTERS", "MIXED_SCRIPTS", "NOT_ALLOWED")
        ],
        ("openapi", (*_prop("Problem", "reason"), "PHONE_INVALID"), "value", None),  # B16 (0.13.3)
    ],
    "C12": [_here(()), ("openapi", _prop("Me", "displayName"), "here", None)],  # B16 built the session rule
    "C13": [
        _here(_prop("DropSummary", "code")),  # built by B19a (0.13.7)
        _here(_prop("DropSummary", "joinOpen")),  # built by B20a (0.13.13)
        _here(_prop("DropSummary", "postponedFromStartAt")),  # built by B25 (0.13.32)
        *[
            _here(_prop("DropSummary", "product", f))  # B19a (0.13.7)
            for f in ("imageSmall", "imageMedium", "category", "referencePriceSantim")
        ],
        *[_here(_prop("Product", f)) for f in ("imageSmall", "imageMedium", "category")],  # B19a (0.13.7)
        _here((*S, "ProductCategory")),  # B19a (0.13.7)
    ],
    "C14": [
        _here(_prop("Phase", "kind")),  # B26b (0.13.28) serves the kinds; B26a (0.13.11) built the clock
        _here(_ws("phase", "kind"), "ws"),
        _here(_prop("AdminPhase", "kind")),  # B26c (0.13.36): admin create takes kinds (B26b's split)
        _here((*S, "DropDetail", "allOf", "1", "properties", "maxDurationS")),  # B26c: always null
        _here((*S, "DropDetail", "allOf", "1", "properties", "registrationClosesAt")),  # B20a (0.13.13)
    ],
    "C15": [  # built by B25 (0.13.32): two admins (the owner)
        _here(_op("/admin/drops/{dropId}/postpone", "post")),
        ("openapi", (*_prop("AdminApproval", "action"), "postpone"), "value", None),
        _here(_prop("AdminApproval", "startAt")),
        _here(_prop("AdminDropRow", "postponedFromStartAt")),
    ],
    "C16": [  # B26c (0.13.36, B25c folded): no maxDurationS, no minRegistrations (test_no_b26c_mark_left)
        _here((*S, "AdminDropCreate")),
    ],
    "C17": [_here(_op("/drops/by-code/{code}", "get"))],  # built by B19a (0.13.7)
    "C18": [_here((*S, "DropStatus")), _here(_op("/drops", "get"))],  # B25a (0.13.34): the gate went
    "C19": [_here(_op(REG, "post"))],  # B20a (0.13.13): joins while live, the check order
    "C20": [  # the tick: built by B20b (0.13.18)
        _here(_op(REG, "post", "requestBody")),
        *_codes(None, "ENTRY_FEE_ACK_REQUIRED"),
        _here(_prop("Me", "entryFeeAcknowledged")),
    ],
    "C21": [_here(_op(REG, "post"))],  # safer play off: built by B20c (0.13.23)
    "C22": [("openapi", _op(REG, "post", "responses", "503"), "here", None)],
    "C23": [_here(_op("/live/ticket", "post"))],  # B21a (0.13.15): a session is needed
    "C24": [  # B21's split (0.13.15): B21a built the room or the lobby
        _here(("$defs", "lobby"), "ws"),
        _here(("$defs", "lobbyTick"), "ws"),
        _here(_ws("snapshot", "maxBids"), "ws"),  # B20a (0.13.13)
        _here(("$defs", "snapshot"), "ws"),
    ],
    "C25": [
        _here(("$defs", "lobbyFields"), "ws"),
        _here(_ws("lobbyFields", "phase", "kind"), "ws"),  # B26b (0.13.28)
    ],
    "C26": [
        _here(_ws("paused", "pausedAt"), "ws"),  # B21b (0.13.17)
        _here(_ws("paused", "remainingMs"), "ws"),
        _here(_ws("postponed", "startAt"), "ws"),  # B25 (0.13.32)
        _here(_ws("postponed", "postponedFromStartAt"), "ws"),
        _here(("$defs", "postponed"), "ws"),  # B25a (0.13.34): no funding gate's postponed any more
    ],
    "C27": [_here(_ws("you", "freeTokens"), "ws"), _here(_ws("you", "maxBids"), "ws")],  # B18a 0.13.2, B20a
    "C28": [  # B21c (0.13.20): the bid decision ceiling; B21e (0.13.22): 020's rule on most keyed routes
        _pending((), "B21h"),  # the leave and the top-up
        _here(_op(BIDS, "post")),  # safer play off: B20c (0.13.23) took its pending
        _here(_prop("Config", "bid")),
    ],
    "C29": [
        _here(_op(BIDS, "get", "parameters", "order")),  # built by B19b (0.13.9)
        _here(_op(BIDS, "get", "parameters", "beforeSeq")),
        _here(_op(BIDS, "get", "responses", "401")),  # B21b (0.13.17): players only while live
        _here(_op(BIDS, "get", "responses", "403")),
        _here(_op("/public/drops/{dropId}/log.csv", "get", "responses", "409")),
        _here(_op(BIDS, "get")),
        _here(_op("/public/drops/{dropId}/log.csv", "get")),
    ],
    "C30": [
        _here(_prop("MyDropState", "bids")),  # built by B23b (0.13.31): your receipts, request 017
        _here(_prop("MyDropState", "maxBids")),  # B20a (0.13.13)
        _here((*S, "MyBidReceipt")),
    ],
    "C31": [
        _here(_prop("DropResult", f))  # built by B19b (0.13.9)
        for f in (
            "code",
            "endedAt",
            "winningBid",
            "bidderCount",
            "winnerBidsUsed",
            "winnerSpentSantim",
            "winnerPhoneMask",
        )
    ],
    "C32": [  # built by B23a (0.13.10); the photo is B23f's (B23c's split, 0.13.30)
        _here(_op("/winners", "get")),
        _here((*S, "Winner")),
        _pending(_prop("Winner", "deliveryPhotoUrl"), "B23f"),
        _here(_prop("Winner", "deliveryStatus")),  # request 022, the owner's B (B23c, 0.13.30)
    ],
    "C33": [  # built by B23d (0.13.16): the typed name; the photo consent by B23c (0.13.30)
        _here(_op(CLAIM, "post")),
        _here(
            _op(
                CLAIM,
                "post",
                "requestBody",
                "content",
                "application/json",
                "schema",
                "properties",
                "recipientName",
            )
        ),
        *_codes(None, "NAME_REQUIRED", "NAME_LOCKED"),
        *[_here(_prop("Claim", f)) for f in ("nameEditable", "detailsEditable", "confirmedAt")],
        _here(_prop("Claim", "showDeliveryPhoto")),
    ],
    "C34": [_here(_op("/awards/{dropId}/photo-consent", "put"))],  # built by B23c (0.13.30)
    "C35": [
        _here(
            _op(
                "/admin/claims/{dropId}",
                "patch",
                "requestBody",
                "content",
                "application/json",
                "schema",
                "properties",
                "publicPhotoUrl",
            )
        )
    ],
    "C36": [  # built by B23e (0.13.14): the share page, and the share url's https pattern
        _here(_op(SHARE, "get", "responses", "200", "content", "application/json", "schema")),
        _here(_op("/share/{code}", "get")),
        _here(_prop("Config", "links", "shareHost")),  # its x-pending is gone: test_no_b23e_mark_left
    ],
    "C37": [  # built by B22a (unread, 0.13.19), B22d part 1 (four, 0.13.26), B22e (the stats: 0.13.29)
        *[
            _here(_prop("Me", f))
            for f in (
                "stats",
                "onboarding",
                "phoneMaskedOwn",
                "verification",
                "pendingClaim",
                "handleChangeableAt",
                "unreadNotifications",
            )
        ],
    ],
    "C38": [  # built by B22b (0.13.24), with request 021's `product.image`; B25 sets postponedFromStartAt
        _here(_op("/me/drops", "get")),
        _here((*S, "MyDropRow")),
        _here(_prop("MyDropRow", "postponedFromStartAt")),  # B25 (0.13.32)
    ],
    "C39": [  # built by B22a (0.13.19), DROP_STARTING by B22c (0.13.21), CLAIM_UPDATE and DEMO_CREDIT by B22f
        # (0.13.27), DROP_POSTPONED by B25 (0.13.32)
        _here(_op("/me/notifications", "get")),
        _here((*S, "Notification")),
        ("openapi", (*_prop("Notification", "type"), "DROP_POSTPONED"), "value", None),
        *[
            ("openapi", (*_prop("Notification", "type"), v), "value", None)
            for v in (
                "OUTBID",
                "PRIZE_WAITING",
                "DROP_STARTING",
                "WINNER_ANNOUNCED",
                "DROP_CANCELLED",
                "CLAIM_UPDATE",
                "DEMO_CREDIT",
            )
        ],
    ],
    "C40": [_here(_op("/me/notifications/read", "post"))],  # B22a (0.13.19)
    "C41": [  # built by B22e (0.13.29): the checklist switch and `smsReminders`' default, its pending gone
        _here(_prop("Preferences", "homeChecklistHidden")),
        _here(_prop("PreferencesPatch", "homeChecklistHidden")),
        _here((*S, "Preferences")),
        _here(_op("/me/preferences", "patch")),  # B22d (0.13.26): the consent-free opt-out, its pending gone
    ],
    "C42": [  # built by B24 (0.13.12)
        _here(_prop("LedgerEntry", f)) for f in ("group", "reference", "dropCode", "productName", "bidNumber")
    ],
    "C43": [  # B24 (0.13.12)
        _here(_op("/wallet/ledger", "get", "parameters", "group")),
        _here(_op("/wallet/ledger", "get", "parameters", "q")),
    ],
    "C44": [  # built by B20c (0.13.23): safer play off
        _here(_op("/me/limits", "put", "responses", "409")),
        _here(_op("/me/break", "post", "responses", "409")),
        _here(_op("/me/limits", "put")),
        _here(_op("/me/break", "post")),
    ],
    "C45": [  # built by B18a (0.13.2): deprecated, fixed values, no marks
        _here(_prop("BidRequest", "useFreeToken")),
        _here(_prop("Me", "freeTokens")),
        _here(_prop("Wallet", "freeTokens")),
        _here(_prop("BidAccepted", "paidWith")),
        _here(_prop("AdminDropReport", "tokenBids")),
    ],
    "C46": [],  # the CHANGELOG's breaking list: test_changelog_names_every_breaking_item
    "C47": [],  # the CHANGELOG: the three test_changelog_* tests
    "C48": [],  # the marks, the drift tool: tests/unit/test_contract_marks.py, test_routes_match_contract.py
    "C49": [],  # 0.13.0: test_contract_valid.py::test_app_version_matches_contract; golden: `make golden`
    "C50": [_here(())],  # built by B18 (0.13.1): no x-pending on the root for it
}

DEPRECATED: Final = [
    _prop("BidRequest", "useFreeToken"),
    _prop("Me", "freeTokens"),
    _prop("Wallet", "freeTokens"),
    _prop("AdminDropReport", "tokenBids"),
    _prop("AdminDropReport", "tokenFaceValueSantim"),
    (*S, "DropDetail", "allOf", "1", "properties", "maxDurationS"),  # always null (B26c)
]


def _find(node: Any, path: tuple[str, ...]) -> Any:
    """Walk `path`. In a `parameters` list a step is the parameter's name; for an enum, the value."""
    for i, step in enumerate(path):
        if isinstance(node, list):
            named = [p for p in node if isinstance(p, dict) and p.get("name") == step]
            node = named[0] if named else node[int(step)]
        elif isinstance(node, dict) and step in node:
            node = node[step]
        elif isinstance(node, dict) and step in (node.get("enum") or []) and i == len(path) - 1:
            return {"value": step, "of": node}
        else:
            raise AssertionError(f"{'/'.join(path)}: no {step!r}")
    return node


ITEM_IDS: Final = [f"C{n}" for n in range(1, 51)]


def test_every_item_has_a_row() -> None:
    assert list(ITEMS) == ITEM_IDS


@pytest.mark.parametrize("item", ITEM_IDS)
def test_item_is_in_the_contract(item: str, contract_full: Doc, ws_schema_full: Doc) -> None:
    for file, path, kind, task in ITEMS[item]:
        node = _find(contract_full if file == "openapi" else ws_schema_full, path)
        where = f"{item} {file} {'/'.join(path)}"
        if kind == "new":
            assert is_marked(node) and node.get(TASK) == task, where
        elif kind == "value":
            assert node["of"].get(VALUES, {}).get(node["value"]) == task, where
        elif kind == "pending":
            assert task in [e["task"] for e in node.get(PENDING, [])], where
        else:
            assert not is_marked(node) and TASK not in node, where


def test_no_b16_mark_left() -> None:
    """B16 (0.13.3) built its part and retagged the rest B16c: no mark of either file names B16 any more."""
    assert "B16" not in {mark.task for mark in all_marks()}


def test_no_b16c_mark_left() -> None:
    """B16c (0.13.4) built its part and retagged the rename and the revoke B16d: no mark names B16c."""
    assert "B16c" not in {mark.task for mark in all_marks()}


def test_no_b16a_mark_left() -> None:
    """B16a (0.13.5) built the demo credit and the two admin user operations: no mark names B16a."""
    assert "B16a" not in {mark.task for mark in all_marks()}


def test_no_b16d_mark_left() -> None:
    """B16d (0.13.6) built support's session revoke and retagged the rename B16e (the owner's split, 27 Nov
    2026): no mark names B16d."""
    assert "B16d" not in {mark.task for mark in all_marks()}


def test_no_b16e_mark_left() -> None:
    """B16e (0.13.8) built the rename (`PATCH /me/handle`, its two codes, `Problem.nextChangeAt`): no mark
    names B16e."""
    assert "B16e" not in {mark.task for mark in all_marks()}


def test_deprecations_are_marked_deprecated(contract_full: Doc) -> None:
    for path in DEPRECATED:
        assert _find(contract_full, path).get("deprecated") is True, "/".join(path)
    share = _find(
        contract_full,
        _op(
            "/drops/{dropId}/share",
            "get",
            "responses",
            "200",
            "content",
            "application/json",
            "schema",
            "properties",
            "text",
        ),
    )
    assert share.get("deprecated") is True


def test_new_response_fields_are_optional(contract_full: Doc, ws_schema_full: Doc) -> None:
    """0.13.0 adds no required field to any object 0.12.2 had, at any depth (components, inline path schemas,
    the WS file): the server sends none of them yet. A later patch may make a built field required, so this
    compares only while the version is 0.13.0, against 0.12.2 from git (skipped without git history)."""
    if contract_full["info"]["version"] != "0.13.0":
        pytest.skip("checked for 0.13.0 itself (B17)")
    try:
        old = yaml.safe_load(_git_show("contracts/openapi.yaml"))
        old_ws = yaml.safe_load(_git_show("contracts/ws-events.schema.json"))
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history not available")
    assert _added_required(old, contract_full) == []
    assert _added_required(old_ws, ws_schema_full) == []


def _git_show(path: str) -> str:
    return subprocess.run(
        ["git", "show", f"52d8ed6:{path}"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout


def _added_required(old: Any, new: Any, path: str = "") -> list[str]:
    """Names required in `new` but not in `old`, at every node both have (lists by index)."""
    found: list[str] = []
    if isinstance(old, dict) and isinstance(new, dict):
        if isinstance(new.get("required"), list):
            was = set(old.get("required") or [])
            found += [f"{path}: {n}" for n in new["required"] if n not in was]
        for key in set(old) & set(new):
            found += _added_required(old[key], new[key], f"{path}/{key}")
    elif isinstance(old, list) and isinstance(new, list):
        for i, (a, b) in enumerate(zip(old, new, strict=False)):
            found += _added_required(a, b, f"{path}/{i}")
    return found


KEY: Final = re.compile(r"^[A-Za-z0-9_$\-./{}~@+]+$")


def _keys(node: Any, path: str = "") -> list[str]:
    if isinstance(node, dict):
        bad = [f"{path}/{k}" for k in node if not KEY.match(str(k)) and not str(k).startswith("/")]
        return bad + [b for k, v in node.items() for b in _keys(v, f"{path}/{k}")]
    if isinstance(node, list):
        return [b for i, v in enumerate(node) for b in _keys(v, f"{path}/{i}")]
    return []


def test_no_stray_keys(contract_full: Doc, ws_schema_full: Doc) -> None:
    """A comma inside a YAML flow mapping (`{ description: a, b }`) makes `b` a key: every key is a name."""
    assert _keys(contract_full) == [] and _keys(ws_schema_full) == []


def test_no_b19_mark_left() -> None:
    """B19a (0.13.7) built the code and the catalogue, and retagged the results and the bid log's order
    B19b: no mark names B19."""
    assert "B19" not in {mark.task for mark in all_marks()}


def test_no_b19b_mark_left() -> None:
    """B19b (0.13.9) built the result's V2 fields and the bid log's order: no mark names B19b."""
    assert "B19b" not in {mark.task for mark in all_marks()}


def test_no_b26_mark_left() -> None:
    """B26a (0.13.11) built the clock without a hard stop and Last call in the defaults, and retagged the
    kinds and admin create's changes B26b: no mark names B26."""
    assert "B26" not in {mark.task for mark in all_marks()}


def test_no_b26b_mark_left(contract_full: Doc, ws_schema_full: Doc) -> None:
    """B26b (0.13.28) serves `kind` and retagged admin create's changes B26c (its split): no mark names B26b.
    `kind` is required wherever it is sent (openapi `Phase`, WS `phase`, the lobby's `phase`) and nullable
    (null only for a drop of 6-8 phases); admin create's phases are `AdminPhase`, whose `kind` is B26c's."""
    assert "B26b" not in {mark.task for mark in all_marks()}
    kinds = ["WARMUP", "HEATING", "HOT", "FINAL", "LAST", None]
    phase = _find(contract_full, (*S, "Phase"))
    lobby = _find(ws_schema_full, _ws("lobbyFields", "phase"))
    for shape in (phase, _find(ws_schema_full, ("$defs", "phase")), lobby):
        assert "kind" in shape["required"]
        assert shape["properties"]["kind"]["type"] == ["string", "null"]
        assert shape["properties"]["kind"]["enum"] == kinds
    create = _find(contract_full, _prop("AdminDropCreate", "phases"))
    assert create["items"] == {"$ref": "#/components/schemas/AdminPhase"}
    admin_phase = _find(contract_full, (*S, "AdminPhase"))  # B26c: `kind` required (test_no_b26c_mark_left)
    assert set(admin_phase["properties"]) == set(phase["properties"]) == {"fromS", "resetS", "kind"}
    for name in ("fromS", "resetS"):  # the same fields; the request's description gives its caps (B26c)
        assert admin_phase["properties"][name]["type"] == phase["properties"][name]["type"] == "integer"


def test_b19b_result_fields_required(contract_full: Doc) -> None:
    """B19b (plan D1): the seven fields are required, as every other `DropResult` field (it is exact)."""
    result = _find(contract_full, (*S, "DropResult"))
    assert set(result["required"]) == set(result["properties"])
    assert result["additionalProperties"] is False


def test_no_b20_mark_left() -> None:
    """B20a (0.13.13) built join while live and retagged the tick B20b and safer play B20c (the split): no
    mark names B20."""
    assert "B20" not in {mark.task for mark in all_marks()}


def test_no_b20b_mark_left(contract_full: Doc) -> None:
    """B20b (0.13.18) built the entry-fee tick: no mark names B20b, `Me.entryFeeAcknowledged` is required, the
    join's body is optional and exact."""
    assert "B20b" not in {mark.task for mark in all_marks()}
    assert "entryFeeAcknowledged" in _find(contract_full, (*S, "Me"))["required"]
    body = _find(contract_full, _op(REG, "post", "requestBody"))
    assert body["required"] is False
    schema = body["content"]["application/json"]["schema"]
    assert schema["required"] == ["acknowledgeNonRefundable"] and schema["additionalProperties"] is False
    assert schema["properties"]["acknowledgeNonRefundable"] == {"type": "boolean", "const": True}


def test_no_b20c_mark_left(contract_full: Doc) -> None:
    """B20c (0.13.23) built safer play off (part 1; the production guard is B20d): no mark names B20c, the
    join and the bid carry no pending, and both settings routes document their 409 `FLAG_OFF`."""
    assert "B20c" not in {mark.task for mark in all_marks()}
    for op in (_op(REG, "post"), _op(BIDS, "post"), _op("/me/limits", "put"), _op("/me/break", "post")):
        assert PENDING not in _find(contract_full, op)
    for op in (_op("/me/limits", "put"), _op("/me/break", "post")):
        assert "FLAG_OFF" in _find(contract_full, (*op, "responses", "409"))["description"]
        assert "Until B20c" not in _find(contract_full, op)["description"]


def test_no_b21a_mark_left(contract_full: Doc) -> None:
    """B21a (0.13.15) built the players-only room and retagged the rest of B21 to B21b and B21c (the
    split): no mark names B21 or B21a, and the ticket is bearer only (no anonymous `{}`)."""
    assert not {"B21", "B21a"} & {mark.task for mark in all_marks()}
    assert _find(contract_full, _op("/live/ticket", "post"))["security"] == [{"bearer": []}]


def test_no_b21b_mark_left(contract_full: Doc, ws_schema_full: Doc) -> None:
    """B21b (0.13.17) built the bid log for players only while live, `log.csv`'s 409 until the end and
    `paused`'s times (criterion 7): no mark names B21b, the bid log's bearer is optional, and both `paused`
    times are required."""
    assert "B21b" not in {mark.task for mark in all_marks()}
    assert _find(contract_full, _op(BIDS, "get"))["security"] == [{}, {"bearer": []}]
    assert {"pausedAt", "remainingMs"} <= set(ws_schema_full["$defs"]["paused"]["required"])


def test_no_b21c_mark_left(contract_full: Doc) -> None:
    """B21c (0.13.20) enforces the bid decision ceiling (criterion 6): no mark names B21, B21a, B21b or B21c,
    the bid has no pending left (B20c took the last, 0.13.23), and the contract's in-progress rule on the last
    keyed routes is B21h's (B21e's split, 0.13.22)."""
    assert not {"B21", "B21a", "B21b", "B21c"} & {mark.task for mark in all_marks()}
    assert [e["task"] for e in _find(contract_full, _op(BIDS, "post")).get(PENDING, [])] == []
    assert PENDING not in _find(contract_full, _prop("Config", "bid"))
    assert "B21h" in [e["task"] for e in contract_full[PENDING]]
    # prose names no B21c either (contract-keeper M1: the top-up's in-progress clause is B21h's, 0.13.22, D1)
    topup_503 = _find(contract_full, _op("/wallet/topups", "post", "responses", "503"))["description"]
    assert "B21c" not in topup_503 and "B21h" in topup_503


# B21e (0.13.22): every keyed operation documents its in-progress 503 as `KeyBusy`, except these, each with
# its own rule or its task (B21h: the leave gains `KeyBusy`, the top-up per its D1).
KEY_BUSY: Final = {"$ref": "#/components/responses/KeyBusy"}
OWN_IN_PROGRESS_RULE: Final = {
    ("/auth/otp/verify", "post"): "B16: the number's row NOWAIT, its 503 says so (0.13.25)",
    ("/auth/signup", "post"): "B16c: the token's row NOWAIT, its 503 says so (0.13.25)",
    (REG, "post"): "0.12.1: the join gate, then the waiting lock_key (one key on two drops)",
    (REG, "delete"): "B21h: the leave",
    (BIDS, "post"): "0.13.20: a same-key repeat gets the first's decision",
    ("/wallet/topups", "post"): "B21h: the top-up, D1",
}


def _keyed_ops(contract: Doc) -> set[tuple[str, str]]:
    return {
        (path, method)
        for path, item in contract[P].items()
        for method, op in item.items()
        if isinstance(op, dict) and any("Idempotency" in p.get("$ref", "") for p in op.get("parameters", []))
    }


def test_no_b21e_mark_left(contract_full: Doc) -> None:
    """B21e (0.13.22), part 1 of its split: no mark names B21e; the root rule's rest (the leave and the
    top-up) is B21h's, and the conventions no longer say "Until B21e"."""
    assert "B21e" not in {mark.task for mark in all_marks()}
    assert [e["task"] for e in contract_full[PENDING] if "503 at once" in e["change"]] == ["B21h"]
    conventions = contract_full["info"]["description"]
    assert "Until B21e" not in conventions and "until B21h" in conventions
    topup_503 = _find(contract_full, _op("/wallet/topups", "post", "responses", "503"))["description"]
    assert "B21e" not in topup_503


def test_every_keyed_route_documents_its_in_progress_503(contract_full: Doc) -> None:
    """B21e (contract-keeper MINOR 4): every keyed operation, built or not, answers its 503 as `KeyBusy` ("or
    a request with this Idempotency-Key is still in progress"), except the named ones with their own rule; no
    unkeyed operation claims it. A new keyed route fails here until it takes `KeyBusy` or is named."""
    keyed = _keyed_ops(contract_full)
    assert set(OWN_IN_PROGRESS_RULE) <= keyed
    key_busy = {
        (path, method)
        for path, item in contract_full[P].items()
        for method, op in item.items()
        if isinstance(op, dict) and op.get("responses", {}).get("503") == KEY_BUSY
    }
    assert key_busy == keyed - set(OWN_IN_PROGRESS_RULE)
    # the 16 served by B21e's helper (the photo consent since B23c, 0.13.30), the postpone (B25), the
    # product create (B29, 0.13.33), the poll's create, open and close (B34a, 0.13.43) and the vote (B34b,
    # 0.13.44)
    assert len(key_busy) == 22
    described = _find(contract_full, ("components", "responses", "KeyBusy"))
    assert "Idempotency-Key is still in progress" in described["description"]
    assert "Retry-After" in described["headers"]


@pytest.mark.parametrize("path", ["/auth/otp/verify", "/auth/signup"])
def test_the_sign_in_routes_503_say_a_key_may_be_in_progress(contract_full: Doc, path: str) -> None:
    """B21h part A (0.13.25): the sign-in and the sign-up keep their own 503 (a retry after the first
    succeeded mints a fresh session or token, B16, never `KeyBusy`'s stored response), and it says what
    `KeyBusy` says: a request with this key may still be in progress, answered at once, with `Retry-After`."""
    busy = _find(contract_full, _op(path, "post", "responses", "503"))
    assert busy != KEY_BUSY and "$ref" not in busy
    text = " ".join(busy["description"].split())
    assert "or a request with this Idempotency-Key is still in progress" in text
    assert "answered at once" in text and "fresh session" in text and "stored response" not in text
    assert "don't retry" in text  # a retry after a first that succeeded revokes the session it gave
    if path == "/auth/otp/verify":  # the 503 is one of the number's counted checks, never a wrong try
        assert "No wrong try was counted" in text and "under 429" in text
    assert "Retry-After" in busy["headers"]


def test_no_b23_mark_left() -> None:
    """B23a (0.13.10) built `GET /winners` and retagged the rest of B23 to its parts (B23b–B23e, the split):
    no mark names B23."""
    assert "B23" not in {mark.task for mark in all_marks()}


def test_no_b23b_mark_left(contract_full: Doc) -> None:
    """B23b (0.13.31) serves your bid receipts: no mark names B23b, `MyDropState.bids` is required (always
    sent, `[]` when there are none) and holds exact `MyBidReceipt`s, all six fields required."""
    assert "B23b" not in {mark.task for mark in all_marks()}
    state = _find(contract_full, (*S, "MyDropState"))
    assert "bids" in state["required"]
    assert state["properties"]["bids"]["maxItems"] == 10
    receipt = _find(contract_full, (*S, "MyBidReceipt"))
    assert set(receipt["properties"]) == set(receipt["required"])
    assert receipt["additionalProperties"] is False


def test_no_b23e_mark_left(contract_full: Doc) -> None:
    """B23e (0.13.14) serves the share page: no mark names B23e, and the share url is https only (013)."""
    assert "B23e" not in {mark.task for mark in all_marks()}
    body = _find(
        contract_full, _op(SHARE, "get", "responses", "200", "content", "application/json", "schema")
    )
    assert body["properties"]["url"]["pattern"] == "^https://"


def test_no_b23d_mark_left(contract_full: Doc) -> None:
    """B23d (0.13.16) builds the typed claim name: no mark names B23d, and `Claim`'s three fields are required
    (B23c, 0.13.30: every `Claim` field, `showDeliveryPhoto` too)."""
    assert "B23d" not in {mark.task for mark in all_marks()}
    claim = _find(contract_full, (*S, "Claim"))
    assert set(claim["properties"]) == set(claim["required"])
    assert claim["additionalProperties"] is False


def test_no_b23c_mark_left(contract_full: Doc) -> None:
    """B23c (0.13.30) builds the photo consent and the admin's `publicPhotoUrl`; the photo itself is B23f's
    (the split): no mark names B23c, `Winner.deliveryPhotoUrl` is pending B23f, and `Winner.deliveryStatus`
    (request 022, the owner's B) is `DELIVERED` or null, required."""
    assert "B23c" not in {mark.task for mark in all_marks()}
    assert {m.label for m in all_marks() if m.task == "B23f"} == {"Winner.deliveryPhotoUrl"}
    winner = _find(contract_full, (*S, "Winner"))
    assert set(winner["properties"]) == set(winner["required"])
    assert winner["properties"]["deliveryStatus"]["enum"] == ["DELIVERED", None]
    body = _find(
        contract_full,
        _op("/admin/claims/{dropId}", "patch", "requestBody", "content", "application/json", "schema"),
    )
    assert "publicPhotoUrl" not in body["required"]


def test_no_b22_mark_left(contract_full: Doc) -> None:
    """B22a (0.13.19) built the inbox and retagged the rest of B22 to B22b (the split): no mark names B22 or
    B22a, `Me.unreadNotifications` is required, and DROP_CANCELLED's `amountSantim` is a count of santim
    (request 023). B22c (0.13.21) writes DROP_STARTING: no mark names B22c, and `params.startAt` says so."""
    assert not {"B22", "B22a", "B22c"} & {mark.task for mark in all_marks()}
    start = _find(contract_full, _prop("Notification", "params", "startAt"))
    assert start["format"] == "date-time" and "DROP_STARTING" in start["description"]
    assert "unreadNotifications" in _find(contract_full, (*S, "Me"))["required"]
    amount = _find(contract_full, _prop("Notification", "params", "amountSantim"))
    assert amount["type"] == "integer" and amount["minimum"] == 0
    assert "DROP_CANCELLED" in amount["description"]


def test_no_b22b_mark_left(contract_full: Doc) -> None:
    """B22b (0.13.24) builds `GET /me/drops` and retags the rest of its scope to B22d (the split): no mark
    names B22b; request 021's `MyDropRow.product.image` is a required URI, as `DropSummary.product.image`;
    every `MyDropRow` field is required."""
    assert "B22b" not in {mark.task for mark in all_marks()}
    product = _find(contract_full, _prop("MyDropRow", "product"))
    assert "image" in product["required"] and product["properties"]["image"]["format"] == "uri"
    summary = _find(contract_full, _prop("DropSummary", "product", "image"))
    assert product["properties"]["image"]["type"] == summary["type"] == "string"
    assert set(_find(contract_full, (*S, "MyDropRow"))["required"]) == set(
        _find(contract_full, (*S, "MyDropRow"))["properties"]
    )


def test_no_b22d_mark_left(contract_full: Doc) -> None:
    """B22d part 1 (0.13.26) serves four of Me's fields and the consent-free opt-out, and retags the rest of
    its scope to B22e and B22f (the split): no mark names B22d; the four fields are required; the own mask
    shows 3 digits; `pendingClaim` is nullable, closed, with `Claim.status`'s values that aren't final; the
    root and `PATCH /me/preferences` lost their pendings."""
    assert "B22d" not in {mark.task for mark in all_marks()}
    me = _find(contract_full, (*S, "Me"))
    assert {"phoneMaskedOwn", "verification", "pendingClaim", "handleChangeableAt"} <= set(me["required"])
    assert me["properties"]["phoneMaskedOwn"]["pattern"] == "^\\+251 [0-9]•• ••• [0-9]{3}$"
    pending = me["properties"]["pendingClaim"]
    assert pending["type"] == ["object", "null"] and pending["additionalProperties"] is False
    assert set(pending["required"]) == set(pending["properties"])
    claim_status = _find(contract_full, _prop("Claim", "status"))["enum"]
    assert pending["properties"]["status"]["enum"] == [
        s for s in claim_status if s not in ("DELIVERED", "FORFEITED")
    ]
    assert PENDING not in _find(contract_full, _op("/me/preferences", "patch"))
    assert not [p for p in contract_full.get(PENDING, []) if p["task"] == "B22d"]


def test_no_b22f_mark_left(contract_full: Doc) -> None:
    """B22f (0.13.27) writes CLAIM_UPDATE and DEMO_CREDIT: no mark names B22f (DROP_POSTPONED, the last
    unwritten type, is B25's since 0.13.32); the type's description says what each carries; `dropId`,
    `dropCode` and `productName` are null only for DEMO_CREDIT; the inbox says the two are written with their
    change, not by the worker."""
    assert "B22f" not in {mark.task for mark in all_marks()}
    kind = _find(contract_full, _prop("Notification", "type"))
    assert "x-unimplemented-values" not in kind
    assert "CLAIM_UPDATE: your prize claim's status changed, to `params.status`" in kind["description"]
    assert "DEMO_CREDIT: demo money was added, `params.amountSantim`" in kind["description"]
    for field in ("dropId", "dropCode", "productName"):
        assert (
            _find(contract_full, _prop("Notification", field))["description"] == "Null only for DEMO_CREDIT"
        )
    inbox = _find(contract_full, _op("/me/notifications", "get"))["description"]
    assert "never in the request that caused it)" in inbox  # the worker's notices
    assert "CLAIM_UPDATE and DEMO_CREDIT are written with the change or the credit itself" in inbox


def test_no_b22e_mark_left(contract_full: Doc) -> None:
    """B22e (0.13.29) serves `Me.stats`, `Me.onboarding` and `homeChecklistHidden`, and `smsReminders` is on
    by default for an account not made by sign-up: no mark names B22e; the two objects and the switch are
    required and closed; `Preferences` lost its pending; the patch says the switch needs the consent."""
    assert "B22e" not in {mark.task for mark in all_marks()}
    me = _find(contract_full, (*S, "Me"))
    assert {"stats", "onboarding"} <= set(me["required"])
    for name, fields in (
        ("stats", {"dropsJoined", "wins", "monthWins"}),
        ("onboarding", {"dropJoined", "checklistHidden"}),
    ):
        part = me["properties"][name]
        assert (
            set(part["required"]) == set(part["properties"]) == fields
            and part["additionalProperties"] is False
        )
    prefs = _find(contract_full, (*S, "Preferences"))
    assert set(prefs["required"]) == set(prefs["properties"]) and PENDING not in prefs
    assert "homeChecklistHidden" in _find(contract_full, (*S, "PreferencesPatch"))["properties"]
    patch = _find(contract_full, _op("/me/preferences", "patch"))["description"]
    assert "`homeChecklistHidden` either way" in patch


PHASE_TYPES: Final = (
    "phases_length",
    "first_phase_not_at_0",
    "reset_too_short",
    "reset_too_long",
    "phases_not_increasing",
    "reset_increases",
    "phase_too_late",
    "kinds_not_in_order",
    "last_kind_not_final",
)


def test_no_b26c_mark_left(contract_full: Doc, ws_schema_full: Doc) -> None:
    """B26c (0.13.36, B25c folded): no mark names B26c or B25c. Admin create's phases need a `kind` (one of
    the five, never null), the body has neither `maxDurationS` nor `minRegistrations` (exact: refused),
    `AdminDropRow` no `minRegistrations`, `DropDetail.maxDurationS` stays deprecated (always null); the
    description names every phase type (the console maps them) and no text says "until B26c" or "B25c"."""
    tasks = {mark.task for mark in all_marks()}
    assert "B26c" not in tasks and "B25c" not in tasks
    phase = _find(contract_full, (*S, "AdminPhase"))
    assert phase["required"] == ["fromS", "resetS", "kind"] and phase["additionalProperties"] is False
    assert phase["properties"]["kind"]["enum"] == ["WARMUP", "HEATING", "HOT", "FINAL", "LAST"]
    assert phase["properties"]["kind"]["type"] == "string"
    create = _find(contract_full, (*S, "AdminDropCreate"))
    assert create["additionalProperties"] is False and PENDING not in create
    for gone in ("maxDurationS", "minRegistrations"):
        assert gone not in create["properties"] and gone not in create["required"]
    assert "minRegistrations" not in _find(contract_full, (*S, "AdminDropRow"))["properties"]
    max_duration = _find(contract_full, (*S, "DropDetail", "allOf", "1", "properties", "maxDurationS"))
    assert PENDING not in max_duration and "Always null" in max_duration["description"]
    text = " ".join(create["description"].split())
    for kind in PHASE_TYPES:
        assert f"`guardrail.{kind}`" in text, kind
    assert "1–5 phases" in text and "maxDurationS" in text and "refused" in text
    for doc in (contract_full, ws_schema_full):
        flat = json.dumps(doc, ensure_ascii=False)
        assert "until B26c" not in flat and "until B25c" not in flat and "B26c" not in flat


def test_no_b25_mark_left(contract_full: Doc, ws_schema_full: Doc) -> None:
    """B25 (0.13.32) builds the two-admin postpone: no mark names B25; admin create's `minRegistrations` reads
    B25c; `postponedFromStartAt` is required (always sent, null unless moved) on `DropSummary` and
    `AdminDropRow`; `AdminApproval.startAt` is a postpone's only (not required). WS `postponed`: B25a's
    test."""
    tasks = {mark.task for mark in all_marks()}
    assert "B25" not in tasks  # B25c (folded into B26c, 0.13.36): test_no_b26c_mark_left
    for name in ("DropSummary", "AdminDropRow", "MyDropRow"):
        assert "postponedFromStartAt" in _find(contract_full, (*S, name))["required"]
    postponed = _find(ws_schema_full, ("$defs", "postponed"))
    assert set(postponed["properties"]) == {"type", "startAt", "postponedFromStartAt"}
    approval = _find(contract_full, (*S, "AdminApproval"))
    assert "startAt" not in approval["required"] and "postpone" in approval["properties"]["action"]["enum"]
    op = _find(contract_full, _op("/admin/drops/{dropId}/postpone", "post"))
    assert "no cap" in op["description"] and "creator" in op["description"]  # the owner, 1 Dec 2026


def test_no_b25a_mark_left(contract_full: Doc, ws_schema_full: Doc) -> None:
    """B25a (0.13.34) removes the funding gate: no mark names B25a; WS `postponed` always carries both times;
    POSTPONED stays an enum value for old drops, described as no longer produced; the schedule's lead is 15
    minutes (publish, admin create, the postpone's new start) and registration has no T−30 rule. Wording pins
    (B25 contract-keeper NIT 13): what the frontend reads off these texts. B25e (0.13.40): the lead is the
    server's, 15 minutes in production, down to 1 minute on a test environment."""
    tasks = {mark.task for mark in all_marks()}
    assert "B25a" not in tasks
    postponed = _find(ws_schema_full, ("$defs", "postponed"))
    assert postponed["required"] == ["type", "startAt", "postponedFromStartAt"]
    assert "until B25a" not in json.dumps(postponed)
    status = _find(contract_full, (*S, "DropStatus"))
    assert "POSTPONED" in status["enum"] and "no longer produced" in " ".join(status["description"].split())
    result_status = _find(contract_full, (*S, "DropResult", "properties", "status"))
    assert "POSTPONED" in result_status["enum"] and "old drop" in result_status["description"]
    publish = " ".join(
        _find(contract_full, _op("/admin/drops/{dropId}/{action}", "post"))["description"].split()
    )
    assert (
        "at least the server's start lead away (15 minutes by default and never less in production" in publish
    )
    assert "30 minutes away" not in publish and "down to 1 minute" in publish
    create = " ".join(_find(contract_full, (*S, "AdminDropCreate"))["description"].split())
    assert "at least the server's start lead in the future (15 minutes by default and never less in" in create
    assert "down to 1 minute" in create and "registrationOpensAt before startAt" in create
    assert "`guardrail.registration_after_funding_gate` is no longer produced" in create
    postpone = " ".join(
        _find(contract_full, _op("/admin/drops/{dropId}/postpone", "post"))["description"].split()
    )
    assert (
        "less than the server's start lead away: 15 minutes by default and never less in production"
        in postpone
    )
    assert "with the server's start lead (the same setting" in postpone and "until B25a" not in postpone
    assert "until B25a" not in json.dumps(contract_full)
    entry = _entry("0.13.34")
    assert "Only a cancel refunds" in entry and "Marks removed** (B25a)" in entry


def test_b25e_the_start_lead_is_the_servers(contract_full: Doc, ws_schema_full: Doc) -> None:
    """B25e (0.13.40, descriptions only): the start lead is the server's, 15 minutes in production, in the
    postpone's `startAt` too; a start under 10 minutes gets no reminder; the ingress paragraph is
    production's; ws-events orders a sub's answer against the drop's messages (the two rows folded in)."""
    start_at = _find(contract_full, _op("/admin/drops/{dropId}/postpone", "post"))["requestBody"]["content"][
        "application/json"
    ]["schema"]["properties"]["startAt"]["description"]
    assert "the server's start lead away (15 minutes by default and never less in production" in " ".join(
        start_at.split()
    )
    create = " ".join(_find(contract_full, (*S, "AdminDropCreate"))["description"].split())
    assert "one published less than 10 minutes ahead reminds nobody" in create
    assert "at least 15 minutes" not in json.dumps(
        contract_full
    )  # no flat lead left (contract-keeper NIT 12)
    info = " ".join(contract_full["info"]["description"].split())
    assert "In production, the ingress in front of the API answers some requests itself" in info
    assert "This whole paragraph is production's (0.13.40): staging has no such ingress" in info
    ws = " ".join(ws_schema_full["description"].split())
    assert "nothing newer than a sub's answer (its snapshot, or its lobby) comes before it" in ws
    assert "A lifecycle message or registered count the answer already reflects may still follow it" in ws
    entry = _entry("0.13.40")
    assert "B25e" in entry and "descriptions only" in entry and "0.13.41" in entry


def _changelog() -> str:
    return (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")


def _entry(version: str) -> str:
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", _changelog(), re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return found.group()


def test_changelog_lists_every_mark() -> None:
    """Every mark that exists is on its task's line in some changelog entry (0.13.0 lists them all)."""
    lines = _changelog().splitlines()
    missing = []
    for mark in all_marks():
        owners = [line for line in lines if line.startswith(f"- **{mark.task}**")]
        said = f"`{mark.label}` ({mark.change})" if mark.kind == "pending" else f"`{mark.label}`"
        if not any(said in line for line in owners):
            missing.append(f"{mark.task} {said}")
    assert missing == []


def test_changelog_answers_every_request() -> None:
    entry = _entry("0.13.0")
    answers = entry[entry.index("**Contract requests, answered by number**") :]
    assert [n for n in (f"{i:03d}" for i in range(1, 21)) if n not in answers] == []


@pytest.mark.parametrize(
    "item",
    [
        "**no spectators**",
        "**`JOIN_CLOSED` narrowed**",
        "**the bid log while live**",
        "**no hard stop**",
        "**safer play off in phase 1**",
        "**postpone**",
        "**B21 lands together with drop-frontend's V5**",
        "**Deprecated**",
        "Frontend (admin)",
    ],
)
def test_changelog_names_every_breaking_item(item: str) -> None:
    assert item in _entry("0.13.0")
