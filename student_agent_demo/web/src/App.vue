<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import { api } from './api';
import ClassroomFeed from './components/ClassroomFeed.vue';
import InspectorPanel from './components/InspectorPanel.vue';
import LectureVisualSync from './components/LectureVisualSync.vue';
import ReportDialog from './components/ReportDialog.vue';
import ScenarioCreatorDialog from './components/ScenarioCreatorDialog.vue';
import type {
  BridgeLiveStatus,
  BridgeStageEvent,
  HealthInfo,
  LectureVisualFrameDTO,
  RealismFlags,
  ScenarioSummary,
  SessionReport,
  SessionSnapshot,
} from './types';

const health = ref<HealthInfo | null>(null);
const scenarios = ref<ScenarioSummary[]>([]);
const selectedScenarioId = ref<string>('math_g8_linear');
const snapshot = ref<SessionSnapshot | null>(null);
const report = ref<SessionReport | null>(null);

const reportDialogRef = ref<InstanceType<typeof ReportDialog>>();
const creatorDialogRef = ref<InstanceType<typeof ScenarioCreatorDialog>>();

const mode = ref<'standalone' | 'zhizhi_bridge'>('standalone');
const realism = ref<RealismFlags>({
  anti_sycophancy: true,
  minimal_disclosure: true,
  cognitive_overload: true,
  pseudo_understanding: true,
  use_live_llm: true,
});

const busy = ref(false);
const errorMsg = ref('');
const noticeMsg = ref('');

// Real-time Bridge SSE & Unlimited Continuous Dialogue state
const bridgeLive = ref<BridgeLiveStatus | null>(null);
const visualFrame = ref<LectureVisualFrameDTO | null>(null);
const sseConnected = ref(false);
const bridgeStage = ref<BridgeStageEvent>({
  session_id: null,
  in_flight: false,
  stage: 'idle',
  label: '',
  step_num: 0,
  total_steps: 5,
});
const autoFollowTeacher = ref(true);
const autoLoopActive = ref(false);

let eventSource: EventSource | null = null;
let autoLoopToken = 0;
let suppressAutoFollowUntil = 0;

const activeScenarioMeta = computed(
  () => scenarios.value.find((s) => s.scenario_id === selectedScenarioId.value) ?? null,
);

const headerLiveStatus = computed(() => {
  if (mode.value !== 'zhizhi_bridge') return null;
  const turns = snapshot.value?.turns.length ?? 0;
  if (!bridgeLive.value?.connected) {
    return { cls: 'offline', dotCls: 'danger', text: '教师端离线' };
  }
  if (snapshot.value?.status === 'ended_by_student') {
    return { cls: 'ended', dotCls: 'warn', text: `学生已终止 · ${turns}轮` };
  }
  if (bridgeLive.value.ended || snapshot.value?.status === 'ended_by_teacher') {
    return { cls: 'ended', dotCls: 'warn', text: `教师已下课 · ${turns}轮` };
  }
  const rtt = bridgeLive.value.rtt_ms !== null ? ` · ${bridgeLive.value.rtt_ms}ms` : '';
  return { cls: '', dotCls: 'online pulse', text: `实时联通${rtt}` };
});

function stopAutoLoop(): void {
  if (autoLoopActive.value) {
    suppressAutoFollowUntil = Date.now() + 3000;
  }
  autoLoopActive.value = false;
  autoLoopToken += 1;
}

function closeBridgeStream(): void {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  sseConnected.value = false;
  bridgeStage.value = {
    session_id: null,
    in_flight: false,
    stage: 'idle',
    label: '',
    step_num: 0,
    total_steps: 5,
  };
}

function applyLiveBridgeStatus(status: BridgeLiveStatus): void {
  bridgeLive.value = status;
  if (health.value) {
    health.value.teacherDemoConnected = status.connected;
    health.value.teacherDemoRttMs = status.rtt_ms;
  }
  if (snapshot.value && mode.value === 'zhizhi_bridge') {
    snapshot.value.teacher_demo_connected = status.connected;
    snapshot.value.bridge_live = status;
    if (status.connected) {
      if (status.ended && snapshot.value.status === 'active') {
        snapshot.value.status = 'ended_by_teacher';
      }
      snapshot.value.current_round_index = status.round_index;
      snapshot.value.current_round = {
        ...snapshot.value.current_round,
        round_index: status.round_index,
        board_mode: 'coordinate_graph',
        question: status.question || status.latest_teacher_text || snapshot.value.current_round.question,
        board_title: status.board_title || snapshot.value.current_round.board_title,
        formulas: status.formulas,
        lines: status.lines,
        stage_name: '知之课堂实时同步',
        step_index: status.step_index,
        total_steps: status.total_steps,
      };
    }
  }
}

