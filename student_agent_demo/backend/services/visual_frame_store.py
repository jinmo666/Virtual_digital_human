"""In-memory ring buffer & synchronization store for real-time Teacher Lecture Page Images."""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass
from typing import Any

from backend.engine.vision_perception import (
    build_structured_visual_perception,
    decode_data_url,
    parse_image_dimensions,
    render_teacher_board_svg,
)
from backend.schemas import BlackboardState, LectureVisualFrameDTO, VisualPerceptionResult


@dataclass
class StoredVisualFrame:
    dto: LectureVisualFrameDTO
    raw_bytes: bytes | None
    remote_url: str | None
    blackboard_snapshot: BlackboardState | None = None


class VisualFrameStore:
    """Stores live teacher lecture page images (auto-synced from 8000, pushed via API, or live screen-captured)."""

    def __init__(self, max_frames: int = 24) -> None:
        self._max_frames = max_frames
        self._seq: int = 0
        self._frames: dict[str, StoredVisualFrame] = {}
        self._order: list[str] = []

        # Active live bridge frame
        self._bridge_frame_id: str | None = None
        # Track if an external push/capture is overriding teacher_state_rendered for a round
        self._override_source: str | None = None
        self._override_round_index: int | None = None

        # Per-session frames (for standalone multi-subject scenarios)
        self._session_frames: dict[str, str] = {}

    def _put(self, stored: StoredVisualFrame) -> StoredVisualFrame:
        fid = stored.dto.frame_id
        self._frames[fid] = stored
        self._order.append(fid)
        while len(self._order) > self._max_frames:
            oldest = self._order.pop(0)
            if oldest != self._bridge_frame_id and oldest not in self._session_frames.values():
                self._frames.pop(oldest, None)
        return stored

    def get_frame(self, frame_id: str) -> StoredVisualFrame | None:
        return self._frames.get(frame_id)

    def get_bridge_frame(self) -> StoredVisualFrame | None:
        if not self._bridge_frame_id:
            return None
        return self._frames.get(self._bridge_frame_id)

    def get_session_frame(self, session_id: str, mode: str) -> StoredVisualFrame | None:
        if mode == "zhizhi_bridge":
            return self.get_bridge_frame()
        fid = self._session_frames.get(session_id)
        return self._frames.get(fid) if fid else None

    def clear_bridge_override(self) -> None:
        self._override_source = None
        self._override_round_index = None

    def update_perception(self, frame_id: str, perception: VisualPerceptionResult) -> None:
        stored = self._frames.get(frame_id)
        if stored is not None:
            stored.dto.visual_perception = perception

    def push_frame(
        self,
        *,
        image_data_url: str | None,
        image_url: str | None,
        slide_title: str,
        caption: str,
        source: str,
        round_index: int = 0,
        step_index: int = 1,
        session_id: str | None = None,
        is_bridge: bool = True,
    ) -> StoredVisualFrame:
        raw_bytes: bytes | None = None
        remote_url: str | None = None
        mime_type = "image/png"
        width, height = 0, 0

        if image_data_url:
            raw_bytes, mime_type = decode_data_url(image_data_url)
            width, height = parse_image_dimensions(raw_bytes, mime_type)
            frame_hash = hashlib.sha256(raw_bytes + slide_title.encode("utf-8") + caption.encode("utf-8")).hexdigest()[:16]
        elif image_url and image_url.startswith(("http://", "https://")):
            remote_url = image_url.strip()
            frame_hash = hashlib.sha256((remote_url + slide_title + caption).encode("utf-8")).hexdigest()[:16]
        else:
            raise ValueError("必须提供有效的 image_data_url（base64 图片）或 http(s) image_url。")

        # Deduplicate identical frame pushes smoothly
        existing = self.get_bridge_frame() if is_bridge else (self._frames.get(self._session_frames.get(session_id or "", "")))
        if existing and existing.dto.frame_hash == frame_hash and existing.dto.source == source:
            return existing

        self._seq += 1
        frame_id = f"vf_{self._seq:04d}_{uuid.uuid4().hex[:6]}"
        servable_url = remote_url if remote_url and raw_bytes is None else f"/api/bridge/zhizhi/visual-frame/image/{frame_id}"

        perception = build_structured_visual_perception(
            frame_id=frame_id,
            source=source,
            width=width,
            height=height,
            slide_title=slide_title,
            caption=caption,
            blackboard=None,
        )
        dto = LectureVisualFrameDTO(
            frame_id=frame_id,
            seq=self._seq,
            source=source,  # type: ignore[arg-type]
            mime_type=mime_type,
            width=width,
            height=height,
            byte_size=len(raw_bytes) if raw_bytes else 0,
            image_url=servable_url,
            slide_title=slide_title,
            caption=caption,
            round_index=round_index,
            step_index=step_index,
            updated_at=time.time(),
            frame_hash=frame_hash,
            visual_perception=perception,
        )
        stored = self._put(StoredVisualFrame(dto=dto, raw_bytes=raw_bytes, remote_url=remote_url))

        if is_bridge:
            self._bridge_frame_id = frame_id
            self._override_source = source
            self._override_round_index = round_index
        if session_id:
            self._session_frames[session_id] = frame_id
        return stored

    def sync_from_teacher_state(
        self,
        *,
        state: dict[str, Any],
        blackboard: BlackboardState,
        round_index: int,
        step_index: int,
        total_steps: int,
        question: str,
    ) -> tuple[StoredVisualFrame, bool]:
        """Synchronize live lecture image directly from Teacher 8000 state (either real image field or rendered SVG)."""
        round_info = state.get("round", {}) if isinstance(state.get("round"), dict) else {}
        course = state.get("course", {}) if isinstance(state.get("course"), dict) else {}

        # Respect active live screen-capture stream, or manual teacher push on the SAME round
        current = self.get_bridge_frame()
        if current is not None and self._override_source == "screen_capture":
            return current, False
        if (
            current is not None
            and self._override_source == "teacher_push"
            and self._override_round_index == round_index
        ):
            return current, False

        # Round changed -> release previous manual round override so Teacher's new slide automatically displays
        if self._override_source == "teacher_push" and self._override_round_index != round_index:
            self.clear_bridge_override()

        # 1) Auto-detect real image URL / base64 if future Teacher backend emits it!
        candidate_data_url = (
            round_info.get("imageBase64")
            or round_info.get("boardImageBase64")
            or round_info.get("slideImageBase64")
            or state.get("boardImageBase64")
        )
        candidate_url = (
            round_info.get("imageUrl")
            or round_info.get("boardImageUrl")
            or round_info.get("slideImageUrl")
            or round_info.get("image_url")
            or state.get("boardImageUrl")
            or state.get("slideImageUrl")
        )
        if candidate_data_url or candidate_url:
            data_url_str = str(candidate_data_url) if candidate_data_url else None
            if data_url_str and not data_url_str.startswith("data:image/"):
                data_url_str = f"data:image/png;base64,{data_url_str}"
            prev_hash = current.dto.frame_hash if current else ""
            stored = self.push_frame(
                image_data_url=data_url_str,
                image_url=str(candidate_url) if candidate_url else None,
                slide_title=blackboard.title,
                caption=blackboard.visual_summary,
                source="teacher_api_image",
                round_index=round_index,
                step_index=step_index,
                is_bridge=True,
            )
            self._override_source = None
            stored.blackboard_snapshot = blackboard
            return stored, stored.dto.frame_hash != prev_hash

        # 2) Render crisp 960x540 lecture slide SVG matching Teacher 8000's current live blackboard!
        svg_bytes = render_teacher_board_svg(
            course_title=str(course.get("title") or "知之课堂"),
            board_title=blackboard.title,
            formulas=blackboard.formulas,
            lines=blackboard.lines,
            question=question,
            step_index=step_index,
            total_steps=total_steps,
            teacher_name=str(course.get("teacher") or "周老师"),
        )
        frame_hash = hashlib.sha256(svg_bytes).hexdigest()[:16]
        if current is not None and current.dto.frame_hash == frame_hash and current.dto.source == "teacher_state_rendered":
            return current, False

        self._seq += 1
        frame_id = f"vf_{self._seq:04d}_{uuid.uuid4().hex[:6]}"
        perception = build_structured_visual_perception(
            frame_id=frame_id,
            source="teacher_state_rendered",
            width=960,
            height=540,
            slide_title=blackboard.title,
            caption=blackboard.visual_summary,
            blackboard=blackboard,
        )
        dto = LectureVisualFrameDTO(
            frame_id=frame_id,
            seq=self._seq,
            source="teacher_state_rendered",
            mime_type="image/svg+xml",
            width=960,
            height=540,
            byte_size=len(svg_bytes),
            image_url=f"/api/bridge/zhizhi/visual-frame/image/{frame_id}",
            slide_title=blackboard.title,
            caption=blackboard.visual_summary,
            round_index=round_index,
            step_index=step_index,
            updated_at=time.time(),
            frame_hash=frame_hash,
            visual_perception=perception,
        )
        stored = self._put(
            StoredVisualFrame(dto=dto, raw_bytes=svg_bytes, remote_url=None, blackboard_snapshot=blackboard)
        )
        self._bridge_frame_id = frame_id
        return stored, True


visual_frame_store = VisualFrameStore()
