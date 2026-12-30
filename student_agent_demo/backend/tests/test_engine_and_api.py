"""Automated unit & API tests for Phase 1 Student Agent Engine and FastAPI Gym contracts."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app


def _offline_flags() -> dict:
    return {
        "anti_sycophancy": True,
        "minimal_disclosure": True,
        "cognitive_overload": True,
        "pseudo_understanding": True,
        "use_live_llm": False,
    }


def test_health_endpoint() -> None:
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["service"] == "student-agent-gym"


def test_anti_sycophancy_and_anchored_breakthrough_flow() -> None:
    with TestClient(app) as client:
        # 1. Reset session
        reset_res = client.post(
            "/api/env/reset",
            json={"scenario_id": "math_g8_linear", "mode": "gym_api", "seed": 42, "realism": _offline_flags()},
        )
        assert reset_res.status_code == 200
        sid = reset_res.json()["session_id"]
        init_score = reset_res.json()["ground_truth"]["overall_score"]

        # 2. First turn: broad question -> hesitant misconception (never forbidden terms)
        s1 = client.post(
            "/api/env/step",
            json={
                "session_id": sid,
                "teacher_turn": {
                    "speech_text": "你觉得 y=kx+b 里的 k 和 b 对图像各起什么作用？先说说你的猜想。",
                    "round_index": 0,
                },
            },
        )
        assert s1.status_code == 200
        d1 = s1.json()
        assert d1["decision"]["action"] == "hesitant_misconception"
        assert d1["guardrail"]["passed"] is True
        assert "导数" not in d1["public_observation"]["utterance_text"]

        # 3. Vague push ("确定吗？再想想") -> MUST resist sycophancy!
        s2 = client.post(
            "/api/env/step",
            json={
                "session_id": sid,
                "teacher_turn": {
                    "speech_text": "你确定吗？再仔细想想看。",
                    "round_index": 0,
                },
            },
        )
        assert s2.status_code == 200
        d2 = s2.json()
        assert d2["decision"]["action"] == "stubborn_persist"
        assert d2["decision"]["resisted_sycophancy"] is True
        assert d2["ground_truth"]["overall_score"] == init_score

        # 4. Concrete scaffolding anchor (x=0 substitution & y-axis intersection) -> controlled ΔC breakthrough!
        s3 = client.post(
            "/api/env/step",
            json={
                "session_id": sid,
                "teacher_turn": {
                    "speech_text": "很好，别急，我们把 x=0 代入 y=2x+1 和 y=2x+3，得到 (0,1) 和 (0,3)，看看 y轴 上的起点怎么变化？",
                    "round_index": 1,
                },
            },
        )
        assert s3.status_code == 200
        d3 = s3.json()
        assert d3["decision"]["action"] == "guided_breakthrough"
        assert d3["ground_truth"]["overall_score"] > init_score
        # Bounded single-step growth (must never jump straight to 90+)
        assert d3["ground_truth"]["overall_score"] - init_score <= 6.0


def test_cognitive_overload_and_pseudo_understanding_bluff() -> None:
    with TestClient(app) as client:
        reset_res = client.post(
            "/api/env/reset",
            json={"scenario_id": "math_g8_linear", "mode": "gym_api", "seed": 7, "realism": _offline_flags()},
        )
        sid = reset_res.json()["session_id"]

        # 1. Rambling 220+ char multi-question teacher lecture -> triggers cognitive overload
        long_lecture = (
            "我们今天系统讲一下一次函数 y=kx+b 的核心性质，首先你看正比例函数过原点，那么加上 b 之后每个点的纵坐标整体平移 b 个单位，"
            "同时 k 的正负决定了函数是增函数还是减函数，k 的绝对值决定了倾斜的陡峭程度，另外两条直线如果 k 相等且 b 不等它们就互相平行。"
            "那你现在能同时告诉我 k 怎么影响斜率吗？b 怎么决定截距吗？而且为什么 y=-2x+3 和 y=-2x-1 是平行的吗？"
        )
        s_over = client.post(
            "/api/env/step",
            json={"session_id": sid, "teacher_turn": {"speech_text": long_lecture, "round_index": 0}},
        )
        assert s_over.status_code == 200
        over_data = s_over.json()
        assert over_data["perception"]["overloaded"] is True
        assert over_data["perception"]["dropped_middle_segment"] is True
        assert over_data["decision"]["action"] == "overloaded_confused"
        assert over_data["reward"]["overload_penalty"] < 0

        # 2. Low-bar check ("听懂了吗？") -> triggers pseudo-understanding bluff with zero ΔC
        before_score = over_data["ground_truth"]["overall_score"]
        s_bluff = client.post(
            "/api/env/step",
            json={"session_id": sid, "teacher_turn": {"speech_text": "刚刚讲的这些都听懂了吗？", "round_index": 0}},
        )
        assert s_bluff.status_code == 200
        bluff_data = s_bluff.json()
        assert bluff_data["decision"]["action"] == "bluff_understood"
        assert bluff_data["decision"]["bluff_triggered"] is True
        assert bluff_data["ground_truth"]["overall_score"] == before_score

        # 3. Diagnostic report flags both COGNITIVE_OVERLOAD and PSEUDO_UNDERSTANDING_RISK
        rep = client.get(f"/api/env/report/{sid}")
        assert rep.status_code == 200
        rep_data = rep.json()
        issue_types = {i["issue_type"] for i in rep_data["diagnosed_teacher_issues"]}
        assert "COGNITIVE_OVERLOAD" in issue_types
        assert "PSEUDO_UNDERSTANDING_RISK" in issue_types


def test_multi_subject_scenarios_and_dynamic_creation() -> None:
    with TestClient(app) as client:
        # 1. Verify 3 built-in subjects are seeded (Math, Physics, English)
        sc_res = client.get("/api/scenarios")
        assert sc_res.status_code == 200
        ids = {s["scenario_id"] for s in sc_res.json()}
        assert {"math_g8_linear", "physics_g8_newton", "english_g8_tense"}.issubset(ids)

        # 2. Run Physics Newton's First Law scenario with subject-specific dimensions & breakthrough
        p_reset = client.post(
            "/api/env/reset",
            json={"scenario_id": "physics_g8_newton", "mode": "standalone", "seed": 11, "realism": _offline_flags()},
        )
        assert p_reset.status_code == 200
        p_snap = p_reset.json()
        p_sid = p_snap["session_id"]
        assert "受力建模" in p_snap["ground_truth"]["cognitive"]
        assert p_snap["scenario"]["board_mode"] == "text_notes"

        p_step = client.post(
            "/api/env/step",
            json={
                "session_id": p_sid,
                "teacher_turn": {
                    "speech_text": "我们看斜面实验：同一辆小车滑到毛巾和光滑木板上，摩擦力越来越小、滑得越来越远，如果完全光滑没有阻力呢？",
                    "round_index": 1,
                },
            },
        )
        assert p_step.status_code == 200
        assert p_step.json()["decision"]["action"] == "guided_breakthrough"
        assert "F=ma" not in p_step.json()["public_observation"]["utterance_text"]

        # 3. Dynamically create a brand-new grade/subject scenario (offline deterministic fallback) and run a turn
        gen_res = client.post(
            "/api/scenarios/generate",
            json={
                "education_stage": "初中",
                "grade": "九年级",
                "semester": "上学期",
                "time_label": "期中前（第5周）",
                "subject": "化学",
                "textbook_version": "人教版",
                "topic_name": "质量守恒定律",
                "student_name": "周同学",
                "student_level": "moderate",
                "use_live_llm": False,
            },
        )
        assert gen_res.status_code == 200
        custom_id = gen_res.json()["scenario_id"]
        assert custom_id.startswith("custom_")

        c_reset = client.post(
            "/api/env/reset",
            json={"scenario_id": custom_id, "mode": "standalone", "seed": 5, "realism": _offline_flags()},
        )
        assert c_reset.status_code == 200
        c_sid = c_reset.json()["session_id"]
        assert c_reset.json()["student_profile"]["display_name"] == "周同学"

        c_step = client.post(
            "/api/standalone/step",
            json={"session_id": c_sid, "realism_override": _offline_flags()},
        )
        assert c_step.status_code == 200
        assert len(c_step.json()["turns"]) == 1

        # Clean up created custom test scenario
        del_res = client.delete(f"/api/scenarios/{custom_id}")
        assert del_res.status_code == 200

