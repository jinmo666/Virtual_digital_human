<script setup lang="ts">
import { onMounted, ref } from 'vue';
import type { SessionReport } from '../types';

const props = defineProps<{
  report: SessionReport | null;
}>();

const dialogRef = ref<HTMLDialogElement>();
const dialogAttrs: Record<string, string> = { closedby: 'any' };

function openModal(): void {
  const el = dialogRef.value;
  if (!el || el.open) return;
  el.showModal();
}

function closeModal(): void {
  const el = dialogRef.value;
  if (!el || !el.open) return;
  el.close();
}

defineExpose({ openModal, closeModal });

onMounted(() => {
  const el = dialogRef.value;
  if (!el) return;
  // Progressive enhancement fallback for browsers without native dialog closedBy support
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
</script>

<template>
  <!-- Native modal dialog without redundant role="dialog" or aria-modal -->
  <dialog
    id="teacher-gym-report-dialog"
    ref="dialogRef"
    class="report-dialog"
    aria-labelledby="report-dialog-title"
    v-bind="dialogAttrs"
  >
    <header class="dialog-head">
      <h1 id="report-dialog-title" class="dialog-title">Teacher Gym 课堂双盲复盘与老师弱点诊断报告</h1>
      <form method="dialog">
        <button type="submit" class="btn btn-sm" autofocus>关闭</button>
      </form>
    </header>

    <template v-if="report">
      <div class="kpi-grid">
        <div class="metric-tile">
          <div class="metric-val">{{ report.total_turns }}</div>
          <div class="metric-lbl">总互动轮次</div>
        </div>
        <div class="metric-tile">
          <div class="metric-val" style="color: var(--teal);">
            {{ report.net_cognitive_gain >= 0 ? '+' : '' }}{{ report.net_cognitive_gain }}
          </div>
          <div class="metric-lbl">真实认知净增益</div>
        </div>
        <div class="metric-tile">
          <div class="metric-val" style="color: var(--red);">{{ report.overload_count }}</div>
          <div class="metric-lbl">触发认知过载</div>
        </div>
        <div class="metric-tile">
          <div class="metric-val" style="color: var(--amber);">{{ report.sycophancy_resisted_count }}</div>
          <div class="metric-lbl">抗讨好拦截次数</div>
        </div>
        <div class="metric-tile">
          <div class="metric-val" style="color: var(--purple);">{{ report.bluff_count }}</div>
          <div class="metric-lbl">假懂风险次数</div>
        </div>
        <div class="metric-tile">
          <div class="metric-val" style="color: var(--blue);">
            {{ report.dual_blind_mae !== null ? report.dual_blind_mae : '--' }}
          </div>
          <div class="metric-lbl">双盲估值 MAE</div>
        </div>
      </div>

      <div>
        <h2 style="font-size: 14px; margin: 4px 0 8px; color: var(--navy);">自动诊断出的老师端可优化问题</h2>
        <div v-if="report.diagnosed_teacher_issues.length === 0" class="zone-box zone-green">
          本节课暂未触发认知过载、空泛追问或假懂漏检问题，教学节奏表现良好！
        </div>
        <div style="display: flex; flex-direction: column; gap: 8px;">
          <div
            v-for="(issue, idx) in report.diagnosed_teacher_issues"
            :key="idx"
            class="issue-card"
            :class="{ high: issue.severity === 'high' }"
          >
            <div style="font-weight: 800; margin-block-end: 3px;">
              [第 {{ issue.turn_index }} 轮 · {{ issue.issue_type }}]
            </div>
            <div><strong>证据：</strong>{{ issue.evidence }}</div>
            <div style="margin-block-start: 3px; color: var(--navy);"><strong>优化建议：</strong>{{ issue.actionable_fix }}</div>
          </div>
        </div>
      </div>

      <div>
        <h2 style="font-size: 14px; margin: 4px 0 8px; color: var(--navy);">迷思演进终态</h2>
        <div v-for="m in report.misconception_summary" :key="m.id" class="misc-item">
          <div class="misc-head">
            <span>{{ m.id }}（{{ m.dimension }}）· {{ m.title }}</span>
            <span class="badge" :class="m.resolved ? 'badge-teal' : 'badge-amber'">
              {{ m.resolved ? '已验证解除' : `剩余信念 ${Math.round(m.final_belief * 100)}%` }}
            </span>
          </div>
        </div>
      </div>
    </template>
  </dialog>
</template>
