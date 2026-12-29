from __future__ import annotations

import argparse
import json
from pathlib import Path

from .body_event import BodyEventPayload
from .capabilities import CapabilitiesSyncPayload
from .control import ControlCommandPayload
from .duplexa import DuplexaStepPayload, ExternalInterruptFrame
from .envelope import PROTOCOL_VERSION, MessageEnvelope
from .repair import RepairInjectionPayload
from .replay import FsmTransitionPayload, LatencySpanPayload, ReplayManifest


def build_schema_bundle() -> dict:
    models = {
        "MessageEnvelope": MessageEnvelope,
        "CapabilitiesSyncPayload": CapabilitiesSyncPayload,
        "ControlCommandPayload": ControlCommandPayload,
        "BodyEventPayload": BodyEventPayload,
        "RepairInjectionPayload": RepairInjectionPayload,
        "FsmTransitionPayload": FsmTransitionPayload,
        "LatencySpanPayload": LatencySpanPayload,
        "ReplayManifest": ReplayManifest,
        "DuplexaStepPayload": DuplexaStepPayload,
        "ExternalInterruptFrame": ExternalInterruptFrame,
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "ei-voice Protocol Bundle",
        "protocol_version": PROTOCOL_VERSION,
        "definitions": {name: cls.model_json_schema() for name, cls in models.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Export ei-voice protocol JSON Schema bundle")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("docs/protocol.schema.json"),
        help="Output JSON Schema file path",
    )
    args = parser.parse_args()
    bundle = build_schema_bundle()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Exported protocol schema v{PROTOCOL_VERSION} to {args.output}")


if __name__ == "__main__":
    main()
