"""Pluggable Teacher Adapters: Standalone MockTeacher & Bulletproof Live Zhizhi Demo Bridge (HTTP 8000)."""

from __future__ import annotations

import asyncio
import time
from typing import Any
import httpx

from backend.schemas import BlackboardState, BridgeLiveStatus, TeacherPublicEvent


class ZhizhiBridgeError(RuntimeError):
    """Structured error raised when communicating with Virtual_digital_human (8000)."""

    def __init__(self, message: str, status_code: int = 503) -> None:
        super().__init__(message)
        self.status_code = status_code


class MockTeacherAdapter:
    """Subject-agnostic built-in teacher so any curriculum scenario works standalone."""

    def __init__(self, pack: dict[str, Any]) -> None:
        self.pack = pack
        self.rounds: list[dict[str, Any]] = pack.get("mock_teacher_rounds", [])
        self.board_mode: str = pack.get("board_mode", "text_notes")

    def get_round_event(self, round_index: int, custom_text: str | None = None) -> TeacherPublicEvent:
        idx = max(0, min(round_index, len(self.rounds) - 1))
        r = self.rounds[idx]
        board = BlackboardState(
            board_mode=self.board_mode,  # type: ignore[arg-type]
            title=r.get("board_title", ""),
            formulas=r.get("formulas", []),
            lines=r.get("lines", []),
            visual_summary=r.get("visual_summary", ""),
            stage_name=r.get("stage_name", "课堂探究"),
            step_index=r.get("step_index", idx + 1),
            total_steps=r.get("total_steps", max(1, len(self.rounds))),
        )
        return TeacherPublicEvent(
            speech_text=(custom_text or r.get("question", "请说说你的想法。")).strip(),
            blackboard=board,
            round_index=idx,
        )

    def generate_followup(self, action: str, triggered_misconception_id: str | None = None) -> str:
        misconceptions = self.pack.get("misconceptions", [])
        target = next((m for m in misconceptions if m.get("id") == triggered_misconception_id), None)
        if target is None and misconceptions:
            target = misconceptions[0]
        anchors = (target or {}).get("breakthrough_anchors", [])[:3]
        anchor_hint = "、".join(anchors) if anchors else "具体例子"

        if action == "overloaded_confused":
            return f"抱歉刚才一次讲太快了，咱们慢下来拆成一步：先只抓住“{anchors[0] if anchors else '最核心的一个点'}”来想？"
        if action == "bluff_understood":
            return f"别光口头说懂了，咱们拿一个小例子核验一下：你能结合 {anchor_hint} 自己再讲一遍吗？"
        if action in ("hesitant_misconception", "stubborn_persist"):
            return f"先别急着猜，我们换个具体锚点看：如果结合 {anchor_hint} 来分析，你会发现什么规律？"
        if action == "guided_breakthrough":
            return "这一步抓得很准！再往前走一步，换一个稍微变化的例子你能用同样的方法解释吗？"
        if action == "independent_correct":
            return "推理很完整！我们可以进入下一个教学环节。"
        return f"思路不错，能结合 {anchor_hint} 把理由再说具体一点吗？"


