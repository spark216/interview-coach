import type { AsrDraftResult, AsrDraftSegment, SessionConfig } from '../types';
import {
  dict,
  normalizeAttempt,
  normalizeDashboard,
  normalizeModels,
  normalizeReport,
  normalizeSession,
  normalizeSessionSummaries,
  normalizeTopic,
  normalizeTopics,
  optionalBoolean,
  optionalText,
} from './normalize';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ?? '';
const API_TOKEN = import.meta.env.VITE_INTERVIEW_TOKEN as string | undefined;

const errorLabels: Record<string, string> = {
  session_revision_conflict: '会话状态已更新。请重新读取后继续，原回答不会被覆盖。',
  answer_already_submitted: '本题已经保存过回答，可以直接进入下一题。',
  answer_required: '请先保存本题回答，再进入下一题。',
  follow_up_not_available: '当前题无法使用证据追问，可以继续使用规则题目。',
  session_already_completed: '本场会话已经完成。',
  audio_already_attached: '这条回答已有录音，不能覆盖原文件。',
  audio_not_found: '这条回答没有已保存的录音。',
  unsupported_audio_type: '当前录音格式不受支持，请换用新版 Chrome 或 Edge 重录。',
  invalid_audio_signature: '录音文件校验失败，请重新录音，原始回答文字仍已保留。',
  audio_too_large: '录音超过本地 20MB 限制，请缩短回答后重录。',
  attempt_not_found: '没有找到这条作答记录。',
  session_not_found: '没有找到这场会话。',
  local_token_required: '本地访问令牌不匹配，请通过 npm run dev 启动前后端。',
  model_not_configured: '尚未配置本地 ASR 服务。录音和手动文字已保留，请检查配置后重试。',
  model_not_ready: '本地 ASR 服务尚未就绪，请稍后重试或手动填写。',
  invalid_audio: '无法解码这段录音，请重新录制或手动填写。',
  audio_too_long: '录音超过本次转写的时长上限，请缩短后重录或手动填写。',
  asr_invalid_segment: '录音片段或参数不符合识别要求。',
  asr_loopback_rejected: '本地识别服务拒绝了转发请求，请检查服务配置。',
  asr_timeout: '识别服务响应超时，录音和文字已保留。服务可能仍在处理，请稍后重试。',
  asr_contract_error: '识别服务接口不一致，请检查转码与转发配置。',
  asr_invalid_response: '识别服务返回了无法确认的结果，请重试或手动填写。',
  asr_unavailable: '无法连接本地识别服务。录音和文字已保留，可稍后重试或手动填写。',
  ffmpeg_unavailable: '本机缺少音频转码工具，无法生成草稿。',
};

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code = '') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

async function request(path: string, init: RequestInit = {}): Promise<unknown> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (API_TOKEN) headers.set('X-Interview-Token', API_TOKEN);

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch (reason) {
    if (reason instanceof Error && reason.name === 'AbortError') throw reason;
    throw new ApiError('无法连接本地服务。请确认 API 已在 127.0.0.1:8767 启动。', 0);
  }

  if (!response.ok) {
    const body = await response.text();
    let detail = body;
    let code = '';
    try {
      const parsed = JSON.parse(body) as {
        detail?: string | Array<{ msg?: string }>;
        message?: string;
        error?: { code?: string; message?: string };
      };
      if (parsed.error?.code) {
        code = parsed.error.code;
        detail = parsed.error.message || code;
      } else if (typeof parsed.detail === 'string') {
        code = parsed.detail;
        detail = parsed.detail;
      } else if (Array.isArray(parsed.detail)) {
        detail = parsed.detail.map((item) => item.msg).filter(Boolean).join('；');
      } else if (parsed.message) {
        detail = parsed.message;
      }
    } catch {
      // Keep the plain-text response when it is not JSON.
    }
    throw new ApiError(errorLabels[code] ?? (detail || `请求失败（HTTP ${response.status}）`), response.status, code);
  }

  if (response.status === 204) return null;
  const contentType = response.headers.get('Content-Type') ?? '';
  return contentType.includes('application/json') ? response.json() : response.text();
}

function jsonBody(value: unknown): RequestInit {
  return { method: 'POST', body: JSON.stringify(value) };
}

function invalidDraftSegment() {
  return new ApiError('分段转写的时间或状态无法确认。请回听录音或重试。', 502, 'asr_invalid_response');
}

