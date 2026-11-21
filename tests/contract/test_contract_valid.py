from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

from app.entrypoints.api import create_app
from app.shared.errors import ErrorCode
from tests.conftest import ROOT


def test_openapi_yaml_is_valid(contract: dict[str, Any]) -> None:
    validate(contract)


def test_ws_schema_is_valid(ws_schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(ws_schema)


def test_error_codes_match_contract(contract: dict[str, Any]) -> None:
    declared = contract["components"]["schemas"]["ErrorCode"]["enum"]
    assert [c.value for c in ErrorCode] == declared


def test_app_version_matches_contract(contract: dict[str, Any]) -> None:
    assert create_app().version == contract["info"]["version"]


def test_ledger_types_match_contract_and_migration(contract: dict[str, Any]) -> None:
    """Contract review #2: LedgerType, the contract enum and the migration's CHECK lists can't drift."""
    import importlib.util

    from app.modules.wallet.interface import CREDIT_TYPES, DEBIT_TYPES, REVERSAL_TYPES, LedgerType

    enum = contract["components"]["schemas"]["LedgerEntry"]["properties"]["type"]["enum"]
    assert [t.value for t in LedgerType] == enum
    spec = importlib.util.spec_from_file_location(
        "m0001", ROOT / "migrations" / "versions" / "0001_initial.py"
    )
    assert spec is not None and spec.loader is not None
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    def parse(sql_list: str) -> set[str]:
        return {s.strip().strip("'") for s in sql_list.split(",")}

    both = {LedgerType.ADMIN_ADJUSTMENT.value}
    assert parse(mig.DEBIT_TYPES) | both == {t.value for t in DEBIT_TYPES}
    assert parse(mig.CREDIT_TYPES) | both == {t.value for t in CREDIT_TYPES}
    assert parse(mig.REVERSAL_TYPES) == {t.value for t in REVERSAL_TYPES}


def test_balance_cap_matches_contract_example(contract: dict[str, Any]) -> None:
    from app.core.money import BALANCE_CAP_SANTIM

    assert (
        contract["components"]["schemas"]["Wallet"]["properties"]["balanceCapSantim"]["example"]
        == BALANCE_CAP_SANTIM
    )
