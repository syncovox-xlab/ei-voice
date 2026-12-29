from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from ei_protocol import MessageEnvelope, ReplayManifest, now_mono_ms, parse_envelope


class SessionRecorder:
    """Records all control/event/telemetry envelopes into a Replay directory (manifest.json + events.jsonl)."""

    def __init__(
        self,
        output_dir: Path,
        *,
        session_id: str,
        title: str = "",
        scenario: str = "",
        body_backend: str = "sim-mock",
        llm_provider: str | None = None,
        llm_model: str | None = None,
    ) -> None:
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = self.output_dir / "events.jsonl"
        self.manifest_path = self.output_dir / "manifest.json"
        self._start_mono_ms = now_mono_ms()
        self.manifest = ReplayManifest(
            session_id=session_id,
            title=title or session_id,
            scenario=scenario,
            body_backend=body_backend,
            llm_provider=llm_provider,
            llm_model=llm_model,
            created_at_iso=datetime.now(timezone.utc).isoformat(),
            events_file="events.jsonl",
        )
        # Ensure empty events file exists
        self.events_path.write_text("", encoding="utf-8")
        self._flush_manifest()

    def record(self, envelope: MessageEnvelope) -> None:
        with self.events_path.open("a", encoding="utf-8") as f:
            f.write(envelope.model_dump_json() + "\n")
        self.manifest.duration_ms = round(max(0.0, now_mono_ms() - self._start_mono_ms), 3)

    def finalize(self) -> ReplayManifest:
        self.manifest.duration_ms = round(max(0.0, now_mono_ms() - self._start_mono_ms), 3)
        self._flush_manifest()
        return self.manifest

    def _flush_manifest(self) -> None:
        self.manifest_path.write_text(
            json.dumps(self.manifest.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


def load_replay(replay_dir: Path) -> tuple[ReplayManifest, list[MessageEnvelope]]:
    manifest = ReplayManifest.model_validate_json((replay_dir / "manifest.json").read_text(encoding="utf-8"))
    events: list[MessageEnvelope] = []
    events_file = replay_dir / manifest.events_file
    if events_file.exists():
        for line in events_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            env, _ = parse_envelope(line)
            events.append(env)
    return manifest, events
