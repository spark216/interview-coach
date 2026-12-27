import type { AsrContextPreview, AsrDraftResult, AsrDraftSegment, AsrEngine, SessionConfig } from '../types';
import {
  dict,
  normalizeAttempt,
  normalizeDashboard,
  normalizeModels,
  normalizeReport,
  normalizeReportItem,
  list,
  optionalNumber,
  normalizeSession,
  normalizeSessionSummaries,
  normalizeTopic,
  normalizeTopics,
  optionalBoolean,
  optionalText,
} from './normalize';

// The loopback proxy adds the API token. Client bundles never receive it.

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
  asr_engine_unavailable: '所选模型未启动，请检查模型状态。',
  asr_engine_mismatch: '返回的模型与选择不符，未接收草稿。请刷新模型状态后重试。',
  asr_loopback_rejected: '本地识别服务拒绝了转发请求，请检查服务配置。',
  asr_timeout: '识别服务响应超时，录音和文字已保留。服务可能仍在处理，请稍后重试。',
  asr_busy: '本机识别队列已满，录音和文字已保留。请等当前任务完成后再补转。',
  asr_retry_pending: '识别服务可能还在处理上一段。请稍后补转，避免重复提交。',
  asr_contract_error: '识别服务接口不一致，请检查转码与转发配置。',
  asr_invalid_response: '识别服务返回了无法确认的结果，请重试或手动填写。',
  asr_unavailable: '无法连接本地识别服务。录音和文字已保留，可稍后重试或手动填写。',
  asr_context_expired: '术语上下文已过期或服务已重启，请重新预览术语后生成草稿。',
  asr_context_unsupported: '当前识别服务不支持简历术语。可以关闭术语增强继续转写，或连接支持上下文的识别服务。',
  asr_context_not_applied: '识别服务没有确认应用本次术语，未接收该草稿。请检查服务或关闭增强后重新生成。',
  asr_context_invalid: '术语上下文不符合要求，请缩短项目描述或调整确认词。',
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

  let response: Response;
  try {
    response = await fetch(path, { ...init, headers, mode: 'same-origin' });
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
    contextApplied: optionalBoolean(raw.context_applied) ?? undefined,
    contextHash: optionalText(raw.context_hash) || undefined,
    contextLanguagePolicy: optionalText(raw.context_language_policy) || undefined,
    contextWireHash: optionalText(raw.context_wire_hash) || undefined,
    contextDecision: optionalText(raw.context_decision) || undefined,
    contextEffectiveHash: optionalText(raw.context_effective_hash) || undefined,
    selectedCandidate: optionalText(raw.selected_candidate) || undefined,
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
  const sameContext = draft.contextEffectiveHash ? recovered.contextEffectiveHash === draft.contextEffectiveHash
    : recovered.contextHash === draft.contextHash && recovered.contextLanguagePolicy === draft.contextLanguagePolicy
      && recovered.contextWireHash === draft.contextWireHash;
  if (draft.contextHash && !sameContext) {
    throw new ApiError('补转使用的术语或语言策略与原草稿不同，请重新生成完整草稿。', 409, 'asr_context_mismatch');
  }
  const segments = draft.segments.map(part => part.id === recovered.id ? recovered : part);
  const status = segmentedDraftStatus(segments);
  const languages = new Set(segments.filter(part => part.status === 'ok' && part.languageGuess !== 'unknown')
    .map(part => part.languageGuess));
  const text = status === 'failed' ? '' : segments
    .filter(part => part.status !== 'silence')
    .map(part => part.status === 'ok' ? part.text : draftGap(part)).join('\n');
  const speech = segments.filter(part => part.status === 'ok');
  const contextMetadata = draft.contextId ? {
    contextApplied: speech.length > 0 && speech.every(part => part.contextApplied === true),
    contextDecision: status === 'silence' ? 'silence_gate'
      : speech.some(part => part.contextDecision === 'context_decode_failed_keep_unbiased') ? 'context_decode_failed_keep_unbiased'
        : speech.length > 0 && speech.every(part => part.contextDecision === 'empty_effective_term_list') ? 'empty_effective_term_list' : 'segmented',
    selectedCandidate: speech.length > 0 && speech.every(part => part.selectedCandidate === 'baseline') ? 'baseline' : undefined,
  } : {};
  return {
    ...draft, segments, status, text,
    languageGuess: languages.size > 1 ? 'mixed' : (languages.values().next().value ?? 'unknown'),
    needsReview: segments.some(part => part.needsReview),
    ...contextMetadata,
  };
}

function draftUpload(blob: Blob, contextId?: string, engine?: AsrEngine): FormData {
  const extension = blob.type.includes('mp4') ? 'm4a' : blob.type.includes('ogg') ? 'ogg' : blob.type.includes('wav') ? 'wav' : 'webm';
  const form = new FormData();
  form.append('file', blob, `recording.${extension}`);
  if (contextId) form.append('context_id', contextId);
  if (engine) form.append('engine', engine);
  return form;
}

function checkEngine(raw: Record<string, unknown>, engine?: AsrEngine, version?: string) {
  if ((engine && raw.engine !== engine) || (version && raw.engine_version !== version)) {
    throw new ApiError(errorLabels.asr_engine_mismatch, 409, 'asr_engine_mismatch');
  }
}

