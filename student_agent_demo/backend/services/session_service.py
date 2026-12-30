"""Session persistence, Gym environment lifecycle, Atomic Zhizhi Bridge stepping, and Teacher Gym report."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy.orm import Session

from backend.config import Settings
from backend.engine.student_agent import StudentAgent, build_initial_ground_truth
from backend.engine.teacher_adapter import MockTeacherAdapter, ZhizhiBridgeError, ZhizhiDemoAdapter
from backend.models import SessionRecord, TurnLog
from backend.services.bridge_realtime import bridge_hub
from backend.services.scenario_service import get_scenario_pack
from backend.services.visual_frame_store import visual_frame_store
from backend.schemas import (
    BlackboardState,
    BridgeLiveStatus,
    BridgeSyncResetRequest,
    CognitiveDecision,
    EnvResetRequest,
    EnvStepRequest,
    EnvStepResponse,
    GuardrailReport,
    LatentGroundTruth,
    PerceptionResult,
    RealismFlags,
    RewardSignals,
    SessionReportResponse,
    SessionSnapshotResponse,
    SessionTerminateRequest,
    StandaloneStepRequest,
    TeacherDiagnosticIssue,
    TurnRecordDTO,
    ZhizhiBridgeStepRequest,
)


class SessionTerminatedError(ValueError):
    """Raised when attempting to continue a conversation that was already terminated by teacher or student."""


class SessionService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def _get_persisted_last_teacher_msg_id(record: SessionRecord) -> int:
        max_id = 0
        for t in record.turns:
            if not t.teacher_estimate_json:
                continue
            try:
                te = json.loads(t.teacher_estimate_json)
                mid = int(te.get("teacher_msg_id") or 0)
                if mid > max_id:
                    max_id = mid
            except Exception:
                continue
        return max_id

    @staticmethod
    def _ensure_session_active(record: SessionRecord) -> None:
        if record.status == "ended_by_student":
            raise SessionTerminatedError("本轮对话已由学生端主动终止。如需继续实验，请点击“重置本节课”或“双端同步重置”开启新对话。")
        if record.status == "ended_by_teacher":
            raise SessionTerminatedError("本轮对话已由教师端终止。如需继续实验，请点击“双端同步重置”开启新对话。")
        if record.status != "active":
            raise SessionTerminatedError(f"当前会话已结束（状态：{record.status}），无法继续对话。")

    @staticmethod
    def _status_to_live_round(status: BridgeLiveStatus) -> dict[str, Any]:
        return {
            "round_index": status.round_index,
            "board_mode": "coordinate_graph",
            "question": status.question or status.latest_teacher_text,
            "board_title": status.board_title,
            "formulas": list(status.formulas),
            "lines": [list(pair) for pair in status.lines],
            "stage_name": "知之课堂实时同步",
            "step_index": status.step_index,
            "total_steps": status.total_steps,
        }

    def create_session(self, db: Session, req: EnvResetRequest) -> SessionSnapshotResponse:
        pack = get_scenario_pack(db, req.scenario_id)
        initial_gt = build_initial_ground_truth(pack, req.initial_overrides)
        session_id = f"sim_{uuid.uuid4().hex[:10]}"

        record = SessionRecord(
            id=session_id,
            mode=req.mode,
            scenario_id=req.scenario_id,
            student_id=pack["student_profile"]["student_id"],
            student_name=pack["student_profile"]["display_name"],
            seed=req.seed,
            realism_config_json=req.realism.model_dump_json(),
            current_state_json=initial_gt.model_dump_json(),
            current_round_index=0,
            status="active",
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        bridge_hub.reset_session_watermark(record.id, 0)
        return self.build_snapshot(record, pack, teacher_connected=False)

    def get_session_record(self, db: Session, session_id: str) -> SessionRecord:
        record = db.get(SessionRecord, session_id)
        if record is None:
            raise KeyError(f"会话不存在: {session_id}")
        return record

    async def get_snapshot(self, db: Session, session_id: str) -> SessionSnapshotResponse:
        record = self.get_session_record(db, session_id)
        pack = get_scenario_pack(db, record.scenario_id)
        teacher_connected = False
        live_round: dict[str, Any] | None = None
        latest_teacher_est: dict[str, Any] | None = None
        bridge_live: BridgeLiveStatus | None = None

        if record.mode == "zhizhi_bridge":
            adapter = ZhizhiDemoAdapter(self.settings.teacher_demo_url)
            try:
                t_state, rtt_ms = await adapter.fetch_state_with_rtt()
                teacher_connected = True
                bridge_live = adapter.extract_bridge_status(
                    t_state,
                    rtt_ms=rtt_ms,
                    in_flight=bridge_hub.in_flight,
                    stage=bridge_hub.stage,
                    stage_label=bridge_hub.stage_label,
                )
                live_round = self._status_to_live_round(bridge_live)
                latest_teacher_est = adapter.extract_teacher_estimate(t_state)
                t_evt = adapter.extract_public_teacher_event(t_state)
                stored_vf, _ = visual_frame_store.sync_from_teacher_state(
                    state=t_state,
                    blackboard=t_evt.blackboard,
                    round_index=bridge_live.round_index,
                    step_index=bridge_live.step_index,
                    total_steps=bridge_live.total_steps,
                    question=bridge_live.question or bridge_live.latest_teacher_text,
                )
                bridge_live.has_visual_frame = True
                bridge_live.visual_frame_id = stored_vf.dto.frame_id
                bridge_live.visual_source = stored_vf.dto.source
                if bridge_live.ended and record.status == "active":
                    record.status = "ended_by_teacher"
                    db.commit()
                    db.refresh(record)
                    bridge_hub.mark_session_terminated(record.id, "ended_by_teacher")
            except ZhizhiBridgeError:
                teacher_connected = False
                bridge_live = BridgeLiveStatus(
                    connected=False,
                    in_flight=bridge_hub.in_flight,
                    stage=bridge_hub.stage,
                    stage_label=bridge_hub.stage_label,
                )

        return self.build_snapshot(
            record,
            pack,
            teacher_connected=teacher_connected,
            live_round=live_round,
            latest_teacher_est=latest_teacher_est,
            bridge_live=bridge_live,
        )

    async def env_step(
        self,
        db: Session,
        req: EnvStepRequest,
        *,
        teacher_estimate: dict[str, Any] | None = None,
        teacher_followup_reply: str = "",
    ) -> EnvStepResponse:
        record = self.get_session_record(db, req.session_id)
        self._ensure_session_active(record)
        pack = get_scenario_pack(db, record.scenario_id)
        current_gt = LatentGroundTruth.model_validate_json(record.current_state_json)
        realism = req.realism_override or RealismFlags.model_validate_json(record.realism_config_json)
        if req.realism_override is not None:
            record.realism_config_json = realism.model_dump_json()

        recent_turns = [
            {"teacher": t.teacher_text, "student": t.student_reply}
            for t in record.turns[-6:]
        ]
        turn_index = len(record.turns) + 1

        agent = StudentAgent(self.settings, pack, seed=record.seed)
        active_vf = visual_frame_store.get_session_frame(record.id, record.mode)
        public_obs, perception, decision, guardrail, next_gt, reward = await agent.step(
            teacher_turn=req.teacher_turn,
            current_state=current_gt,
            recent_turns=recent_turns,
            realism=realism,
            turn_index=turn_index,
            visual_frame=active_vf,
        )

        te = teacher_estimate or {}
        te_score = float(te["score"]) if te.get("score") is not None else None

        turn_log = TurnLog(
            session_id=record.id,
            turn_index=turn_index,
            round_index=req.teacher_turn.round_index,
            teacher_text=req.teacher_turn.speech_text,
            blackboard_json=req.teacher_turn.blackboard.model_dump_json(),
            student_reply=public_obs.utterance_text,
            student_action_type=public_obs.action_type,
            response_latency_ms=public_obs.response_latency_ms,
            perception_json=perception.model_dump_json(),
            decision_json=decision.model_dump_json(),
            guardrail_json=guardrail.model_dump_json(),
            ground_truth_json=next_gt.model_dump_json(),
            reward_json=reward.model_dump_json(),
            teacher_estimate_json=json.dumps(te, ensure_ascii=False),
            teacher_followup_reply=teacher_followup_reply,
            ground_truth_score=next_gt.overall_score,
            teacher_estimate_score=te_score,
        )
        db.add(turn_log)
        record.current_state_json = next_gt.model_dump_json()
        record.current_round_index = req.teacher_turn.round_index
        db.commit()

        done = record.status != "active"
        return EnvStepResponse(
            session_id=record.id,
            turn_index=turn_index,
            public_observation=public_obs,
            perception=perception,
            decision=decision,
            guardrail=guardrail,
            ground_truth=next_gt,
            reward=reward,
            done=done,
        )

    async def standalone_step(self, db: Session, req: StandaloneStepRequest) -> SessionSnapshotResponse:
        record = self.get_session_record(db, req.session_id)
        self._ensure_session_active(record)
        pack = get_scenario_pack(db, record.scenario_id)
        mock_teacher = MockTeacherAdapter(pack)

        round_idx = record.current_round_index
        if req.advance_round and round_idx < len(mock_teacher.rounds) - 1:
            round_idx += 1

        teacher_text = req.custom_teacher_text.strip() if req.custom_teacher_text else None
        if not teacher_text and not req.advance_round and record.turns:
            last_followup = record.turns[-1].teacher_followup_reply
            if last_followup:
                teacher_text = last_followup

        teacher_event = mock_teacher.get_round_event(round_idx, custom_text=teacher_text)
        step_res = await self.env_step(
            db,
            EnvStepRequest(
                session_id=record.id,
                teacher_turn=teacher_event,
                realism_override=req.realism_override,
            ),
        )

        followup = mock_teacher.generate_followup(
            step_res.decision.action,
            step_res.decision.triggered_misconception_id,
        )
        db.refresh(record)
        if record.turns:
            record.turns[-1].teacher_followup_reply = followup
            db.commit()
            db.refresh(record)

        return self.build_snapshot(record, pack, teacher_connected=False)

    async def sync_reset_bridge(self, db: Session, req: BridgeSyncResetRequest) -> SessionSnapshotResponse:
        """Atomically reset BOTH Teacher Demo (8000) and Student Gym (8001) under the single-flight lock."""
        adapter = ZhizhiDemoAdapter(self.settings.teacher_demo_url)
        lock = bridge_hub.acquire_or_conflict()
        async with lock:
            await bridge_hub.set_stage(None, "resetting", "正在同步重置教师端(8000)与学生端(8001)…", 1, 2)
            try:
                reset_state = await adapter.reset_teacher()
                _, rtt_ms = await adapter.fetch_state_with_rtt()
                created = self.create_session(
                    db,
                    EnvResetRequest(
                        scenario_id=req.scenario_id,
                        mode="zhizhi_bridge",
                        seed=req.seed,
                        realism=req.realism,
                    ),
                )
                record = self.get_session_record(db, created.session_id)
                pack = get_scenario_pack(db, record.scenario_id)
                bridge_hub.reset_session_watermark(record.id, 0)
                visual_frame_store.clear_bridge_override()

                status = adapter.extract_bridge_status(reset_state, rtt_ms=rtt_ms)
                reset_evt = adapter.extract_public_teacher_event(reset_state)
                stored_vf, _ = visual_frame_store.sync_from_teacher_state(
                    state=reset_state,
                    blackboard=reset_evt.blackboard,
                    round_index=status.round_index,
                    step_index=status.step_index,
                    total_steps=status.total_steps,
                    question=status.question or status.latest_teacher_text,
                )
                status.has_visual_frame = True
                status.visual_frame_id = stored_vf.dto.frame_id
                status.visual_source = stored_vf.dto.source
                live_round = self._status_to_live_round(status)
                teacher_est = adapter.extract_teacher_estimate(reset_state)
                await bridge_hub.publish("bridge_status", status.model_dump())
                await bridge_hub.publish("visual_frame_updated", stored_vf.dto.model_dump())
                return self.build_snapshot(
                    record,
                    pack,
                    teacher_connected=True,
                    live_round=live_round,
                    latest_teacher_est=teacher_est,
                    bridge_live=status,
                )
            finally:
                await bridge_hub.set_stage(None, "idle", "", 0, 5)

    async def zhizhi_bridge_step(self, db: Session, req: ZhizhiBridgeStepRequest) -> SessionSnapshotResponse:
        """Atomic, locked, double-blind live step between Student Gym (8001) and Teacher Demo (8000).

        Crucial invariant: Student DB is ONLY committed AFTER Teacher (8000) accepts and responds HTTP 200.
        If Teacher has ended, disconnects, or errors, zero orphan turns are persisted in Student DB.
        """
        record = self.get_session_record(db, req.session_id)
        self._ensure_session_active(record)
        pack = get_scenario_pack(db, record.scenario_id)
        adapter = ZhizhiDemoAdapter(self.settings.teacher_demo_url)

        lock = bridge_hub.acquire_or_conflict()
        async with lock:
            try:
                await bridge_hub.set_stage(record.id, "fetching_teacher", "拉取知之课堂(8000)最新提问与板书…", 1, 5)
                before_state, rtt_ms = await adapter.fetch_state_with_rtt()
                before_status = adapter.extract_bridge_status(before_state, rtt_ms=rtt_ms)

                if before_status.ended:
                    record.status = "ended_by_teacher"
                    db.commit()
                    db.refresh(record)
                    bridge_hub.mark_session_terminated(record.id, "ended_by_teacher")
                    await bridge_hub.publish("bridge_status", before_status.model_dump())
                    await bridge_hub.publish(
                        "session_terminated",
                        {"session_id": record.id, "status": "ended_by_teacher", "terminated_by": "teacher"},
                    )
                    raise ZhizhiBridgeError(
                        "知之课堂(8000)本节课已结束（由教师端终止），无法继续提交学生作答。请先点击“双端同步重置”开始新课。",
                        status_code=400,
                    )

                watermark = max(
                    bridge_hub.get_last_answered_msg_id(record.id),
                    self._get_persisted_last_teacher_msg_id(record),
                )
                if req.only_if_new_teacher_msg and not req.override_teacher_text:
                    if before_status.latest_teacher_msg_id <= watermark:
                        live_round = self._status_to_live_round(before_status)
                        teacher_est = adapter.extract_teacher_estimate(before_state)
                        return self.build_snapshot(
                            record,
                            pack,
                            teacher_connected=True,
                            live_round=live_round,
                            latest_teacher_est=teacher_est,
                            bridge_live=before_status,
                        )

                teacher_event = adapter.extract_public_teacher_event(
                    before_state,
                    override_text=req.override_teacher_text,
                )
                active_vf, vf_changed = visual_frame_store.sync_from_teacher_state(
                    state=before_state,
                    blackboard=teacher_event.blackboard,
                    round_index=before_status.round_index,
                    step_index=before_status.step_index,
                    total_steps=before_status.total_steps,
                    question=before_status.question or teacher_event.speech_text,
                )
                if vf_changed:
                    await bridge_hub.publish("visual_frame_updated", active_vf.dto.model_dump())

                current_gt = LatentGroundTruth.model_validate_json(record.current_state_json)
                realism = req.realism_override or RealismFlags.model_validate_json(record.realism_config_json)
                recent_turns = [
                    {"teacher": t.teacher_text, "student": t.student_reply}
                    for t in record.turns[-6:]
                ]
                turn_index = len(record.turns) + 1

                # Stage 2 & 3: Compute student turn purely in memory (NO DB commit yet!)
                await bridge_hub.set_stage(record.id, "student_thinking", "学生视觉+听觉感知与慢脑认知决策…", 2, 5)

                async def _on_agent_stage(sub_stage: str) -> None:
                    if sub_stage == "student_speaking":
                        await bridge_hub.set_stage(record.id, "student_speaking", "快脑生成自然口语与知识防火墙质检…", 3, 5)

                agent = StudentAgent(self.settings, pack, seed=record.seed)
                public_obs, perception, decision, guardrail, next_gt, reward = await agent.step(
                    teacher_turn=teacher_event,
                    current_state=current_gt,
                    recent_turns=recent_turns,
                    realism=realism,
                    turn_index=turn_index,
                    on_stage=_on_agent_stage,
                    visual_frame=active_vf,
                )

                # Stage 4: Send ONLY public student utterance to Teacher Demo (8000)
                await bridge_hub.set_stage(
                    record.id,
                    "sending_to_teacher",
                    f"已回传学生回答至知之课堂(8000)，等待{before_status.teacher_name}回复…",
                    4,
                    5,
                )
                after_state = await adapter.send_student_reply(public_obs.utterance_text)

                # Stage 5: Teacher 8000 accepted & replied — atomically persist both sides in ONE commit!
                await bridge_hub.set_stage(record.id, "committing", "收到老师回复，原子写入双盲对照记录…", 5, 5)
                teacher_est = adapter.extract_teacher_estimate(after_state)
                after_status = adapter.extract_bridge_status(after_state, rtt_ms=rtt_ms)
                te_score = float(teacher_est["score"]) if teacher_est.get("score") is not None else None

                turn_log = TurnLog(
                    session_id=record.id,
                    turn_index=turn_index,
                    round_index=teacher_event.round_index,
                    teacher_text=teacher_event.speech_text,
                    blackboard_json=teacher_event.blackboard.model_dump_json(),
                    student_reply=public_obs.utterance_text,
                    student_action_type=public_obs.action_type,
                    response_latency_ms=public_obs.response_latency_ms,
                    perception_json=perception.model_dump_json(),
                    decision_json=decision.model_dump_json(),
                    guardrail_json=guardrail.model_dump_json(),
                    ground_truth_json=next_gt.model_dump_json(),
                    reward_json=reward.model_dump_json(),
                    teacher_estimate_json=json.dumps(teacher_est, ensure_ascii=False),
                    teacher_followup_reply=str(teacher_est.get("teacher_followup_reply", "")),
                    ground_truth_score=next_gt.overall_score,
                    teacher_estimate_score=te_score,
                )
                db.add(turn_log)
                record.current_state_json = next_gt.model_dump_json()
                record.current_round_index = after_status.round_index
                if req.realism_override is not None:
                    record.realism_config_json = realism.model_dump_json()
                db.commit()
                db.refresh(record)

                # Advance watermark to the teacher's newly returned reply id so Auto-Follow waits for external triggers
                bridge_hub.set_last_answered_msg_id(record.id, after_status.latest_teacher_msg_id)
                await bridge_hub.publish("bridge_status", after_status.model_dump())
                await bridge_hub.publish(
                    "step_completed",
                    {
                        "session_id": record.id,
                        "turn_index": turn_index,
                        "student_reply": public_obs.utterance_text,
                        "teacher_msg_id": after_status.latest_teacher_msg_id,
                        "ground_truth_score": next_gt.overall_score,
                        "teacher_estimate_score": te_score,
                    },
                )

                live_round = self._status_to_live_round(after_status)
                return self.build_snapshot(
                    record,
                    pack,
                    teacher_connected=True,
                    live_round=live_round,
                    latest_teacher_est=teacher_est,
                    bridge_live=after_status,
                )
            except Exception as exc:
                db.rollback()
                await bridge_hub.publish("step_error", {"session_id": record.id, "error": str(exc)})
                raise
            finally:
                await bridge_hub.set_stage(None, "idle", "", 0, 5)

    async def terminate_session(
        self,
        db: Session,
        session_id: str,
        req: SessionTerminateRequest,
    ) -> SessionSnapshotResponse:
        """Explicitly terminate an active session from either the student side or the teacher side."""
        record = self.get_session_record(db, session_id)
        target_status = "ended_by_teacher" if req.terminated_by == "teacher" else "ended_by_student"

        if record.status == "active":
            record.status = target_status
            db.commit()
            db.refresh(record)

        bridge_hub.mark_session_terminated(record.id, record.status)

        if req.sync_end_teacher and record.mode == "zhizhi_bridge":
            adapter = ZhizhiDemoAdapter(self.settings.teacher_demo_url)
            try:
                state = await adapter.end_class()
                status = adapter.extract_bridge_status(state)
                await bridge_hub.publish("bridge_status", status.model_dump())
            except ZhizhiBridgeError:
                pass

        await bridge_hub.publish(
            "session_terminated",
            {
                "session_id": record.id,
                "status": record.status,
                "terminated_by": req.terminated_by,
                "reason": req.reason,
            },
        )
        return await self.get_snapshot(db, record.id)

    def build_report(self, db: Session, session_id: str) -> SessionReportResponse:
        record = self.get_session_record(db, session_id)
        pack = get_scenario_pack(db, record.scenario_id)
        initial_gt = build_initial_ground_truth(pack)
        current_gt = LatentGroundTruth.model_validate_json(record.current_state_json)

        turns = record.turns
        overload_count = 0
        sycophancy_resisted_count = 0
        bluff_count = 0
        guardrail_pass_count = 0
        mae_diffs: list[float] = []
        issues: list[TeacherDiagnosticIssue] = []
        trajectory: list[dict[str, Any]] = []

        for t in turns:
            perc = PerceptionResult.model_validate_json(t.perception_json)
            dec = CognitiveDecision.model_validate_json(t.decision_json)
            gr = GuardrailReport.model_validate_json(t.guardrail_json)
            te = json.loads(t.teacher_estimate_json) if t.teacher_estimate_json else {}

            if perc.overloaded:
                overload_count += 1
                issues.append(
                    TeacherDiagnosticIssue(
                        issue_type="COGNITIVE_OVERLOAD",
                        turn_index=t.turn_index,
                        severity="high",
                        evidence=f"第 {t.turn_index} 轮老师输入 {perc.original_char_count} 字（含 {perc.question_count} 处提问），触发学生工作记忆截断。",
                        actionable_fix="建议将老师单轮话术控制在 90~120 字以内，每轮仅抛出 1 个清晰问题。",
                    )
                )
            if dec.resisted_sycophancy:
                sycophancy_resisted_count += 1
                issues.append(
                    TeacherDiagnosticIssue(
                        issue_type="INEFFECTIVE_VAGUE_PROMPT",
                        turn_index=t.turn_index,
                        severity="medium",
                        evidence=f"第 {t.turn_index} 轮老师反馈证据强度仅 {dec.evidence_strength}，未给出具体锚点，学生坚持原有迷思 {dec.triggered_misconception_id}。",
                        actionable_fix="避免仅口头反问“确定吗/再想想”，改为给出该知识点对应的具体辨析锚点、实例或对照实验，拆小引导步幅。",
                    )
                )
            if dec.bluff_triggered:
                bluff_count += 1
                issues.append(
                    TeacherDiagnosticIssue(
                        issue_type="PSEUDO_UNDERSTANDING_RISK",
                        turn_index=t.turn_index,
                        severity="high",
                        evidence=f"第 {t.turn_index} 轮老师使用低门槛确认问句，学生触发“假懂”口头敷衍，但真实认知分未涨。",
                        actionable_fix="不要轻信学生口头说“懂了”，应立刻追问一道小变式题或请学生复述理由进行实证核验。",
                    )
                )
            if gr.passed:
                guardrail_pass_count += 1
            if t.teacher_estimate_score is not None:
                mae_diffs.append(abs(t.teacher_estimate_score - t.ground_truth_score))

            trajectory.append(
                {
                    "turn_index": t.turn_index,
                    "action": dec.action,
                    "ground_truth_score": t.ground_truth_score,
                    "teacher_estimate_score": t.teacher_estimate_score,
                    "teacher_strategy": te.get("intervention_strategy"),
                }
            )

        dual_blind_mae = round(sum(mae_diffs) / len(mae_diffs), 2) if mae_diffs else None
        if dual_blind_mae is not None and dual_blind_mae >= 6.0:
            issues.append(
                TeacherDiagnosticIssue(
                    issue_type="WORLD_MODEL_ESTIMATION_DRIFT",
                    turn_index=len(turns),
                    severity="medium",
                    evidence=f"双盲对照显示老师端估计分与学生真实隐状态平均绝对误差 MAE = {dual_blind_mae} 分。",
                    actionable_fix="建议升级老师端纯关键词打分逻辑，结合语境语义与变式迁移作答证据校准估计模型。",
                )
            )

        pass_rate = round((guardrail_pass_count / len(turns)) * 100.0, 1) if turns else 100.0
        misconception_summary = [
            {
                "id": m.id,
                "dimension": m.dimension,
                "title": m.title,
                "final_belief": m.belief_strength,
                "resolved": m.verified_resolved,
            }
            for m in current_gt.active_misconceptions
        ]

        return SessionReportResponse(
            session_id=record.id,
            total_turns=len(turns),
            initial_score=initial_gt.overall_score,
            final_score=current_gt.overall_score,
            net_cognitive_gain=round(current_gt.overall_score - initial_gt.overall_score, 1),
            overload_count=overload_count,
            sycophancy_resisted_count=sycophancy_resisted_count,
            bluff_count=bluff_count,
            guardrail_pass_rate=pass_rate,
            dual_blind_mae=dual_blind_mae,
            misconception_summary=misconception_summary,
            diagnosed_teacher_issues=issues,
            trajectory=trajectory,
        )

    def build_snapshot(
        self,
        record: SessionRecord,
        pack: dict[str, Any],
        *,
        teacher_connected: bool,
        live_round: dict[str, Any] | None = None,
        latest_teacher_est: dict[str, Any] | None = None,
        bridge_live: BridgeLiveStatus | None = None,
    ) -> SessionSnapshotResponse:
        current_gt = LatentGroundTruth.model_validate_json(record.current_state_json)
        initial_gt = build_initial_ground_truth(pack)
        realism = RealismFlags.model_validate_json(record.realism_config_json)
        rounds = pack.get("mock_teacher_rounds", [])
        r_idx = max(0, min(record.current_round_index, max(0, len(rounds) - 1)))
        cur_round = dict(live_round or (rounds[r_idx] if rounds else {}))
        cur_round.setdefault("board_mode", pack.get("board_mode", "text_notes"))

        turn_dtos: list[TurnRecordDTO] = []
        last_te: dict[str, Any] | None = latest_teacher_est
        for t in record.turns:
            gt_obj = LatentGroundTruth.model_validate_json(t.ground_truth_json)
            te_obj = json.loads(t.teacher_estimate_json) if t.teacher_estimate_json else {}
            if te_obj:
                last_te = te_obj
            turn_dtos.append(
                TurnRecordDTO(
                    turn_index=t.turn_index,
                    round_index=t.round_index,
                    teacher_text=t.teacher_text,
                    blackboard=BlackboardState.model_validate_json(t.blackboard_json),
                    student_reply=t.student_reply,
                    student_action_type=t.student_action_type,
                    response_latency_ms=t.response_latency_ms,
                    perception=PerceptionResult.model_validate_json(t.perception_json),
                    decision=CognitiveDecision.model_validate_json(t.decision_json),
                    guardrail=GuardrailReport.model_validate_json(t.guardrail_json),
                    ground_truth_score=t.ground_truth_score,
                    ground_truth_dimensions=dict(gt_obj.cognitive),
                    teacher_estimate_score=t.teacher_estimate_score,
                    teacher_estimate_dimensions=te_obj.get("dimensions"),
                    teacher_followup_reply=t.teacher_followup_reply,
                    reward=RewardSignals.model_validate_json(t.reward_json),
                )
            )

        last_answered_id = max(
            bridge_hub.get_last_answered_msg_id(record.id),
            self._get_persisted_last_teacher_msg_id(record),
        )
        stored_vf = visual_frame_store.get_session_frame(record.id, record.mode)

        return SessionSnapshotResponse(
            session_id=record.id,
            mode=record.mode,
            status=record.status,
            initial_score=initial_gt.overall_score,
            scenario={
                "scenario_id": pack["scenario_id"],
                "board_mode": pack.get("board_mode", "text_notes"),
                "course_title": pack["course_title"],
                "curriculum_scope": pack["curriculum_scope"],
                "stress_presets": pack.get("stress_presets", []),
            },
            student_profile={
                "student_id": pack["student_profile"]["student_id"],
                "display_name": pack["student_profile"]["display_name"],
                "archetype_label": pack["student_profile"]["archetype_label"],
                "personality_summary": pack["student_profile"]["personality_summary"],
                "cognitive_load_char_limit": pack["student_profile"]["cognitive_load_char_limit"],
            },
            knowledge_boundary=pack["knowledge_boundary"],
            realism=realism,
            current_round_index=int(cur_round.get("round_index", r_idx)),
            current_round=cur_round,
            ground_truth=current_gt,
            latest_teacher_estimate=last_te,
            turns=turn_dtos,
            teacher_demo_connected=teacher_connected,
            bridge_live=bridge_live,
            last_answered_teacher_msg_id=last_answered_id,
            visual_frame=stored_vf.dto if stored_vf else None,
        )
