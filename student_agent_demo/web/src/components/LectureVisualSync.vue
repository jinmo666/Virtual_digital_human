<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { api } from '../api';
import type { BridgeLiveStatus, LectureVisualFrameDTO, SessionSnapshot } from '../types';

const props = defineProps<{
  snapshot: SessionSnapshot;
  visualFrame: LectureVisualFrameDTO | null;
  bridgeLive: BridgeLiveStatus | null;
  busy: boolean;
  autoLoopActive: boolean;
}>();

const emit = defineEmits<{
  (e: 'frame-updated', frame: LectureVisualFrameDTO | null): void;
  (e: 'next-stage'): void;
  (e: 'error', message: string): void;
  (e: 'notice', message: string): void;
}>();

const fileInputRef = ref<HTMLInputElement>();
const zoomDialogRef = ref<HTMLDialogElement>();
const dialogAttrs: Record<string, string> = { closedby: 'any' };

const uploading = ref(false);
const capturing = ref(false);
const captureFramesSent = ref(0);

let mediaStream: MediaStream | null = null;
let captureVideo: HTMLVideoElement | null = null;
let captureTimer: number | undefined;
let lastFrameSignature = '';

const LINE_COLORS = ['#ffd666', '#7dd3fc', '#f9a8d4'];

function computeLinePoints(k: number, b: number): [number, number][] {
  const f = (x: number) => k * x + b;
  let a = -5;
  let z = 5;
  const yMin = -5.5;
  const yMax = 5.5;
  if (k > 0) {
    if (f(a) > yMax) a = (yMax - b) / k;
    if (f(z) < yMin) z = (yMin - b) / k;
  } else if (k < 0) {
    if (f(a) < yMin) a = (yMin - b) / k;
    if (f(z) > yMax) z = (yMax - b) / k;
  }
  if (z <= a) return [];
  const toPx = (x: number, y: number): [number, number] => [75 + x * 12, 65 - y * 10];
  return [toPx(a, f(a)), toPx(z, f(z))];
}

const showCoordinateGraph = computed(() => {
  const mode = props.snapshot.current_round.board_mode || props.snapshot.scenario.board_mode;
  return mode === 'coordinate_graph';
});

const plottedLines = computed(() => {
  const raw = props.snapshot.current_round.lines || [];
  return raw.map(([k, b], idx) => ({
    color: LINE_COLORS[idx % LINE_COLORS.length],
    pts: computeLinePoints(k, b),
  }));
});

const SOURCE_LABELS: Record<string, string> = {
  teacher_state_rendered: '教师端实时同步',
  teacher_api_image: '教师原图直推',
  screen_capture: '窗口实时捕获',
  teacher_push: '外部课件图',
};

const sourceLabel = computed(() => {
  if (!props.visualFrame) return '结构化板书';
  return SOURCE_LABELS[props.visualFrame.source] || props.visualFrame.source;
});

const sessionEnded = computed(
  () =>
    props.snapshot.status !== 'active' ||
    (props.snapshot.mode === 'zhizhi_bridge' && Boolean(props.bridgeLive?.ended)),
);

const atLastStage = computed(() => {
  const step = props.bridgeLive?.step_index ?? props.snapshot.current_round.step_index;
  const total = props.bridgeLive?.total_steps ?? props.snapshot.current_round.total_steps;
  return step >= total;
});

const canRestoreTeacherSync = computed(
  () =>
    props.snapshot.mode === 'zhizhi_bridge' &&
    props.visualFrame !== null &&
    (props.visualFrame.source === 'teacher_push' || props.visualFrame.source === 'screen_capture'),
);

function openZoom(): void {
  const el = zoomDialogRef.value;
  if (!el || el.open || !props.visualFrame) return;
  el.showModal();
}

function triggerFilePick(): void {
  fileInputRef.value?.click();
}