function connectBridgeStream(sessionId: string): void {
  closeBridgeStream();
  if (mode.value !== 'zhizhi_bridge') return;

  const url = `/api/bridge/zhizhi/events?session_id=${encodeURIComponent(sessionId)}`;
  const es = new EventSource(url);
  eventSource = es;

  es.onopen = () => {
    sseConnected.value = true;
  };

  es.onerror = () => {
    sseConnected.value = false;
  };

  es.addEventListener('bridge_status', (ev: MessageEvent) => {
    try {
      const data = JSON.parse(ev.data) as BridgeLiveStatus;
      sseConnected.value = true;
      applyLiveBridgeStatus(data);
    } catch {
      // ignore malformed frame
    }
  });

  es.addEventListener('visual_frame_updated', (ev: MessageEvent) => {
    try {
      const frame = JSON.parse(ev.data) as LectureVisualFrameDTO;
      visualFrame.value = frame;
      if (snapshot.value) {
        snapshot.value.visual_frame = frame;
      }
    } catch {
      // ignore
    }
  });

  es.addEventListener('step_stage', (ev: MessageEvent) => {
    try {
      const data = JSON.parse(ev.data) as BridgeStageEvent;
      bridgeStage.value = data;
    } catch {
      // ignore
    }
  });

  es.addEventListener('teacher_reset_detected', () => {
    stopAutoLoop();
    noticeMsg.value = '检测到知之教师端(8000)已重置课堂，板书已自动同步。';
  });

  es.addEventListener('teacher_ended', () => {
    stopAutoLoop();
    if (snapshot.value) {
      snapshot.value.status = 'ended_by_teacher';
      const sid = snapshot.value.session_id;
      void api.getSession(sid).then((snap) => {
        if (snapshot.value?.session_id === sid) {
          snapshot.value = snap;
        }
      }).catch(() => {});
    }
    const turns = snapshot.value?.turns.length ?? 0;
    noticeMsg.value = `知之教师端(8000)已结束本节课（共 ${turns} 轮对话），可点击右上角“诊断报告”复盘。`;
  });

  es.addEventListener('session_terminated', (ev: MessageEvent) => {
    stopAutoLoop();
    try {
      const data = JSON.parse(ev.data) as { session_id?: string; status?: string };
      if (snapshot.value && data.session_id === snapshot.value.session_id && data.status) {
        snapshot.value.status = data.status;
      }
    } catch {
      // ignore
    }
  });

  es.addEventListener('teacher_new_message', (ev: MessageEvent) => {
    if (
      mode.value !== 'zhizhi_bridge' ||
      !autoFollowTeacher.value ||
      autoLoopActive.value ||
      Date.now() < suppressAutoFollowUntil ||
      busy.value ||
      !snapshot.value ||
      snapshot.value.status !== 'active' ||
      bridgeLive.value?.ended
    ) {
      return;
    }
    try {
      const info = JSON.parse(ev.data) as { teacher_msg_id: number; step_index: number };
      noticeMsg.value = `捕获到教师端新提问（阶段 ${info.step_index}），正在自动跟答…`;
      void handleBridgeStep({ onlyIfNew: true });
    } catch {
      // ignore
    }
  });
}

async function loadHealth(): Promise<void> {
  health.value = await api.health();
  if (!health.value.llmReady) {
    realism.value.use_live_llm = false;
  }
}

async function loadScenarios(): Promise<void> {
  scenarios.value = await api.listScenarios();
  if (scenarios.value.length > 0 && !scenarios.value.some((s) => s.scenario_id === selectedScenarioId.value)) {
    selectedScenarioId.value = scenarios.value[0].scenario_id;
  }
}

