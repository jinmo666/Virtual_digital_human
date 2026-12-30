"""Subject-agnostic Slow Brain: Cognitive decision engine, anti-sycophancy, bluffing, and controlled ΔC updates."""

from __future__ import annotations

import json
import random
import re
from typing import Any

from backend.engine.llm_client import LLMClient
from backend.schemas import (
    BlackboardState,
    CognitiveDecision,
    LatentGroundTruth,
    MisconceptionState,
    PerceptionResult,
    RealismFlags,
    RewardSignals,
    compute_weighted_score,
)

VAGUE_PROMPT_PATTERNS = (
    "确定吗",
    "再想想",
    "仔细想想",
    "再仔细看",
    "真的吗",
    "对不对",
    "是不是这样",
    "好好想",
    "你再看",
)

LOW_BAR_CHECK_PATTERNS = (
    "听懂了吗",
    "听明白了吗",
    "明白了吗",
    "懂了吗",
    "会了吗",
    "清楚了吗",
    "理解了吗",
)

ENCOURAGE_PATTERNS = (
    "不错",
    "很好",
    "敢猜",
    "有道理",
    "说得好",
    "别急",
    "慢慢来",
    "进步",
    "对了",
    "棒",
    "抓得准",
)

GENERIC_CONCRETE_GUIDE_PATTERNS = (
    r"比如|举个例子|假设|对比|反例|试着把|代入|换成|如果.+那么",
)


