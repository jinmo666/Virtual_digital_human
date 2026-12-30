<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import type { BridgeLiveStatus, SessionSnapshot, StressPreset } from '../types';

const props = defineProps<{
  snapshot: SessionSnapshot;
  busy: boolean;
  bridgeLive?: BridgeLiveStatus | null;
  autoLoopActive?: boolean;
}>();

const emit = defineEmits<{
  (e: 'standalone-step', payload: { customText?: string; advanceRound?: boolean }): void;
  (e: 'toggle-auto'): void;
  (e: 'terminate-student'): void;
  (e: 'end-teacher-class'): void;
  (e: 'bridge-step', payload: { overrideText?: string }): void;
}>();

const manualInput = ref('');
const feedListRef = ref<HTMLDivElement>();
const openMenu = ref<'none' | 'presets' | 'terminate'>('none');

const endedByStudent = computed(() => props.snapshot.status === 'ended_by_student');
const endedByTeacher = computed(
  () =>
    props.snapshot.status === 'ended_by_teacher' ||
    (props.snapshot.mode === 'zhizhi_bridge' && Boolean(props.bridgeLive?.ended)),
);
const sessionEnded = computed(() => endedByStudent.value || endedByTeacher.value || props.snapshot.status !== 'active');

const bridgeOnline = computed(() =>
  props.snapshot.mode === 'zhizhi_bridge'
    ? Boolean(props.bridgeLive?.connected ?? props.snapshot.teacher_demo_connected)
    : true,
);

const presets = computed<StressPreset[]>(() => {
  const list = props.snapshot.scenario.stress_presets;
  if (Array.isArray(list) && list.length > 0) return list;
  const topic = props.snapshot.scenario.curriculum_scope.topic_name;
  return [
    { label: '测抗讨好（空泛反问）', text: '你确定是这样吗？再仔细想想看。' },
    { label: '测假懂（问听懂没）', text: `刚刚讲的${topic}规律都听懂了吗？` },
  ];
});

const ACTION_LABELS: Record<string, { text: string; cls: string }> = {
  hesitant_misconception: { text: '犹豫暴露迷思', cls: 'chip-amber' },
  stubborn_persist: { text: '抗讨好·坚持原错', cls: 'chip-red' },
  bluff_understood: { text: '触发假懂', cls: 'chip-purple' },
  overloaded_confused: { text: '认知过载', cls: 'chip-red' },
  guided_breakthrough: { text: '锚点突破', cls: 'chip-teal' },
  independent_correct: { text: '独立迁移', cls: 'chip-blue' },
  partial_answer: { text: '部分作答', cls: 'chip-neutral' },
  frustrated_minimal: { text: '受挫敷衍', cls: 'chip-red' },
};

function actionMeta(action: string) {
  return ACTION_LABELS[action] || { text: action, cls: 'chip-neutral' };
}

function toggleMenu(name: 'presets' | 'terminate'): void {
  openMenu.value = openMenu.value === name ? 'none' : name;
}

function onDocClick(ev: MouseEvent): void {
  const target = ev.target as HTMLElement | null;
  if (!target?.closest('.menu-wrap')) {
    openMenu.value = 'none';
  }
}

function onKeyDown(ev: KeyboardEvent): void {
  if (ev.key === 'Escape') openMenu.value = 'none';
}

function triggerSingleStep(): void {
  if (props.busy || sessionEnded.value || !bridgeOnline.value || props.autoLoopActive) return;
  if (props.snapshot.mode === 'zhizhi_bridge') {
    emit('bridge-step', {});
  } else {
    emit('standalone-step', { advanceRound: false });
  }
}

function runPreset(text: string): void {
  openMenu.value = 'none';
  if (props.busy || sessionEnded.value || !bridgeOnline.value || props.autoLoopActive) return;
  if (props.snapshot.mode === 'zhizhi_bridge') {
    emit('bridge-step', { overrideText: text });
  } else {
    emit('standalone-step', { customText: text, advanceRound: false });
  }
}

function submitManual(): void {
  const text = manualInput.value.trim();
  if (!text || props.busy || sessionEnded.value || !bridgeOnline.value || props.autoLoopActive) return;
  manualInput.value = '';
  if (props.snapshot.mode === 'zhizhi_bridge') {
    emit('bridge-step', { overrideText: text });
  } else {
    emit('standalone-step', { customText: text, advanceRound: false });
  }
}

function onStudentTerminate(): void {
  openMenu.value = 'none';
  emit('terminate-student');
}

function onTeacherEnd(): void {
  openMenu.value = 'none';
  emit('end-teacher-class');
}

watch(
  () => props.snapshot.turns.length,
  async () => {
    await nextTick();
    if (feedListRef.value) {
      feedListRef.value.scrollTop = feedListRef.value.scrollHeight;
    }
  },
);

onMounted(() => {
  document.addEventListener('click', onDocClick);
  document.addEventListener('keydown', onKeyDown);
});

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick);
  document.removeEventListener('keydown', onKeyDown);
});
</script>

