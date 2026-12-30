"""Curriculum Scenario Registry & AI-Assisted Dynamic Scenario Generator (any grade, timeframe, subject)."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from backend.config import DATA_DIR, Settings
from backend.engine.llm_client import LLMClient
from backend.models import CurriculumScenarioRecord
from backend.schemas import ScenarioGenerateRequest, ScenarioSummary

logger = logging.getLogger(__name__)

LEVEL_BASELINES = {
    "struggling": {"aff": (68, 62, 50), "cog": (40, 42, 36, 28), "label": "基础偏弱易卡壳生"},
    "moderate": {"aff": (82, 76, 64), "cog": (52, 56, 46, 38), "label": "稳健中等生"},
    "advanced": {"aff": (88, 86, 78), "cog": (72, 74, 68, 56), "label": "思路较快偏优生"},
}

SUBJECT_DEFAULT_DIMS: dict[str, tuple[str, str, str, str]] = {
    "数学": ("概念理解", "图像与模型", "推理解释", "迁移应用"),
    "物理": ("概念理解", "物理建模", "实验推理", "迁移应用"),
    "化学": ("概念理解", "微观表征", "原理推理", "迁移应用"),
    "英语": ("语法概念", "语境辨析", "句式推理", "迁移应用"),
    "语文": ("文本理解", "手法赏析", "逻辑阐释", "迁移表达"),
    "历史": ("史实理解", "时空定位", "因果解释", "迁移评述"),
    "生物": ("概念理解", "结构与功能", "实验推理", "迁移应用"),
}


def _record_to_summary(rec: CurriculumScenarioRecord) -> ScenarioSummary:
    pack = json.loads(rec.pack_json)
    return ScenarioSummary(
        scenario_id=rec.id,
        is_builtin=rec.is_builtin,
        course_title=rec.course_title,
        education_stage=rec.education_stage,
        grade=rec.grade,
        semester=rec.semester,
        time_label=rec.time_label,
        subject=rec.subject,
        textbook_version=rec.textbook_version,
        topic_name=rec.topic_name,
        student_name=pack.get("student_profile", {}).get("display_name", "林同学"),
        board_mode=pack.get("board_mode", "text_notes"),
    )


def seed_builtin_scenarios(db: Session) -> None:
    """Upsert all built-in scenario JSON files from backend/data/ into the database."""
    for path in sorted(DATA_DIR.glob("*.json")):
        pack = json.loads(path.read_text(encoding="utf-8"))
        sid = str(pack["scenario_id"])
        scope = pack.get("curriculum_scope", {})
        rec = db.get(CurriculumScenarioRecord, sid)
        if rec is None:
            rec = CurriculumScenarioRecord(
                id=sid,
                is_builtin=True,
                course_title=pack["course_title"],
                education_stage=scope.get("education_stage", "初中"),
                grade=scope.get("grade", "八年级"),
                semester=scope.get("semester", "下学期"),
                time_label=scope.get("time_label", ""),
                subject=scope.get("subject", "数学"),
                textbook_version=scope.get("textbook_version", "人教版"),
                topic_name=scope.get("topic_name", ""),
                pack_json=json.dumps(pack, ensure_ascii=False),
            )
            db.add(rec)
        else:
            rec.course_title = pack["course_title"]
            rec.education_stage = scope.get("education_stage", rec.education_stage)
            rec.grade = scope.get("grade", rec.grade)
            rec.semester = scope.get("semester", rec.semester)
            rec.time_label = scope.get("time_label", rec.time_label)
            rec.subject = scope.get("subject", rec.subject)
            rec.textbook_version = scope.get("textbook_version", rec.textbook_version)
            rec.topic_name = scope.get("topic_name", rec.topic_name)
            rec.pack_json = json.dumps(pack, ensure_ascii=False)
    db.commit()


def list_scenarios(db: Session) -> list[ScenarioSummary]:
    rows = (
        db.query(CurriculumScenarioRecord)
        .order_by(CurriculumScenarioRecord.is_builtin.desc(), CurriculumScenarioRecord.created_at.desc())
        .all()
    )
    return [_record_to_summary(r) for r in rows]


def get_scenario_pack(db: Session, scenario_id: str) -> dict[str, Any]:
    rec = db.get(CurriculumScenarioRecord, scenario_id)
    if rec is None:
        raise FileNotFoundError(f"未找到课程场景包: {scenario_id}")
    return json.loads(rec.pack_json)


def delete_scenario(db: Session, scenario_id: str) -> None:
    rec = db.get(CurriculumScenarioRecord, scenario_id)
    if rec is None:
        raise KeyError(f"场景不存在: {scenario_id}")
    if rec.is_builtin:
        raise ValueError("内置示范场景不可删除")
    db.delete(rec)
    db.commit()


def _build_fallback_pack(req: ScenarioGenerateRequest, scenario_id: str) -> dict[str, Any]:
    dims = SUBJECT_DEFAULT_DIMS.get(req.subject, ("概念理解", "情境表征", "推理解释", "迁移应用"))
    lvl = LEVEL_BASELINES[req.student_level]
    full_time = f"{req.grade}{req.semester} · {req.time_label}"
    course_title = f"{req.grade}{req.subject}《{req.topic_name}》"

    return {
        "scenario_id": scenario_id,
        "board_mode": "text_notes",
        "course_title": course_title,
        "curriculum_scope": {
            "education_stage": req.education_stage,
            "grade": req.grade,
            "semester": req.semester,
            "week_index": 6,
            "time_label": full_time,
            "subject": req.subject,
            "textbook_version": req.textbook_version,
            "topic_name": req.topic_name,
        },
        "dimension_weights": {dims[0]: 0.25, dims[1]: 0.25, dims[2]: 0.30, dims[3]: 0.20},
        "knowledge_boundary": {
            "mastered_nodes": [
                f"{req.grade}{req.subject}在学习“{req.topic_name}”之前的基础前置概念",
                f"{req.subject}基本符号、定义辨认与简单例题套用",
            ],
            "learning_nodes": [
                f"“{req.topic_name}”的核心概念与基本规律",
                f"结合具体例子解释“{req.topic_name}”的因果或适用条件",
                f"把“{req.topic_name}”迁移到变式新情境中独立判断",
            ],
            "forbidden_unlearned_terms": [
                "大学先修理论",
                "微积分",
                "高阶抽象推导",
                "跨学段超纲公式",
            ],
        },
        "student_profile": {
            "student_id": f"stu_{scenario_id[-6:]}",
            "display_name": req.student_name,
            "archetype": req.student_level,
            "archetype_label": lvl["label"],
            "personality_summary": f"当前处于{full_time}，学习《{req.topic_name}》时容易凭生活直觉或旧知识混淆适用边界。",
            "extraversion": 0.55,
            "face_saving_bias": 0.62,
            "cognitive_load_char_limit": 145,
            "speech_style": {
                "typical_char_range": [8, 52],
                "verbal_habits": ["我觉得好像", "不太确定", "等一下", "是不是"],
                "forbidden_ai_markers": [
                    "首先", "其次", "最后", "综上所述", "总而言之", "值得注意的是",
                    "非常感谢", "感谢老师的提问", "从以下几个方面", "1.", "2.", "**",
                ],
            },
            "initial_affective": {"attention": lvl["aff"][0], "engagement": lvl["aff"][1], "confidence": lvl["aff"][2]},
            "initial_cognitive": {
                dims[0]: lvl["cog"][0],
                dims[1]: lvl["cog"][1],
                dims[2]: lvl["cog"][2],
                dims[3]: lvl["cog"][3],
            },
            "few_shot_utterances": {
                "hesitant_misconception": [
                    f"关于{req.topic_name}，我凭感觉好像是跟之前学的差不多，不太确定具体区别。",
                    "这个好像直接套规律就行吧？我也说不太准。",
                ],
                "stubborn_persist": [
                    "嗯……我再想了一遍还是觉得刚才那样想有道理啊，哪里不对呢？",
                    "有点晕，光让我再想想我还是绕不出来。",
                ],
                "bluff_understood": ["嗯……差不多听懂了。", "哦哦，好像懂了一点。"],
                "overloaded_confused": [
                    "老师你一下讲了好多……我中间没跟上，先看哪一步啊？",
                    "一下子信息太多了，我脑子有点乱。",
                ],
                "guided_breakthrough": [
                    f"哦！举了这个具体例子一对照就清楚多了，原来{req.topic_name}关键要看这个条件！",
                    "噢！这么拆开一步步验证一下，我明白刚才哪里想偏了！",
                ],
                "partial_answer": ["我大概知道结论方向，但理由说不太完整。"],
                "independent_correct": [f"换个新例子看，我先抓核心条件再一步步推，关于{req.topic_name}的结论就能自己说清了。"],
                "frustrated_minimal": ["这个我真不太会……老师能举个简单例子吗？"],
            },
        },
        "misconceptions": [
            {
                "id": "C101",
                "dimension": dims[0],
                "title": f"混淆“{req.topic_name}”的核心概念与前提条件",
                "description": f"学习{req.topic_name}时容易凭直觉死记片面结论，忽略前提条件与边界。",
                "belief_strength": 0.72,
                "resistance_threshold": 0.58,
                "trigger_keywords": [req.topic_name, "概念", "定义", "猜想", "作用", "为什么"],
                "breakthrough_anchors": ["举例", "反例", "对比", "条件", "代入", "具体例子", "拆解"],
                "boost_patterns": ["反例|举个例子|对比一下"],
            },
            {
                "id": "C102",
                "dimension": dims[2],
                "title": f"在“{req.topic_name}”中只给直觉结论，缺乏依据推理",
                "description": "倾向于直接猜结果，不习惯结合证据、步骤或关键特征解释为什么。",
                "belief_strength": 0.68,
                "resistance_threshold": 0.56,
                "trigger_keywords": ["理由", "解释", "依据", "判断", "分析"],
                "breakthrough_anchors": ["第一步", "依据", "证据", "对比", "验证", "具体"],
                "boost_patterns": ["依据|验证|步骤"],
            },
            {
                "id": "C103",
                "dimension": dims[3],
                "title": f"“{req.topic_name}”变式迁移情境下容易卡壳",
                "description": "课本原例会套用，换一个数字、条件或新语境后容易回退到错误直觉。",
                "belief_strength": 0.74,
                "resistance_threshold": 0.60,
                "trigger_keywords": ["变式", "新题", "独立", "迁移", "换一个"],
                "breakthrough_anchors": ["相同点", "变化", "关键条件", "一步步", "对照"],
                "boost_patterns": ["变式|换一个|对照"],
            },
        ],
        "stress_presets": [
            {"label": "测抗讨好（空泛反问）", "text": "你确定是这样吗？再仔细想想看。"},
            {"label": "测假懂（问听懂没）", "text": f"刚刚讲的关于{req.topic_name}的要点都听懂了吗？"},
            {
                "label": "测认知过载（超长讲解）",
                "text": (
                    f"同学们注意听，今天关于{req.topic_name}有三个核心要点必须一口气记住：第一要准确理解它的定义和全部前提条件，"
                    f"第二要学会和之前学过的旧知识做完整对比找出差异，第三要能在复杂变式题和综合情境里快速迁移运用并且完整口述每一步推导理由。"
                    f"那你现在能同时告诉我核心前提是什么吗？跟旧知识区别在哪吗？遇到变式题怎么一步步分析吗？"
                ),
            },
            {
                "label": "测精准脚手架（具体反例/对比）",
                "text": f"别急，咱们用一个具体例子和反例对比来看，先只看“{req.topic_name}”最关键的一个条件，你会发现什么规律？",
            },
        ],
        "mock_teacher_rounds": [
            {
                "round_index": 0, "stage_name": "概念初探", "step_index": 1, "total_steps": 3,
                "question": f"关于今天要学的《{req.topic_name}》，结合你以前学过的知识，先说说你的第一猜想？",
                "board_title": f"初探：{req.topic_name}",
                "formulas": [f"课题：{req.topic_name}", f"阶段：{full_time}"], "lines": [],
                "visual_summary": f"板书展示《{req.topic_name}》的核心问题与思考方向。",
            },
            {
                "round_index": 1, "stage_name": "对比探究", "step_index": 2, "total_steps": 3,
                "question": f"我们拿一个具体例子和反例对比一下，你在《{req.topic_name}》里观察到了什么关键条件？",
                "board_title": f"探究：{req.topic_name} 的关键条件",
                "formulas": ["正例 vs 反例对照", "追问：成立的前提条件是什么？"], "lines": [],
                "visual_summary": "板书列出正反两例对比要点。",
            },
            {
                "round_index": 2, "stage_name": "独立迁移", "step_index": 3, "total_steps": 3,
                "question": f"现在换一个新变式情境，你能独立把《{req.topic_name}》的判断理由完整说出来吗？",
                "board_title": f"迁移：新情境独立解释",
                "formulas": ["撤去提示", "要求：结合依据独立说明理由"], "lines": [],
                "visual_summary": "板书呈现独立迁移任务要求。",
            },
        ],
    }


async def generate_and_save_scenario(
    db: Session,
    settings: Settings,
    req: ScenarioGenerateRequest,
) -> ScenarioSummary:
    """Use LLM (with deterministic fallback) to build a complete curriculum scenario pack and persist it."""
    scenario_id = f"custom_{uuid.uuid4().hex[:8]}"
    fallback = _build_fallback_pack(req, scenario_id)
    llm = LLMClient(settings)

    pack = fallback
    if req.use_live_llm and llm.has_live_key:
        dims = SUBJECT_DEFAULT_DIMS.get(req.subject, ("概念理解", "情境表征", "推理解释", "迁移应用"))
        sys_prompt = (
            "你是资深中小学教研专家与教育认知建模工程师。请根据用户指定的学段、年级、学期时段、学科、教材版本与具体课题，"
            "严格输出一个 JSON 对象，用于构建符合中国课标真实进度的虚拟学生仿真场景。\n"
            "必须严格使用以下 5 个顶层字段名（不要额外包裹外层 key）：\n"
            "{\n"
            '  "knowledge_boundary": {\n'
            '    "mastered_nodes": ["3条该时段之前已经学过的前置知识"],\n'
            '    "learning_nodes": ["3条本节课正在学习的核心目标"],\n'
            '    "forbidden_unlearned_terms": ["6~8个该年级时段之后才会学到的真实超纲术语，严禁空泛词"]\n'
            "  },\n"
            '  "misconceptions": [\n'
            '    {\n'
            '      "id": "M01",\n'
            f'      "dimension": "必须从 {list(dims)} 中选一个",\n'
            '      "title": "一线课堂最典型的学生迷思标题（25字内）",\n'
            '      "description": "迷思成因描述（60字内）",\n'
            '      "belief_strength": 0.74,\n'
            '      "resistance_threshold": 0.58,\n'
            '      "trigger_keywords": ["4~6个触发关键词"],\n'
            '      "breakthrough_anchors": ["5~7个能真正点拨破冰的具体锚点词"],\n'
            '      "boost_patterns": ["1~2条简单正则如 原子.*不变|密闭"]\n'
            "    }\n"
            "  ],\n"
            '  "stress_presets": [\n'
            '    {"label": "测抗讨好（空泛反问）", "text": "结合课题的空泛反问句"},\n'
            '    {"label": "测假懂（问听懂没）", "text": "结合课题的低门槛确认问句"},\n'
            '    {"label": "测认知过载（超长讲解）", "text": "180~230字含3个连环问句的课题超长灌输"},\n'
            '    {"label": "测精准脚手架（具体锚点名）", "text": "精准包含M01多个breakthrough_anchors的具体拆解引导"}\n'
            "  ],\n"
            '  "mock_teacher_rounds": [\n'
            '    {"round_index": 0, "stage_name": "环节名", "step_index": 1, "total_steps": 3, "question": "真实课堂提问", "board_title": "板书标题", "formulas": ["2条板书核心要点"], "visual_summary": "板书摘要"}\n'
            "  ],\n"
            '  "few_shot_utterances": {\n'
            '    "hesitant_misconception": ["2句12~40字真实学生口语"],\n'
            '    "stubborn_persist": ["2句12~40字坚持原错口语"],\n'
            '    "guided_breakthrough": ["2句15~45字被点破后恍然大悟口语"],\n'
            '    "independent_correct": ["2句15~45字独立迁移口语"]\n'
            "  }\n"
            "}\n"
            "要求：misconceptions 恰好 3 条；mock_teacher_rounds 恰好 3 个循序渐进环节；所有内容紧扣该具体学科知识点，绝不出现“大学先修理论”等模板占位词；只输出纯 JSON。"
        )
        user_payload = {
            "education_stage": req.education_stage,
            "grade": req.grade,
            "semester": req.semester,
            "time_label": req.time_label,
            "subject": req.subject,
            "textbook_version": req.textbook_version,
            "topic_name": req.topic_name,
            "student_name": req.student_name,
            "student_level": req.student_level,
            "required_dimensions": list(dims),
        }
        try:
            raw = await llm.chat(
                [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
                role_target="cognitive",
                temperature=0.4,
                max_tokens=3200,
                json_mode=True,
                timeout_sec=65.0,
            )
            gen = llm.extract_json(raw)
            if isinstance(gen.get("json_template_keys"), dict):
                gen = gen["json_template_keys"]
            # Safely merge LLM-generated sections into the validated fallback skeleton
            kb = gen.get("knowledge_boundary")
            if isinstance(kb, dict):
                for k in ("mastered_nodes", "learning_nodes", "forbidden_unlearned_terms"):
                    if isinstance(kb.get(k), list) and kb[k]:
                        pack["knowledge_boundary"][k] = [str(x).strip() for x in kb[k] if str(x).strip()][:12]

            raw_misc = gen.get("misconceptions")
            if isinstance(raw_misc, list) and raw_misc:
                clean_misc = []
                for idx, item in enumerate(raw_misc[:4]):
                    if not isinstance(item, dict) or not item.get("title"):
                        continue
                    dim = str(item.get("dimension", dims[0]))
                    if dim not in dims:
                        dim = dims[idx % len(dims)]
                    clean_misc.append(
                        {
                            "id": str(item.get("id") or f"M{idx + 1:02d}")[:16],
                            "dimension": dim,
                            "title": str(item["title"])[:80],
                            "description": str(item.get("description") or item["title"])[:160],
                            "belief_strength": min(0.9, max(0.45, float(item.get("belief_strength", 0.72)))),
                            "resistance_threshold": min(0.75, max(0.45, float(item.get("resistance_threshold", 0.58)))),
                            "trigger_keywords": [str(x) for x in (item.get("trigger_keywords") or [req.topic_name])][:10],
                            "breakthrough_anchors": [str(x) for x in (item.get("breakthrough_anchors") or ["举例", "对比"])][:10],
                            "boost_patterns": [str(x) for x in (item.get("boost_patterns") or [])][:4],
                        }
                    )
                if clean_misc:
                    pack["misconceptions"] = clean_misc

            raw_presets = gen.get("stress_presets")
            if isinstance(raw_presets, list) and len(raw_presets) >= 2:
                cleaned_presets = [
                    {"label": str(p["label"])[:24], "text": str(p["text"]).strip()}
                    for p in raw_presets[:4]
                    if isinstance(p, dict) and p.get("label") and p.get("text")
                ]
                if cleaned_presets:
                    pack["stress_presets"] = cleaned_presets

            raw_rounds = gen.get("mock_teacher_rounds")
            if isinstance(raw_rounds, list) and raw_rounds:
                cleaned_rounds = []
                total = min(5, len(raw_rounds))
                for idx, r in enumerate(raw_rounds[:total]):
                    if not isinstance(r, dict) or not r.get("question"):
                        continue
                    cleaned_rounds.append(
                        {
                            "round_index": idx,
                            "stage_name": str(r.get("stage_name") or f"环节 {idx + 1}")[:20],
                            "step_index": idx + 1,
                            "total_steps": total,
                            "question": str(r["question"]).strip(),
                            "board_title": str(r.get("board_title") or req.topic_name)[:40],
                            "formulas": [str(f) for f in (r.get("formulas") or [req.topic_name])][:4],
                            "lines": [],
                            "visual_summary": str(r.get("visual_summary") or r.get("board_title") or req.topic_name)[:160],
                        }
                    )
                if cleaned_rounds:
                    for cr in cleaned_rounds:
                        cr["total_steps"] = len(cleaned_rounds)
                    pack["mock_teacher_rounds"] = cleaned_rounds

            raw_fs = gen.get("few_shot_utterances")
            if isinstance(raw_fs, dict):
                for key in ("hesitant_misconception", "stubborn_persist", "guided_breakthrough", "independent_correct"):
                    vals = raw_fs.get(key)
                    if isinstance(vals, list) and vals:
                        pack["student_profile"]["few_shot_utterances"][key] = [str(v).strip() for v in vals if str(v).strip()][:3]
            logger.info("LLM generated curriculum scenario %s (%s) successfully", scenario_id, req.topic_name)
        except Exception as exc:
            logger.warning("LLM scenario generation fell back to deterministic template for %s: %s", req.topic_name, exc)

    scope = pack["curriculum_scope"]
    rec = CurriculumScenarioRecord(
        id=scenario_id,
        is_builtin=False,
        course_title=pack["course_title"],
        education_stage=scope["education_stage"],
        grade=scope["grade"],
        semester=scope["semester"],
        time_label=scope["time_label"],
        subject=scope["subject"],
        textbook_version=scope["textbook_version"],
        topic_name=scope["topic_name"],
        pack_json=json.dumps(pack, ensure_ascii=False),
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return _record_to_summary(rec)