async function initSession(targetMode: 'standalone' | 'zhizhi_bridge', targetScenarioId?: string): Promise<void> {
  stopAutoLoop();
  closeBridgeStream();
  busy.value = true;
  errorMsg.value = '';
  noticeMsg.value = '';
  try {
    let nextScenarioId = targetScenarioId ?? selectedScenarioId.value;
    if (targetMode === 'zhizhi_bridge' && nextScenarioId !== 'math_g8_linear') {
      nextScenarioId = 'math_g8_linear';
      noticeMsg.value = '知之教师端当前内置为八年级数学一次函数，已自动对齐该场景。';
    }
    selectedScenarioId.value = nextScenarioId;
    mode.value = targetMode;

    await loadHealth();
    const created = await api.resetSession(nextScenarioId, targetMode, realism.value);
    const snap = await api.getSession(created.session_id);
    snapshot.value = snap;
    visualFrame.value = snap.visual_frame ?? null;

    if (targetMode === 'zhizhi_bridge') {
      if (snap.bridge_live) {
        applyLiveBridgeStatus(snap.bridge_live);
      }
      connectBridgeStream(snap.session_id);
    } else {
      bridgeLive.value = null;
    }
  } catch (err) {
    errorMsg.value = (err as Error).message || '初始化会话失败';
  } finally {
    busy.value = false;
  }
}

async function handleBridgeSyncReset(): Promise<void> {
  stopAutoLoop();
  closeBridgeStream();
  busy.value = true;
  errorMsg.value = '';
  noticeMsg.value = '';
  try {
    mode.value = 'zhizhi_bridge';
    selectedScenarioId.value = 'math_g8_linear';
    await loadHealth();
    const snap = await api.bridgeSyncReset('math_g8_linear', realism.value);
    snapshot.value = snap;
    visualFrame.value = snap.visual_frame ?? null;
    if (snap.bridge_live) {
      applyLiveBridgeStatus(snap.bridge_live);
    }
    connectBridgeStream(snap.session_id);
    noticeMsg.value = '已完成双端同步重置，支持无限轮次实时对话。';
  } catch (err) {
    errorMsg.value = (err as Error).message || '双端同步重置失败';
  } finally {
    busy.value = false;
  }
}

async function handleStudentTerminate(): Promise<void> {
  stopAutoLoop();
  if (!snapshot.value || snapshot.value.status !== 'active') return;
  errorMsg.value = '';
  try {
    const snap = await api.terminateSession(snapshot.value.session_id, {
      terminated_by: 'student',
      sync_end_teacher: false,
      reason: '学生主动终止本轮对话',
    });
    snapshot.value = snap;
    if (snap.bridge_live) {
      applyLiveBridgeStatus(snap.bridge_live);
    }
    noticeMsg.value = `学生端已终止本次对话（共 ${snap.turns.length} 轮），已停止后续自动跟答。`;
  } catch (err) {
    errorMsg.value = (err as Error).message || '终止对话失败';
  }
}

async function handleBridgeEndClass(): Promise<void> {
  stopAutoLoop();
  if (!snapshot.value) return;
  busy.value = true;
  errorMsg.value = '';
  try {
    const res = await api.bridgeEndClass(snapshot.value.session_id);
    if (res.bridge_live) {
      applyLiveBridgeStatus(res.bridge_live);
    }
    snapshot.value = await api.getSession(snapshot.value.session_id);
    noticeMsg.value = `教师端已结束课堂（共 ${snapshot.value.turns.length} 轮），正在打开诊断报告。`;
    await openReport();
  } catch (err) {
    errorMsg.value = (err as Error).message || '结束教师端课堂失败';
  } finally {
    busy.value = false;
  }
}

async function handleScenarioSelect(ev: Event): Promise<void> {
  const nextId = (ev.target as HTMLSelectElement).value;
  if (!nextId) return;
  selectedScenarioId.value = nextId;
  const targetMode = mode.value === 'zhizhi_bridge' && nextId !== 'math_g8_linear' ? 'standalone' : mode.value;
  await initSession(targetMode, nextId);
}

