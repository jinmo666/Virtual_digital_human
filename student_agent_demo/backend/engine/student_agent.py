"""Unified subject-agnostic StudentAgent orchestrating Perception → Slow Brain → Fast Brain → Guardrail."""

from __future__ import annotations

import random
from collections.abc import Awaitable, Callable
from typing import Any

from backend.config import Settings
from backend.engine.cognitive_brain import run_cognitive_brain
from backend.engine.llm_client import LLMClient
from backend.engine.perception import apply_perception_filter
from backend.engine.speaker_brain import run_speaker_brain
from backend.engine.vision_perception import analyze_visual_frame
from backend.services.visual_frame_store import StoredVisualFrame, visual_frame_store
from backend.schemas import (
    AffectiveState,
    CognitiveDecision,
    GuardrailReport,
    LatentGroundTruth,
    MisconceptionState,
    PerceptionResult,
    RealismFlags,
    RewardSignals,
    StudentPublicObservation,
    TeacherPublicEvent,
    compute_weighted_score,
)

ACTION_TO_PUBLIC_TYPE = {
    "hesitant_misconception": "hesitate",
    "stubborn_persist": "hesitate",
    "partial_answer": "speak",
    "bluff_understood": "bluff",
    "overloaded_confused": "confused",
    "guided_breakthrough": "speak",
    "independent_correct": "speak",
    "frustrated_minimal": "hesitate",
}


def build_initial_ground_truth(pack: dict[str, Any], overrides: dict[str, Any] | None = None) -> LatentGroundTruth:
    prof = pack["student_profile"]
    aff = dict(prof["initial_affective"])
    cog = {str(k): int(v) for k, v in prof["initial_cognitive"].items()}
    weights = {str(k): float(v) for k, v in pack.get("dimension_weights", {}).items()}
    if not weights and cog:
        equal_w = round(1.0 / len(cog), 4)
        weights = {k: equal_w for k in cog}

    if overrides:
        for k in ("attention", "engagement", "confidence"):
            if k in overrides:
                aff[k] = int(overrides[k])
        for k in list(cog.keys()):
            if k in overrides:
                cog[k] = int(overrides[k])

    misconceptions = [MisconceptionState(**m) for m in pack.get("misconceptions", [])]
    return LatentGroundTruth(
        affective=AffectiveState(**aff),
        cognitive=cog,
        dimension_weights=weights,
        overall_score=compute_weighted_score(cog, weights),
        active_misconceptions=misconceptions,
        consecutive_errors=0,
        is_pseudo_understanding=False,
    )


class StudentAgent:
    def __init__(self, settings: Settings, pack: dict[str, Any], seed: int = 42) -> None:
        self.settings = settings
        self.pack = pack
        self.llm = LLMClient(settings)
        self.seed = seed

    async def step(
        self,
        *,
        teacher_turn: TeacherPublicEvent,
        current_state: LatentGroundTruth,
        recent_turns: list[dict[str, str]],
        realism: RealismFlags,
        turn_index: int,
        on_stage: Callable[[str], Awaitable[None]] | None = None,
        visual_frame: StoredVisualFrame | None = None,
    ) -> tuple[
        StudentPublicObservation,
        PerceptionResult,
        CognitiveDecision,
        GuardrailReport,
        LatentGroundTruth,
        RewardSignals,
    ]:
        rng = random.Random(self.seed + turn_index * 131)
        profile = self.pack["student_profile"]

        # Analyze live lecture page image (VLM pixel reading when configured, or structured sync)
        if visual_frame is not None:
            vp = await analyze_visual_frame(
                frame_id=visual_frame.dto.frame_id,
                frame_hash=visual_frame.dto.frame_hash,
                source=visual_frame.dto.source,
                mime_type=visual_frame.dto.mime_type,
                raw_bytes=visual_frame.raw_bytes,
                remote_url=visual_frame.remote_url,
                width=visual_frame.dto.width,
                height=visual_frame.dto.height,
                slide_title=visual_frame.dto.slide_title or teacher_turn.blackboard.title,
                caption=visual_frame.dto.caption or teacher_turn.blackboard.visual_summary,
                blackboard=teacher_turn.blackboard,
                pack=self.pack,
                llm=self.llm,
            )
            visual_frame_store.update_perception(visual_frame.dto.frame_id, vp)
            teacher_turn.blackboard.image_url = visual_frame.dto.image_url
            teacher_turn.blackboard.frame_id = visual_frame.dto.frame_id
            teacher_turn.blackboard.visual_source = visual_frame.dto.source
            teacher_turn.blackboard.visual_perception = vp

        perception = apply_perception_filter(
            teacher_turn.speech_text,
            attention=current_state.affective.attention,
            char_limit=int(profile.get("cognitive_load_char_limit", 145)),
            realism=realism,
        )

        decision, next_state, reward = await run_cognitive_brain(
            teacher_text=teacher_turn.speech_text,
            perception=perception,
            blackboard=teacher_turn.blackboard,
            state=current_state,
            pack=self.pack,
            recent_turns=recent_turns,
            realism=realism,
            llm=self.llm,
            rng=rng,
        )

        if on_stage is not None:
            await on_stage("student_speaking")

        utterance, guardrail = await run_speaker_brain(
            teacher_perceived_text=perception.perceived_teacher_text,
            blackboard=teacher_turn.blackboard,
            decision=decision,
            state=next_state,
            pack=self.pack,
            recent_turns=recent_turns,
            realism=realism,
            llm=self.llm,
            rng=rng,
        )

        public_obs = StudentPublicObservation(
            student_id=profile["student_id"],
            student_name=profile["display_name"],
            action_type=ACTION_TO_PUBLIC_TYPE.get(decision.action, "speak"),  # type: ignore[arg-type]
            utterance_text=utterance,
            response_latency_ms=decision.think_latency_ms,
        )
        return public_obs, perception, decision, guardrail, next_state, reward