function parseDraftSegment(input: unknown): AsrDraftSegment {
  const raw = dict(input);
  const { start_ms: startMs, end_ms: endMs, status } = raw;
  const id = optionalText(raw.segment_id);
  if (status !== 'ok' && status !== 'silence' && status !== 'failed' && status !== 'not_attempted') {
    throw invalidDraftSegment();
  }
  if (!id || typeof startMs !== 'number' || typeof endMs !== 'number' || startMs < 0
    || !Number.isSafeInteger(startMs) || !Number.isSafeInteger(endMs) || endMs <= startMs
    || endMs - startMs > 30_000) throw invalidDraftSegment();
  const text = optionalText(raw.text);
  if (status === 'ok' && !text) throw invalidDraftSegment();
  return {
    id, startMs, endMs, status, text, languageGuess: optionalText(raw.language_guess, 'unknown'),
    needsReview: optionalBoolean(raw.needs_review) ?? false, errorMessage: optionalText(dict(raw.error).message),
  };
}

function parseDraftSegments(input: unknown, durationMs: unknown): AsrDraftSegment[] {
  if (!Array.isArray(input) || !input.length || input.length > 5) throw invalidDraftSegment();
  let cursor = 0;
  const ids = new Set<string>();
  const segments = input.map(entry => {
    const part = parseDraftSegment(entry);
    if (ids.has(part.id) || part.startMs !== cursor) throw invalidDraftSegment();
    ids.add(part.id);
    cursor = part.endMs;
    return part;
  });
  if (cursor !== durationMs || cursor > 120_000) throw invalidDraftSegment();
  return segments;
}

function segmentedDraftStatus(segments: AsrDraftSegment[]): AsrDraftResult['status'] {
  const recognized = segments.some(part => part.status === 'ok');
  const silence = segments.some(part => part.status === 'silence');
  const hasGaps = segments.some(part => part.status === 'failed' || part.status === 'not_attempted');
  if (hasGaps) return recognized || silence ? 'partial' : 'failed';
  return recognized ? 'ok' : 'silence';
}

export function draftGap(part: AsrDraftSegment): string {
  return `[待补转 ${part.startMs}–${part.endMs} ms]`;
}

export function mergeDraftSegment(draft: AsrDraftResult, recovered: AsrDraftSegment): AsrDraftResult {
  const previous = draft.segments.find(part => part.id === recovered.id);
  if (!previous || previous.startMs !== recovered.startMs || previous.endMs !== recovered.endMs) {
    throw invalidDraftSegment();
  }
  const segments = draft.segments.map(part => part.id === recovered.id ? recovered : part);
  const status = segmentedDraftStatus(segments);
  const languages = new Set(segments.filter(part => part.status === 'ok' && part.languageGuess !== 'unknown')
    .map(part => part.languageGuess));
  const text = status === 'failed' ? '' : segments
    .filter(part => part.status !== 'silence')
    .map(part => part.status === 'ok' ? part.text : draftGap(part)).join('\n');
  return {
    ...draft, segments, status, text,
    languageGuess: languages.size > 1 ? 'mixed' : (languages.values().next().value ?? 'unknown'),
    needsReview: segments.some(part => part.needsReview),
  };
}

function draftUpload(blob: Blob): FormData {
  const extension = blob.type.includes('mp4') ? 'm4a' : blob.type.includes('ogg') ? 'ogg' : blob.type.includes('wav') ? 'wav' : 'webm';
  const form = new FormData();
  form.append('file', blob, `recording.${extension}`);
  return form;
}

