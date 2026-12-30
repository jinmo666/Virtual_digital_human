import type {
  BridgeLiveStatus,
  HealthInfo,
  LectureVisualFrameDTO,
  RealismFlags,
  ScenarioGeneratePayload,
  ScenarioSummary,
  SessionReport,
  SessionSnapshot,
  VisualFramePushPayload,
} from './types';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    ...init,
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const detail =
      (data as { detail?: string; error?: string } | null)?.detail ||
      (data as { error?: string } | null)?.error ||
      `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export const api = {
  health(): Promise<HealthInfo> {
    return request<HealthInfo>('/api/health');
  },
  listScenarios(): Promise<ScenarioSummary[]> {
    return request<ScenarioSummary[]>('/api/scenarios');
  },
  generateScenario(payload: ScenarioGeneratePayload): Promise<ScenarioSummary> {
    return request<ScenarioSummary>('/api/scenarios/generate', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  deleteScenario(scenarioId: string): Promise<{ ok: boolean; deleted: string }> {
    return request<{ ok: boolean; deleted: string }>(`/api/scenarios/${encodeURIComponent(scenarioId)}`, {
      method: 'DELETE',
    });
  },
  resetSession(
    scenarioId: string,
    mode: 'standalone' | 'zhizhi_bridge',
    realism: RealismFlags,
  ): Promise<SessionSnapshot> {
    return request<SessionSnapshot>('/api/env/reset', {
      method: 'POST',
      body: JSON.stringify({ scenario_id: scenarioId, mode, seed: 42, realism }),
    });
  },
  getSession(sessionId: string): Promise<SessionSnapshot> {
    return request<SessionSnapshot>(`/api/env/session/${encodeURIComponent(sessionId)}`);
  },
  terminateSession(
    sessionId: string,
    opts: { terminated_by: 'student' | 'teacher'; sync_end_teacher?: boolean; reason?: string },
  ): Promise<SessionSnapshot> {
    return request<SessionSnapshot>(`/api/env/session/${encodeURIComponent(sessionId)}/terminate`, {
      method: 'POST',
      body: JSON.stringify(opts),
    });
  },
  standaloneStep(
    sessionId: string,
    opts: { custom_teacher_text?: string | null; advance_round?: boolean; realism_override?: RealismFlags },
  ): Promise<SessionSnapshot> {
    return request<SessionSnapshot>('/api/standalone/step', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId, ...opts }),
    });
  },
  bridgeStatus(): Promise<BridgeLiveStatus> {
    return request<BridgeLiveStatus>('/api/bridge/zhizhi/status');
  },
  bridgeSyncReset(scenarioId: string, realism: RealismFlags): Promise<SessionSnapshot> {
    return request<SessionSnapshot>('/api/bridge/zhizhi/sync-reset', {
      method: 'POST',
      body: JSON.stringify({ scenario_id: scenarioId, seed: 42, realism }),
    });
  },
  bridgeZhizhiStep(
    sessionId: string,
    opts: {
      realism_override?: RealismFlags;
      override_teacher_text?: string | null;
      only_if_new_teacher_msg?: boolean;
    },
  ): Promise<SessionSnapshot> {
    return request<SessionSnapshot>('/api/bridge/zhizhi/step', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId, ...opts }),
    });
  },
  bridgeNextRound(): Promise<{ ok: boolean; bridge_live: BridgeLiveStatus; visual_frame?: LectureVisualFrameDTO | null }> {
    return request<{ ok: boolean; bridge_live: BridgeLiveStatus; visual_frame?: LectureVisualFrameDTO | null }>(
      '/api/bridge/zhizhi/next-round',
      {
        method: 'POST',
        body: '{}',
      },
    );
  },
  getCurrentVisualFrame(sessionId?: string): Promise<LectureVisualFrameDTO | null> {
    const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
    return request<LectureVisualFrameDTO | null>(`/api/bridge/zhizhi/visual-frame/current${q}`);
  },
  pushVisualFrame(payload: VisualFramePushPayload): Promise<LectureVisualFrameDTO> {
    return request<LectureVisualFrameDTO>('/api/bridge/zhizhi/visual-frame', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  pushSampleVisualFrame(sessionId?: string): Promise<LectureVisualFrameDTO> {
    const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
    return request<LectureVisualFrameDTO>(`/api/bridge/zhizhi/visual-frame/sample${q}`, {
      method: 'POST',
      body: '{}',
    });
  },
  clearVisualFrameOverride(): Promise<{
    ok: boolean;
    bridge_live: BridgeLiveStatus;
    visual_frame: LectureVisualFrameDTO | null;
  }> {
    return request<{
      ok: boolean;
      bridge_live: BridgeLiveStatus;
      visual_frame: LectureVisualFrameDTO | null;
    }>('/api/bridge/zhizhi/visual-frame', { method: 'DELETE' });
  },
  bridgeEndClass(
    sessionId?: string,
  ): Promise<{ ok: boolean; bridge_live: BridgeLiveStatus; teacher_evaluation?: Record<string, unknown> | null }> {
    return request<{ ok: boolean; bridge_live: BridgeLiveStatus; teacher_evaluation?: Record<string, unknown> | null }>(
      '/api/bridge/zhizhi/end-class',
      { method: 'POST', body: JSON.stringify({ session_id: sessionId ?? null }) },
    );
  },
  bridgeResetTeacher(): Promise<{ ok: boolean; bridge_live: BridgeLiveStatus }> {
    return request<{ ok: boolean; bridge_live: BridgeLiveStatus }>('/api/bridge/zhizhi/reset-teacher', {
      method: 'POST',
      body: '{}',
    });
  },
  getReport(sessionId: string): Promise<SessionReport> {
    return request<SessionReport>(`/api/env/report/${encodeURIComponent(sessionId)}`);
  },
};
