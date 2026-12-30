from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .body_event import BodyEventPayload
from .capabilities import CapabilitiesSyncPayload
from .control import ControlCommandPayload
from .duplexa import DuplexaStepPayload, ExternalInterruptFrame
from .envelope import PROTOCOL_VERSION, MessageEnvelope
from .repair import RepairInjectionPayload
from .replay import (
    ErrorPayload,
    FsmTransitionPayload,
    LatencySpanPayload,
    ReplayManifest,
    SpeechEventPayload,
)


def build_schema_bundle() -> dict:
    models = {
        "MessageEnvelope": MessageEnvelope,
        "CapabilitiesSyncPayload": CapabilitiesSyncPayload,
        "ControlCommandPayload": ControlCommandPayload,
        "BodyEventPayload": BodyEventPayload,
        "RepairInjectionPayload": RepairInjectionPayload,
        "FsmTransitionPayload": FsmTransitionPayload,
        "LatencySpanPayload": LatencySpanPayload,
        "SpeechEventPayload": SpeechEventPayload,
        "ErrorPayload": ErrorPayload,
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
    parser = argparse.ArgumentParser(description="Export or check ei-voice protocol JSON Schema bundle")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("docs/protocol.schema.json"),
        help="Output JSON Schema file path",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the existing schema file matches current models without writing",
    )
    args = parser.parse_args()
    rendered = json.dumps(build_schema_bundle(), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if not args.output.exists() or args.output.read_text(encoding="utf-8") != rendered:
            print(f"Schema drift detected in {args.output}. Run `ei-export-schema` to update.", file=sys.stderr)
            sys.exit(1)
        print(f"Schema {args.output} is up-to-date (v{PROTOCOL_VERSION}).")
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"Exported protocol schema v{PROTOCOL_VERSION} to {args.output}")


if __name__ == "__main__":
    main()
