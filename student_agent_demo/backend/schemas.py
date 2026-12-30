"""Subject-agnostic Pydantic v2 contracts for Student Gym API, Multi-Subject Scenarios, and Zhizhi Bridge."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class VisualPerceptionResult(BaseModel):
    """What the virtual student visually sees on the teacher's current lecture slide / screen image."""

    frame_id: str = ""
    source: str = "none"
    vision_engine: Literal["vlm_pixel", "structured_sync", "metadata_fallback"] = "structured_sync"
    slide_title: str = ""
    dimensions_label: str = ""
    visible_elements: list[str] = Field(default_factory=list)
    extracted_text: str = ""
    student_visual_impression: str = ""
    visual_confusion_points: list[str] = Field(default_factory=list)


class LectureVisualFrameDTO(BaseModel):
    """Metadata + servable URL of the teacher's live lecture page image synchronized to Student Gym."""

    frame_id: str
    seq: int
    source: Literal["teacher_api_image", "teacher_state_rendered", "teacher_push", "screen_capture"]
    mime_type: str
    width: int = 0
    height: int = 0
    byte_size: int = 0
    image_url: str
    slide_title: str = ""
    caption: str = ""
    round_index: int = 0
    step_index: int = 1
    updated_at: float
    frame_hash: str
    visual_perception: VisualPerceptionResult | None = None


class VisualFramePushRequest(BaseModel):
    """Standard API for Teacher Client, PPT Presenter, or Browser Screen Capture to push live lecture images."""

    image_data_url: str | None = Field(default=None, max_length=6_000_000)
    image_url: str | None = Field(default=None, max_length=2000)
    slide_title: str = Field(default="", max_length=160)
    caption: str = Field(default="", max_length=1200)
    round_index: int | None = None
    step_index: int | None = None
    source: Literal["teacher_push", "screen_capture", "teacher_api_image"] = "teacher_push"
    session_id: str | None = None


class BlackboardState(BaseModel):
    board_mode: Literal["coordinate_graph", "text_notes"] = "text_notes"
    title: str = ""
    formulas: list[str] = Field(default_factory=list)
    lines: list[list[float]] = Field(default_factory=list)
    visual_summary: str = ""
    stage_name: str = ""
    step_index: int = 1
    total_steps: int = 5
    image_url: str = ""
    frame_id: str = ""
    visual_source: str = ""
    visual_perception: VisualPerceptionResult | None = None


class RealismFlags(BaseModel):
    anti_sycophancy: bool = Field(default=True, description="抗讨好与认知惯性：空泛反问绝不秒改口")
    minimal_disclosure: bool = Field(default=True, description="碎片口语与挤牙膏式暴露")
    cognitive_overload: bool = Field(default=True, description="有损听觉与认知过载截断")
    pseudo_understanding: bool = Field(default=True, description="假懂/装懂机制（遇低门槛确认问句）")
    use_live_llm: bool = Field(default=True, description="是否调用真实 LLM（关闭则走零成本本地规则仿真）")


class MisconceptionState(BaseModel):
    id: str
    dimension: str
    title: str
    description: str
    belief_strength: float = Field(ge=0.0, le=1.0)
    resistance_threshold: float = Field(ge=0.0, le=1.0, default=0.58)
    trigger_keywords: list[str] = Field(default_factory=list)
    breakthrough_anchors: list[str] = Field(default_factory=list)
    boost_patterns: list[str] = Field(default_factory=list)
    verified_resolved: bool = False


class AffectiveState(BaseModel):
    attention: int = Field(ge=0, le=100)
    engagement: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)


def compute_weighted_score(cognitive: dict[str, int], weights: dict[str, float] | None = None) -> float:
    if not cognitive:
        return 0.0
    if weights:
        total_w = sum(weights.get(k, 0.0) for k in cognitive)
        if total_w > 0:
            return round(sum(cognitive[k] * weights.get(k, 0.0) for k in cognitive) / total_w, 1)
    return round(sum(cognitive.values()) / len(cognitive), 1)


