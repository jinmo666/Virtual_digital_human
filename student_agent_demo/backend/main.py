"""FastAPI entrypoint for the Student Agent Simulation Service (port 8001) & Real-Time Zhizhi Bridge."""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from typing import Any, Generator

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from backend.config import load_settings
from backend.database import SessionLocal, init_db
from backend.engine.llm_client import LLMClient
from backend.engine.teacher_adapter import ZhizhiBridgeError, ZhizhiDemoAdapter
from backend.engine.vision_perception import analyze_visual_frame, build_sample_lecture_slide_svg
from backend.schemas import (
    BridgeEndClassRequest,
    BridgeLiveStatus,
    BridgeSyncResetRequest,
    EnvResetRequest,
    EnvStepRequest,
    EnvStepResponse,
    LectureVisualFrameDTO,
    ScenarioGenerateRequest,
    ScenarioSummary,
    SessionReportResponse,
    SessionSnapshotResponse,
    SessionTerminateRequest,
    StandaloneStepRequest,
    VisualFramePushRequest,
    ZhizhiBridgeStepRequest,
)
from backend.services.bridge_realtime import BridgeConflictError, bridge_hub
from backend.services.scenario_service import (
    delete_scenario,
    generate_and_save_scenario,
    get_scenario_pack,
    list_scenarios,
    seed_builtin_scenarios,
)
from backend.services.session_service import SessionService, SessionTerminatedError
from backend.services.visual_frame_store import visual_frame_store


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with SessionLocal() as db:
        seed_builtin_scenarios(db)
    yield