async function handleFileSelected(ev: Event): Promise<void> {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!file) return;
  if (!file.type.startsWith('image/')) {
    emit('error', '请选择 PNG / JPG / WebP / SVG 格式的讲课图片。');
    return;
  }

  uploading.value = true;
  try {
    const dataUrl = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => reject(new Error('读取本地图片失败'));
      reader.readAsDataURL(file);
    });
    const pushed = await api.pushVisualFrame({
      image_data_url: dataUrl,
      slide_title: file.name.replace(/\.[^.]+$/, ''),
      caption: '',
      source: 'teacher_push',
      session_id: props.snapshot.session_id,
    });
    emit('frame-updated', pushed);
    emit('notice', `已同步讲课图片《${pushed.slide_title || file.name}》（${pushed.width}×${pushed.height}）。`);
  } catch (err) {
    emit('error', (err as Error).message || '推送讲课图片失败');
  } finally {
    uploading.value = false;
  }
}

async function handlePushSampleSlide(): Promise<void> {
  uploading.value = true;
  try {
    const pushed = await api.pushSampleVisualFrame(props.snapshot.session_id);
    emit('frame-updated', pushed);
    emit('notice', `已推送示例课件图《${pushed.slide_title}》，已同步至学生视觉感知。`);
  } catch (err) {
    emit('error', (err as Error).message || '推送示例课件图失败');
  } finally {
    uploading.value = false;
  }
}

async function handleRestoreTeacherBoard(): Promise<void> {
  stopScreenCapture();
  uploading.value = true;
  try {
    const res = await api.clearVisualFrameOverride();
    emit('frame-updated', res.visual_frame);
    emit('notice', '已恢复同步知之教师端板书画面。');
  } catch (err) {
    emit('error', (err as Error).message || '恢复教师端画面同步失败');
  } finally {
    uploading.value = false;
  }
}

function computeFrameSignature(video: HTMLVideoElement): string {
  const probe = document.createElement('canvas');
  probe.width = 24;
  probe.height = 14;
  const ctx = probe.getContext('2d');
  if (!ctx) return '';
  ctx.drawImage(video, 0, 0, 24, 14);
  const px = ctx.getImageData(0, 0, 24, 14).data;
  const buckets: number[] = [];
  for (let i = 0; i < px.length; i += 16) {
    const lum = Math.round((px[i] * 0.3 + px[i + 1] * 0.59 + px[i + 2] * 0.11) / 24);
    buckets.push(lum);
  }
  return buckets.join(',');
}

async function captureAndPushOnce(force = false): Promise<void> {
  if (!captureVideo || captureVideo.readyState < 2 || uploading.value) return;
  const sig = computeFrameSignature(captureVideo);
  if (!force && sig && sig === lastFrameSignature) return;

  const vw = captureVideo.videoWidth || 960;
  const vh = captureVideo.videoHeight || 540;
  const maxW = 960;
  const scale = vw > maxW ? maxW / vw : 1;
  const cw = Math.max(160, Math.round(vw * scale));
  const ch = Math.max(90, Math.round(vh * scale));

  const canvas = document.createElement('canvas');
  canvas.width = cw;
  canvas.height = ch;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.drawImage(captureVideo, 0, 0, cw, ch);
  const dataUrl = canvas.toDataURL('image/jpeg', 0.78);

  uploading.value = true;
  try {
    const pushed = await api.pushVisualFrame({
      image_data_url: dataUrl,
      slide_title: '教师讲课窗口实时截帧',
      caption: '来自教师端讲课窗口的实时屏幕画面',
      source: 'screen_capture',
      session_id: props.snapshot.session_id,
    });
    lastFrameSignature = sig;
    captureFramesSent.value += 1;
    emit('frame-updated', pushed);
  } catch (err) {
    emit('error', (err as Error).message || '窗口截帧同步失败');
  } finally {
    uploading.value = false;
  }
}