class LatentGroundTruth(BaseModel):
    affective: AffectiveState
    cognitive: dict[str, int]
    dimension_weights: dict[str, float] = Field(default_factory=dict)
    overall_score: float
    active_misconceptions: list[MisconceptionState]
    consecutive_errors: int = 0
    is_pseudo_understanding: bool = False


class PerceptionResult(BaseModel):
    original_char_count: int
    question_count: int
    cognitive_load_score: int
    overloaded: bool
    perceived_teacher_text: str
    dropped_middle_segment: bool = False
    note: str = ""


class CognitiveDecision(BaseModel):
    action: Literal[
        "hesitant_misconception",
        "stubborn_persist",
        "partial_answer",
        "bluff_understood",
        "overloaded_confused",
        "guided_breakthrough",
        "independent_correct",
        "frustrated_minimal",
    ]
    evidence_strength: float = Field(ge=0.0, le=1.0)
    matched_anchors: list[str] = Field(default_factory=list)
    triggered_misconception_id: str | None = None
    resisted_sycophancy: bool = False
    bluff_triggered: bool = False
    correct_parts: list[str] = Field(default_factory=list)
    error_or_confusion_part: str = ""
    cognitive_deltas: dict[str, int] = Field(default_factory=dict)
    affective_deltas: dict[str, int] = Field(default_factory=dict)
    max_reply_chars: int = 45
    think_latency_ms: int = 1600
    internal_monologue: str = ""
    engine_mode: Literal["llm_guided", "rule_engine"] = "rule_engine"


class GuardrailReport(BaseModel):
    passed: bool
    forbidden_term_hits: list[str] = Field(default_factory=list)
    ai_marker_hits: list[str] = Field(default_factory=list)
    length_exceeded: bool = False
    rewrite_triggered: bool = False
    final_char_count: int = 0


class RewardSignals(BaseModel):
    cognitive_gain: float
    misconception_reduction: float
    overload_penalty: float
    bluff_risk_flag: bool
    scaffolding_effective: bool
    step_reward: float


class TeacherPublicEvent(BaseModel):
    """Public teacher turn passed into /api/env/step (strictly NO private teacher strategies)."""

    speech_text: str = Field(..., min_length=1, max_length=3000)
    blackboard: BlackboardState = Field(default_factory=BlackboardState)
    round_index: int = 0
    addressed_student_id: str | None = None


class StudentPublicObservation(BaseModel):
    """Public student output returned to the teacher model for inference (strictly blind to ground truth)."""

    student_id: str
    student_name: str
    action_type: Literal["speak", "hesitate", "bluff", "confused", "silent"] = "speak"
    utterance_text: str
    response_latency_ms: int


class ScenarioSummary(BaseModel):
    scenario_id: str
    is_builtin: bool
    course_title: str
    education_stage: str
    grade: str
    semester: str
    time_label: str
    subject: str
    textbook_version: str
    topic_name: str
    student_name: str
    board_mode: str = "text_notes"


class ScenarioGenerateRequest(BaseModel):
    education_stage: str = Field(default="初中", min_length=1, max_length=24)
    grade: str = Field(..., min_length=1, max_length=24, examples=["七年级", "八年级", "高一"])
    semester: str = Field(default="下学期", min_length=1, max_length=24)
    time_label: str = Field(default="期中前（第6周）", min_length=1, max_length=64)
    subject: str = Field(..., min_length=1, max_length=32, examples=["数学", "物理", "英语", "化学", "语文"])
    textbook_version: str = Field(default="人教版", min_length=1, max_length=32)
    topic_name: str = Field(..., min_length=1, max_length=120, examples=["勾股定理", "浮力与阿基米德原理", "定语从句"])
    student_name: str = Field(default="林同学", min_length=1, max_length=24)
    student_level: Literal["struggling", "moderate", "advanced"] = "moderate"
    use_live_llm: bool = True


class EnvResetRequest(BaseModel):
    scenario_id: str = "math_g8_linear"
    mode: Literal["standalone", "zhizhi_bridge", "gym_api"] = "standalone"
    seed: int = 42
    realism: RealismFlags = Field(default_factory=RealismFlags)
    initial_overrides: dict[str, Any] | None = None


class EnvStepRequest(BaseModel):
    session_id: str
    teacher_turn: TeacherPublicEvent
    realism_override: RealismFlags | None = None


