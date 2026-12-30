<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { api } from '../api';
import type { ScenarioGeneratePayload, ScenarioSummary } from '../types';

const props = defineProps<{
  llmReady: boolean;
  useLiveLlm: boolean;
}>();

const emit = defineEmits<{
  (e: 'created', scenario: ScenarioSummary): void;
}>();

const dialogRef = ref<HTMLDialogElement>();
const dialogAttrs: Record<string, string> = { closedby: 'any' };

const generating = ref(false);
const formError = ref('');

const STAGE_GRADES: Record<string, string[]> = {
  小学: ['三年级', '四年级', '五年级', '六年级'],
  初中: ['七年级', '八年级', '九年级'],
  高中: ['高一', '高二', '高三'],
};

const QUICK_TEMPLATES: Array<{
  label: string;
  stage: string;
  grade: string;
  semester: string;
  time_label: string;
  subject: string;
  textbook_version: string;
  topic_name: string;
  student_name: string;
  student_level: 'struggling' | 'moderate' | 'advanced';
}> = [
  {
    label: '九年级化学 · 质量守恒定律',
    stage: '初中',
    grade: '九年级',
    semester: '上学期',
    time_label: '期中前（第6周）',
    subject: '化学',
    textbook_version: '人教版',
    topic_name: '质量守恒定律与化学方程式配平',
    student_name: '周同学',
    student_level: 'moderate',
  },
  {
    label: '七年级数学 · 一元一次方程',
    stage: '初中',
    grade: '七年级',
    semester: '上学期',
    time_label: '期中后（第10周）',
    subject: '数学',
    textbook_version: '人教版',
    topic_name: '一元一次方程的移项与去分母',
    student_name: '陈同学',
    student_level: 'struggling',
  },
  {
    label: '高一物理 · 匀变速直线运动',
    stage: '高中',
    grade: '高一',
    semester: '上学期',
    time_label: '期中前（第5周）',
    subject: '物理',
    textbook_version: '人教版',
    topic_name: '加速度与匀变速直线运动 v-t 图像',
    student_name: '苏同学',
    student_level: 'moderate',
  },
  {
    label: '六年级语文 · 记叙文修辞赏析',
    stage: '小学',
    grade: '六年级',
    semester: '下学期',
    time_label: '小升初一轮复习（第8周）',
    subject: '语文',
    textbook_version: '部编版',
    topic_name: '比喻与拟人修辞手法的辨析与表达效果',
    student_name: '小满',
    student_level: 'moderate',
  },
];

const form = reactive({
  education_stage: '初中',
  grade: '九年级',
  semester: '上学期',
  time_label: '期中前（第6周）',
  subject: '化学',
  textbook_version: '人教版',
  topic_name: '',
  student_name: '林同学',
  student_level: 'moderate' as 'struggling' | 'moderate' | 'advanced',
});

const gradeOptions = computed(() => STAGE_GRADES[form.education_stage] || STAGE_GRADES['初中']);

function onStageChange(): void {
  const opts = gradeOptions.value;
  if (!opts.includes(form.grade)) {
    form.grade = opts[0];
  }
}

function applyTemplate(tpl: (typeof QUICK_TEMPLATES)[number]): void {
  form.education_stage = tpl.stage;
  form.grade = tpl.grade;
  form.semester = tpl.semester;
  form.time_label = tpl.time_label;
  form.subject = tpl.subject;
  form.textbook_version = tpl.textbook_version;
  form.topic_name = tpl.topic_name;
  form.student_name = tpl.student_name;
  form.student_level = tpl.student_level;
  formError.value = '';
}

function openModal(): void {
  formError.value = '';
  const el = dialogRef.value;
  if (!el || el.open) return;
  el.showModal();
}

function closeModal(): void {
  if (generating.value) return;
  const el = dialogRef.value;
  if (!el || !el.open) return;
  el.close();
}

async function handleSubmit(): Promise<void> {
  const topic = form.topic_name.trim();
  const subject = form.subject.trim();
  if (!topic || !subject) {
    formError.value = '请填写完整的学科和具体知识点名称。';
    return;
  }

  generating.value = true;
  formError.value = '';
  try {
    const payload: ScenarioGeneratePayload = {
      education_stage: form.education_stage,
      grade: form.grade,
      semester: form.semester,
      time_label: form.time_label.trim() || `${form.grade}${form.semester}`,
      subject,
      textbook_version: form.textbook_version.trim() || '人教版',
      topic_name: topic,
      student_name: form.student_name.trim() || '林同学',
      student_level: form.student_level,
      use_live_llm: props.llmReady && props.useLiveLlm,
    };
    const created = await api.generateScenario(payload);
    dialogRef.value?.close();
    emit('created', created);
  } catch (err) {
    formError.value = (err as Error).message || '生成教学场景失败，请重试。';
  } finally {
    generating.value = false;
  }
}

defineExpose({ openModal, closeModal });

onMounted(() => {
  const el = dialogRef.value;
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
      if (!generating.value && pressedOutside && isOutside(e)) el.close();
    });
  }
});
</script>

