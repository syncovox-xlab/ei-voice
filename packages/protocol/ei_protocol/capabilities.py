from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SupportedFeatures(BaseModel):
    model_config = ConfigDict(extra="forbid")

    emotion_modulation: bool = True
    fault_injection: bool = True
    exact_tts_watermark: bool = False


class ToolDefinition(BaseModel):
    """OpenAI Function Calling / MCP compatible tool schema."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})


class CapabilitiesSyncPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_backend: str = Field(min_length=1, description="e.g. sim-mock, sim-libero-primitive, sim-libero-smolvla")
    supported_features: SupportedFeatures = Field(default_factory=SupportedFeatures)
    scene_objects: list[str] = Field(default_factory=list)
    tools: list[ToolDefinition] = Field(default_factory=list)
