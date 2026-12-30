export type BoardMode = 'coordinate_graph' | 'text_notes';

export interface HealthInfo {
  ok: boolean;
  service: string;
  llmReady: boolean;
  llmSource: 'local_env' | 'shared_teacher_env' | 'offline_simulator';
  llmModel: string;
  speakerModel: string;
  visionReady?: boolean;
  visionModel?: string | null;
  teacherDemoUrl: string;
  teacherDemoConnected: boolean;
  teacherDemoRttMs?: number | null;
  teacherDemoScenario: string | null;
  databaseBackend: string;
}

export interface VisualPerceptionResult {
  frame_id: string;
  source: string;
  vision_engine: 'vlm_pixel' | 'structured_sync' | 'metadata_fallback';
  slide_title: string;
  dimensions_label: string;
  visible_elements: string[];
  extracted_text: string;
  student_visual_impression: string;
  visual_confusion_points: string[];
}

export interface LectureVisualFrameDTO {
  frame_id: string;
  seq: number;
  source: 'teacher_api_image' | 'teacher_state_rendered' | 'teacher_push' | 'screen_capture';
  mime_type: string;
  width: number;
  height: number;
  byte_size: number;
  image_url: string;
  slide_title: string;
  caption: string;
  round_index: number;
  step_index: number;
  updated_at: number;
  frame_hash: string;
  visual_perception: VisualPerceptionResult | null;
}

export interface VisualFramePushPayload {
  image_data_url?: string | null;
  image_url?: string | null;
  slide_title?: string;
  caption?: string;
  round_index?: number | null;
  step_index?: number | null;
  source?: 'teacher_push' | 'screen_capture' | 'teacher_api_image';
  session_id?: string | null;
}

export interface BridgeLiveStatus {
  connected: boolean;
  rtt_ms: number | null;
  course_title: string;
  teacher_name: string;
  student_name: string;
  ended: boolean;
  elapsed_seconds: number;
  round_index: number;
  step_index: number;
  total_steps: number;
  question: string;
  board_title: string;
  formulas: string[];
  lines: number[][];
  total_interactions: number;
  student_turns_count: number;
  latest_msg_id: number;
  latest_msg_role: string;
  latest_teacher_msg_id: number;
  latest_teacher_text: string;
  latest_student_msg_id: number;
  latest_student_text: string;
  teacher_score: number | null;
  teacher_strategy: string | null;
  teacher_llm_degraded: boolean;
  in_flight: boolean;
  stage: string;
  stage_label: string;
  has_visual_frame?: boolean;
  visual_frame_id?: string;
  visual_source?: string;
}

export interface BridgeStageEvent {
  session_id: string | null;
  in_flight: boolean;
  stage: string;
  label: string;
  step_num: number;
  total_steps: number;
}

export interface RealismFlags {
  anti_sycophancy: boolean;
  minimal_disclosure: boolean;
  cognitive_overload: boolean;
  pseudo_understanding: boolean;
  use_live_llm: boolean;
}

export interface StressPreset {
  label: string;
  text: string;
}

export interface ScenarioSummary {
  scenario_id: string;
  is_builtin: boolean;
  course_title: string;
  education_stage: string;
  grade: string;
  semester: string;
  time_label: string;
  subject: string;
  textbook_version: string;
  topic_name: string;
  student_name: string;
  board_mode: BoardMode;
}

export interface ScenarioGeneratePayload {
  education_stage: string;
  grade: string;
  semester: string;
  time_label: string;
  subject: string;
  textbook_version: string;
  topic_name: string;
  student_name: string;
  student_level: 'struggling' | 'moderate' | 'advanced';
  use_live_llm: boolean;
}

export interface BlackboardState {
  board_mode?: BoardMode;
  title: string;
  formulas: string[];
  lines: number[][];
  visual_summary: string;
  stage_name: string;
  step_index: number;
  total_steps: number;
  image_url?: string;
  frame_id?: string;
  visual_source?: string;
  visual_perception?: VisualPerceptionResult | null;
}

export interface MisconceptionState {
  id: string;
  dimension: string;
  title: string;
  description: string;
  belief_strength: number;
  resistance_threshold: number;
  verified_resolved: boolean;
}

export interface LatentGroundTruth {
  affective: {
    attention: number;
    engagement: number;
    confidence: number;
  };
  cognitive: Record<string, number>;
  dimension_weights?: Record<string, number>;
  overall_score: number;
  active_misconceptions: MisconceptionState[];
  consecutive_errors: number;
  is_pseudo_understanding: boolean;
}