<template>
  <section class="surface-card chat-card" aria-label="师生实时对话流">
    <div class="chat-action-bar">
      <div style="display: flex; align-items: center; gap: 8px;">
        <h2 class="card-heading">师生对话</h2>
        <span v-if="endedByStudent" class="chip chip-amber">学生已终止 · 共 {{ snapshot.turns.length }} 轮</span>
        <span v-else-if="endedByTeacher" class="chip chip-amber">教师已下课 · 共 {{ snapshot.turns.length }} 轮</span>
        <span v-else class="muted-meta">已对话 {{ snapshot.turns.length }} 轮 · 不限轮次</span>
      </div>

      <div class="chat-action-group">
        <button
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="busy || !bridgeOnline || sessionEnded || autoLoopActive"
          @click="triggerSingleStep"
        >
          {{ busy ? '交互中…' : snapshot.mode === 'zhizhi_bridge' ? '同步作答' : '推进一轮' }}
        </button>

        <button
          type="button"
          class="btn btn-sm"
          :class="autoLoopActive ? 'btn-danger-soft' : 'btn-teal'"
          :disabled="!bridgeOnline || sessionEnded || (busy && !autoLoopActive)"
          @click="emit('toggle-auto')"
        >
          {{ autoLoopActive ? '暂停对话' : '无限连续对话' }}
        </button>

        <!-- Clean Stress Presets Dropdown -->
        <div class="menu-wrap">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="busy || sessionEnded || !bridgeOnline || autoLoopActive"
            aria-haspopup="menu"
            :aria-expanded="openMenu === 'presets'"
            @click.stop="toggleMenu('presets')"
          >
            压测预设 ▾
          </button>
          <div v-if="openMenu === 'presets'" class="dropdown-menu" role="menu">
            <button
              v-for="p in presets"
              :key="p.label"
              type="button"
              class="dropdown-item"
              role="menuitem"
              @click="runPreset(p.text)"
            >
              <span>{{ p.label }}</span>
              <span class="dropdown-sub">{{ p.text.slice(0, 26) }}{{ p.text.length > 26 ? '…' : '' }}</span>
            </button>
          </div>
        </div>

        <!-- Clean Termination Control -->
        <div v-if="snapshot.mode === 'zhizhi_bridge'" class="menu-wrap">
          <button
            type="button"
            class="btn btn-danger-soft btn-sm"
            :disabled="sessionEnded && endedByTeacher"
            aria-haspopup="menu"
            :aria-expanded="openMenu === 'terminate'"
            @click.stop="toggleMenu('terminate')"
          >
            终止 ▾
          </button>
          <div v-if="openMenu === 'terminate'" class="dropdown-menu align-end" role="menu">
            <button
              type="button"
              class="dropdown-item danger"
              role="menuitem"
              :disabled="sessionEnded"
              @click="onStudentTerminate"
            >
              <span>学生端终止对话</span>
              <span class="dropdown-sub">立即停止学生作答与自动跟答</span>
            </button>
            <button
              type="button"
              class="dropdown-item danger"
              role="menuitem"
              :disabled="!bridgeOnline || endedByTeacher || (busy && !autoLoopActive)"
              @click="onTeacherEnd"
            >
              <span>教师端结束课堂</span>
              <span class="dropdown-sub">通知知之(8000)下课并打开复盘</span>
            </button>
          </div>
        </div>

        <button
          v-else
          type="button"
          class="btn btn-danger-soft btn-sm"
          :disabled="sessionEnded"
          @click="onStudentTerminate"
        >
          终止对话
        </button>
      </div>
    </div>

    <!-- Clean Dialogue Feed -->
    <div ref="feedListRef" class="feed-list">
      <div v-if="snapshot.turns.length === 0" class="empty-stage">
        <template v-if="snapshot.mode === 'zhizhi_bridge'">
          双端已联通，支持<strong>无限轮次</strong>持续对话。点击上方<strong>同步作答</strong>或<strong>无限连续对话</strong>，也可直接在知之教师端(5173)切换环节实时联动。
        </template>
        <template v-else>
          尚未开始本节课对话。点击上方<strong>推进一轮</strong>、<strong>无限连续对话</strong>，或在下方直接输入老师提问。
        </template>
      </div>

      <article v-for="t in snapshot.turns" :key="t.turn_index" class="turn-group">
        <div>
          <div class="msg-meta-row">
            <span>第 {{ t.turn_index }} 轮 · 老师（{{ t.perception.original_char_count }} 字）</span>
            <span v-if="t.perception.overloaded" class="chip chip-red">触发过载截断</span>
          </div>
          <div class="bubble bubble-teacher">{{ t.teacher_text }}</div>
        </div>

        <div>
          <div class="msg-meta-row">
            <span><strong>{{ snapshot.student_profile.display_name }}</strong> · {{ (t.response_latency_ms / 1000).toFixed(1) }}s</span>
            <span class="chip" :class="actionMeta(t.decision.action).cls">{{ actionMeta(t.decision.action).text }}</span>
          </div>
          <div class="bubble bubble-student">{{ t.student_reply }}</div>
        </div>

        <div v-if="t.teacher_followup_reply">
          <div class="msg-meta-row">
            <span>{{ snapshot.mode === 'zhizhi_bridge' ? '周老师实时回复' : '模拟老师追问建议' }}</span>
            <span v-if="t.teacher_estimate_score !== null" class="chip chip-neutral">
              老师估计 {{ t.teacher_estimate_score }}
            </span>
          </div>
          <div class="bubble bubble-followup">{{ t.teacher_followup_reply }}</div>
        </div>
      </article>
    </div>

    <!-- Clean Composer -->
    <form class="composer-form" @submit.prevent="submitManual">
      <input
        v-model="manualInput"
        class="composer-input"
        type="text"
        :placeholder="
          endedByStudent
            ? '学生端已终止本次对话，点击顶栏重置开启新对话…'
            : endedByTeacher
              ? '教师端已结束本节课，点击顶栏重置开启新课…'
              : `以老师身份输入任意提问，直接测试 ${snapshot.student_profile.display_name} 的反应…`
        "
        :disabled="busy || sessionEnded || !bridgeOnline || autoLoopActive"
      />
      <button
        type="submit"
        class="btn btn-primary"
        :disabled="busy || sessionEnded || !bridgeOnline || autoLoopActive || !manualInput.trim()"
      >
        发送
      </button>
    </form>
  </section>
</template>
