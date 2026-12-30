"""Real-time Zhizhi Teacher <-> Student Bridge Coordinator: single-flight lock, watermarks & SSE event bus."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from backend.engine.teacher_adapter import ZhizhiBridgeError, ZhizhiDemoAdapter
from backend.schemas import BridgeLiveStatus
from backend.services.visual_frame_store import visual_frame_store


class BridgeConflictError(RuntimeError):
    """Raised when a concurrent write step is attempted while another bridge turn is still in-flight."""


class BridgeRealtimeHub:
    """Singleton coordinator preventing race conditions against 8000 and broadcasting real-time SSE events."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[tuple[str, dict[str, Any]]]] = set()
        self._in_flight: bool = False
        self._active_session_id: str | None = None
        self._stage: str = "idle"
        self._stage_label: str = ""
        self._last_answered_msg_by_session: dict[str, int] = {}
        self._terminated_sessions: dict[str, str] = {}

    @property
    def in_flight(self) -> bool:
        return self._in_flight or self._lock.locked()

    @property
    def stage(self) -> str:
        return self._stage

    @property
    def stage_label(self) -> str:
        return self._stage_label

    def get_last_answered_msg_id(self, session_id: str) -> int:
        return self._last_answered_msg_by_session.get(session_id, 0)

    def set_last_answered_msg_id(self, session_id: str, msg_id: int) -> None:
        prev = self._last_answered_msg_by_session.get(session_id, 0)
        if msg_id > prev:
            self._last_answered_msg_by_session[session_id] = msg_id

    def reset_session_watermark(self, session_id: str, initial_msg_id: int = 0) -> None:
        self._last_answered_msg_by_session[session_id] = initial_msg_id
        self._terminated_sessions.pop(session_id, None)

    def mark_session_terminated(self, session_id: str, status: str) -> None:
        self._terminated_sessions[session_id] = status

    def is_session_terminated(self, session_id: str | None) -> bool:
        return bool(session_id and session_id in self._terminated_sessions)

    def acquire_or_conflict(self) -> asyncio.Lock:
        if self._lock.locked():
            raise BridgeConflictError("当前正有一轮实时双端交互执行中，请等待本轮完成后再操作。")
        return self._lock

    async def set_stage(self, session_id: str | None, stage: str, label: str, step_num: int = 0, total_steps: int = 5) -> None:
        self._in_flight = stage != "idle"
        self._active_session_id = session_id if self._in_flight else None
        self._stage = stage
        self._stage_label = label
        await self.publish(
            "step_stage",
            {
                "session_id": session_id,
                "in_flight": self._in_flight,
                "stage": stage,
                "label": label,
                "step_num": step_num,
                "total_steps": total_steps,
                "ts": time.time(),
            },
        )

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        stale: list[asyncio.Queue[tuple[str, dict[str, Any]]]] = []
        for q in list(self._subscribers):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait((event_type, payload))
            except Exception:
                stale.append(q)
        for q in stale:
            self._subscribers.discard(q)

    async def fetch_live_status(self, teacher_url: str) -> BridgeLiveStatus:
        adapter = ZhizhiDemoAdapter(teacher_url)
        try:
            state, rtt_ms = await adapter.fetch_state_with_rtt()
            status = adapter.extract_bridge_status(
                state,
                rtt_ms=rtt_ms,
                in_flight=self.in_flight,
                stage=self._stage,
                stage_label=self._stage_label,
            )
            evt = adapter.extract_public_teacher_event(state)
            stored_frame, _ = visual_frame_store.sync_from_teacher_state(
                state=state,
                blackboard=evt.blackboard,
                round_index=status.round_index,
                step_index=status.step_index,
                total_steps=status.total_steps,
                question=status.question or status.latest_teacher_text,
            )
            status.has_visual_frame = True
            status.visual_frame_id = stored_frame.dto.frame_id
            status.visual_source = stored_frame.dto.source
            return status
        except ZhizhiBridgeError:
            cur_frame = visual_frame_store.get_bridge_frame()
            return BridgeLiveStatus(
                connected=False,
                in_flight=self.in_flight,
                stage=self._stage,
                stage_label=self._stage_label,
                has_visual_frame=cur_frame is not None,
                visual_frame_id=cur_frame.dto.frame_id if cur_frame else "",
                visual_source=cur_frame.dto.source if cur_frame else "",
            )

    @staticmethod
    def _format_sse(event: str, data: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def event_stream(self, teacher_url: str, session_id: str | None = None) -> AsyncIterator[str]:
        """Async generator yielding Server-Sent Events with real-time Teacher 8000 diffing & stage push."""
        q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(q)

        prev_connected: bool | None = None
        prev_teacher_msg_id: int = 0
        prev_latest_msg_id: int = 0
        prev_round_index: int | None = None
        prev_ended: bool | None = None
        prev_visual_frame_id: str = ""
        last_poll_at = 0.0
        last_heartbeat_at = 0.0

        try:
            while True:
                now = time.monotonic()

                # Poll Teacher 8000 every 1.2s for external actions (next-round, end, reset, direct chat)
                if now - last_poll_at >= 1.2:
                    last_poll_at = now
                    status = await self.fetch_live_status(teacher_url)
                    status_dict = status.model_dump()
                    status_dict["ts"] = time.time()

                    changed = (
                        prev_connected is None
                        or status.connected != prev_connected
                        or status.latest_msg_id != prev_latest_msg_id
                        or status.round_index != prev_round_index
                        or status.ended != prev_ended
                        or status.visual_frame_id != prev_visual_frame_id
                    )

                    if changed or (now - last_heartbeat_at >= 2.5):
                        last_heartbeat_at = now
                        yield self._format_sse("bridge_status", status_dict)

                    if status.visual_frame_id and status.visual_frame_id != prev_visual_frame_id:
                        cur_vf = visual_frame_store.get_frame(status.visual_frame_id)
                        if cur_vf is not None:
                            yield self._format_sse("visual_frame_updated", cur_vf.dto.model_dump())
                        prev_visual_frame_id = status.visual_frame_id

                    if status.connected:
                        # Detect external reset on Teacher UI (8000/5173)
                        if prev_latest_msg_id > 1 and status.latest_msg_id < prev_latest_msg_id:
                            yield self._format_sse(
                                "teacher_reset_detected",
                                {
                                    "previous_msg_id": prev_latest_msg_id,
                                    "current_msg_id": status.latest_msg_id,
                                    "round_index": status.round_index,
                                    "step_index": status.step_index,
                                },
                            )
                        # Detect external teacher class ended
                        if prev_ended is False and status.ended is True:
                            yield self._format_sse("teacher_ended", {"ended": True, "ts": time.time()})

                        # Detect brand new teacher message (e.g., professor clicked Next Round on Teacher UI)
                        if (
                            prev_teacher_msg_id > 0
                            and status.latest_teacher_msg_id > prev_teacher_msg_id
                            and not self.in_flight
                            and not status.ended
                            and not self.is_session_terminated(session_id)
                        ):
                            last_answered = self.get_last_answered_msg_id(session_id) if session_id else 0
                            if status.latest_teacher_msg_id > last_answered:
                                yield self._format_sse(
                                    "teacher_new_message",
                                    {
                                        "teacher_msg_id": status.latest_teacher_msg_id,
                                        "teacher_text": status.latest_teacher_text,
                                        "round_index": status.round_index,
                                        "step_index": status.step_index,
                                        "total_steps": status.total_steps,
                                        "board_title": status.board_title,
                                        "question": status.question,
                                    },
                                )

                        prev_teacher_msg_id = status.latest_teacher_msg_id
                        prev_latest_msg_id = status.latest_msg_id
                        prev_round_index = status.round_index
                        prev_ended = status.ended
                    prev_connected = status.connected

                # Drain any immediate pushed stage/completion events for up to 0.35s before next poll tick
                try:
                    ev_type, ev_payload = await asyncio.wait_for(q.get(), timeout=0.35)
                    if ev_type == "visual_frame_updated" and isinstance(ev_payload, dict):
                        fid = str(ev_payload.get("frame_id", ""))
                        if fid:
                            prev_visual_frame_id = fid
                    if ev_type == "bridge_status" and isinstance(ev_payload, dict):
                        if ev_payload.get("connected"):
                            prev_teacher_msg_id = int(ev_payload.get("latest_teacher_msg_id", prev_teacher_msg_id))
                            prev_latest_msg_id = int(ev_payload.get("latest_msg_id", prev_latest_msg_id))
                            prev_round_index = ev_payload.get("round_index", prev_round_index)
                            prev_ended = ev_payload.get("ended", prev_ended)
                            prev_connected = True
                    yield self._format_sse(ev_type, ev_payload)
                except asyncio.TimeoutError:
                    continue
        finally:
            self._subscribers.discard(q)


bridge_hub = BridgeRealtimeHub()