export interface PerceptionResult {
  original_char_count: number;
  question_count: number;
  cognitive_load_score: number;
  overloaded: boolean;
  perceived_teacher_text: string;
  dropped_middle_segment: boolean;
  note: string;
}

export interface CognitiveDecision {
  action: string;
  evidence_strength: number;
  matched_anchors: string[];
  triggered_misconception_id: string | null;
  resisted_sycophancy: boolean;
  bluff_triggered: boolean;
  correct_parts: string[];
  error_or_confusion_part: string;
  cognitive_deltas: Record<string, number>;
  affective_deltas: Record<string, number>;
  max_reply_chars: number;
  think_latency_ms: number;
  internal_monologue: string;
  engine_mode: 'llm_guided' | 'rule_engine';
}

export interface GuardrailReport {
  passed: boolean;
  forbidden_term_hits: string[];
  ai_marker_hits: string[];
  length_exceeded: boolean;
  rewrite_triggered: boolean;
  final_char_count: number;
}

export interface RewardSignals {
  cognitive_gain: number;
  misconception_reduction: number;
  overload_penalty: number;
  bluff_risk_flag: boolean;
  scaffolding_effective: boolean;
  step_reward: number;
}

export interface TurnRecordDTO {
  turn_index: number;
  round_index: number;
  teacher_text: string;
  blackboard: BlackboardState;
  student_reply: string;
  student_action_type: string;
  response_latency_ms: number;
  perception: PerceptionResult;
  decision: CognitiveDecision;
  guardrail: GuardrailReport;
  ground_truth_score: number;
  ground_truth_dimensions: Record<string, number>;
  teacher_estimate_score: number | null;
  teacher_estimate_dimensions: Record<string, number> | null;
  teacher_followup_reply: string;
  reward: RewardSignals;
}

export interface SessionSnapshot {
  session_id: string;
  mode: 'standalone' | 'zhizhi_bridge' | 'gym_api';
  status: 'active' | 'ended_by_student' | 'ended_by_teacher' | string;
  initial_score: number;
  scenario: {
    scenario_id: string;
    board_mode: BoardMode;
    course_title: string;
    curriculum_scope: {
      education_stage: string;
      grade: string;
      semester: string;
      time_label: string;
      subject: string;
      textbook_version: string;
      topic_name: string;
    };
    stress_presets: StressPreset[];
  };
  student_profile: {
    student_id: string;
    display_name: string;
    archetype_label: string;
    personality_summary: string;
    cognitive_load_char_limit: number;
  };
  knowledge_boundary: {
    mastered_nodes: string[];
    learning_nodes: string[];
    forbidden_unlearned_terms: string[];
  };
  realism: RealismFlags;
  current_round_index: number;
  current_round: {
    round_index: number;
    board_mode?: BoardMode;
    question: string;
    board_title: string;
    formulas: string[];
    lines: number[][];
    stage_name: string;
    step_index: number;
    total_steps: number;
  };
  ground_truth: LatentGroundTruth;
  latest_teacher_estimate: {
    score?: number;
    predicted_score?: number;
    dimensions?: Record<string, number>;
    intervention_strategy?: string;
    teacher_followup_reply?: string;
  } | null;
  turns: TurnRecordDTO[];
  teacher_demo_connected: boolean;
  bridge_live?: BridgeLiveStatus | null;
  last_answered_teacher_msg_id?: number;
  visual_frame?: LectureVisualFrameDTO | null;
}

export interface TeacherDiagnosticIssue {
  issue_type: string;
  turn_index: number;
  severity: 'high' | 'medium' | 'low';
  evidence: string;
  actionable_fix: string;
}

export interface SessionReport {
  session_id: string;
  total_turns: number;
  initial_score: number;
  final_score: number;
  net_cognitive_gain: number;
  overload_count: number;
  sycophancy_resisted_count: number;
  bluff_count: number;
  guardrail_pass_rate: number;
  dual_blind_mae: number | null;
  misconception_summary: Array<{
    id: string;
    dimension: string;
    title: string;
    final_belief: number;
    resolved: boolean;
  }>;
  diagnosed_teacher_issues: TeacherDiagnosticIssue[];
  trajectory: Array<{
    turn_index: number;
    action: string;
    ground_truth_score: number;
    teacher_estimate_score: number | null;
    teacher_strategy: string | null;
  }>;
}
