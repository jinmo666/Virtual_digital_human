"""Bulletproof unit & integration tests for Real-Time Zhizhi Bridge invariants (atomicity, lock, idempotency, double-blind)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.engine.teacher_adapter import ZhizhiBridgeError, ZhizhiDemoAdapter
from backend.main import app
from backend.services.bridge_realtime import bridge_hub


def _fake_teacher_state(
    *,
    round_index_1based: int = 1,
    total_rounds: int = 5,
    ended: bool = False,
    interactions: list[dict[str, Any]] | None = None,
    score: int = 49,
    strategy: str = "配点诊断",
) -> dict[str, Any]:
    msgs = interactions or [
        {"id": 1, "role": "teacher", "time": "00:00", "text": "课堂开始。你觉得 y=kx+b 里的 k 和 b 对图像各起什么作用？"}
    ]
    return {
        "course": {"title": "八年级数学《一次函数的图像与性质》", "student": "林同学", "teacher": "周老师"},
        "elapsedSeconds": 12,
        "ended": ended,
        "round": {
            "index": round_index_1based,
            "total": total_rounds,
            "question": "你觉得 y=kx+b 里的 k 和 b 对图像各起什么作用？",
            "boardTitle": "猜想：k 与 b 的作用",
            "formulas": ["y = kx + b", "k：？ b：？"],
            "lines": [[2, 1]],
            "strategy": strategy,
        },
        "interactions": msgs,
        "cognition": {
            "score": score,
            "predictedScore": 58,
            "liveMetrics": {"attention": 78, "participation": 72, "confidence": 64},
            "dimensions": [
                {"name": "概念理解", "score": 52, "observed": True},
                {"name": "图像解读", "score": 58, "observed": False},
                {"name": "推理解释", "score": 46, "observed": False},
                {"name": "迁移应用", "score": 38, "observed": False},
            ],
        },
        "intervention": {"strategy": strategy},
    }


def test_round_index_normalization_and_double_blind_purity():
    # Round 1 (1-based) -> zero_idx=0, step_index=1/5
    state_1 = _fake_teacher_state(round_index_1based=1, total_rounds=5, strategy="双图对照")
    evt_1 = ZhizhiDemoAdapter.extract_public_teacher_event(state_1)
    assert evt_1.round_index == 0
    assert evt_1.blackboard.step_index == 1
    assert evt_1.blackboard.total_steps == 5
    # Strategy must NEVER leak into public student event!
    assert "双图对照" not in evt_1.blackboard.stage_name
    assert "双图对照" not in evt_1.model_dump_json()

    # Final Round 5 (1-based) -> zero_idx=4, step_index=5/5 (never 6/5!)
    state_5 = _fake_teacher_state(round_index_1based=5, total_rounds=5, strategy="独立练习")
    evt_5 = ZhizhiDemoAdapter.extract_public_teacher_event(state_5)
    assert evt_5.round_index == 4
    assert evt_5.blackboard.step_index == 5
    assert evt_5.blackboard.total_steps == 5
    status_5 = ZhizhiDemoAdapter.extract_bridge_status(state_5, rtt_ms=5)
    assert status_5.step_index == 5
    assert status_5.round_index == 4
    assert status_5.rtt_ms == 5


def test_atomic_rollback_when_teacher_ended_or_interact_fails(monkeypatch: pytest.MonkeyPatch):
    # 1) Teacher already ended -> HTTP 400 and ZERO turns committed in student DB
    async def mock_fetch_ended(self):
        return _fake_teacher_state(ended=True), 4

    monkeypatch.setattr(ZhizhiDemoAdapter, "fetch_state_with_rtt", mock_fetch_ended)

    with TestClient(app) as client:
        s = client.post(
            "/api/env/reset",
            json={"scenario_id": "math_g8_linear", "mode": "zhizhi_bridge", "realism": {"use_live_llm": False}},
        ).json()
        sid = s["session_id"]

        r = client.post("/api/bridge/zhizhi/step", json={"session_id": sid})
        assert r.status_code == 400
        assert "已结束" in r.json()["detail"]

        snap = client.get(f"/api/env/session/{sid}").json()
        assert len(snap["turns"]) == 0

    # 2) Teacher active on fetch, but POST /interact fails with 503 -> ZERO orphan turns in student DB!
    async def mock_fetch_active(self):
        return _fake_teacher_state(ended=False), 3

    async def mock_send_fail(self, text: str):
        raise ZhizhiBridgeError("模拟教师端断开", status_code=503)

    monkeypatch.setattr(ZhizhiDemoAdapter, "fetch_state_with_rtt", mock_fetch_active)
    monkeypatch.setattr(ZhizhiDemoAdapter, "send_student_reply", mock_send_fail)

    with TestClient(app) as client:
        s = client.post(
            "/api/env/reset",
            json={"scenario_id": "math_g8_linear", "mode": "zhizhi_bridge", "realism": {"use_live_llm": False}},
        ).json()
        sid = s["session_id"]
        init_score = s["ground_truth"]["overall_score"]

        r = client.post("/api/bridge/zhizhi/step", json={"session_id": sid})
        assert r.status_code == 503

        snap = client.get(f"/api/env/session/{sid}").json()
        assert len(snap["turns"]) == 0
        assert snap["ground_truth"]["overall_score"] == init_score


def test_bridge_step_atomic_success_watermark_and_sync_reset(monkeypatch: pytest.MonkeyPatch):
    teacher_msgs = [
        {"id": 1, "role": "teacher", "time": "00:00", "text": "课堂开始。你觉得 y=kx+b 里的 k 和 b 对图像各起什么作用？"}
    ]
    send_calls: list[str] = []

    async def mock_fetch(self):
        return _fake_teacher_state(round_index_1based=1, interactions=list(teacher_msgs), score=50), 4

    async def mock_send(self, text: str):
        send_calls.append(text)
        teacher_msgs.append({"id": len(teacher_msgs) + 1, "role": "student", "time": "00:08", "text": text})
        teacher_msgs.append(
            {
                "id": len(teacher_msgs) + 1,
                "role": "teacher",
                "time": "00:10",
                "text": "我们把 x=0 代入 y=2x+1 和 y=2x+3 看看交点 (0,1) 和 (0,3) 怎么上下平移？",
            }
        )
        return _fake_teacher_state(round_index_1based=1, interactions=list(teacher_msgs), score=53)

    async def mock_reset(self):
        teacher_msgs.clear()
        teacher_msgs.append(
            {"id": 1, "role": "teacher", "time": "00:00", "text": "课堂开始。你觉得 y=kx+b 里的 k 和 b 对图像各起什么作用？"}
        )
        return _fake_teacher_state(round_index_1based=1, interactions=list(teacher_msgs), score=49)

    monkeypatch.setattr(ZhizhiDemoAdapter, "fetch_state_with_rtt", mock_fetch)
    monkeypatch.setattr(ZhizhiDemoAdapter, "send_student_reply", mock_send)
    monkeypatch.setattr(ZhizhiDemoAdapter, "reset_teacher", mock_reset)

    with TestClient(app) as client:
        # Sync reset both sides
        synced = client.post(
            "/api/bridge/zhizhi/sync-reset",
            json={"scenario_id": "math_g8_linear", "realism": {"use_live_llm": False}},
        )
        assert synced.status_code == 200
        snap0 = synced.json()
        sid = snap0["session_id"]
        assert snap0["current_round"]["step_index"] == 1
        assert snap0["bridge_live"]["latest_teacher_msg_id"] == 1

        # Turn 1 with only_if_new_teacher_msg=True -> runs because msg #1 > watermark 0
        r1 = client.post(
            "/api/bridge/zhizhi/step",
            json={"session_id": sid, "only_if_new_teacher_msg": True},
        )
        assert r1.status_code == 200
        snap1 = r1.json()
        assert len(snap1["turns"]) == 1
        assert len(send_calls) == 1
        assert snap1["last_answered_teacher_msg_id"] == 3
        assert snap1["turns"][0]["teacher_estimate_score"] == 53.0

        # Duplicate auto-follow call on same teacher msg #3 -> skipped idempotently!
        r_dup = client.post(
            "/api/bridge/zhizhi/step",
            json={"session_id": sid, "only_if_new_teacher_msg": True},
        )
        assert r_dup.status_code == 200
        assert len(r_dup.json()["turns"]) == 1
        assert len(send_calls) == 1

        # External teacher next-round adds msg #4 -> now only_if_new_teacher_msg=True executes Turn 2!
        teacher_msgs.append({"id": 4, "role": "teacher", "time": "00:20", "text": "进入下一环节：比较 y=2x+1 和 y=2x+3。"})
        r2 = client.post(
            "/api/bridge/zhizhi/step",
            json={"session_id": sid, "only_if_new_teacher_msg": True},
        )
        assert r2.status_code == 200
        assert len(r2.json()["turns"]) == 2
        assert len(send_calls) == 2


def test_single_flight_lock_returns_409_on_concurrent_write():
    """Verify BridgeRealtimeHub immediately rejects a second overlapping write with BridgeConflictError."""
    async def _run():
        lock = bridge_hub.acquire_or_conflict()
        async with lock:
            with pytest.raises(RuntimeError, match="执行中"):
                bridge_hub.acquire_or_conflict()

    asyncio.run(_run())


def test_unlimited_continuous_bridge_turns_until_student_or_teacher_terminates(monkeypatch: pytest.MonkeyPatch):
    """Verify >5 consecutive turns (12 turns including 7 turns at final stage 5/5) keep going until explicit termination."""
    teacher_msgs = [
        {"id": 1, "role": "teacher", "time": "00:00", "text": "课堂开始。你觉得 y=kx+b 里的 k 和 b 对图像各起什么作用？"}
    ]
    state_box = {"round": 1, "ended": False}

    async def mock_fetch(self):
        return (
            _fake_teacher_state(
                round_index_1based=state_box["round"],
                total_rounds=5,
                ended=state_box["ended"],
                interactions=list(teacher_msgs),
                score=50 + min(40, len(teacher_msgs)),
            ),
            4,
        )

    async def mock_send(self, text: str):
        teacher_msgs.append({"id": len(teacher_msgs) + 1, "role": "student", "time": "00:10", "text": text})
        turn_no = len([m for m in teacher_msgs if m["role"] == "student"])
        teacher_msgs.append(
            {
                "id": len(teacher_msgs) + 1,
                "role": "teacher",
                "time": "00:12",
                "text": f"第 {turn_no} 轮追问：把 x=0 代入 y=2x+{turn_no} 看看 y轴 起点变化量？",
            }
        )
        return _fake_teacher_state(
            round_index_1based=state_box["round"],
            total_rounds=5,
            ended=state_box["ended"],
            interactions=list(teacher_msgs),
            score=50 + min(40, len(teacher_msgs)),
        )

    async def mock_end(self):
        state_box["ended"] = True
        return _fake_teacher_state(
            round_index_1based=state_box["round"],
            total_rounds=5,
            ended=True,
            interactions=list(teacher_msgs),
            score=75,
        )

    async def mock_eval(self):
        return {"interactionCount": len([m for m in teacher_msgs if m["role"] == "student"])}

    monkeypatch.setattr(ZhizhiDemoAdapter, "fetch_state_with_rtt", mock_fetch)
    monkeypatch.setattr(ZhizhiDemoAdapter, "send_student_reply", mock_send)
    monkeypatch.setattr(ZhizhiDemoAdapter, "end_class", mock_end)
    monkeypatch.setattr(ZhizhiDemoAdapter, "fetch_evaluation", mock_eval)

    with TestClient(app) as client:
        # Part A: Run 12 consecutive turns (exceeding 5 stages cleanly), then terminate from STUDENT side
        s = client.post(
            "/api/env/reset",
            json={"scenario_id": "math_g8_linear", "mode": "zhizhi_bridge", "realism": {"use_live_llm": False}},
        ).json()
        sid = s["session_id"]

        for i in range(1, 13):
            # Advance stage 1->5 over the first 5 turns, then keep conversing on stage 5/5 for turns 6..12!
            state_box["round"] = min(5, i)
            r = client.post("/api/bridge/zhizhi/step", json={"session_id": sid})
            assert r.status_code == 200
            snap = r.json()
            assert snap["status"] == "active"
            assert len(snap["turns"]) == i
            assert snap["current_round"]["step_index"] == min(5, i)

        # Student explicitly terminates after 12 turns
        term = client.post(
            f"/api/env/session/{sid}/terminate",
            json={"terminated_by": "student", "sync_end_teacher": False, "reason": "学生结束测试"},
        )
        assert term.status_code == 200
        assert term.json()["status"] == "ended_by_student"
        assert bridge_hub.is_session_terminated(sid) is True

        # Any further step MUST be rejected with HTTP 400 and turn count stays at 12
        blocked = client.post("/api/bridge/zhizhi/step", json={"session_id": sid})
        assert blocked.status_code == 400
        assert "学生端主动终止" in blocked.json()["detail"]
        assert len(client.get(f"/api/env/session/{sid}").json()["turns"]) == 12

        # Part B: Start a fresh session and terminate from TEACHER side via /end-class
        state_box["ended"] = False
        s2 = client.post(
            "/api/env/reset",
            json={"scenario_id": "math_g8_linear", "mode": "zhizhi_bridge", "realism": {"use_live_llm": False}},
        ).json()
        sid2 = s2["session_id"]
        assert client.post("/api/bridge/zhizhi/step", json={"session_id": sid2}).status_code == 200

        end_res = client.post("/api/bridge/zhizhi/end-class", json={"session_id": sid2})
        assert end_res.status_code == 200
        assert client.get(f"/api/env/session/{sid2}").json()["status"] == "ended_by_teacher"
        blocked2 = client.post("/api/bridge/zhizhi/step", json={"session_id": sid2})
        assert blocked2.status_code == 400
        assert "教师端" in blocked2.json()["detail"]


def test_realtime_lecture_visual_frame_sync_png_push_and_restore(monkeypatch: pytest.MonkeyPatch):
    """Verify Teacher 8000 slide image sync, direct PNG push + header parsing, student perception injection & restore."""
    import base64
    import struct
    import zlib

    # Build a minimal valid 320x180 RGB PNG in pure Python
    def _make_png(w: int, h: int) -> bytes:
        def _chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        raw_scanlines = b"".join(b"\x00" + b"\x16\x33\x27" * w for _ in range(h))
        return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_scanlines)) + _chunk(b"IEND", b"")

    png_bytes = _make_png(320, 180)
    png_data_url = f"data:image/png;base64,{base64.b64encode(png_bytes).decode('ascii')}"

    teacher_msgs = [
        {"id": 1, "role": "teacher", "time": "00:00", "text": "课堂开始。请看屏幕上的函数图像。"}
    ]

    async def mock_fetch(self):
        return _fake_teacher_state(round_index_1based=2, interactions=list(teacher_msgs), score=50), 3

    async def mock_send(self, text: str):
        teacher_msgs.append({"id": len(teacher_msgs) + 1, "role": "student", "time": "00:08", "text": text})
        teacher_msgs.append({"id": len(teacher_msgs) + 1, "role": "teacher", "time": "00:10", "text": "很好，继续看图！"})
        return _fake_teacher_state(round_index_1based=2, interactions=list(teacher_msgs), score=54)

    monkeypatch.setattr(ZhizhiDemoAdapter, "fetch_state_with_rtt", mock_fetch)
    monkeypatch.setattr(ZhizhiDemoAdapter, "send_student_reply", mock_send)

    with TestClient(app) as client:
        # 1. Start bridged session -> auto-renders Teacher 8000 lecture board SVG and serves it over HTTP
        s = client.post(
            "/api/env/reset",
            json={"scenario_id": "math_g8_linear", "mode": "zhizhi_bridge", "realism": {"use_live_llm": False}},
        ).json()
        sid = s["session_id"]

        snap = client.get(f"/api/env/session/{sid}").json()
        vf = snap["visual_frame"]
        assert vf is not None
        assert vf["source"] == "teacher_state_rendered"
        assert vf["width"] == 960 and vf["height"] == 540
        img_res = client.get(vf["image_url"])
        assert img_res.status_code == 200
        assert "image/svg+xml" in img_res.headers["content-type"]

        # 2. Push a real 320x180 PNG lecture screenshot via standard push API
        push_res = client.post(
            "/api/bridge/zhizhi/visual-frame",
            json={
                "image_data_url": png_data_url,
                "slide_title": "数字人讲课实拍图：双线平行平移",
                "caption": "白板上画出 y=2x+1 和 y=2x+3，标出交点 (0,1) 与 (0,3)",
                "source": "teacher_push",
                "session_id": sid,
            },
        )
        assert push_res.status_code == 200
        pushed = push_res.json()
        assert pushed["source"] == "teacher_push"
        assert pushed["mime_type"] == "image/png"
        assert pushed["width"] == 320 and pushed["height"] == 180
        assert pushed["visual_perception"] is not None
        assert "双线平行平移" in pushed["visual_perception"]["student_visual_impression"]

        # Binary PNG image endpoint returns exact bytes
        png_http = client.get(pushed["image_url"])
        assert png_http.status_code == 200
        assert png_http.headers["content-type"] == "image/png"
        assert png_http.content == png_bytes

        # 3. Run a bridged step -> student's turn blackboard records the pushed frame & visual perception!
        step_res = client.post("/api/bridge/zhizhi/step", json={"session_id": sid})
        assert step_res.status_code == 200
        turn_board = step_res.json()["turns"][0]["blackboard"]
        assert turn_board["frame_id"] == pushed["frame_id"]
        assert turn_board["visual_source"] == "teacher_push"
        assert turn_board["visual_perception"]["dimensions_label"] == "320×180"

        # 4. Clear override -> snaps back to Teacher 8000 automatic synced board image
        clear_res = client.delete("/api/bridge/zhizhi/visual-frame")
        assert clear_res.status_code == 200
        restored = clear_res.json()["visual_frame"]
        assert restored["source"] == "teacher_state_rendered"


