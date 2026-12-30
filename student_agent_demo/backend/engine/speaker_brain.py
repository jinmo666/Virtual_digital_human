"""Fast Brain (Colloquial Persona Speaker) + Deterministic Post-Generation Guardrail."""

from __future__ import annotations

import json
import random
import re
from typing import Any

from backend.engine.llm_client import LLMClient
from backend.schemas import (
    BlackboardState,
    CognitiveDecision,
    GuardrailReport,
    LatentGroundTruth,
    PerceptionResult,
    RealismFlags,
)


def _check_guardrail(
    utterance: str,
    *,
    forbidden_terms: list[str],
    ai_markers: list[str],
    max_chars: int,
) -> GuardrailReport:
    term_hits = [t for t in forbidden_terms if t and t in utterance]
    marker_hits = [m for m in ai_markers if m and m in utterance]
    # Also flag numbered lists or markdown bullets
    if re.search(r"(^|\n)\s*([-*•]|\d+[.、])", utterance):
        if "分点列表" not in marker_hits:
            marker_hits.append("分点列表")
    length_exceeded = len(utterance) > max_chars + 18
    passed = not term_hits and not marker_hits and not length_exceeded
    return GuardrailReport(
        passed=passed,
        forbidden_term_hits=term_hits,
        ai_marker_hits=marker_hits,
        length_exceeded=length_exceeded,
        rewrite_triggered=False,
        final_char_count=len(utterance),
    )


def _pick_offline_utterance(
    decision: CognitiveDecision,
    profile: dict[str, Any],
    rng: random.Random,
) -> str:
    bank: dict[str, list[str]] = profile.get("few_shot_utterances", {})
    candidates = bank.get(decision.action) or bank.get("partial_answer") or ["嗯……我有点不太确定。"]
    return rng.choice(candidates)