async function startScreenCapture(): Promise<void> {
  if (capturing.value) {
    stopScreenCapture();
    return;
  }
  if (!navigator.mediaDevices?.getDisplayMedia) {
    emit('error', '当前浏览器不支持窗口画面捕获，请使用“上传图片”。');
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { ideal: 5, max: 10 } },
      audio: false,
    });
    mediaStream = stream;
    const video = document.createElement('video');
    video.srcObject = stream;
    video.muted = true;
    await video.play();
    captureVideo = video;
    capturing.value = true;
    captureFramesSent.value = 0;
    lastFrameSignature = '';

    const track = stream.getVideoTracks()[0];
    if (track) {
      track.addEventListener('ended', () => stopScreenCapture());
    }

    emit('notice', '已开启教师窗口实时截帧：画面翻页时自动同步到学生端。');
    await captureAndPushOnce(true);
    captureTimer = window.setInterval(() => {
      void captureAndPushOnce(false);
    }, 1500);
  } catch (err) {
    const name = (err as DOMException)?.name || '';
    if (name !== 'NotAllowedError' && name !== 'AbortError') {
      emit('error', (err as Error).message || '启动教师讲课窗口捕获失败');
    }
  }
}

function stopScreenCapture(): void {
  if (captureTimer !== undefined) {
    window.clearInterval(captureTimer);
    captureTimer = undefined;
  }
  if (mediaStream) {
    mediaStream.getTracks().forEach((t) => t.stop());
    mediaStream = null;
  }
  if (captureVideo) {
    captureVideo.srcObject = null;
    captureVideo = null;
  }
  if (capturing.value) {
    capturing.value = false;
    emit('notice', '已停止教师窗口画面捕获。');
  }
}

onMounted(() => {
  const el = zoomDialogRef.value;
  if (!el) return;
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const isOutside = (e: PointerEvent) => {
      const r = el.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    el.addEventListener('pointerdown', (e) => {
      pressedOutside = isOutside(e);
    });
    el.addEventListener('pointerup', (e) => {
      if (pressedOutside && isOutside(e)) el.close();
    });
  }
});

onBeforeUnmount(() => {
  stopScreenCapture();
});
</script>