async function handleScenarioCreated(created: ScenarioSummary): Promise<void> {
  await loadScenarios();
  selectedScenarioId.value = created.scenario_id;
  await initSession('standalone', created.scenario_id);
  noticeMsg.value = `已创建并切换场景：${created.course_title}`;
}

async function handleDeleteCustomScenario(): Promise<void> {
  const meta = activeScenarioMeta.value;
  if (!meta || meta.is_builtin || busy.value) return;
  busy.value = true;
  errorMsg.value = '';
  noticeMsg.value = '';
  try {
    await api.deleteScenario(meta.scenario_id);
    await loadScenarios();
    const fallback = scenarios.value[0]?.scenario_id || 'math_g8_linear';
    await initSession('standalone', fallback);
    noticeMsg.value = `已删除自定义场景：${meta.course_title}`;
  } catch (err) {
    errorMsg.value = (err as Error).message || '删除场景失败';
    busy.value = false;
  }
}

async function handleStandaloneStep(payload: { customText?: string; advanceRound?: boolean }): Promise<boolean> {
  if (!snapshot.value || busy.value || snapshot.value.status !== 'active') return false;
  busy.value = true;
  errorMsg.value = '';
  try {
    snapshot.value = await api.standaloneStep(snapshot.value.session_id, {
      custom_teacher_text: payload.customText ?? null,
      advance_round: Boolean(payload.advanceRound),
      realism_override: realism.value,
    });
    return true;
  } catch (err) {
    errorMsg.value = (err as Error).message || '互动执行失败';
    return false;
  } finally {
    busy.value = false;
  }
}

async function handleBridgeStep(payload: { overrideText?: string; onlyIfNew?: boolean }): Promise<boolean> {
  if (!snapshot.value || busy.value || snapshot.value.status !== 'active') return false;
  busy.value = true;
  errorMsg.value = '';
  try {
    const snap = await api.bridgeZhizhiStep(snapshot.value.session_id, {
      realism_override: realism.value,
      override_teacher_text: payload.overrideText ?? null,
      only_if_new_teacher_msg: Boolean(payload.onlyIfNew),
    });
    snapshot.value = snap;
    if (snap.visual_frame) {
      visualFrame.value = snap.visual_frame;
    }
    if (snap.bridge_live) {
      applyLiveBridgeStatus(snap.bridge_live);
    }
    return true;
  } catch (err) {
    errorMsg.value = (err as Error).message || '联通知之课堂失败';
    return false;
  } finally {
    busy.value = false;
  }
}