export const api = {
  async dashboard() {
    return normalizeDashboard(await request('/api/dashboard'));
  },
  async topics() {
    return normalizeTopics(await request('/api/topics'));
  },
  async topic(id: string) {
    return normalizeTopic(await request(`/api/topics/${encodeURIComponent(id)}`));
  },
  async createPracticeAttempt(input: {
    topicId: string;
    questionId: string;
    transcript: string;
    selfScore: number;
    durationMs: number;
  }) {
    return normalizeAttempt(await request('/api/practice/attempts', jsonBody({
      topic_id: input.topicId,
      question_id: input.questionId,
      manual_transcript: input.transcript,
      self_score: input.selfScore,
      note: '',
      duration_ms: Math.round(input.durationMs),
    })));
  },
  async asrDraft(blob: Blob, signal?: AbortSignal, segmented = false): Promise<AsrDraftResult> {
    const path = segmented ? '/api/asr/draft?segmented=true' : '/api/asr/draft';
    const raw = dict(await request(path, { method: 'POST', body: draftUpload(blob), signal }));
    const status = optionalText(raw.status);
    if (status !== 'ok' && status !== 'silence' && !(segmented && (status === 'partial' || status === 'failed'))) {
      throw new ApiError('识别服务返回了无法确认的状态。', 502, 'asr_invalid_response');
    }
    const segments = segmented ? parseDraftSegments(raw.segments, raw.duration_ms) : [];
    if (segmented && status !== segmentedDraftStatus(segments)) {
      throw new ApiError('分段状态与转写结果不一致。请回听录音或重试。', 502, 'asr_invalid_response');
    }
    return {
      requestId: optionalText(raw.request_id),
      segmentId: optionalText(raw.segment_id),
      status,
      text: optionalText(raw.text),
      languageGuess: optionalText(raw.language_guess, 'unknown'),
      needsReview: optionalBoolean(raw.needs_review) ?? false,
      segments,
    };
  },
  async retryAsrSegment(blob: Blob, segmentId: string, signal: AbortSignal): Promise<AsrDraftSegment> {
    const path = `/api/asr/draft/segments/${encodeURIComponent(segmentId)}/retry`;
    const segment = parseDraftSegment(await request(path, { method: 'POST', body: draftUpload(blob), signal }));
    if (segment.id !== segmentId || (segment.status !== 'ok' && segment.status !== 'silence')) throw invalidDraftSegment();
    return segment;
  },
  async uploadAttemptAudio(attemptId: string, blob: Blob) {
    const extension = blob.type.includes('mp4') ? 'm4a' : blob.type.includes('ogg') ? 'ogg' : 'webm';
    const form = new FormData();
    form.append('file', blob, `answer.${extension}`);
    return normalizeAttempt(await request(`/api/attempts/${encodeURIComponent(attemptId)}/audio`, {
      method: 'POST',
      body: form,
    }));
  },
  async reviewAttempt(attemptId: string, resolved: boolean) {
    return normalizeAttempt(await request(`/api/attempts/${encodeURIComponent(attemptId)}/review`, jsonBody({ resolved })));
  },
  async createSession(config: SessionConfig) {
    return normalizeSession(await request('/api/sessions', jsonBody({ mode: config.mode })));
  },
  async sessions() {
    return normalizeSessionSummaries(await request('/api/sessions'));
  },
  async session(id: string) {
    return normalizeSession(await request(`/api/sessions/${encodeURIComponent(id)}`));
  },
  async submitAnswer(sessionId: string, input: {
    transcript: string;
    selfScore: number;
    durationMs: number;
    expectedRevision: number;
  }) {
    const response = dict(await request(`/api/sessions/${encodeURIComponent(sessionId)}/answers`, jsonBody({
      manual_transcript: input.transcript,
      self_score: input.selfScore,
      note: '',
      duration_ms: Math.round(input.durationMs),
      expected_revision: input.expectedRevision,
    })));
    return { attempt: normalizeAttempt(response.attempt), session: normalizeSession(response.session) };
  },
  async advanceSession(sessionId: string, expectedRevision: number, useEvidenceFollowUp = false) {
    return normalizeSession(await request(`/api/sessions/${encodeURIComponent(sessionId)}/advance`, jsonBody({
      expected_revision: expectedRevision, use_evidence_follow_up: useEvidenceFollowUp,
    })));
  },
  async report(sessionId: string) {
    return normalizeReport(await request(`/api/sessions/${encodeURIComponent(sessionId)}/report`));
  },
  async models() {
    return normalizeModels(await request('/api/models/status'));
  },
  async audio(attemptId: string): Promise<Blob> {
    const headers = new Headers();
    if (API_TOKEN) headers.set('X-Interview-Token', API_TOKEN);
    let response: Response;
    try {
      response = await fetch(`${API_BASE}/api/attempts/${encodeURIComponent(attemptId)}/audio`, { headers });
    } catch {
      throw new ApiError('无法读取录音，请检查本地 API 服务。', 0);
    }
    if (!response.ok) throw new ApiError('录音读取失败，可能尚未上传或已被移除。', response.status);
    return response.blob();
  },
};