app = FastAPI(
    title="虚拟学生智能体仿真服务 (Student Agent Gym)",
    version="0.2.0",
    description="独立学生端仿真与 Teacher Gym 训练环境，支持标准 /api/env/* 训练接口与知之课堂实时双盲双向联通。",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_service() -> SessionService:
    return SessionService(load_settings())


@app.get("/api/health")
async def health() -> dict[str, Any]:
    settings = load_settings()
    llm = LLMClient(settings)
    adapter = ZhizhiDemoAdapter(settings.teacher_demo_url)
    teacher_ok, teacher_info, teacher_rtt = await adapter.probe_with_rtt()
    return {
        "ok": True,
        "service": "student-agent-gym",
        "llmReady": llm.has_live_key,
        "llmSource": settings.llm_source,
        "llmModel": settings.llm_model,
        "speakerModel": settings.speaker_model,
        "visionReady": llm.has_vision_key,
        "visionModel": settings.vision_model if llm.has_vision_key else None,
        "teacherDemoUrl": settings.teacher_demo_url,
        "teacherDemoConnected": teacher_ok,
        "teacherDemoRttMs": teacher_rtt,
        "teacherDemoScenario": teacher_info.get("classroomScenario") if teacher_ok else None,
        "databaseBackend": settings.database_url.split("://", 1)[0],
    }


# ------------------------------------------------------------------------------
# Curriculum Scenario Library & Dynamic Generator (Any Grade / Timeframe / Subject)
# ------------------------------------------------------------------------------
@app.get("/api/scenarios", response_model=list[ScenarioSummary])
def api_list_scenarios(db: Session = Depends(get_db)) -> list[ScenarioSummary]:
    return list_scenarios(db)


@app.get("/api/scenarios/{scenario_id}")
def api_get_scenario(scenario_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return get_scenario_pack(db, scenario_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@app.post("/api/scenarios/generate", response_model=ScenarioSummary)
async def api_generate_scenario(
    req: ScenarioGenerateRequest,
    db: Session = Depends(get_db),
) -> ScenarioSummary:
    return await generate_and_save_scenario(db, load_settings(), req)


@app.delete("/api/scenarios/{scenario_id}")
def api_delete_scenario(scenario_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        delete_scenario(db, scenario_id)
        return {"ok": True, "deleted": scenario_id}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


# ------------------------------------------------------------------------------
# Standard Gym Training API (for Teacher Model Training / Batch Rollout / RL)
# ------------------------------------------------------------------------------
@app.post("/api/env/reset", response_model=SessionSnapshotResponse)
def env_reset(
    req: EnvResetRequest,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> SessionSnapshotResponse:
    try:
        return service.create_session(db, req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@app.post("/api/env/step", response_model=EnvStepResponse)
async def env_step(
    req: EnvStepRequest,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> EnvStepResponse:
    try:
        return await service.env_step(db, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except SessionTerminatedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.post("/api/env/session/{session_id}/terminate", response_model=SessionSnapshotResponse)
async def env_terminate_session(
    session_id: str,
    req: SessionTerminateRequest,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> SessionSnapshotResponse:
    try:
        return await service.terminate_session(db, session_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@app.get("/api/env/session/{session_id}", response_model=SessionSnapshotResponse)
async def env_session(
    session_id: str,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> SessionSnapshotResponse:
    try:
        return await service.get_snapshot(db, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@app.get("/api/env/report/{session_id}", response_model=SessionReportResponse)
def env_report(
    session_id: str,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> SessionReportResponse:
    try:
        return service.build_report(db, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


# ------------------------------------------------------------------------------
# Standalone Workbench Mode (built-in MockTeacher or Manual Teacher Input)
# ------------------------------------------------------------------------------
@app.post("/api/standalone/step", response_model=SessionSnapshotResponse)
async def standalone_step(
    req: StandaloneStepRequest,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> SessionSnapshotResponse:
    try:
        return await service.standalone_step(db, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except SessionTerminatedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


# ------------------------------------------------------------------------------
# Real-Time Bidirectional Bridge to Virtual_digital_human (http://127.0.0.1:8000)
# ------------------------------------------------------------------------------
@app.get("/api/bridge/zhizhi/status", response_model=BridgeLiveStatus)
async def bridge_zhizhi_status() -> BridgeLiveStatus:
    return await bridge_hub.fetch_live_status(load_settings().teacher_demo_url)


@app.get("/api/bridge/zhizhi/events")
async def bridge_zhizhi_events(session_id: str | None = Query(default=None)) -> StreamingResponse:
    settings = load_settings()
    return StreamingResponse(
        bridge_hub.event_stream(settings.teacher_demo_url, session_id=session_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/bridge/zhizhi/sync-reset", response_model=SessionSnapshotResponse)
async def bridge_zhizhi_sync_reset(
    req: BridgeSyncResetRequest,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> SessionSnapshotResponse:
    try:
        return await service.sync_reset_bridge(db, req)
    except BridgeConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ZhizhiBridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@app.post("/api/bridge/zhizhi/step", response_model=SessionSnapshotResponse)
async def bridge_zhizhi_step(
    req: ZhizhiBridgeStepRequest,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> SessionSnapshotResponse:
    try:
        return await service.zhizhi_bridge_step(db, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except SessionTerminatedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BridgeConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ZhizhiBridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@app.post("/api/bridge/zhizhi/next-round")
async def bridge_zhizhi_next_round() -> dict[str, Any]:
    adapter = ZhizhiDemoAdapter(load_settings().teacher_demo_url)
    try:
        lock = bridge_hub.acquire_or_conflict()
        async with lock:
            state = await adapter.next_round()
            status = adapter.extract_bridge_status(state)
            evt = adapter.extract_public_teacher_event(state)
            stored_vf, vf_changed = visual_frame_store.sync_from_teacher_state(
                state=state,
                blackboard=evt.blackboard,
                round_index=status.round_index,
                step_index=status.step_index,
                total_steps=status.total_steps,
                question=status.question or status.latest_teacher_text,
            )
            status.has_visual_frame = True
            status.visual_frame_id = stored_vf.dto.frame_id
            status.visual_source = stored_vf.dto.source
            await bridge_hub.publish("bridge_status", status.model_dump())
            if vf_changed:
                await bridge_hub.publish("visual_frame_updated", stored_vf.dto.model_dump())
            return {"ok": True, "bridge_live": status.model_dump(), "visual_frame": stored_vf.dto.model_dump()}
    except BridgeConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ZhizhiBridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


# ------------------------------------------------------------------------------
# Real-Time Lecture Visual Frame Sync (Teacher Page Images / PPT Slides / Live Capture)
# ------------------------------------------------------------------------------
@app.get("/api/bridge/zhizhi/visual-frame/current", response_model=LectureVisualFrameDTO | None)
async def bridge_get_current_visual_frame(
    session_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> LectureVisualFrameDTO | None:
    if session_id:
        try:
            rec = service.get_session_record(db, session_id)
            stored = visual_frame_store.get_session_frame(rec.id, rec.mode)
            if stored is not None:
                return stored.dto
        except KeyError:
            pass
    stored = visual_frame_store.get_bridge_frame()
    if stored is None:
        # Try fetching latest Teacher 8000 state on demand to render the live slide immediately
        await bridge_hub.fetch_live_status(load_settings().teacher_demo_url)
        stored = visual_frame_store.get_bridge_frame()
    return stored.dto if stored else None


@app.get("/api/bridge/zhizhi/visual-frame/image/{frame_id}")
def bridge_get_visual_frame_image(frame_id: str) -> Response:
    stored = visual_frame_store.get_frame(frame_id)
    if stored is None or stored.raw_bytes is None:
        raise HTTPException(status_code=404, detail=f"未找到讲课画面帧: {frame_id}")
    return Response(
        content=stored.raw_bytes,
        media_type=stored.dto.mime_type,
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.post("/api/bridge/zhizhi/visual-frame", response_model=LectureVisualFrameDTO)
async def bridge_push_visual_frame(
    req: VisualFramePushRequest,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> LectureVisualFrameDTO:
    settings = load_settings()
    is_bridge = True
    scenario_id = "math_g8_linear"
    round_index = req.round_index if req.round_index is not None else 0
    step_index = req.step_index if req.step_index is not None else round_index + 1

    if req.session_id:
        try:
            rec = service.get_session_record(db, req.session_id)
            is_bridge = rec.mode == "zhizhi_bridge"
            scenario_id = rec.scenario_id
            if req.round_index is None:
                round_index = rec.current_round_index
                step_index = round_index + 1
        except KeyError:
            pass

    if is_bridge and req.round_index is None:
        cur_bridge = visual_frame_store.get_bridge_frame()
        if cur_bridge is not None:
            round_index = cur_bridge.dto.round_index
            step_index = cur_bridge.dto.step_index

    try:
        stored = visual_frame_store.push_frame(
            image_data_url=req.image_data_url,
            image_url=req.image_url,
            slide_title=req.slide_title.strip(),
            caption=req.caption.strip(),
            source=req.source,
            round_index=round_index,
            step_index=step_index,
            session_id=req.session_id,
            is_bridge=is_bridge,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    # Immediately run visual perception (VLM pixel analysis if configured, else structured sync)
    try:
        pack = get_scenario_pack(db, scenario_id)
    except FileNotFoundError:
        pack = {"scenario_id": scenario_id, "curriculum_scope": {}, "knowledge_boundary": {}}

    vp = await analyze_visual_frame(
        frame_id=stored.dto.frame_id,
        frame_hash=stored.dto.frame_hash,
        source=stored.dto.source,
        mime_type=stored.dto.mime_type,
        raw_bytes=stored.raw_bytes,
        remote_url=stored.remote_url,
        width=stored.dto.width,
        height=stored.dto.height,
        slide_title=stored.dto.slide_title,
        caption=stored.dto.caption,
        blackboard=None,
        pack=pack,
        llm=LLMClient(settings),
    )
    visual_frame_store.update_perception(stored.dto.frame_id, vp)
    if is_bridge:
        await bridge_hub.publish("visual_frame_updated", stored.dto.model_dump())
    return stored.dto


@app.post("/api/bridge/zhizhi/visual-frame/sample", response_model=LectureVisualFrameDTO)
async def bridge_push_sample_visual_frame(
    session_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> LectureVisualFrameDTO:
    """One-click helper that pushes a realistic lecture diagram image through the standard push pipeline."""
    subject = "数学"
    topic_name = "一次函数"
    if session_id:
        try:
            rec = service.get_session_record(db, session_id)
            pack = get_scenario_pack(db, rec.scenario_id)
            scope = pack.get("curriculum_scope", {})
            subject = str(scope.get("subject") or subject)
            topic_name = str(scope.get("topic_name") or topic_name)
        except Exception:
            pass
    svg_bytes, title, caption = build_sample_lecture_slide_svg(subject, topic_name)
    data_url = f"data:image/svg+xml;base64,{base64.b64encode(svg_bytes).decode('ascii')}"
    return await bridge_push_visual_frame(
        VisualFramePushRequest(
            image_data_url=data_url,
            slide_title=title,
            caption=caption,
            source="teacher_push",
            session_id=session_id,
        ),
        db=db,
        service=service,
    )


@app.delete("/api/bridge/zhizhi/visual-frame")
async def bridge_clear_visual_frame_override() -> dict[str, Any]:
    """Clear manual image push / screen-capture override and snap back to Teacher 8000 auto-sync."""
    visual_frame_store.clear_bridge_override()
    status = await bridge_hub.fetch_live_status(load_settings().teacher_demo_url)
    stored = visual_frame_store.get_bridge_frame()
    if stored is not None:
        await bridge_hub.publish("visual_frame_updated", stored.dto.model_dump())
    return {
        "ok": True,
        "bridge_live": status.model_dump(),
        "visual_frame": stored.dto.model_dump() if stored else None,
    }


@app.post("/api/bridge/zhizhi/end-class")
async def bridge_zhizhi_end_class(
    req: BridgeEndClassRequest | None = None,
    db: Session = Depends(get_db),
    service: SessionService = Depends(get_service),
) -> dict[str, Any]:
    adapter = ZhizhiDemoAdapter(load_settings().teacher_demo_url)
    try:
        lock = bridge_hub.acquire_or_conflict()
        async with lock:
            state = await adapter.end_class()
            status = adapter.extract_bridge_status(state)
            if req and req.session_id:
                try:
                    rec = service.get_session_record(db, req.session_id)
                    if rec.status == "active":
                        rec.status = "ended_by_teacher"
                        db.commit()
                    bridge_hub.mark_session_terminated(rec.id, rec.status)
                except KeyError:
                    pass
            await bridge_hub.publish("bridge_status", status.model_dump())
            await bridge_hub.publish("teacher_ended", {"ended": True, "session_id": req.session_id if req else None})
            evaluation: dict[str, Any] | None = None
            try:
                evaluation = await adapter.fetch_evaluation()
            except Exception:
                pass
            return {"ok": True, "bridge_live": status.model_dump(), "teacher_evaluation": evaluation}
    except BridgeConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ZhizhiBridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@app.post("/api/bridge/zhizhi/reset-teacher")
async def bridge_zhizhi_reset_teacher() -> dict[str, Any]:
    adapter = ZhizhiDemoAdapter(load_settings().teacher_demo_url)
    try:
        lock = bridge_hub.acquire_or_conflict()
        async with lock:
            state = await adapter.reset_teacher()
            status = adapter.extract_bridge_status(state)
            await bridge_hub.publish("bridge_status", status.model_dump())
            return {"ok": True, "bridge_live": status.model_dump()}
    except BridgeConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ZhizhiBridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