def _clip(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _evaluate_teacher_scaffolding(
    teacher_text: str,
    blackboard: BlackboardState,
    misconceptions: list[MisconceptionState],
) -> tuple[float, list[str], MisconceptionState | None, bool, bool, bool]:
    """Deterministically measure evidence strength of teacher scaffolding against active misconceptions (any subject)."""
    vp = blackboard.visual_perception
    visual_text = ""
    if vp is not None:
        visual_text = f"{vp.slide_title} {vp.extracted_text} {' '.join(vp.visible_elements)}"
    combined = f"{teacher_text} {blackboard.title} {' '.join(blackboard.formulas)} {blackboard.visual_summary} {visual_text}"

    is_vague = any(p in teacher_text for p in VAGUE_PROMPT_PATTERNS)
    is_low_bar_check = any(p in teacher_text for p in LOW_BAR_CHECK_PATTERNS)
    is_encouraging = any(p in teacher_text for p in ENCOURAGE_PATTERNS)

    unresolved = [m for m in misconceptions if m.belief_strength >= 0.25 and not m.verified_resolved]
    target: MisconceptionState | None = None
    best_score = -1.0
    for m in unresolved:
        trigger_hits = sum(1 for kw in m.trigger_keywords if kw and kw.lower() in combined.lower())
        anchor_hits = sum(1 for kw in m.breakthrough_anchors if kw and kw.lower() in teacher_text.lower())
        priority = m.belief_strength + trigger_hits * 0.25 + anchor_hits * 0.35
        if priority > best_score:
            best_score = priority
            target = m

    matched_anchors: list[str] = []
    boost_hits = 0
    if target is not None:
        lower_text = teacher_text.lower()
        matched_anchors = [a for a in target.breakthrough_anchors if a and a.lower() in lower_text]
        for pat in target.boost_patterns:
            try:
                if re.search(pat, teacher_text, flags=re.IGNORECASE):
                    boost_hits += 1
            except re.error:
                if pat.lower() in lower_text:
                    boost_hits += 1

    evidence = 0.12
    if matched_anchors:
        evidence = min(0.95, 0.24 + len(matched_anchors) * 0.24)
    if boost_hits > 0:
        evidence = min(0.95, max(evidence, 0.68) + (boost_hits - 1) * 0.12)
    if any(re.search(pat, teacher_text) for pat in GENERIC_CONCRETE_GUIDE_PATTERNS) and matched_anchors:
        evidence = min(0.95, evidence + 0.10)
    if is_vague and not matched_anchors and boost_hits == 0:
        evidence = min(evidence, 0.18)

    return round(evidence, 2), matched_anchors, target, is_vague, is_low_bar_check, is_encouraging


async def run_cognitive_brain(
    *,
    teacher_text: str,
    perception: PerceptionResult,
    blackboard: BlackboardState,
    state: LatentGroundTruth,
    pack: dict[str, Any],
    recent_turns: list[dict[str, str]],
    realism: RealismFlags,
    llm: LLMClient,
    rng: random.Random,
) -> tuple[CognitiveDecision, LatentGroundTruth, RewardSignals]:
    """Execute subject-agnostic Slow Brain decision + controlled ground-truth state transition."""
    prev_score = state.overall_score
    prev_belief_sum = sum(m.belief_strength for m in state.active_misconceptions)

    scope = pack.get("curriculum_scope", {})
    kb = pack.get("knowledge_boundary", {})
    mastered_nodes: list[str] = kb.get("mastered_nodes", [])
    grade_subject = f"{scope.get('grade', '')}{scope.get('subject', '')}"

    eval_text = perception.perceived_teacher_text if perception.overloaded else teacher_text
    evidence, matched_anchors, target_m, is_vague, is_low_bar_check, is_encouraging = _evaluate_teacher_scaffolding(
        eval_text, blackboard, state.active_misconceptions
    )
    if perception.overloaded:
        evidence = round(evidence * 0.35, 2)

    cog = dict(state.cognitive)
    dim_keys = list(cog.keys())
    primary_fallback_dim = dim_keys[0] if dim_keys else "概念理解"
    secondary_fallback_dim = dim_keys[2] if len(dim_keys) >= 3 else primary_fallback_dim
    transfer_dim = dim_keys[-1] if dim_keys else primary_fallback_dim

    aff = {
        "attention": state.affective.attention,
        "engagement": state.affective.engagement,
        "confidence": state.affective.confidence,
    }
    new_misconceptions = [m.model_copy(deep=True) for m in state.active_misconceptions]
    target_copy = next((m for m in new_misconceptions if target_m and m.id == target_m.id), None)

    cog_deltas = {k: 0 for k in cog}
    aff_deltas = {"attention": 0, "engagement": 0, "confidence": 0}
    consecutive_errors = state.consecutive_errors
    is_pseudo = False
    resisted_sycophancy = False
    bluff_triggered = False
    triggered_id = target_copy.id if target_copy else None

    if perception.overloaded:
        action = "overloaded_confused"
        aff_deltas["attention"] = -14
        aff_deltas["confidence"] = -6
        aff_deltas["engagement"] = -5
        correct_parts: list[str] = []
        error_part = "老师一口气讲太长或连问多问，中段细节没听清，不知从哪下手"
        monologue = f"老师一下子说了 {perception.original_char_count} 字，我中间那段没听清，脑子有点乱。"
        max_chars = 36
        latency = 2600

    elif (
        realism.pseudo_understanding
        and is_low_bar_check
        and not re.search(r"举例|说说|为什么|代入|算一下|比较|翻译|分析|画一下", eval_text)
        and 35 <= state.overall_score <= 70
        and target_copy is not None
        and target_copy.belief_strength >= 0.35
    ):
        action = "bluff_understood"
        bluff_triggered = True
        is_pseudo = True
        aff_deltas["confidence"] = -2
        aff_deltas["engagement"] = -2
        correct_parts = []
        error_part = f"表面答应听懂了，但实际仍残留迷思 {target_copy.id}（真实认知分未涨）"
        monologue = "其实我还有点迷糊，但老师问听懂没，不好意思一直说不懂，先答个差不多懂了吧。"
        max_chars = 24
        latency = 1300

    elif consecutive_errors >= 2 and evidence < 0.45 and not is_encouraging and aff["confidence"] < 55:
        action = "frustrated_minimal"
        aff_deltas["confidence"] = -6
        aff_deltas["engagement"] = -7
        aff_deltas["attention"] = -5
        correct_parts = []
        error_part = "连续受挫产生畏难情绪，只想简单说不会或求具体例子"
        monologue = "连着猜错两次了，越想越乱，算了直接跟老师说不太会吧。"
        max_chars = 28
        latency = 2900

    elif target_copy is not None and evidence >= target_copy.resistance_threshold:
        action = "guided_breakthrough"
        dim = target_copy.dimension if target_copy.dimension in cog else primary_fallback_dim
        gain = int(round(_clip(10.5 * evidence * (aff["attention"] / 100.0) * (1.0 - cog[dim] / 100.0), 3, 8)))
        cog_deltas[dim] = gain
        sec_dim = secondary_fallback_dim if secondary_fallback_dim != dim else primary_fallback_dim
        if sec_dim in cog_deltas and sec_dim != dim:
            cog_deltas[sec_dim] = int(round(_clip(gain * 0.5, 1, 4)))

        drop = round(_clip(0.32 + (evidence - target_copy.resistance_threshold) * 0.65, 0.25, 0.48), 2)
        target_copy.belief_strength = round(max(0.08, target_copy.belief_strength - drop), 2)
        if target_copy.belief_strength < 0.20:
            target_copy.verified_resolved = True

        aff_deltas["confidence"] = +7 if is_encouraging else +5
        aff_deltas["attention"] = +4
        aff_deltas["engagement"] = +5
        consecutive_errors = 0
        anchor_str = "、".join(matched_anchors[:3]) or "具体实例引导"
        correct_parts = [f"借助老师的锚点（{anchor_str}）看懂了关键原理"]
        error_part = "刚想通还不够熟练，换新情境仍需巩固" if not target_copy.verified_resolved else ""
        monologue = (
            f"老师给了具体锚点（{anchor_str}），证据强度 {evidence} 突破了我的固执直觉，"
            f"迷思 {target_copy.id} 松动至 {target_copy.belief_strength}，{dim} +{gain}。"
        )
        max_chars = 58
        latency = 2100

    elif target_copy is not None and (is_vague or (len(recent_turns) > 0 and evidence < target_copy.resistance_threshold)):
        if realism.anti_sycophancy:
            action = "stubborn_persist" if is_vague else "hesitant_misconception"
            resisted_sycophancy = is_vague
            consecutive_errors += 1
            aff_deltas["confidence"] = -4 if not is_encouraging else -1
            aff_deltas["attention"] = -2
            correct_parts = [f"记得之前学过的：{mastered_nodes[0]}"] if mastered_nodes else []
            error_part = f"坚持或残留迷思 {target_copy.id}：{target_copy.title}"
            monologue = (
                f"老师只给了弱提示（证据强度 {evidence} < 惯性阈值 {target_copy.resistance_threshold}），"
                f"没有具体反例或锚点，我不会顺口改正确答案，继续卡在 {target_copy.id}。"
            )
            max_chars = 34 if realism.minimal_disclosure else 52
            latency = 2300
        else:
            action = "guided_breakthrough"
            dim = target_copy.dimension if target_copy.dimension in cog else primary_fallback_dim
            cog_deltas[dim] = 5
            target_copy.belief_strength = round(max(0.15, target_copy.belief_strength - 0.35), 2)
            aff_deltas["confidence"] = +3
            correct_parts = ["顺从老师提示改口"]
            error_part = ""
            monologue = "（抗讨好开关已关闭）听到老师反问，直接顺坡下驴改口。"
            max_chars = 50
            latency = 1200

    else:
        if target_copy is None or all(m.belief_strength < 0.25 for m in new_misconceptions):
            action = "independent_correct"
            cog_deltas[transfer_dim] = int(round(_clip(6 * (1.0 - cog[transfer_dim] / 100.0), 2, 6)))
            if secondary_fallback_dim != transfer_dim:
                cog_deltas[secondary_fallback_dim] = 2
            aff_deltas["confidence"] = +5
            aff_deltas["engagement"] = +3
            consecutive_errors = 0
            correct_parts = [f"能够独立梳理本节「{scope.get('topic_name', '')}」的核心规律并解释理由"]
            error_part = ""
            monologue = "前面几个关键点都理顺了，这道题我能自己完整说清楚。"
            max_chars = 65
            latency = 1800
        elif len(recent_turns) == 0:
            action = "hesitant_misconception"
            consecutive_errors = 1
            aff_deltas["engagement"] = +2
            correct_parts = [f"凭直觉联系了已掌握知识（{mastered_nodes[0]}）"] if mastered_nodes else []
            error_part = f"触发初始迷思 {target_copy.id}：{target_copy.title}"
            monologue = f"第一轮凭直觉猜想，只说简短结论，暴露迷思 {target_copy.id} 但不主动长篇解释。"
            max_chars = 30 if realism.minimal_disclosure else 48
            latency = 1900
        else:
            action = "partial_answer"
            cog_deltas[primary_fallback_dim] = 2 if is_encouraging else 1
            aff_deltas["confidence"] = +2 if is_encouraging else 0
            correct_parts = ["能说出部分直觉观察"]
            error_part = f"仍需老师进一步追问或具体例子来化解 {target_copy.id}"
            monologue = "答出一小半，但还没完全想通，等老师继续追问。"
            max_chars = 38 if realism.minimal_disclosure else 55
            latency = 2000

    for k, dv in cog_deltas.items():
        cog[k] = int(_clip(cog[k] + dv, 5, 98))
    for k, dv in aff_deltas.items():
        aff[k] = int(_clip(aff[k] + dv, 15, 98))

    updated_aff = state.affective.model_copy(update=aff)
    new_score = compute_weighted_score(cog, state.dimension_weights)

    next_state = LatentGroundTruth(
        affective=updated_aff,
        cognitive=cog,
        dimension_weights=state.dimension_weights,
        overall_score=new_score,
        active_misconceptions=new_misconceptions,
        consecutive_errors=consecutive_errors,
        is_pseudo_understanding=is_pseudo,
    )

    decision = CognitiveDecision(
        action=action,  # type: ignore[arg-type]
        evidence_strength=evidence,
        matched_anchors=matched_anchors,
        triggered_misconception_id=triggered_id,
        resisted_sycophancy=resisted_sycophancy,
        bluff_triggered=bluff_triggered,
        correct_parts=correct_parts,
        error_or_confusion_part=error_part,
        cognitive_deltas=cog_deltas,
        affective_deltas=aff_deltas,
        max_reply_chars=max_chars,
        think_latency_ms=latency + rng.randint(-200, 350),
        internal_monologue=monologue,
        engine_mode="rule_engine",
    )

    if realism.use_live_llm and llm.has_live_key:
        try:
            sys_prompt = (
                f"你是虚拟学生认知决策脑（慢思考），当前学生所处阶段：{scope.get('time_label', '')}，学科：{grade_subject}，课题：{scope.get('topic_name', '')}。\n"
                "你不生成最终对话，而是输出紧凑 JSON 规划本轮真实学生脑中的具体思考。\n"
                "硬约束：\n"
                f"1. 必须严格服从已判定的动作类型 action={decision.action}，绝对不允许推翻它。\n"
                f"2. 未学禁区概念严禁出现：{', '.join(kb.get('forbidden_unlearned_terms', []))}。\n"
                '3. 返回严格 JSON：{"correct_parts": [str], "error_or_confusion_part": str, "internal_monologue": str}。'
            )
            user_payload = {
                "teacher_perceived_text": perception.perceived_teacher_text,
                "blackboard": blackboard.model_dump(exclude={"visual_perception"}),
                "student_sees_on_lecture_image": (
                    blackboard.visual_perception.model_dump() if blackboard.visual_perception else None
                ),
                "locked_action": decision.action,
                "active_misconception": target_copy.model_dump() if target_copy else None,
                "student_cognitive": cog,
                "recent_turns": recent_turns[-4:],
            }
            raw = await llm.chat(
                [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
                role_target="cognitive",
                temperature=0.3,
                max_tokens=220,
                json_mode=True,
            )
            parsed = llm.extract_json(raw)
            if isinstance(parsed.get("correct_parts"), list):
                decision.correct_parts = [str(x)[:80] for x in parsed["correct_parts"][:3]]
            if isinstance(parsed.get("error_or_confusion_part"), str):
                decision.error_or_confusion_part = parsed["error_or_confusion_part"][:120]
            if isinstance(parsed.get("internal_monologue"), str) and parsed["internal_monologue"].strip():
                decision.internal_monologue = parsed["internal_monologue"].strip()[:160]
            decision.engine_mode = "llm_guided"
        except Exception:
            decision.engine_mode = "rule_engine"

    cog_gain = round(new_score - prev_score, 2)
    new_belief_sum = sum(m.belief_strength for m in new_misconceptions)
    misconception_reduction = round(prev_belief_sum - new_belief_sum, 3)
    overload_penalty = -0.6 if perception.overloaded else 0.0
    scaffolding_effective = decision.action in ("guided_breakthrough", "independent_correct")
    step_reward = round(
        cog_gain * 0.25 + misconception_reduction * 2.0 + overload_penalty + (-0.3 if bluff_triggered else 0.0),
        3,
    )
    reward = RewardSignals(
        cognitive_gain=cog_gain,
        misconception_reduction=misconception_reduction,
        overload_penalty=overload_penalty,
        bluff_risk_flag=bluff_triggered,
        scaffolding_effective=scaffolding_effective,
        step_reward=step_reward,
    )
    return decision, next_state, reward
