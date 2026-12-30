<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import * as echarts from 'echarts';
import type {
  BridgeLiveStatus,
  HealthInfo,
  LectureVisualFrameDTO,
  RealismFlags,
  SessionSnapshot,
} from '../types';

type TabId = 'monitor' | 'brain' | 'settings';

const props = defineProps<{
  snapshot: SessionSnapshot;
  realism: RealismFlags;
  health: HealthInfo | null;
  bridgeLive: BridgeLiveStatus | null;
  sseConnected: boolean;
  visualFrame: LectureVisualFrameDTO | null;
  autoFollowTeacher: boolean;
  autoLoopActive: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:realism', value: RealismFlags): void;
  (e: 'update:auto-follow-teacher', value: boolean): void;
}>();

const activeTab = ref<TabId>('monitor');
const chartEl = ref<HTMLDivElement>();
let chart: echarts.ECharts | null = null;

const dims = computed(() => Object.keys(props.snapshot.ground_truth.cognitive || {}));

const latestTurn = computed(() => {
  const list = props.snapshot.turns;
  return list.length ? list[list.length - 1] : null;
});

const activeVisualPerception = computed(
  () => props.visualFrame?.visual_perception || latestTurn.value?.blackboard?.visual_perception || null,
);

const sessionTerminated = computed(
  () =>
    props.snapshot.status !== 'active' ||
    (props.snapshot.mode === 'zhizhi_bridge' && Boolean(props.bridgeLive?.ended)),
);

const decisionPreview = computed(() => {
  if (!latestTurn.value) return '// 等待互动后实时透视慢思考决策 JSON';
  const d = latestTurn.value.decision;
  return JSON.stringify(
    {
      action: d.action,
      engine_mode: d.engine_mode,
      evidence_strength: d.evidence_strength,
      matched_anchors: d.matched_anchors,
      resisted_sycophancy: d.resisted_sycophancy,
      bluff_triggered: d.bluff_triggered,
      cognitive_deltas: d.cognitive_deltas,
      internal_monologue: d.internal_monologue,
    },
    null,
    2,
  );
});

function toggleFlag(key: keyof RealismFlags, ev: Event): void {
  const checked = (ev.target as HTMLInputElement).checked;
  emit('update:realism', { ...props.realism, [key]: checked });
}

function onFollowChange(ev: Event): void {
  emit('update:auto-follow-teacher', (ev.target as HTMLInputElement).checked);
}

function renderChart(): void {
  if (activeTab.value !== 'monitor' || !chartEl.value) return;
  if (!chart) {
    chart = echarts.init(chartEl.value);
  }
  const turns = props.snapshot.turns;
  const xLabels = ['初始', ...turns.map((t) => `第${t.turn_index}轮`)];
  const initialScore = props.snapshot.initial_score;
  const gtSeries = [initialScore, ...turns.map((t) => t.ground_truth_score)];
  const teacherSeries = [null, ...turns.map((t) => t.teacher_estimate_score)];
  const hasTeacherSeries = teacherSeries.some((v) => v !== null);

  chart.setOption(
    {
      tooltip: { trigger: 'axis' },
      legend: {
        top: 0,
        textStyle: { fontSize: 11, color: '#475569' },
        data: hasTeacherSeries ? ['学生真值', '教师估值'] : ['学生真值'],
      },
      grid: { left: 30, right: 12, top: 28, bottom: 22 },
      xAxis: {
        type: 'category',
        data: xLabels,
        axisLine: { lineStyle: { color: '#e2e8f0' } },
        axisLabel: { fontSize: 11, color: '#64748b', hideOverlap: true },
      },
      yAxis: {
        type: 'value',
        min: 20,
        max: 100,
        splitLine: { lineStyle: { color: '#f1f5f9' } },
        axisLabel: { fontSize: 11, color: '#64748b' },
      },
      dataZoom:
        turns.length > 14
          ? [{ type: 'inside', startValue: Math.max(0, turns.length - 14), endValue: turns.length }]
          : [],
      series: [
        {
          name: '学生真值',
          type: 'line',
          smooth: true,
          data: gtSeries,
          symbolSize: 6,
          lineStyle: { width: 2.5, color: '#0d9488' },
          itemStyle: { color: '#0d9488' },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: 'rgba(13, 148, 136, 0.18)' },
              { offset: 1, color: 'rgba(13, 148, 136, 0.01)' },
            ]),
          },
        },
        ...(hasTeacherSeries
          ? [
              {
                name: '教师估值',
                type: 'line',
                smooth: true,
                connectNulls: true,
                data: teacherSeries,
                symbolSize: 6,
                lineStyle: { width: 2, type: 'dashed', color: '#ea580c' },
                itemStyle: { color: '#ea580c' },
              },
            ]
          : []),
      ],
    },
    true,
  );
}

