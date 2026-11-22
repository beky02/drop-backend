"""Runtime validation of outgoing messages against `contracts/ws-events.schema.json` (B08 plan D15).

On by default in dev and test (`GATEWAY_VALIDATE_OUTGOING`); staging and production refuse it, because
`jsonschema` is a dev dependency and isn't in the image. An invalid message is not sent, is counted
(`invalid`), and is logged by type only. Tests run the gateway with it on and assert the count stays 0.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from app.shared.logging import get_logger

log = get_logger(__name__)

SCHEMA_PATH: Final = Path(__file__).resolve().parents[3] / "contracts" / "ws-events.schema.json"


class OutgoingValidator:
    def __init__(self, schema_path: Path = SCHEMA_PATH) -> None:
        from jsonschema import Draft202012Validator, FormatChecker  # dev dependency: dev and test only

        defs = json.loads(schema_path.read_text(encoding="utf-8"))["$defs"]
        self._validator = Draft202012Validator(
            {"$ref": "#/$defs/ServerMessage", "$defs": defs}, format_checker=FormatChecker()
        )
        self.invalid = 0

    def check(self, message: dict[str, Any]) -> bool:
        errors = sum(1 for _ in self._validator.iter_errors(message))
        if errors == 0:
            return True
        self.invalid += 1
        log.error("live_invalid_message", message_type=str(message.get("type"))[:40], errors=errors)
        return False