async def run_speaker_brain(
    *,
    teacher_perceived_text: str,
    blackboard: BlackboardState,
    decision: CognitiveDecision,
    state: LatentGroundTruth,
    pack: dict[str, Any],
    recent_turns: list[dict[str, str]],
    realism: RealismFlags,
    llm: LLMClient,
    rng: random.Random,
) -> tuple[str, GuardrailReport]:
    """Generate short colloquial student speech obeying the Slow Brain decision and Guardrail (any grade/subject)."""
    profile: dict[str, Any] = pack["student_profile"]
    knowledge_boundary: dict[str, Any] = pack["knowledge_boundary"]
    scope: dict[str, Any] = pack.get("curriculum_scope", {})
    grade_label = f"{scope.get('education_stage', '')}{scope.get('grade', '八年级')}"
    subject_label = scope.get("subject", "数学")
    forbidden_terms: list[str] = knowledge_boundary.get("forbidden_unlearned_terms", [])
    speech_style: dict[str, Any] = profile.get("speech_style", {})
    ai_markers: list[str] = speech_style.get("forbidden_ai_markers", [])
    few_shots: list[str] = profile.get("few_shot_utterances", {}).get(decision.action, [])

    if not (realism.use_live_llm and llm.has_live_key):
        utterance = _pick_offline_utterance(decision, profile, rng)
        report = _check_guardrail(
            utterance,
            forbidden_terms=forbidden_terms,
            ai_markers=ai_markers,
            max_chars=decision.max_reply_chars,
        )
        return utterance, report

    base_sys = (
        f"你正在扮演真实的中国{grade_label}学生「{profile.get('display_name', '林同学')}」，当前在学{subject_label}《{scope.get('topic_name', '')}》（时段：{scope.get('time_label', '')}）。\n"
        "【核心铁律】\n"
        f"1. 严格服从认知决策脑的指令：action={decision.action}；不要越权直接答对决策脑要求保留困惑的内容。\n"
        f"2. 口语自然且简短：严格控制在 {decision.max_reply_chars} 个汉字以内（1~2句），像该年龄段学生随口回答，绝不分点、绝不说“首先/其次/综上/感谢老师提问”。\n"
        f"3. 若 action=hesitant_misconception 或 stubborn_persist，切忌主动长篇解释错误逻辑，只给简短模糊的猜想或困惑。\n"
        f"4. 若 action=bluff_understood，只需简短说“嗯，差不多懂了”之类的话，不要展开复述知识点。\n"
        f"5. 绝对禁用超纲词：{', '.join(forbidden_terms)}。\n"
        "6. 只输出学生嘴里说出来的纯口语文本，不要加引号、动作括号或前缀。"
    )
    user_ctx = {
        "teacher_said": teacher_perceived_text,
        "blackboard_formulas": blackboard.formulas,
        "student_sees_on_lecture_image": (
            {
                "slide_title": blackboard.visual_perception.slide_title,
                "visible_elements": blackboard.visual_perception.visible_elements,
                "student_visual_impression": blackboard.visual_perception.student_visual_impression,
            }
            if blackboard.visual_perception
            else None
        ),
        "decision_plan": {
            "action": decision.action,
            "correct_parts": decision.correct_parts,
            "error_or_confusion_part": decision.error_or_confusion_part,
            "internal_monologue": decision.internal_monologue,
            "confidence_level": state.affective.confidence,
        },
        "style_reference_examples": few_shots[:3],
        "recent_dialogue": recent_turns[-3:],
    }

    messages = [
        {"role": "system", "content": base_sys},
        {"role": "user", "content": json.dumps(user_ctx, ensure_ascii=False)},
    ]

    try:
        utterance = await llm.chat(messages, role_target="speaker", temperature=0.72, max_tokens=110)
        utterance = utterance.strip().strip("“”\"'")
    except Exception:
        utterance = _pick_offline_utterance(decision, profile, rng)

    report = _check_guardrail(
        utterance,
        forbidden_terms=forbidden_terms,
        ai_markers=ai_markers,
        max_chars=decision.max_reply_chars,
    )

    if not report.passed:
        # Attempt 1 fast targeted rewrite with violation reasons
        issues: list[str] = []
        if report.forbidden_term_hits:
            issues.append(f"包含了未学超纲词：{', '.join(report.forbidden_term_hits)}")
        if report.ai_marker_hits:
            issues.append(f"包含了AI书面套话：{', '.join(report.ai_marker_hits)}")
        if report.length_exceeded:
            issues.append(f"字数太长（当前 {len(utterance)} 字，需压缩到 {decision.max_reply_chars} 字以内）")

        rewrite_msgs = [
            {"role": "system", "content": base_sys},
            {"role": "user", "content": json.dumps(user_ctx, ensure_ascii=False)},
            {"role": "assistant", "content": utterance},
            {
                "role": "user",
                "content": f"刚才这句质检未通过（{'；'.join(issues)}）。请直接重写为一句更短更自然的{grade_label}学生口语回答：",
            },
        ]
        try:
            rewritten = await llm.chat(rewrite_msgs, role_target="speaker", temperature=0.55, max_tokens=90)
            rewritten = rewritten.strip().strip("“”\"'")
            recheck = _check_guardrail(
                rewritten,
                forbidden_terms=forbidden_terms,
                ai_markers=ai_markers,
                max_chars=decision.max_reply_chars,
            )
            recheck.rewrite_triggered = True
            if recheck.passed:
                return rewritten, recheck
            # Final hard fallback to guaranteed-safe few-shot utterance
            safe = _pick_offline_utterance(decision, profile, rng)
            safe_report = _check_guardrail(
                safe,
                forbidden_terms=forbidden_terms,
                ai_markers=ai_markers,
                max_chars=decision.max_reply_chars,
            )
            safe_report.rewrite_triggered = True
            return safe, safe_report
        except Exception:
            safe = _pick_offline_utterance(decision, profile, rng)
            safe_report = _check_guardrail(
                safe,
                forbidden_terms=forbidden_terms,
                ai_markers=ai_markers,
                max_chars=decision.max_reply_chars,
            )
            safe_report.rewrite_triggered = True
            return safe, safe_report

    return utterance, report