<template>
  <!-- Native modal dialog without redundant role="dialog" or aria-modal -->
  <dialog
    id="scenario-creator-dialog"
    ref="dialogRef"
    class="report-dialog creator-dialog"
    aria-labelledby="creator-dialog-title"
    v-bind="dialogAttrs"
  >
    <header class="dialog-head">
      <div>
        <h1 id="creator-dialog-title" class="dialog-title">AI 动态新建课程与学生仿真场景</h1>
        <div class="brand-sub">支持任意学段、年级、学期进度与学科，自动生成三态知识边界、典型迷思库与课堂脚本</div>
      </div>
      <form method="dialog">
        <button type="submit" class="btn btn-sm" :disabled="generating">关闭</button>
      </form>
    </header>

    <div>
      <div class="field-hint" style="margin-block-end: 6px;">快速填充示例（点击即可一键填入，也可自由编辑）：</div>
      <div class="quick-chips">
        <button
          v-for="tpl in QUICK_TEMPLATES"
          :key="tpl.label"
          type="button"
          class="preset-btn"
          :disabled="generating"
          @click="applyTemplate(tpl)"
        >
          {{ tpl.label }}
        </button>
      </div>
    </div>

    <form class="creator-form" @submit.prevent="handleSubmit">
      <div class="form-grid">
        <div class="form-field">
          <label for="sc-stage">学段</label>
          <select id="sc-stage" v-model="form.education_stage" class="form-select" :disabled="generating" @change="onStageChange">
            <option value="小学">小学</option>
            <option value="初中">初中</option>
            <option value="高中">高中</option>
          </select>
        </div>

        <div class="form-field">
          <label for="sc-grade">年级</label>
          <select id="sc-grade" v-model="form.grade" class="form-select" :disabled="generating">
            <option v-for="g in gradeOptions" :key="g" :value="g">{{ g }}</option>
          </select>
        </div>

        <div class="form-field">
          <label for="sc-semester">学期</label>
          <select id="sc-semester" v-model="form.semester" class="form-select" :disabled="generating">
            <option value="上学期">上学期</option>
            <option value="下学期">下学期</option>
          </select>
        </div>

        <div class="form-field">
          <label for="sc-time">教学时间段（进度锚点）</label>
          <input
            id="sc-time"
            v-model="form.time_label"
            class="form-input"
            type="text"
            placeholder="如：期中前（第6周）"
            :disabled="generating"
          />
        </div>

        <div class="form-field">
          <label for="sc-subject">学科</label>
          <input
            id="sc-subject"
            v-model="form.subject"
            class="form-input"
            type="text"
            list="subject-suggestions"
            placeholder="如：数学、物理、化学、英语、语文"
            required
            :disabled="generating"
          />
          <datalist id="subject-suggestions">
            <option value="数学" />
            <option value="物理" />
            <option value="化学" />
            <option value="英语" />
            <option value="语文" />
            <option value="生物" />
            <option value="历史" />
            <option value="地理" />
          </datalist>
        </div>

        <div class="form-field">
          <label for="sc-textbook">教材版本</label>
          <input
            id="sc-textbook"
            v-model="form.textbook_version"
            class="form-input"
            type="text"
            list="textbook-suggestions"
            placeholder="如：人教版、北师大版、部编版"
            :disabled="generating"
          />
          <datalist id="textbook-suggestions">
            <option value="人教版" />
            <option value="北师大版" />
            <option value="部编版" />
            <option value="外研版" />
            <option value="沪教版" />
            <option value="苏教版" />
          </datalist>
        </div>

        <div class="form-field form-field-wide">
          <label for="sc-topic">具体课题 / 核心知识点（必填）</label>
          <input
            id="sc-topic"
            v-model="form.topic_name"
            class="form-input"
            type="text"
            autofocus
            required
            placeholder="例如：质量守恒定律与化学方程式配平 / 勾股定理逆定理 / 定语从句关系代词"
            :disabled="generating"
          />
        </div>

        <div class="form-field">
          <label for="sc-student">虚拟学生姓名</label>
          <input
            id="sc-student"
            v-model="form.student_name"
            class="form-input"
            type="text"
            placeholder="如：林同学"
            :disabled="generating"
          />
        </div>

        <div class="form-field form-field-span2">
          <label for="sc-level">学生基础档位与性格画像</label>
          <select id="sc-level" v-model="form.student_level" class="form-select" :disabled="generating">
            <option value="struggling">基础薄弱型（初始掌握偏低、易受生活直觉误导、抗压较弱）</option>
            <option value="moderate">中等谨慎型（有典型迷思、容易半懂装懂、需精准脚手架点拨）</option>
            <option value="advanced">基础较好型（概念较稳、偶尔审题跃步、适合测深度迁移）</option>
          </select>
        </div>
      </div>

      <div v-if="formError" class="zone-box zone-red" role="alert">
        {{ formError }}
      </div>

      <footer class="dialog-footer">
        <span class="field-hint">
          {{ llmReady && useLiveLlm ? '将调用实时 LLM 按该年级课标严格生成禁区词表与典型迷思（约 5~10 秒），并永久入库。' : '当前为离线规则模式，将自动构建标准学科模板并入库。' }}
        </span>
        <div style="display: flex; gap: 8px; flex-shrink: 0;">
          <button type="button" class="btn" :disabled="generating" @click="closeModal">取消</button>
          <button type="submit" class="btn btn-teal" :disabled="generating || !form.topic_name.trim()">
            {{ generating ? 'AI 正在生成课标场景…' : '生成并开始本节课' }}
          </button>
        </div>
      </footer>
    </form>
  </dialog>
</template>
