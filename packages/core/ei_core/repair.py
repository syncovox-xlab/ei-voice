from __future__ import annotations

from dataclasses import dataclass

from ei_protocol import (
    BodyEventCode,
    BodyEventPayload,
    RecoveryAction,
    RepairInjectionPayload,
    TtsAbortInfo,
    TtsEmotionOverride,
    WatermarkSource,
)


@dataclass(slots=True)
class ActiveSpeechState:
    planned_text: str = ""
    spoken_so_far: str = ""
    spoken_watermark_ms: int = 0
    watermark_source: WatermarkSource = WatermarkSource.SERVER_TOKEN_ESTIMATE
    speaking: bool = False


class RepairEngine:
    """Builds model-agnostic Self-Barge-in repair payloads from P0 BodyEvents and exact/estimated TTS watermarks."""

    _CODE_DESCRIPTIONS_ZH: dict[BodyEventCode, str] = {
        BodyEventCode.OBJECT_SLIP: "物体从夹爪滑脱",
        BodyEventCode.COLLISION_DETECTED: "检测到意外碰撞",
        BodyEventCode.GRASP_MISS: "未能稳妥抓到目标物体",
        BodyEventCode.SAFETY_LIMIT: "触及安全限位",
    }

    _RECOVERY_HINTS_ZH: dict[RecoveryAction, str] = {
        RecoveryAction.ESTOP_LOCK: "机械臂已紧急悬停锁定，请先温柔安抚用户并确认周围安全后再询问是否继续。",
        RecoveryAction.HOVER_WAIT_CONFIRM: "机械臂已安全悬停，请自然承接刚才没说完的话，温和说明情况并询问是否需要重新稳妥抓取。",
        RecoveryAction.AUTO_RETRY_ONCE: "机械臂已回高位并正在自动调整重新抓取，请温和安抚并告知用户稍等一下。",
    }

    def build_repair(
        self,
        *,
        event: BodyEventPayload,
        recovery_action: RecoveryAction,
        speech: ActiveSpeechState,
    ) -> RepairInjectionPayload:
        planned = speech.planned_text
        spoken = speech.spoken_so_far
        if planned and spoken and planned.startswith(spoken):
            unspoken = planned[len(spoken) :]
        elif planned and not spoken:
            unspoken = planned
        else:
            unspoken = ""

        display_spoken = f"{spoken}——" if spoken and unspoken else spoken
        desc = self._CODE_DESCRIPTIONS_ZH.get(event.code, event.human_readable or event.code.value)
        recovery_hint = self._RECOVERY_HINTS_ZH[recovery_action]

        if display_spoken:
            prompt_hint = (
                f"[BODY_EVENT priority={event.priority.value} code={event.code.value} "
                f"recoverable={str(event.recoverable).lower()}] "
                f"你刚才说到「{display_spoken}」时，机械臂发生{desc}。{recovery_hint}"
            )
        else:
            prompt_hint = (
                f"[BODY_EVENT priority={event.priority.value} code={event.code.value} "
                f"recoverable={str(event.recoverable).lower()}] "
                f"机械臂执行中发生{desc}。{recovery_hint}"
            )

        style = "calm_urgent_reassuring" if recovery_action == RecoveryAction.ESTOP_LOCK else "gentle_reassuring"
        return RepairInjectionPayload(
            trigger_event_id=event.event_id,
            trigger_code=event.code,
            recoverable=event.recoverable,
            recovery_action_taken=recovery_action,
            tts_abort=TtsAbortInfo(
                planned_text=planned,
                spoken_so_far=display_spoken,
                unspoken_text=unspoken,
                spoken_watermark_ms=speech.spoken_watermark_ms,
                watermark_source=speech.watermark_source,
            ),
            tts_emotion_override=TtsEmotionOverride(
                style=style,
                speech_rate=0.90 if recovery_action == RecoveryAction.ESTOP_LOCK else 0.92,
                urgency="immediate",
            ),
            default_prompt_hint=prompt_hint,
        )