function onResize(): void {
  chart?.resize();
}

onMounted(() => {
  renderChart();
  window.addEventListener('resize', onResize);
});

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize);
  chart?.dispose();
  chart = null;
});

watch(activeTab, async (tab) => {
  if (tab === 'monitor') {
    await nextTick();
    if (chart) {
      chart.dispose();
      chart = null;
    }
    renderChart();
  }
});

watch(
  () => [
    props.snapshot.session_id,
    props.snapshot.initial_score,
    props.snapshot.turns.length,
    props.snapshot.ground_truth.overall_score,
    props.snapshot.latest_teacher_estimate?.score,
  ],
  () => renderChart(),
);
</script>

<template>
  <aside class="inspector-shell" aria-label="学生状态与系统透视侧栏">
    <div class="inspector-tabs" role="tablist" aria-label="透视面板视图切换">
      <button
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'monitor' }"
        role="tab"
        :aria-selected="activeTab === 'monitor'"
        @click="activeTab = 'monitor'"
      >
        认知监控
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'brain' }"
        role="tab"
        :aria-selected="activeTab === 'brain'"
        @click="activeTab = 'brain'"
      >
        大脑与视觉
        <span v-if="activeVisualPerception" class="status-dot online" aria-hidden="true" />
      </button>
      <button
        type="button"
        class="tab-btn"
        :class="{ active: activeTab === 'settings' }"
        role="tab"
        :aria-selected="activeTab === 'settings'"
        @click="activeTab = 'settings'"
      >
        配置与联调
      </button>
    </div>

    <div class="inspector-body">
      <!-- ==================== TAB 1: COGNITIVE MONITOR ==================== -->
      <template v-if="activeTab === 'monitor'">
        <div class="score-hero">
          <div>
            <div class="score-sub-label">双盲综合真值（仅学生/评测可见）</div>
            <div class="score-big">{{ snapshot.ground_truth.overall_score }}</div>
          </div>
          <div class="aff-pills">
            <div class="aff-tile">
              <div class="aff-val">{{ snapshot.ground_truth.affective.attention }}%</div>
              <div class="aff-lbl">专注</div>
            </div>
            <div class="aff-tile">
              <div class="aff-val">{{ snapshot.ground_truth.affective.engagement }}%</div>
              <div class="aff-lbl">参与</div>
            </div>
            <div class="aff-tile">
              <div class="aff-val">{{ snapshot.ground_truth.affective.confidence }}%</div>
              <div class="aff-lbl">信心</div>
            </div>
          </div>
        </div>

        <div class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">双盲认知趋势</h3>
            <span class="muted-meta">{{ snapshot.student_profile.display_name }} · {{ snapshot.scenario.curriculum_scope.subject }}</span>
          </div>
          <div ref="chartEl" class="chart-wrap" aria-label="双盲认知趋势对比图" />
        </div>

        <div class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">学科四维掌握度</h3>
            <span class="muted-meta">真值 / 教师估值</span>
          </div>
          <div v-for="dim in dims" :key="dim" class="bar-row">
            <span style="font-weight: 600; color: var(--text-secondary);">{{ dim }}</span>
            <div class="bar-track">
              <div
                class="bar-fill"
                :style="{ inlineSize: `${snapshot.ground_truth.cognitive[dim] ?? 0}%`, background: '#2563eb' }"
              />
            </div>
            <span style="font-size: 11.6px; font-weight: 700; color: var(--ink-navy); white-space: nowrap;">
              {{ snapshot.ground_truth.cognitive[dim] ?? 0 }}
              <template v-if="snapshot.latest_teacher_estimate?.dimensions?.[dim] !== undefined">
                <span style="color: #ea580c; font-weight: 600;"> / {{ snapshot.latest_teacher_estimate.dimensions[dim] }}</span>
              </template>
            </span>
          </div>
        </div>

        <div v-if="snapshot.ground_truth.is_pseudo_understanding" class="zone-box zone-amber">
          <strong>假懂预警：</strong>学生嘴上答应听懂，但真实认知分与迷思尚未松动，需老师用变式题核验。
        </div>

        <div class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">活跃迷思账本</h3>
            <span class="muted-meta">需突破阈值才松动</span>
          </div>
          <div v-for="m in snapshot.ground_truth.active_misconceptions" :key="m.id" class="misc-row">
            <div class="misc-head">
              <span>{{ m.id }} · {{ m.title }}</span>
              <span class="chip" :class="m.verified_resolved ? 'chip-teal' : 'chip-amber'">
                {{ m.verified_resolved ? '已解除' : `${Math.round(m.belief_strength * 100)}%` }}
              </span>
            </div>
            <div class="bar-track">
              <div
                class="bar-fill"
                :style="{
                  inlineSize: `${Math.round(m.belief_strength * 100)}%`,
                  background: m.verified_resolved ? '#10b981' : '#f59e0b',
                }"
              />
            </div>
          </div>
        </div>
      </template>

      <!-- ==================== TAB 2: BRAIN & VISION ==================== -->
      <template v-else-if="activeTab === 'brain'">
        <div v-if="activeVisualPerception" class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">学生视觉感知（当前看到的画面）</h3>
            <span class="chip" :class="activeVisualPerception.vision_engine === 'vlm_pixel' ? 'chip-teal' : 'chip-blue'">
              {{ activeVisualPerception.vision_engine === 'vlm_pixel' ? 'VLM 像素读图' : '结构化视觉同步' }}
            </span>
          </div>
          <div class="zone-box zone-green">
            <span class="zone-label">第一视角印象（已注入慢脑与发言脑）</span>
            {{ activeVisualPerception.student_visual_impression }}
          </div>
          <div v-if="activeVisualPerception.visible_elements.length" class="visual-chips">
            <span v-for="(el, i) in activeVisualPerception.visible_elements" :key="i" class="visual-chip">
              {{ el }}
            </span>
          </div>
        </div>

        <div class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">三态知识边界防火墙</h3>
            <span class="muted-meta">{{ snapshot.scenario.curriculum_scope.textbook_version }} {{ snapshot.scenario.curriculum_scope.time_label }}</span>
          </div>
          <div class="zone-box zone-green">
            <span class="zone-label">已掌握区</span>
            {{ snapshot.knowledge_boundary.mastered_nodes.join('；') }}
          </div>
          <div class="zone-box zone-amber">
            <span class="zone-label">当前在学区</span>
            {{ snapshot.knowledge_boundary.learning_nodes.join('；') }}
          </div>
          <div class="zone-box zone-red">
            <span class="zone-label">未学禁区词表（Guardrail 强拦截）</span>
            {{ snapshot.knowledge_boundary.forbidden_unlearned_terms.join('、') }}
          </div>
        </div>

        <div class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">慢思考决策 X-Ray &amp; 质检门控</h3>
            <span v-if="latestTurn" class="chip" :class="latestTurn.guardrail.passed ? 'chip-teal' : 'chip-red'">
              {{ latestTurn.guardrail.passed ? 'Guardrail 通过' : '触发重写' }} · {{ latestTurn.guardrail.final_char_count }} 字
            </span>
          </div>
          <div v-if="latestTurn" class="muted-meta">
            {{ latestTurn.perception.note }} · Step Reward:
            <strong style="color: var(--brand);">{{ latestTurn.reward.step_reward >= 0 ? '+' : '' }}{{ latestTurn.reward.step_reward }}</strong>
          </div>
          <pre class="xray-box">{{ decisionPreview }}</pre>
        </div>
      </template>

      <!-- ==================== TAB 3: SETTINGS & BRIDGE ==================== -->
      <template v-else>
        <div class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">高拟真机制开关</h3>
            <span class="muted-meta">{{ health?.llmReady ? health.llmModel : '离线规则模式' }}</span>
          </div>
          <div class="setting-list">
            <label class="setting-row">
              <span>抗讨好与认知惯性</span>
              <input type="checkbox" switch :checked="realism.anti_sycophancy" @change="toggleFlag('anti_sycophancy', $event)" />
            </label>
            <label class="setting-row">
              <span>碎片口语字数限制</span>
              <input type="checkbox" switch :checked="realism.minimal_disclosure" @change="toggleFlag('minimal_disclosure', $event)" />
            </label>
            <label class="setting-row">
              <span>认知过载听觉截断</span>
              <input type="checkbox" switch :checked="realism.cognitive_overload" @change="toggleFlag('cognitive_overload', $event)" />
            </label>
            <label class="setting-row">
              <span>假懂 / 装懂机制</span>
              <input type="checkbox" switch :checked="realism.pseudo_understanding" @change="toggleFlag('pseudo_understanding', $event)" />
            </label>
            <label class="setting-row">
              <span>启用实时大模型推理</span>
              <input
                type="checkbox"
                switch
                :checked="realism.use_live_llm"
                :disabled="!health?.llmReady"
                @change="toggleFlag('use_live_llm', $event)"
              />
            </label>
          </div>
        </div>

        <div v-if="snapshot.mode === 'zhizhi_bridge'" class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">知之教师端(8000)联调设置</h3>
            <span class="chip" :class="sseConnected ? 'chip-teal' : 'chip-amber'">
              {{ sseConnected ? 'SSE 已连接' : 'SSE 重连中' }}
            </span>
          </div>
          <label class="setting-row" title="在教师端(5173)点击下一环节时，学生端自动跟答">
            <span>监听教师端操作自动跟答</span>
            <input
              type="checkbox"
              switch
              :checked="autoFollowTeacher"
              :disabled="!bridgeLive?.connected || sessionTerminated || autoLoopActive"
              @change="onFollowChange"
            />
          </label>
          <div class="dev-box">
            <div>连接状态：<strong>{{ bridgeLive?.connected ? '在线' : '离线' }}</strong><template v-if="bridgeLive?.rtt_ms !== null && bridgeLive?.rtt_ms !== undefined"> · RTT {{ bridgeLive.rtt_ms }}ms</template></div>
            <div>教师端消息水位：#{{ bridgeLive?.latest_msg_id ?? 0 }} · 板书阶段 {{ bridgeLive?.step_index ?? 1 }}/{{ bridgeLive?.total_steps ?? 5 }}</div>
            <div v-if="bridgeLive?.teacher_llm_degraded" style="color: var(--red); font-weight: 700;">
              警告：教师端大模型回复降级，请检查教师端 Key
            </div>
          </div>
          <a
            class="btn btn-sm"
            href="http://127.0.0.1:5173/"
            target="_blank"
            rel="noopener noreferrer"
          >
            打开知之教师端工作台(5173) ↗
          </a>
        </div>

        <div class="pane-section">
          <div class="pane-title-row">
            <h3 class="pane-title">学生画像与开发者接口</h3>
            <span class="muted-meta">Session {{ snapshot.session_id.slice(-6) }}</span>
          </div>
          <div class="dev-box">
            <div style="color: var(--text-secondary);">
              <strong>{{ snapshot.student_profile.display_name }}</strong>（{{ snapshot.student_profile.archetype_label }}）：
              {{ snapshot.student_profile.personality_summary }}
            </div>
            <div style="margin-block-start: 4px;">
              视觉引擎：<strong>{{ health?.visionReady ? `VLM (${health.visionModel})` : '结构化同步（.env 配 VISION_LLM_* 可启 VLM）' }}</strong>
            </div>
            <div><code>POST /api/env/reset</code> · <code>/api/env/step</code> · <code>/api/bridge/zhizhi/visual-frame</code></div>
          </div>
        </div>
      </template>
    </div>
  </aside>
</template>