<template>
  <section class="surface-card lecture-card" aria-label="教师讲课画面与同步板书">
    <div class="lecture-head">
      <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
        <h2 class="card-heading">讲课画面</h2>
        <span class="chip" :class="visualFrame ? 'chip-teal' : 'chip-neutral'">{{ sourceLabel }}</span>
        <span class="muted-meta">
          板书阶段 {{ snapshot.current_round.step_index }}/{{ snapshot.current_round.total_steps }}
        </span>
      </div>

      <div class="lecture-tools">
        <button
          type="button"
          class="btn btn-xs"
          :class="capturing ? 'btn-danger-soft' : 'btn-ghost'"
          :disabled="uploading && !capturing"
          title="捕获教师端标签页或数字人/PPT窗口画面"
          @click="startScreenCapture"
        >
          {{ capturing ? `停止捕获 (${captureFramesSent})` : '捕获窗口' }}
        </button>

        <button type="button" class="btn btn-ghost btn-xs" :disabled="uploading" @click="triggerFilePick">
          上传图片
        </button>

        <button type="button" class="btn btn-ghost btn-xs" :disabled="uploading" @click="handlePushSampleSlide">
          {{ uploading ? '同步中…' : '示例课件' }}
        </button>

        <button
          v-if="canRestoreTeacherSync"
          type="button"
          class="btn btn-ghost btn-xs"
          :disabled="uploading"
          @click="handleRestoreTeacherBoard"
        >
          恢复同步
        </button>

        <button
          type="button"
          class="btn btn-xs"
          :disabled="busy || sessionEnded || autoLoopActive || atLastStage"
          title="切换至下一板书阶段（对话轮次本身无上限）"
          @click="emit('next-stage')"
        >
          {{ atLastStage ? '最终板书' : '下一阶段 →' }}
        </button>

        <input
          ref="fileInputRef"
          type="file"
          accept="image/png,image/jpeg,image/webp,image/svg+xml,image/gif"
          style="display: none;"
          @change="handleFileSelected"
        />
      </div>
    </div>

    <!-- Mode A: Live Synchronized Lecture Page Image -->
    <template v-if="visualFrame">
      <div class="visual-stage-frame">
        <button
          type="button"
          class="visual-img-btn"
          title="点击放大查看完整讲课画面"
          @click="openZoom"
        >
          <img
            class="visual-stage-img"
            :src="visualFrame.image_url"
            :alt="visualFrame.slide_title || '教师端当前讲课页面同步图'"
          />
        </button>
        <span class="visual-stage-overlay">帧 #{{ visualFrame.seq }} · 点击放大</span>
      </div>
      <div v-if="snapshot.current_round.question" class="question-ribbon">
        <strong>当前提问：</strong>{{ snapshot.current_round.question }}
      </div>
    </template>

    <!-- Mode B: Clean Dark Blackboard (Standalone default before any image push) -->
    <div v-else class="clean-blackboard" :class="{ 'text-only': !showCoordinateGraph }">
      <div>
        <div class="board-meta">
          {{ snapshot.scenario.course_title }} · {{ snapshot.scenario.curriculum_scope.textbook_version }}
        </div>
        <div class="board-title">{{ snapshot.current_round.board_title || '当前板书' }}</div>
        <div class="board-formulas">
          <span v-for="f in snapshot.current_round.formulas" :key="f" class="formula-chip">{{ f }}</span>
        </div>
        <div class="board-question">
          <strong>当前提问：</strong>{{ snapshot.current_round.question }}
        </div>
      </div>

      <svg v-if="showCoordinateGraph" class="board-svg" viewBox="0 0 150 130" aria-label="同步板书坐标系图像">
        <line x1="75" y1="8" x2="75" y2="122" stroke="#6ee7b7" stroke-width="1.2" opacity="0.65" />
        <line x1="8" y1="65" x2="142" y2="65" stroke="#6ee7b7" stroke-width="1.2" opacity="0.65" />
        <polygon points="75,6 72,12 78,12" fill="#6ee7b7" opacity="0.7" />
        <polygon points="144,65 138,62 138,68" fill="#6ee7b7" opacity="0.7" />
        <g v-for="(item, i) in plottedLines" :key="i">
          <line
            v-if="item.pts.length === 2"
            :x1="item.pts[0][0]"
            :y1="item.pts[0][1]"
            :x2="item.pts[1][0]"
            :y2="item.pts[1][1]"
            :stroke="item.color"
            stroke-width="2.4"
            stroke-linecap="round"
          />
        </g>
      </svg>
    </div>

    <!-- Native Modal Zoom Lightbox -->
    <dialog
      id="lecture-visual-zoom-dialog"
      ref="zoomDialogRef"
      class="report-dialog visual-zoom-dialog"
      aria-labelledby="visual-zoom-title"
      v-bind="dialogAttrs"
    >
      <header class="dialog-head">
        <div>
          <h1 id="visual-zoom-title" class="dialog-title">
            {{ visualFrame?.slide_title || '教师端当前讲课画面预览' }}
          </h1>
          <div class="brand-sub">
            {{ sourceLabel }}
            <template v-if="visualFrame && visualFrame.width > 0"> · {{ visualFrame.width }}×{{ visualFrame.height }}</template>
          </div>
        </div>
        <form method="dialog">
          <button type="submit" class="btn btn-sm" autofocus>关闭</button>
        </form>
      </header>
      <img
        v-if="visualFrame"
        class="visual-zoom-img"
        :src="visualFrame.image_url"
        :alt="visualFrame.slide_title || '讲课画面大图'"
      />
      <div v-if="visualFrame?.visual_perception?.student_visual_impression" class="zone-box zone-green">
        <strong>学生视觉感知：</strong>{{ visualFrame.visual_perception.student_visual_impression }}
      </div>
    </dialog>
  </section>
</template>