class ZhizhiDemoAdapter:
    """Bulletproof non-invasive HTTP bridge to Virtual_digital_human (http://127.0.0.1:8000)."""

    def __init__(self, base_url: str = "http://127.0.0.1:8000") -> None:
        self.base_url = base_url.rstrip("/")

    @staticmethod
    def _extract_error_message(resp: httpx.Response, fallback: str) -> str:
        try:
            body = resp.json()
            if isinstance(body, dict):
                msg = body.get("error") or body.get("detail")
                if isinstance(msg, str) and msg.strip():
                    return msg.strip()
        except Exception:
            pass
        text = resp.text.strip()[:240]
        return text or fallback

    async def _get_json(self, path: str, *, timeout: float = 8.0, retries: int = 1) -> tuple[dict[str, Any], int]:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.get(f"{self.base_url}{path}")
                rtt_ms = int(round((time.perf_counter() - t0) * 1000))
                if resp.status_code >= 400:
                    raise ZhizhiBridgeError(
                        self._extract_error_message(resp, f"教师端返回 HTTP {resp.status_code}"),
                        status_code=resp.status_code if resp.status_code < 500 else 502,
                    )
                return resp.json(), rtt_ms
            except ZhizhiBridgeError:
                raise
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.RemoteProtocolError) as exc:
                last_exc = exc
                if attempt < retries:
                    await asyncio.sleep(0.18)
                    continue
                raise ZhizhiBridgeError(f"无法连接教师端 Demo（{self.base_url}）：{exc}", status_code=503) from None
            except Exception as exc:
                raise ZhizhiBridgeError(f"读取教师端数据失败：{exc}", status_code=502) from None
        raise ZhizhiBridgeError(f"无法连接教师端 Demo：{last_exc}", status_code=503)

    async def _post_json(self, path: str, payload: dict[str, Any], *, timeout: float = 15.0) -> tuple[dict[str, Any], int]:
        """Write calls NEVER auto-retry after sending to guarantee zero duplicate turns on 8000."""
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(f"{self.base_url}{path}", json=payload)
            rtt_ms = int(round((time.perf_counter() - t0) * 1000))
            if resp.status_code >= 400:
                msg = self._extract_error_message(resp, f"教师端操作失败（HTTP {resp.status_code}）")
                raise ZhizhiBridgeError(msg, status_code=resp.status_code if resp.status_code < 500 else 502)
            return resp.json(), rtt_ms
        except ZhizhiBridgeError:
            raise
        except httpx.TimeoutException:
            raise ZhizhiBridgeError(
                "等待教师端大模型回复超时，请稍后刷新状态确认教师端是否已完成本轮。",
                status_code=504,
            ) from None
        except httpx.ConnectError:
            raise ZhizhiBridgeError(
                f"无法连接教师端 Demo（{self.base_url}），请确认 Virtual_digital_human 服务已启动。",
                status_code=503,
            ) from None
        except Exception as exc:
            raise ZhizhiBridgeError(f"向教师端发送请求失败：{exc}", status_code=502) from None

    async def probe(self) -> tuple[bool, dict[str, Any]]:
        ok, info, _ = await self.probe_with_rtt()
        return ok, info

    async def probe_with_rtt(self) -> tuple[bool, dict[str, Any], int | None]:
        try:
            data, rtt_ms = await self._get_json("/api/health", timeout=2.5, retries=0)
            return True, data, rtt_ms
        except Exception:
            return False, {}, None

    async def fetch_state(self) -> dict[str, Any]:
        data, _ = await self._get_json("/api/classroom/state", timeout=8.0, retries=1)
        return data

    async def fetch_state_with_rtt(self) -> tuple[dict[str, Any], int]:
        return await self._get_json("/api/classroom/state", timeout=8.0, retries=1)

    async def send_student_reply(self, text: str) -> dict[str, Any]:
        # 95s timeout exceeds Virtual_digital_human's 90s upstream LLM timeout so 8001 never drops early
        data, _ = await self._post_json("/api/classroom/interact", {"text": text}, timeout=95.0)
        return data

    async def next_round(self) -> dict[str, Any]:
        data, _ = await self._post_json("/api/classroom/next-round", {}, timeout=12.0)
        return data

    async def end_class(self) -> dict[str, Any]:
        data, _ = await self._post_json("/api/classroom/end", {}, timeout=12.0)
        return data

    async def reset_teacher(self) -> dict[str, Any]:
        data, _ = await self._post_json("/api/classroom/reset", {}, timeout=12.0)
        return data

    async def fetch_evaluation(self) -> dict[str, Any]:
        data, _ = await self._get_json("/api/evaluation", timeout=8.0, retries=1)
        return data

    @staticmethod
    def normalize_round_indices(round_info: dict[str, Any]) -> tuple[int, int, int]:
        """Convert Virtual_digital_human's 1-based round.index (1..total) to (zero_idx, step_index, total_steps)."""
        total_steps = max(1, int(round_info.get("total", 5)))
        raw_index = int(round_info.get("index", 1))
        step_index = max(1, min(raw_index, total_steps))
        zero_idx = step_index - 1
        return zero_idx, step_index, total_steps

    @staticmethod
    def extract_public_teacher_event(state: dict[str, Any], override_text: str | None = None) -> TeacherPublicEvent:
        """Strictly extract ONLY public teacher speech & blackboard — NEVER leak private intervention strategy."""
        round_info = state.get("round", {})
        interactions = state.get("interactions", [])
        latest_teacher = ""
        for item in reversed(interactions):
            if item.get("role") == "teacher" and item.get("text"):
                latest_teacher = str(item["text"])
                break
        speech = (override_text or latest_teacher or round_info.get("question") or "请说说你的想法。").strip()
        zero_idx, step_index, total_steps = ZhizhiDemoAdapter.normalize_round_indices(round_info)
        lines = round_info.get("lines") or []
        board = BlackboardState(
            board_mode="coordinate_graph",
            title=str(round_info.get("boardTitle", "")),
            formulas=[str(f) for f in (round_info.get("formulas") or [])],
            lines=[[float(p[0]), float(p[1])] for p in lines if isinstance(p, (list, tuple)) and len(p) >= 2],
            visual_summary=f"板书标题：{round_info.get('boardTitle', '')}；公式：{', '.join(round_info.get('formulas') or [])}",
            # Strictly public round label; NEVER expose round_info["strategy"] to the student brain
            stage_name="知之课堂实时同步",
            step_index=step_index,
            total_steps=total_steps,
        )
        return TeacherPublicEvent(
            speech_text=speech,
            blackboard=board,
            round_index=zero_idx,
        )

    @staticmethod
    def extract_teacher_estimate(state: dict[str, Any]) -> dict[str, Any]:
        """Extract teacher-side estimated cognition ONLY for offline dual-blind evaluation."""
        cog = state.get("cognition", {})
        dims_list = cog.get("dimensions", [])
        dims_map = {str(d["name"]): int(d["score"]) for d in dims_list if "name" in d and "score" in d}
        live_metrics = cog.get("liveMetrics", {}) if isinstance(cog.get("liveMetrics"), dict) else {}
        score_val = cog.get("score")
        if score_val is None:
            score_val = cog.get("currentScore")

        latest_reply = ""
        latest_teacher_msg_id = 0
        for item in reversed(state.get("interactions", [])):
            if item.get("role") == "teacher":
                latest_reply = str(item.get("text", ""))
                latest_teacher_msg_id = int(item.get("id", 0) or 0)
                break

        degraded = "当前智能讲解暂不可用" in latest_reply
        return {
            "score": score_val,
            "predicted_score": cog.get("predictedScore"),
            "dimensions": dims_map,
            "focus": live_metrics.get("attention", cog.get("focus")),
            "participation": live_metrics.get("participation", cog.get("participation")),
            "confidence": live_metrics.get("confidence", cog.get("confidence")),
            "intervention_strategy": state.get("intervention", {}).get("strategy"),
            "teacher_followup_reply": latest_reply,
            "teacher_msg_id": latest_teacher_msg_id,
            "teacher_llm_degraded": degraded,
        }

    @staticmethod
    def extract_bridge_status(
        state: dict[str, Any],
        *,
        rtt_ms: int | None = None,
        in_flight: bool = False,
        stage: str = "idle",
        stage_label: str = "",
    ) -> BridgeLiveStatus:
        """Build complete real-time bridge telemetry payload for SSE & frontend sync."""
        course = state.get("course", {})
        round_info = state.get("round", {})
        cog = state.get("cognition", {})
        interactions = state.get("interactions", []) or []

        zero_idx, step_index, total_steps = ZhizhiDemoAdapter.normalize_round_indices(round_info)
        latest_msg = interactions[-1] if interactions else {}
        latest_teacher = next((item for item in reversed(interactions) if item.get("role") == "teacher"), None)
        latest_student = next((item for item in reversed(interactions) if item.get("role") == "student"), None)
        student_turns_count = sum(1 for item in interactions if item.get("role") == "student")
        latest_teacher_text = str((latest_teacher or {}).get("text", ""))

        raw_lines = round_info.get("lines") or []
        parsed_lines = [[float(p[0]), float(p[1])] for p in raw_lines if isinstance(p, (list, tuple)) and len(p) >= 2]

        return BridgeLiveStatus(
            connected=True,
            rtt_ms=rtt_ms,
            course_title=str(course.get("title", "")),
            teacher_name=str(course.get("teacher", "周老师")),
            student_name=str(course.get("student", "林同学")),
            ended=bool(state.get("ended", False)),
            elapsed_seconds=int(state.get("elapsedSeconds", 0) or 0),
            round_index=zero_idx,
            step_index=step_index,
            total_steps=total_steps,
            question=str(round_info.get("question", "")),
            board_title=str(round_info.get("boardTitle", "")),
            formulas=[str(f) for f in (round_info.get("formulas") or [])],
            lines=parsed_lines,
            total_interactions=len(interactions),
            student_turns_count=student_turns_count,
            latest_msg_id=int(latest_msg.get("id", 0) or 0),
            latest_msg_role=str(latest_msg.get("role", "")),
            latest_teacher_msg_id=int((latest_teacher or {}).get("id", 0) or 0),
            latest_teacher_text=latest_teacher_text,
            latest_student_msg_id=int((latest_student or {}).get("id", 0) or 0),
            latest_student_text=str((latest_student or {}).get("text", "")),
            teacher_score=float(cog["score"]) if cog.get("score") is not None else None,
            teacher_strategy=state.get("intervention", {}).get("strategy"),
            teacher_llm_degraded="当前智能讲解暂不可用" in latest_teacher_text,
            in_flight=in_flight,
            stage=stage,
            stage_label=stage_label,
        )
