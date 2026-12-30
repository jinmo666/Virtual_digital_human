"""Attention-gated lossy perception & cognitive overload filter."""

from __future__ import annotations

import re

from backend.schemas import PerceptionResult, RealismFlags


def apply_perception_filter(
    teacher_text: str,
    *,
    attention: int,
    char_limit: int,
    realism: RealismFlags,
) -> PerceptionResult:
    """Simulate real middle-school working-memory limits when teacher turns are too long or multi-question."""
    text = teacher_text.strip()
    char_count = len(text)
    question_count = len(re.findall(r"[？?]", text))
    # Compute cognitive load score (0-100)
    length_ratio = char_count / max(60, char_limit)
    load = int(min(100, round(length_ratio * 58 + max(0, question_count - 1) * 18 + max(0, 80 - attention) * 0.45)))

    if not realism.cognitive_overload:
        return PerceptionResult(
            original_char_count=char_count,
            question_count=question_count,
            cognitive_load_score=load,
            overloaded=False,
            perceived_teacher_text=text,
            dropped_middle_segment=False,
            note="认知过载开关已关闭，完整接收老师话术。",
        )

    overloaded = (char_count > char_limit and load >= 72) or (question_count >= 3 and char_count > 95) or (
        attention < 50 and char_count > 100
    )

    if not overloaded:
        return PerceptionResult(
            original_char_count=char_count,
            question_count=question_count,
            cognitive_load_score=load,
            overloaded=False,
            perceived_teacher_text=text,
            dropped_middle_segment=False,
            note=f"认知负荷 {load}/100，处于可承受范围，完整听清。",
        )

    # Lossy compression: middle-schooler retains opening fragment + ending fragment, drops dense middle!
    head = text[:38].rstrip("，。；、 ")
    tail = text[-48:].lstrip("，。；、 ")
    perceived = f"{head}……（中间讲太快没跟上）……{tail}"
    note = (
        f"触发认知过载（单轮 {char_count} 字，含 {question_count} 处提问，负荷 {load}/100 > 上限）："
        "中段讲解发生工作记忆丢失，仅记住开头与末尾片段。"
    )
    return PerceptionResult(
        original_char_count=char_count,
        question_count=question_count,
        cognitive_load_score=load,
        overloaded=True,
        perceived_teacher_text=perceived,
        dropped_middle_segment=True,
        note=note,
    )