async function handleNextStage(): Promise<void> {
  if (!snapshot.value || busy.value || snapshot.value.status !== 'active') return;
  if (mode.value === 'zhizhi_bridge') {
    busy.value = true;
    errorMsg.value = '';
    try {
      const res = await api.bridgeNextRound();
      if (res.bridge_live) applyLiveBridgeStatus(res.bridge_live);
      if (res.visual_frame) visualFrame.value = res.visual_frame;
      snapshot.value = await api.getSession(snapshot.value.session_id);
    } catch (err) {
      errorMsg.value = (err as Error).message || '切换教师板书下一阶段失败';
    } finally {
      busy.value = false;
    }
  } else {
    await handleStandaloneStep({ advanceRound: true });
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function toggleUnifiedAutoLoop(): Promise<void> {
  if (autoLoopActive.value) {
    stopAutoLoop();
    noticeMsg.value = `已暂停连续对话（当前共 ${snapshot.value?.turns.length ?? 0} 轮）。`;
    return;
  }
  if (!snapshot.value || snapshot.value.status !== 'active') return;

  if (mode.value === 'zhizhi_bridge') {
    if (!bridgeLive.value?.connected || bridgeLive.value.ended) return;
    autoLoopActive.value = true;
    const myToken = ++autoLoopToken;
    noticeMsg.value = '已启动无限轮次双端实时连续对话，随时可暂停或终止。';
    let turnsOnStage = 0;

    while (autoLoopActive.value && myToken === autoLoopToken) {
      if (
        !snapshot.value ||
        snapshot.value.status !== 'active' ||
        mode.value !== 'zhizhi_bridge' ||
        !bridgeLive.value?.connected ||
        bridgeLive.value.ended
      ) {
        break;
      }
      const ok = await handleBridgeStep({});
      if (!ok || !autoLoopActive.value || myToken !== autoLoopToken) break;
      turnsOnStage += 1;

      const latest = snapshot.value?.turns ?? [];
      const lastAction = latest.length ? latest[latest.length - 1].decision.action : '';
      const stepIdx = bridgeLive.value?.step_index ?? 1;
      const totalSteps = bridgeLive.value?.total_steps ?? 5;

      if (
        stepIdx < totalSteps &&
        (turnsOnStage >= 3 || lastAction === 'guided_breakthrough' || lastAction === 'independent_correct')
      ) {
        await sleep(1100);
        if (
          !autoLoopActive.value ||
          myToken !== autoLoopToken ||
          snapshot.value?.status !== 'active' ||
          bridgeLive.value?.ended
        ) {
          break;
        }
        await handleNextStage();
        turnsOnStage = 0;
      }
      await sleep(1300);
    }
    if (myToken === autoLoopToken) autoLoopActive.value = false;
  } else {
    autoLoopActive.value = true;
    const myToken = ++autoLoopToken;
    noticeMsg.value = '已启动独立模式无限连续对话，随时可暂停或终止。';
    let turnsOnStage = 0;

    while (autoLoopActive.value && myToken === autoLoopToken) {
      if (!snapshot.value || snapshot.value.status !== 'active' || mode.value !== 'standalone') break;
      const maxStageIdx = Math.max(0, (snapshot.value.current_round.total_steps || 1) - 1);
      const shouldAdvance = snapshot.value.current_round_index < maxStageIdx && turnsOnStage >= 3;
      const ok = await handleStandaloneStep({ advanceRound: shouldAdvance });
      if (!ok || !autoLoopActive.value || myToken !== autoLoopToken) break;
      turnsOnStage = shouldAdvance ? 1 : turnsOnStage + 1;
      await sleep(1200);
    }
    if (myToken === autoLoopToken) autoLoopActive.value = false;
  }
}

async function openReport(): Promise<void> {
  if (!snapshot.value) return;
  errorMsg.value = '';
  try {
    report.value = await api.getReport(snapshot.value.session_id);
    await nextTick();
    reportDialogRef.value?.openModal();
  } catch (err) {
    errorMsg.value = (err as Error).message || '加载诊断报告失败';
  }
}

function handleVisualFrameUpdated(frame: LectureVisualFrameDTO | null): void {
  visualFrame.value = frame;
  if (snapshot.value) {
    snapshot.value.visual_frame = frame;
  }
}

function openCreator(): void {
  creatorDialogRef.value?.openModal();
}

onMounted(async () => {
  try {
    await loadScenarios();
  } catch (err) {
    errorMsg.value = (err as Error).message || '加载场景列表失败';
  }
  await initSession('standalone');
});

onBeforeUnmount(() => {
  stopAutoLoop();
  closeBridgeStream();
});
</script>

<template>
  <div class="app-shell">
    <!-- Single-Row Minimal Studio Header (56px) -->
    <header class="studio-header">
      <div class="header-left">
        <div class="brand-mark" aria-hidden="true">生</div>
        <h1 class="brand-name">Student Gym</h1>
        <span class="header-divider" aria-hidden="true" />
        <select
          class="scenario-select"
          aria-label="选择课程场景"
          :value="selectedScenarioId"
          :disabled="busy || autoLoopActive || scenarios.length === 0"
          @change="handleScenarioSelect"
        >
          <option v-for="s in scenarios" :key="s.scenario_id" :value="s.scenario_id">
            {{ s.grade }}{{ s.subject }} · {{ s.topic_name }}
          </option>
        </select>
        <button type="button" class="btn btn-sm" :disabled="busy || autoLoopActive" @click="openCreator">
          + 新建场景
        </button>
        <button
          v-if="activeScenarioMeta && !activeScenarioMeta.is_builtin"
          type="button"
          class="btn btn-ghost btn-sm"
          style="color: var(--red);"
          :disabled="busy || autoLoopActive"
          @click="handleDeleteCustomScenario"
        >
          删除
        </button>
      </div>

      <div class="header-center">
        <div class="segmented" role="group" aria-label="运行模式">
          <button
            type="button"
            class="seg-btn"
            :class="{ active: mode === 'standalone' }"
            :disabled="busy || autoLoopActive"
            @click="initSession('standalone')"
          >
            独立仿真
          </button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: mode === 'zhizhi_bridge' }"
            :disabled="busy || autoLoopActive"
            @click="initSession('zhizhi_bridge')"
          >
            <span class="status-dot" :class="{ online: health?.teacherDemoConnected }" />
            直连知之(8000)
          </button>
        </div>
      </div>

      <div class="header-right">
        <span v-if="headerLiveStatus" class="live-pill" :class="headerLiveStatus.cls">
          <span class="status-dot" :class="headerLiveStatus.dotCls" />
          {{ headerLiveStatus.text }}
        </span>

        <button
          type="button"
          class="btn btn-sm"
          :disabled="busy || autoLoopActive"
          @click="mode === 'zhizhi_bridge' ? handleBridgeSyncReset() : initSession(mode)"
        >
          {{ mode === 'zhizhi_bridge' ? '双端重置' : '重置' }}
        </button>

        <button type="button" class="btn btn-primary btn-sm" :disabled="busy || !snapshot" @click="openReport">
          诊断报告
        </button>
      </div>
    </header>

    <!-- Slim Live Step Progress (Only appears while a real-time turn is executing) -->
    <div v-if="bridgeStage.in_flight && bridgeStage.label" class="slim-progress-bar" role="status" aria-live="polite">
      <div class="slim-progress-track">
        <div
          class="slim-progress-fill"
          :style="{
            inlineSize: `${Math.max(12, Math.round((bridgeStage.step_num / Math.max(1, bridgeStage.total_steps)) * 100))}%`,
          }"
        />
      </div>
      <span>
        <strong v-if="bridgeStage.step_num > 0">[{{ bridgeStage.step_num }}/{{ bridgeStage.total_steps }}]</strong>
        {{ bridgeStage.label }}
      </span>
    </div>

    <!-- Subtle Dismissible Toast -->
    <div v-if="errorMsg" class="toast-banner toast-error" role="alert">
      <span>{{ errorMsg }}</span>
      <button type="button" class="btn btn-ghost btn-xs" @click="errorMsg = ''">关闭</button>
    </div>

    <div v-else-if="noticeMsg" class="toast-banner toast-info" role="status">
      <span>{{ noticeMsg }}</span>
      <button type="button" class="btn btn-ghost btn-xs" @click="noticeMsg = ''">知道了</button>
    </div>

    <!-- Spacious 2-Column Studio Workspace -->
    <main v-if="snapshot" class="studio-workspace">
      <div class="stage-column">
        <LectureVisualSync
          :snapshot="snapshot"
          :visual-frame="visualFrame"
          :bridge-live="bridgeLive"
          :busy="busy"
          :auto-loop-active="autoLoopActive"
          @frame-updated="handleVisualFrameUpdated"
          @next-stage="handleNextStage"
          @error="errorMsg = $event"
          @notice="noticeMsg = $event"
        />

        <ClassroomFeed
          :snapshot="snapshot"
          :busy="busy"
          :bridge-live="bridgeLive"
          :auto-loop-active="autoLoopActive"
          @standalone-step="handleStandaloneStep"
          @toggle-auto="toggleUnifiedAutoLoop"
          @terminate-student="handleStudentTerminate"
          @end-teacher-class="handleBridgeEndClass"
          @bridge-step="handleBridgeStep"
        />
      </div>

      <InspectorPanel
        :snapshot="snapshot"
        :realism="realism"
        :health="health"
        :bridge-live="bridgeLive"
        :sse-connected="sseConnected"
        :visual-frame="visualFrame"
        :auto-follow-teacher="autoFollowTeacher"
        :auto-loop-active="autoLoopActive"
        @update:realism="realism = $event"
        @update:auto-follow-teacher="autoFollowTeacher = $event"
      />
    </main>

    <ReportDialog ref="reportDialogRef" :report="report" />
    <ScenarioCreatorDialog
      ref="creatorDialogRef"
      :llm-ready="Boolean(health?.llmReady)"
      :use-live-llm="realism.use_live_llm"
      @created="handleScenarioCreated"
    />
  </div>
</template>
