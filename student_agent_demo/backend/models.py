"""ORM models for curriculum scenarios, classroom simulation sessions, and turn logs."""

from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CurriculumScenarioRecord(Base):
    """Persisted curriculum scenario packs (built-in multi-subject + AI-generated custom slices)."""

    __tablename__ = "curriculum_scenarios"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    course_title: Mapped[str] = mapped_column(String(200))
    education_stage: Mapped[str] = mapped_column(String(32), default="初中")
    grade: Mapped[str] = mapped_column(String(32), default="八年级")
    semester: Mapped[str] = mapped_column(String(32), default="下学期")
    time_label: Mapped[str] = mapped_column(String(80), default="")
    subject: Mapped[str] = mapped_column(String(48), default="数学")
    textbook_version: Mapped[str] = mapped_column(String(48), default="人教版")
    topic_name: Mapped[str] = mapped_column(String(160), default="")
    pack_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class SessionRecord(Base):
    __tablename__ = "simulation_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mode: Mapped[str] = mapped_column(String(32), default="standalone")  # standalone | zhizhi_bridge | gym_api
    scenario_id: Mapped[str] = mapped_column(String(64), default="math_g8_linear")
    student_id: Mapped[str] = mapped_column(String(64), default="stu_lin_01")
    student_name: Mapped[str] = mapped_column(String(64), default="林同学")
    seed: Mapped[int] = mapped_column(Integer, default=42)
    realism_config_json: Mapped[str] = mapped_column(Text, default="{}")
    current_state_json: Mapped[str] = mapped_column(Text, default="{}")
    current_round_index: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    turns: Mapped[list[TurnLog]] = relationship(
        "TurnLog",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="TurnLog.turn_index",
    )


class TurnLog(Base):
    __tablename__ = "simulation_turn_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), ForeignKey("simulation_sessions.id"), index=True)
    turn_index: Mapped[int] = mapped_column(Integer)
    round_index: Mapped[int] = mapped_column(Integer, default=0)

    # Public channel (visible to both sides)
    teacher_text: Mapped[str] = mapped_column(Text)
    blackboard_json: Mapped[str] = mapped_column(Text, default="{}")
    student_reply: Mapped[str] = mapped_column(Text)
    student_action_type: Mapped[str] = mapped_column(String(48), default="speak")
    response_latency_ms: Mapped[int] = mapped_column(Integer, default=1500)

    # Private student ground-truth & diagnostics (strictly blind to teacher)
    perception_json: Mapped[str] = mapped_column(Text, default="{}")
    decision_json: Mapped[str] = mapped_column(Text, default="{}")
    guardrail_json: Mapped[str] = mapped_column(Text, default="{}")
    ground_truth_json: Mapped[str] = mapped_column(Text, default="{}")
    reward_json: Mapped[str] = mapped_column(Text, default="{}")

    # Optional teacher-side estimate captured from Zhizhi Demo for dual-blind calibration
    teacher_estimate_json: Mapped[str] = mapped_column(Text, default="{}")
    teacher_followup_reply: Mapped[str] = mapped_column(Text, default="")
    ground_truth_score: Mapped[float] = mapped_column(Float, default=0.0)
    teacher_estimate_score: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    session: Mapped[SessionRecord] = relationship("SessionRecord", back_populates="turns")