export const api = {
  async noiseAvailable() {
    return dict(await request('/api/benchmarks/noise')).configured === true;
  },
  async runNoiseLab() {
    return request('/api/benchmarks/noise/run', { method: 'POST' });
  },
  async attempts(scope: 'practice' | 'review' | 'answers', offset: number, limit: number) {
    const data = dict(await request(`/api/attempts?scope=${scope}&offset=${offset}&limit=${limit}`));
    const items = list(data.items).map(normalizeReportItem);
    return { items, total: optionalNumber(data.total) ?? items.length };
  },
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
  async asrContext(resumeText: string, questionText: string, confirmedTerms: string[] = []): Promise<AsrContextPreview> {
    const raw = dict(await request('/api/asr/context', jsonBody({
      resume_text: resumeText, question_text: questionText, confirmed_terms: confirmedTerms,
    })));
    const profile = dict(raw.profile);
    const contextId = optionalText(raw.context_id);
    if (!/^[a-f0-9]{32}$/.test(contextId) || !Array.isArray(profile.hotwords)) {
      throw new ApiError('术语预览返回无效结果。', 502, 'asr_context_invalid');
    }
    return {
      contextId, expiresInSeconds: typeof raw.expires_in_s === 'number' ? raw.expires_in_s : 0,
      hotwords: profile.hotwords.filter((word): word is string => typeof word === 'string'),
      suggestions: Array.isArray(profile.suggestions) ? profile.suggestions.map(item => {
        const entry = dict(item);
        return { term: optionalText(entry.canonical, optionalText(entry.term)), reason: optionalText(entry.reason, '相关术语建议') };
      }).filter(item => item.term) : [],
      profileHash: optionalText(profile.profile_hash),
      agentStatus: optionalText(raw.agent_status, 'catalog_only'),
      languagePolicy: optionalText(raw.language_policy, 'auto'),
      effectiveHash: optionalText(raw.context_effective_hash),
    };
  },
  async asrDraft(blob: Blob, signal?: AbortSignal, segmented = false, contextId?: string, engine?: AsrEngine): Promise<AsrDraftResult> {
    const path = segmented ? '/api/asr/draft?segmented=true' : '/api/asr/draft';
    const raw = dict(await request(path, { method: 'POST', body: draftUpload(blob, contextId, engine), signal }));
    checkEngine(raw, engine);
    const status = optionalText(raw.status);
    if (status !== 'ok' && status !== 'silence' && !(segmented && (status === 'partial' || status === 'failed'))) {
      throw new ApiError('识别服务返回了无法确认的状态。', 502, 'asr_invalid_response');
    }
    const segments = segmented ? parseDraftSegments(raw.segments, raw.duration_ms) : [];
    if (segmented && status !== segmentedDraftStatus(segments)) {
      throw new ApiError('分段状态与转写结果不一致。请回听录音或重试。', 502, 'asr_invalid_response');
    }
    if (contextId && raw.context_id !== contextId) throw new ApiError('术语上下文与本次请求不匹配。', 502, 'asr_context_invalid');
    return {
      requestId: optionalText(raw.request_id),
      segmentId: optionalText(raw.segment_id),
      engine: raw.engine === 'sensevoice' || raw.engine === 'whisper' ? raw.engine : undefined,
      engineVersion: optionalText(raw.engine_version) || undefined,
      status,
      text: optionalText(raw.text),
      languageGuess: optionalText(raw.language_guess, 'unknown'),
      needsReview: optionalBoolean(raw.needs_review) ?? false,
      segments,
      contextId: contextId || undefined,
      contextApplied: optionalBoolean(raw.context_applied) ?? undefined,
      contextHash: optionalText(raw.context_hash) || undefined,
      contextLanguagePolicy: optionalText(raw.context_language_policy) || undefined,
      contextWireHash: optionalText(raw.context_wire_hash) || undefined,
      contextDecision: optionalText(raw.context_decision) || undefined,
      contextEffectiveHash: optionalText(raw.context_effective_hash) || undefined,
      selectedCandidate: optionalText(raw.selected_candidate) || undefined,
    };
  },
  async retryAsrSegment(blob: Blob, segmentId: string, signal: AbortSignal, contextId?: string,
                        engine?: AsrEngine, engineVersion?: string): Promise<AsrDraftSegment> {
    const path = `/api/asr/draft/segments/${encodeURIComponent(segmentId)}/retry`;
    const raw = dict(await request(path, { method: 'POST', body: draftUpload(blob, contextId, engine), signal }));
    checkEngine(raw, engine, engineVersion);
    if (contextId && raw.context_id !== contextId) throw new ApiError('补转术语上下文与原草稿不匹配。', 502, 'asr_context_invalid');
    const segment = parseDraftSegment(raw);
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
    let response: Response;
    try {
      response = await fetch(`/api/attempts/${encodeURIComponent(attemptId)}/audio`, { mode: 'same-origin' });
    } catch {
      throw new ApiError('无法读取录音，请检查本地 API 服务。', 0);
    }
    if (!response.ok) throw new ApiError('录音读取失败，可能尚未上传或已被移除。', response.status);
    return response.blob();
  },
};