class EnvStepResponse(BaseModel):
    session_id: str
    turn_index: int
    public_observation: StudentPublicObservation
    perception: PerceptionResult
    decision: CognitiveDecision
    guardrail: GuardrailReport
    ground_truth: LatentGroundTruth
    reward: RewardSignals
    done: bool = False


class StandaloneStepRequest(BaseModel):
    session_id: str
    custom_teacher_text: str | None = None
    advance_round: bool = False
    realism_override: RealismFlags | None = None


class ZhizhiBridgeStepRequest(BaseModel):
    session_id: str
    realism_override: RealismFlags | None = None
    override_teacher_text: str | None = None
    only_if_new_teacher_msg: bool = False


class BridgeLiveStatus(BaseModel):
    connected: bool = False
    rtt_ms: int | None = None
    course_title: str = ""
    teacher_name: str = "周老师"
    student_name: str = "林同学"
    ended: bool = False
    elapsed_seconds: int = 0
    round_index: int = 0
    step_index: int = 1
    total_steps: int = 5
    question: str = ""
    board_title: str = ""
    formulas: list[str] = Field(default_factory=list)
    lines: list[list[float]] = Field(default_factory=list)
    total_interactions: int = 0
    student_turns_count: int = 0
    latest_msg_id: int = 0
    latest_msg_role: str = ""
    latest_teacher_msg_id: int = 0
    latest_teacher_text: str = ""
    latest_student_msg_id: int = 0
    latest_student_text: str = ""
    teacher_score: float | None = None
    teacher_strategy: str | None = None
    teacher_llm_degraded: bool = False
    in_flight: bool = False
    stage: str = "idle"
    stage_label: str = ""
    has_visual_frame: bool = False
    visual_frame_id: str = ""
    visual_source: str = ""


class BridgeSyncResetRequest(BaseModel):
    scenario_id: str = "math_g8_linear"
    seed: int = 42
    realism: RealismFlags = Field(default_factory=RealismFlags)


class BridgeEndClassRequest(BaseModel):
    session_id: str | None = None


class SessionTerminateRequest(BaseModel):
    terminated_by: Literal["student", "teacher"] = "student"
    sync_end_teacher: bool = False
    reason: str = ""


class TurnRecordDTO(BaseModel):
    turn_index: int
    round_index: int
    teacher_text: str
    blackboard: BlackboardState
    student_reply: str
    student_action_type: str
    response_latency_ms: int
    perception: PerceptionResult
    decision: CognitiveDecision
    guardrail: GuardrailReport
    ground_truth_score: float
    ground_truth_dimensions: dict[str, int]
    teacher_estimate_score: float | None = None
    teacher_estimate_dimensions: dict[str, int] | None = None
    teacher_followup_reply: str = ""
    reward: RewardSignals


class SessionSnapshotResponse(BaseModel):
    session_id: str
    mode: str
    status: str
    initial_score: float
    scenario: dict[str, Any]
    student_profile: dict[str, Any]
    knowledge_boundary: dict[str, Any]
    realism: RealismFlags
    current_round_index: int
    current_round: dict[str, Any]
    ground_truth: LatentGroundTruth
    latest_teacher_estimate: dict[str, Any] | None = None
    turns: list[TurnRecordDTO]
    teacher_demo_connected: bool = False
    bridge_live: BridgeLiveStatus | None = None
    last_answered_teacher_msg_id: int = 0
    visual_frame: LectureVisualFrameDTO | None = None


class TeacherDiagnosticIssue(BaseModel):
    issue_type: str
    turn_index: int
    severity: Literal["high", "medium", "low"]
    evidence: str
    actionable_fix: str


class SessionReportResponse(BaseModel):
    session_id: str
    total_turns: int
    initial_score: float
    final_score: float
    net_cognitive_gain: float
    overload_count: int
    sycophancy_resisted_count: int
    bluff_count: int
    guardrail_pass_rate: float
    dual_blind_mae: float | None = None
    misconception_summary: list[dict[str, Any]]
    diagnosed_teacher_issues: list[TeacherDiagnosticIssue]
    trajectory: list[dict[str, Any]]
