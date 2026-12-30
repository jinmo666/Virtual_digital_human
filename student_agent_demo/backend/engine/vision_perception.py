"""Multimodal Visual Perception & High-Res Lecture Slide Renderer for Student Agent Gym."""

from __future__ import annotations

import base64
import html
import json
import re
import struct
from typing import Any

from backend.engine.llm_client import LLMClient
from backend.schemas import BlackboardState, VisualPerceptionResult

LINE_COLORS = ("#ffd666", "#7dd3fc", "#f9a8d4")
_VISION_CACHE: dict[str, VisualPerceptionResult] = {}
_MAX_CACHE_ITEMS = 64


def parse_image_dimensions(raw_bytes: bytes, mime_type: str) -> tuple[int, int]:
    """Parse pixel width & height from PNG, JPEG, GIF, WebP, or SVG without third-party binary deps."""
    if not raw_bytes:
        return 0, 0
    mt = mime_type.lower()
    try:
        # PNG: 8-byte signature + IHDR chunk (width, height at bytes 16..24)
        if "png" in mt or raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
            if len(raw_bytes) >= 24:
                w, h = struct.unpack(">II", raw_bytes[16:24])
                return int(w), int(h)

        # GIF: bytes 6..10 little-endian width, height
        if "gif" in mt or raw_bytes[:6] in (b"GIF87a", b"GIF89a"):
            if len(raw_bytes) >= 10:
                w, h = struct.unpack("<HH", raw_bytes[6:10])
                return int(w), int(h)

        # JPEG: scan SOF0..SOF3 markers
        if "jpeg" in mt or "jpg" in mt or raw_bytes[:2] == b"\xff\xd8":
            idx = 2
            n = len(raw_bytes)
            while idx + 4 < n:
                if raw_bytes[idx] != 0xFF:
                    break
                marker = raw_bytes[idx + 1]
                idx += 2
                if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                    continue
                if idx + 2 > n:
                    break
                seg_len = struct.unpack(">H", raw_bytes[idx : idx + 2])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3) and idx + 7 < n:
                    h, w = struct.unpack(">HH", raw_bytes[idx + 3 : idx + 7])
                    return int(w), int(h)
                if seg_len < 2:
                    break
                idx += seg_len

        # WebP: RIFF....WEBP + VP8 / VP8L / VP8X
        if "webp" in mt or (raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"):
            chunk = raw_bytes[12:16]
            if chunk == b"VP8X" and len(raw_bytes) >= 30:
                w = 1 + int.from_bytes(raw_bytes[24:27], "little")
                h = 1 + int.from_bytes(raw_bytes[27:30], "little")
                return w, h
            if chunk == b"VP8 " and len(raw_bytes) >= 30:
                w, h = struct.unpack("<HH", raw_bytes[26:30])
                return w & 0x3FFF, h & 0x3FFF
            if chunk == b"VP8L" and len(raw_bytes) >= 25:
                bits = struct.unpack("<I", raw_bytes[21:25])[0]
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1

        # SVG: read width/height or viewBox
        if "svg" in mt or b"<svg" in raw_bytes[:512].lower():
            text = raw_bytes[:1024].decode("utf-8", errors="ignore")
            vb = re.search(r'viewBox=["\']\s*[\d.\-]+\s+[\d.\-]+\s+([\d.]+)\s+([\d.]+)\s*["\']', text)
            if vb:
                return int(float(vb.group(1))), int(float(vb.group(2)))
            mw = re.search(r'\bwidth=["\']([\d.]+)', text)
            mh = re.search(r'\bheight=["\']([\d.]+)', text)
            if mw and mh:
                return int(float(mw.group(1))), int(float(mh.group(1)))
    except Exception:
        pass
    return 0, 0


def decode_data_url(data_url: str) -> tuple[bytes, str]:
    """Decode a data:image/...;base64,... URL into (raw_bytes, mime_type)."""
    match = re.match(r"^data:(image/[a-zA-Z0-9.+-]+)(?:;charset=[^;]+)?;base64,(.+)$", data_url.strip(), flags=re.DOTALL)
    if not match:
        raise ValueError("image_data_url 格式不合法，需为 data:image/png|jpeg|webp|svg+xml;base64,... 格式。")
    mime = match.group(1).lower()
    b64 = re.sub(r"\s+", "", match.group(2))
    raw = base64.b64decode(b64)
    if not raw:
        raise ValueError("上传的讲课图片数据为空。")
    if len(raw) > 4_500_000:
        raise ValueError("单张讲课图片不能超过 4.5MB。")
    return raw, mime


def _clip_line_segment(k: float, b: float) -> tuple[tuple[float, float], tuple[float, float]] | None:
    x_min, x_max = -5.0, 5.0
    y_min, y_max = -5.2, 5.2
    a, z = x_min, x_max
    if k > 0:
        if k * a + b > y_max:
            a = (y_max - b) / k
        if k * z + b < y_min:
            z = (y_min - b) / k
        if k * a + b < y_min:
            a = (y_min - b) / k
        if k * z + b > y_max:
            z = (y_max - b) / k
    elif k < 0:
        if k * a + b < y_min:
            a = (y_min - b) / k
        if k * z + b > y_max:
            z = (y_max - b) / k
        if k * a + b > y_max:
            a = (y_max - b) / k
        if k * z + b < y_min:
            z = (y_min - b) / k
    else:
        if b > y_max or b < y_min:
            return None
    if z <= a:
        return None
    # Coordinate viewport box: x in [560..910], y in [95..445], center (735, 270), scale 32px/unit
    cx, cy, scale = 735.0, 270.0, 32.0
    p1 = (cx + a * scale, cy - (k * a + b) * scale)
    p2 = (cx + z * scale, cy - (k * z + b) * scale)
    return p1, p2


def _wrap_text(text: str, width: int = 24, max_lines: int = 3) -> list[str]:
    clean = " ".join((text or "").split())
    if not clean:
        return []
    lines: list[str] = []
    cur = ""
    for ch in clean:
        cur += ch
        if len(cur) >= width:
            lines.append(cur)
            cur = ""
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(clean) > sum(len(x) for x in lines) and lines:
        lines[-1] = lines[-1][:-1] + "…"
    return lines


def render_teacher_board_svg(
    *,
    course_title: str,
    board_title: str,
    formulas: list[str],
    lines: list[list[float]],
    question: str,
    step_index: int = 1,
    total_steps: int = 5,
    teacher_name: str = "周老师",
) -> bytes:
    """Render a crisp 960x540 (16:9) live lecture slide SVG matching Zhizhi Teacher's blackboard."""
    esc = html.escape
    has_graph = bool(lines)

    # Grid lines inside coordinate canvas (560..910, 95..445)
    grid_parts: list[str] = []
    if has_graph:
        cx, cy, scale = 735, 270, 32
        for i in range(-5, 6):
            gx = cx + i * scale
            gy = cy - i * scale
            if i != 0:
                grid_parts.append(f'<line x1="{gx}" y1="100" x2="{gx}" y2="440" stroke="#2d5a46" stroke-width="1" />')
                grid_parts.append(f'<line x1="565" y1="{gy}" x2="905" y2="{gy}" stroke="#2d5a46" stroke-width="1" />')
        # Axes
        grid_parts.append(f'<line x1="{cx}" y1="98" x2="{cx}" y2="442" stroke="#86efac" stroke-width="2" />')
        grid_parts.append(f'<line x1="562" y1="{cy}" x2="908" y2="{cy}" stroke="#86efac" stroke-width="2" />')
        grid_parts.append(f'<polygon points="{cx},92 {cx-6},104 {cx+6},104" fill="#86efac" />')
        grid_parts.append(f'<polygon points="914,{cy} 902,{cy-6} 902,{cy+6}" fill="#86efac" />')
        grid_parts.append(f'<text x="{cx+10}" y="108" fill="#a7f3d0" font-size="14" font-weight="700">y</text>')
        grid_parts.append(f'<text x="896" y="{cy-10}" fill="#a7f3d0" font-size="14" font-weight="700">x</text>')
        grid_parts.append(f'<text x="{cx+6}" y="{cy+16}" fill="#a7f3d0" font-size="12">O</text>')

        for idx, pair in enumerate(lines[:3]):
            if len(pair) < 2:
                continue
            k, b = float(pair[0]), float(pair[1])
            seg = _clip_line_segment(k, b)
            color = LINE_COLORS[idx % len(LINE_COLORS)]
            if seg:
                (x1, y1), (x2, y2) = seg
                grid_parts.append(
                    f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                    f'stroke="{color}" stroke-width="3.4" stroke-linecap="round" />'
                )
            # Highlight y-intercept dot (0, b) if inside range
            if -5.0 <= b <= 5.0:
                iy = cy - b * scale
                grid_parts.append(f'<circle cx="{cx}" cy="{iy:.1f}" r="4.5" fill="{color}" stroke="#0f291e" stroke-width="1.5" />')
                lbl_b = int(b) if b == int(b) else b
                grid_parts.append(
                    f'<text x="{cx+9}" y="{iy+4:.1f}" fill="{color}" font-size="12" font-weight="700">(0,{lbl_b})</text>'
                )

    # Formula chips on left side
    formula_parts: list[str] = []
    fy = 165
    for idx, f_text in enumerate(formulas[:4]):
        color = LINE_COLORS[idx % len(LINE_COLORS)] if has_graph and idx < len(lines) else "#e2e8f0"
        formula_parts.append(
            f'<rect x="44" y="{fy}" width="{470 if has_graph else 872}" height="44" rx="10" fill="rgba(255,255,255,0.10)" stroke="rgba(167,243,208,0.28)" />'
        )
        formula_parts.append(
            f'<text x="62" y="{fy+28}" fill="{color}" font-size="21" font-family="Consolas, Microsoft YaHei, sans-serif" font-weight="700">{esc(f_text[:46])}</text>'
        )
        fy += 54

    # Current question box at bottom-left
    q_lines = _wrap_text(question, width=25 if has_graph else 46, max_lines=3)
    q_text_svg = "".join(
        f'<text x="62" y="{424 + i * 24}" fill="#ffffff" font-size="17" font-family="Microsoft YaHei, sans-serif">{esc(line)}</text>'
        for i, line in enumerate(q_lines)
    )

    graph_panel = ""
    if has_graph:
        graph_panel = (
            '<rect x="548" y="84" width="374" height="374" rx="14" fill="rgba(0,0,0,0.24)" stroke="rgba(167,243,208,0.32)" />'
            + "".join(grid_parts)
            + '<text x="564" y="486" fill="#a7f3d0" font-size="13">同步坐标系板书图 · 自动镜像知之教师端(8000)</text>'
        )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540" viewBox="0 0 960 540">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#132e23" />
      <stop offset="100%" stop-color="#1c4534" />
    </linearGradient>
  </defs>
  <rect width="960" height="540" rx="16" fill="url(#bg)" />
  <rect x="16" y="16" width="928" height="508" rx="12" fill="none" stroke="#34d399" stroke-opacity="0.28" stroke-width="2" />

  <!-- Top lecture header -->
  <text x="44" y="54" fill="#a7f3d0" font-size="15" font-family="Microsoft YaHei, sans-serif" font-weight="700">{esc(course_title or "实时同步讲课板书")}</text>
  <rect x="748" y="32" width="174" height="30" rx="15" fill="rgba(16,185,129,0.24)" stroke="#6ee7b7" />
  <text x="835" y="52" text-anchor="middle" fill="#ecfdf5" font-size="13" font-family="Microsoft YaHei, sans-serif" font-weight="700">{esc(teacher_name)} · 阶段 {step_index}/{total_steps}</text>

  <!-- Main board title -->
  <text x="44" y="114" fill="#fde68a" font-size="30" font-family="Microsoft YaHei, sans-serif" font-weight="800">{esc((board_title or "当前讲课页面")[:26])}</text>
  <line x1="44" y1="132" x2="{514 if has_graph else 916}" y2="132" stroke="#6ee7b7" stroke-opacity="0.35" stroke-width="1.5" />

  <!-- Formulas / notes -->
  {"".join(formula_parts)}

  <!-- Teacher question callout -->
  <rect x="44" y="382" width="{470 if has_graph else 872}" height="114" rx="10" fill="rgba(0,0,0,0.30)" stroke="#fbbf24" stroke-opacity="0.55" />
  <rect x="44" y="382" width="6" height="114" rx="3" fill="#fbbf24" />
  <text x="62" y="402" fill="#fde68a" font-size="13" font-family="Microsoft YaHei, sans-serif" font-weight="700">当前板书提问</text>
  {q_text_svg}

  <!-- Coordinate graph panel -->
  {graph_panel}
</svg>"""
    return svg.encode("utf-8")


def build_sample_lecture_slide_svg(subject: str, topic_name: str) -> tuple[bytes, str, str]:
    """Generate a crisp sample lecture diagram SVG for instant 1-click push testing."""
    if "物理" in subject or "牛顿" in topic_name or "力" in topic_name:
        title = "斜面阻力对比实验示意板书图"
        caption = "板书图展示小车从同一高度斜面滑下：毛巾表面粗糙滑行最近、棉布次之、光滑木板阻力最小滑行最远；虚线推导：若完全光滑无阻力将保持匀速直线运动。"
        svg = render_teacher_board_svg(
            course_title="八年级物理 · 斜面理想实验图",
            board_title=title,
            formulas=[
                "1. 毛巾表面：摩擦力大 → 滑行距离短",
                "2. 棉布表面：摩擦力中 → 滑行距离较远",
                "3. 光滑木板：摩擦力小 → 滑行距离最远",
                "推论：阻力 = 0 → 永远匀速直线运动",
            ],
            lines=[],
            question="结合板书图中的三条滑行轨迹对比，如果水平面完全光滑没有阻力，小车会停下来吗？",
            step_index=2,
            total_steps=4,
            teacher_name="物理讲师",
        )
        return svg, title, caption

    title = "双线对照讲课板书图：y=2x+1 与 y=2x+3"
    caption = "板书坐标系中画出两条平行直线：黄色直线 y=2x+1 经过 (0,1) 与 (1,3)，蓝色直线 y=2x+3 经过 (0,3) 与 (1,5)；两条直线斜率 k 都是 2、倾斜程度完全相同，y=2x+3 整体位于 y=2x+1 上方 2 个单位（沿 y 轴向上平移）。"
    svg = render_teacher_board_svg(
        course_title="八年级数学 · 实时推送课件图",
        board_title=title,
        formulas=[
            "黄线：y = 2x + 1   经过 (0,1)、(1,3)",
            "蓝线：y = 2x + 3   经过 (0,3)、(1,5)",
            "斜率 k 均为 2（变化量相同）→ 互相平行",
            "截距 b：1 → 3，沿 y 轴向上平移 2 格",
        ],
        lines=[[2, 1], [2, 3]],
        question="仔细看当前课件图里的黄线和蓝线：它们与 y 轴的交点分别是多少？b 变大时直线是向上移还是向右移？",
        step_index=3,
        total_steps=5,
        teacher_name="课件推送",
    )
    return svg, title, caption


def _describe_lines_visually(lines: list[list[float]]) -> list[str]:
    elements: list[str] = []
    color_names = ("黄色直线", "浅蓝直线", "粉色直线")
    for idx, pair in enumerate(lines[:3]):
        if len(pair) < 2:
            continue
        k, b = float(pair[0]), float(pair[1])
        cname = color_names[idx % len(color_names)]
        trend = "从左下向右上倾斜（递增）" if k > 0 else ("从左上向右下倾斜（递减）" if k < 0 else "水平直线")
        b_lbl = int(b) if b == int(b) else b
        k_lbl = int(k) if k == int(k) else k
        elements.append(f"坐标系中绘有{cname}（y={k_lbl}x+{b_lbl}），{trend}，与 y 轴交于 (0, {b_lbl})")
    if len(lines) >= 2 and abs(float(lines[0][0]) - float(lines[1][0])) < 1e-6:
        elements.append("两条直线倾斜程度完全一致、彼此平行，仅在 y 轴方向存在上下位置差")
    return elements


def build_structured_visual_perception(
    *,
    frame_id: str,
    source: str,
    width: int,
    height: int,
    slide_title: str,
    caption: str,
    blackboard: BlackboardState | None = None,
) -> VisualPerceptionResult:
    """Build deterministic student-perspective visual observation when pixel VLM is not configured."""
    dim_label = f"{width}×{height}" if width > 0 and height > 0 else "自适应画面"
    elements: list[str] = []
    extracted_parts: list[str] = []

    if slide_title:
        elements.append(f"讲课页面标题：{slide_title}")
        extracted_parts.append(slide_title)

    if blackboard is not None:
        if blackboard.formulas:
            elements.append("板书关键公式/要点：" + "；".join(blackboard.formulas[:4]))
            extracted_parts.extend(blackboard.formulas[:4])
        if blackboard.lines:
            elements.extend(_describe_lines_visually(blackboard.lines))

    if caption:
        elements.append(f"讲课画面内容标注：{caption[:220]}")
        extracted_parts.append(caption[:300])

    if not elements:
        elements.append(f"已实时接收到老师讲课画面图像（{dim_label}）")

    engine: str = "structured_sync" if source == "teacher_state_rendered" else "metadata_fallback"
    if caption:
        impression = f"我正看着老师屏幕上的讲课图片《{slide_title or '当前课件'}》：{caption[:110]}"
    elif blackboard and blackboard.lines:
        impression = f"我看到黑板坐标系里画了 {len(blackboard.lines)} 条直线和公式（{'、'.join(blackboard.formulas[:2])}），正在对照线的倾斜和交点位置。"
    else:
        impression = f"我正看着老师当前页面展示的《{slide_title or '讲课画面'}》（{dim_label}）。"

    confusion: list[str] = []
    if blackboard and blackboard.lines and len(blackboard.lines) >= 2:
        confusion.append("两条平行线在视觉上既像往上移又像往左移，容易看错平移方向")

    return VisualPerceptionResult(
        frame_id=frame_id,
        source=source,
        vision_engine=engine,  # type: ignore[arg-type]
        slide_title=slide_title or (blackboard.title if blackboard else ""),
        dimensions_label=dim_label,
        visible_elements=elements[:6],
        extracted_text=" | ".join(extracted_parts)[:400],
        student_visual_impression=impression[:220],
        visual_confusion_points=confusion,
    )


async def analyze_visual_frame(
    *,
    frame_id: str,
    frame_hash: str,
    source: str,
    mime_type: str,
    raw_bytes: bytes | None,
    remote_url: str | None,
    width: int,
    height: int,
    slide_title: str,
    caption: str,
    blackboard: BlackboardState | None,
    pack: dict[str, Any],
    llm: LLMClient,
) -> VisualPerceptionResult:
    """Analyze the current live lecture image with VLM (if configured) or structured sync fallback, cached by hash."""
    cache_key = f"{frame_hash}:{pack.get('scenario_id', '')}:{int(llm.has_vision_key)}"
    cached = _VISION_CACHE.get(cache_key)
    if cached is not None:
        return cached.model_copy(update={"frame_id": frame_id})

    fallback = build_structured_visual_perception(
        frame_id=frame_id,
        source=source,
        width=width,
        height=height,
        slide_title=slide_title,
        caption=caption,
        blackboard=blackboard,
    )

    # Pixel-level multimodal VLM analysis for real bitmap frames (PNG/JPEG/WebP/GIF or remote HTTPS image URL)
    is_bitmap_mime = mime_type.lower() in ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif")
    image_ref: str | None = None
    if is_bitmap_mime and raw_bytes:
        image_ref = f"data:{mime_type};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
    elif remote_url and remote_url.startswith(("http://", "https://")):
        image_ref = remote_url

    if llm.has_vision_key and image_ref:
        scope = pack.get("curriculum_scope", {})
        forbidden = pack.get("knowledge_boundary", {}).get("forbidden_unlearned_terms", [])
        sys_prompt = (
            f"你是虚拟学生视觉感知模块，正在以{scope.get('grade', '初中')}学生的视角观看老师当前讲课页面的截图或板书图片。\n"
            "请准确提取画面中真正展示的文字、公式、图形、坐标或实验现象，但绝不使用该学段未学超纲词："
            f"{', '.join(forbidden[:10])}。\n"
            "严格输出 JSON：\n"
            '{"slide_title": str, "visible_elements": [3~5条简短画面要素], "extracted_text": str, '
            '"student_visual_impression": "第一人称60字内学生看到的直观印象", "visual_confusion_points": [0~2条容易看混的视觉点]}'
        )
        user_content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": f"当前课题：{scope.get('topic_name', '')}；已知页面标题：{slide_title or '未知'}；补充标注：{caption or '无'}。请解析这张讲课画面：",
            },
            {"type": "image_url", "image_url": {"url": image_ref}},
        ]
        try:
            raw = await llm.chat(
                [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_content}],
                role_target="vision",
                temperature=0.2,
                max_tokens=360,
                json_mode=True,
                timeout_sec=30.0,
            )
            parsed = llm.extract_json(raw)
            vlm_res = VisualPerceptionResult(
                frame_id=frame_id,
                source=source,
                vision_engine="vlm_pixel",
                slide_title=str(parsed.get("slide_title") or slide_title or fallback.slide_title)[:100],
                dimensions_label=fallback.dimensions_label,
                visible_elements=[str(x)[:120] for x in (parsed.get("visible_elements") or fallback.visible_elements)][:6],
                extracted_text=str(parsed.get("extracted_text") or fallback.extracted_text)[:500],
                student_visual_impression=str(parsed.get("student_visual_impression") or fallback.student_visual_impression)[:220],
                visual_confusion_points=[str(x)[:120] for x in (parsed.get("visual_confusion_points") or [])][:3],
            )
            if len(_VISION_CACHE) >= _MAX_CACHE_ITEMS:
                _VISION_CACHE.pop(next(iter(_VISION_CACHE)))
            _VISION_CACHE[cache_key] = vlm_res
            return vlm_res
        except Exception:
            pass

    if len(_VISION_CACHE) >= _MAX_CACHE_ITEMS:
        _VISION_CACHE.pop(next(iter(_VISION_CACHE)))
    _VISION_CACHE[cache_key] = fallback
    return fallback
