import type {
  Attempt,
  DashboardData,
  InterviewSession,
  ModelStatus,
  Question,
  ReportDimension,
  ReportItem,
  SessionReport,
  SessionSummary,
  StudyTask,
  Topic,
  TopicMaterial,
} from '../types';

export type Dict = Record<string, unknown>;

export function dict(value: unknown): Dict {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? (value as Dict) : {};
}

export function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

export function optionalText(...values: unknown[]): string {
  for (const value of values) {
    if (typeof value === 'string' && value.trim()) return value;
    if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  }
  return '';
}

export function optionalNumber(...values: unknown[]): number | null {
  for (const value of values) {
    if (typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) return Number(value);
  }
  return null;
}

export function optionalBoolean(...values: unknown[]): boolean | null {
  for (const value of values) {
    if (typeof value === 'boolean') return value;
    if (value === 'true' || value === 'available' || value === 'ready') return true;
    if (value === 'false' || value === 'unavailable' || value === 'not_configured') return false;
  }
  return null;
}

function collection(input: unknown, keys: string[]): unknown[] {
  if (Array.isArray(input)) return input;
  const root = dict(input);
  for (const key of keys) {
    if (Array.isArray(root[key])) return root[key] as unknown[];
    const nested = dict(root[key]);
    if (Array.isArray(nested.items)) return nested.items;
  }
  return [];
}

function strings(value: unknown): string[] {
  return list(value).map((entry) => {
    if (typeof entry === 'string') return entry;
    const item = dict(entry);
    return optionalText(item.text, item.title, item.name, item.description, item.point, item.label);
  }).filter(Boolean);
}

function sessionTitle(mode: string): string {
  return mode === 'quick' ? '快速练习' : mode === 'standard' ? '标准模拟' : '模拟面试';
}

export function normalizeQuestion(input: unknown): Question {
  if (typeof input === 'string') return { id: '', prompt: input, hint: '', outline: [], followUps: [], source: '', language: '', difficulty: '' };
  const raw = dict(input);
  return {
    id: optionalText(raw.id, raw.question_id, raw.turn_id),
    prompt: optionalText(raw.prompt, raw.question, raw.question_text, raw.text, raw.title),
    hint: optionalText(raw.hint, raw.thinking_hint),
    outline: strings(raw.outline ?? raw.expected_points ?? raw.answer_points ?? raw.key_points),
    followUps: strings(raw.follow_ups ?? raw.followups ?? raw.follow_up_questions),
    source: optionalText(raw.source, raw.source_scope, raw.evidence_source),
    language: optionalText(raw.language, raw.lang, raw.section === 'english' ? '英语' : ''),
    difficulty: optionalText(raw.difficulty, raw.level, raw.kind),
  };
}

export function normalizeTask(input: unknown): StudyTask {
  const raw = dict(input);
  return {
    id: optionalText(raw.id, raw.task_id, raw.attempt_id),
    questionId: optionalText(raw.question_id, dict(raw.question).id),
    customPrompt: raw.custom_prompt === true,
    title: optionalText(raw.title, raw.name, raw.task, raw.label, raw.question_prompt, '未命名任务'),
    description: optionalText(raw.description, raw.detail, raw.reason, raw.subtitle, raw.topic_title),
    kind: optionalText(raw.kind, raw.type, raw.task_type, raw.question_kind),
    estimatedMinutes: optionalNumber(raw.estimated_minutes, raw.duration_minutes, raw.minutes),
    dueDate: optionalText(raw.due_date, raw.due_at, raw.review_at),
    topicId: optionalText(raw.topic_id, dict(raw.topic).id),
    sessionId: optionalText(raw.session_id, dict(raw.session).id),
    status: optionalText(raw.status, raw.state),
  };
}

export function normalizeSessionSummary(input: unknown): SessionSummary {
  const raw = dict(input);
  const mode = optionalText(raw.mode, raw.session_mode);
  return {
    id: optionalText(raw.id, raw.session_id),
    title: optionalText(raw.title, raw.name, raw.scenario_label, raw.scenario, sessionTitle(mode)),
    mode,
    scenario: optionalText(raw.scenario, raw.scene),
    status: optionalText(raw.status, raw.state, 'unknown'),
    startedAt: optionalText(raw.started_at, raw.created_at, raw.start_time),
    endedAt: optionalText(raw.ended_at, raw.completed_at, raw.end_time),
    questionCount: optionalNumber(raw.question_count, raw.answer_count, raw.turn_count),
    answeredCount: optionalNumber(raw.answered_count),
    priorities: strings(raw.priorities ?? raw.top_priorities ?? raw.improvements),
  };
}

export function normalizeSessionSummaries(input: unknown): SessionSummary[] {
  return collection(input, ['sessions', 'items']).map(normalizeSessionSummary);
}

export function normalizeDashboard(input: unknown): DashboardData {
  const root = dict(input);
  const today = dict(root.today);
  const profile = dict(root.profile ?? root.target);
  const stats = dict(root.stats ?? root.statistics);
  const coverage = dict(stats.topic_coverage ?? root.topic_coverage);
  const primary = root.primary_task ?? today.primary_task ?? root.main_task ?? today.task;
  const reviews = collection(root.review_queue ?? root.reviews ?? today.review_queue, ['items']).map(normalizeTask);
  return {
    profile: {
      school: optionalText(profile.school, profile.target_school, profile.university),
      program: optionalText(profile.program, profile.target_program, profile.major),
      retestDate: optionalText(profile.retest_date, profile.target_date, profile.exam_date),
      planMode: optionalText(profile.plan_mode, profile.plan, root.plan_mode),
    },
    stats: {
      completedSessions: optionalNumber(root.completed_sessions, stats.completed_sessions),
      topicsCompleted: optionalNumber(stats.topics_completed, stats.completed_topics, coverage.completed, coverage.covered),
      topicsTotal: optionalNumber(stats.topics_total, stats.total_topics, coverage.total),
      dueReviews: optionalNumber(stats.due_reviews, stats.review_due, root.due_review_count, root.review_count),
      spokenAttempts: optionalNumber(stats.spoken_attempts, stats.total_attempts, stats.practice_count, root.answers_count),
      weeklyMinutes: optionalNumber(stats.weekly_minutes, stats.practice_minutes_7d, stats.minutes_this_week),
    },
    primaryTask: primary ? normalizeTask(primary) : reviews[0] ?? null,
    nextTasks: collection(root.next_tasks ?? today.next_tasks ?? root.tasks ?? today.tasks, ['items']).map(normalizeTask),
    reviewQueue: reviews,
    activeSession: root.active_session ? normalizeSessionSummary(root.active_session) : null,
    recentSessions: collection(root.recent_sessions ?? root.sessions ?? root.review_history, ['items']).map(normalizeSessionSummary),
  };
}

function normalizeMaterial(input: unknown, sourceLabel: string): TopicMaterial {
  if (typeof input === 'string') return { id: '', title: '学习要点', content: input, source: sourceLabel };
  const raw = dict(input);
  return {
    id: optionalText(raw.id, raw.section_id, raw.material_id),
    title: optionalText(raw.title, raw.heading, raw.name),
    content: optionalText(raw.content, raw.text, raw.body, raw.summary),
    source: optionalText(raw.source, raw.source_scope, raw.citation, sourceLabel),
  };
}

export function normalizeTopic(input: unknown): Topic {
  const root = dict(input);
  const raw = Object.keys(dict(root.topic)).length ? { ...root, ...dict(root.topic) } : root;
  const progress = dict(raw.progress);
  const sourceLabel = optionalText(dict(raw.source).label, raw.source);
  const coverageLabel = optionalText(raw.coverage, raw.coverage_label);
  const coverageMatch = coverageLabel.match(/(\d+)\s*\/\s*(\d+)/);
  const questions = collection(raw.questions ?? raw.question_list, ['items']).map((question) => {
    const normalized = normalizeQuestion(question);
    return { ...normalized, source: normalized.source || sourceLabel };
  });
  return {
    id: optionalText(raw.id, raw.topic_id),
    title: optionalText(raw.title, raw.name, raw.topic, '未命名主题'),
    tier: optionalText(raw.category, raw.tier, raw.group, raw.level, raw.priority),
    category: optionalText(raw.category, raw.domain, raw.section),
    summary: optionalText(raw.summary, raw.description, raw.overview),
    coverageLabel,
    coverageCount: optionalNumber(raw.coverage_count, raw.appearance_count, raw.session_count, coverageMatch?.[1]),
    coverageTotal: optionalNumber(raw.coverage_total, raw.total_sessions, raw.sample_sessions, coverageMatch?.[2]),
    mastery: optionalText(raw.mastery, raw.mastery_status, raw.status),
    questionCount: optionalNumber(raw.question_count, list(raw.questions).length || null),
    attempts: optionalNumber(progress.attempts, raw.attempts),
    lastSelfScore: optionalNumber(progress.last_self_score, raw.last_self_score),
    lastPracticedAt: optionalText(progress.last_attempt_at, raw.last_practiced_at, raw.last_attempt_at, raw.last_practiced),
    questions,
    materials: collection(raw.materials ?? raw.sections ?? raw.reading_sections ?? raw.learning_points, ['items']).map((material) => normalizeMaterial(material, sourceLabel)),
    commonErrors: strings(raw.common_errors ?? raw.errors ?? raw.pitfalls),
    relatedTopics: strings(raw.related_topics ?? raw.prerequisites ?? raw.neighbors),
  };
}

export function normalizeTopics(input: unknown): Topic[] {
  return collection(input, ['topics', 'items', 'results']).map(normalizeTopic);
}

export function normalizeAttempt(input: unknown): Attempt {
  const root = dict(input);
  const raw = Object.keys(dict(root.attempt)).length ? { ...root, ...dict(root.attempt) } : root;
  const seconds = optionalNumber(raw.duration_seconds);
  return {
    id: optionalText(raw.attempt_id, raw.id),
    topicId: optionalText(raw.topic_id),
    questionId: optionalText(raw.question_id, raw.turn_id),
    transcript: optionalText(raw.manual_transcript, raw.transcript, raw.text, raw.answer),
    originalTranscript: optionalText(raw.original_transcript, raw.raw_transcript),
    selfScore: optionalNumber(raw.self_score, raw.score),
    durationMs: optionalNumber(raw.duration_ms, seconds === null ? null : seconds * 1000),
    createdAt: optionalText(raw.created_at, raw.started_at),
    hasAudio: optionalBoolean(raw.has_audio, raw.audio_available) ?? Boolean(optionalText(raw.audio_url, raw.audio_path, dict(raw.audio).url)),
    reviewResolved: optionalBoolean(raw.review_resolved) ?? false,
  };
}

const sectionLabels: Record<string, string> = { english: '英语自我介绍', fundamentals: '专业基础', project: '项目深挖', comprehensive: '综合问答' };

export function normalizeSession(input: unknown): InterviewSession {
  const root = dict(input);
  const raw = Object.keys(dict(root.session)).length ? { ...root, ...dict(root.session) } : root;
  const current = raw.current_question ?? raw.current_turn ?? raw.question ?? dict(raw.current).question;
  const currentQuestion = current ? normalizeQuestion(current) : null;
  const currentAttemptId = optionalText(raw.current_attempt_id, raw.attempt_id, dict(raw.current_answer).attempt_id);
  const followUp = dict(raw.project_follow_up);
  const followUpMode = followUp.mode;
  const section = optionalText(dict(current).section);
  const stages = collection(raw.stages ?? (Array.isArray(raw.progress) ? raw.progress : null), ['items']).map((entry) => {
    const stage = dict(entry);
    return { id: optionalText(stage.id, stage.stage_id, stage.name), title: optionalText(stage.title, stage.name, stage.label, stage.stage), status: optionalText(stage.status, stage.state) };
  });
  return {
    id: optionalText(raw.id, raw.session_id),
    revision: optionalNumber(raw.revision) ?? 0,
    createdAt: optionalText(raw.created_at, raw.started_at),
    status: optionalText(raw.status, raw.state, 'ready'),
    mode: optionalText(raw.mode, raw.session_mode),
    scenario: optionalText(raw.scenario, raw.scene),
    currentStage: optionalText(raw.current_stage, raw.stage, dict(raw.current).stage, sectionLabels[section]),
    currentQuestionIndex: optionalNumber(raw.current_question_index, raw.question_index, raw.current_index),
    questionCount: optionalNumber(raw.question_count, raw.total_questions, list(raw.questions).length || null),
    answeredCount: optionalNumber(raw.answered_count),
    elapsedSeconds: optionalNumber(raw.elapsed_seconds, raw.elapsed_time_seconds),
    durationMinutes: optionalNumber(raw.duration_minutes, raw.configured_minutes, dict(raw.config).duration_minutes),
    currentQuestion,
    currentAnswerId: optionalText(raw.current_answer_id, raw.answer_id, dict(raw.current_answer).id),
    currentAttemptId,
    currentAttemptHasAudio: optionalBoolean(raw.current_attempt_has_audio) ?? Boolean(currentAttemptId),
    agentFixture: optionalBoolean(raw.agent_fixture) ?? false,
    agentModelExperiment: optionalBoolean(raw.agent_model_experiment) ?? false,
    agentQuestionAudio: optionalBoolean(raw.agent_question_audio) ?? false,
    projectFollowUp: followUpMode === 'anchored' || followUpMode === 'clarify' || followUpMode === 'fixed'
      ? { mode: followUpMode, reason: optionalText(followUp.reason), quote: optionalText(followUp.quote),
        source: optionalText(followUp.source, 'fixture') } : null,
    stages,
    hints: currentQuestion?.hint ? [currentQuestion.hint] : strings(raw.hints ?? raw.thinking_hints),
  };
}

function normalizeDimension(input: unknown): ReportDimension {
  const raw = dict(input);
  return {
    id: optionalText(raw.id, raw.dimension, raw.name),
    name: optionalText(raw.name, raw.label, raw.dimension, '未命名维度'),
    score: optionalNumber(raw.score, raw.average_score, raw.value),
    answerCount: optionalNumber(raw.answer_count, raw.sample_count, raw.count),
    rubricVersion: optionalText(raw.rubric_version, raw.version),
  };
}

export function normalizeReportItem(input: unknown, index: number): ReportItem {
  const raw = dict(input);
  const attempt = dict(raw.attempt);
  const evaluation = dict(raw.evaluation ?? raw.review);
  return {
    id: optionalText(raw.id, raw.turn_id, raw.answer_id, String(index)),
    attemptId: optionalText(raw.attempt_id, attempt.id, raw.id),
    sessionId: optionalText(raw.session_id, attempt.session_id),
    questionId: optionalText(raw.question_id, attempt.question_id),
    customPrompt: raw.custom_prompt === true || Boolean(dict(raw.project_follow_up).prompt),
    topicId: optionalText(raw.topic_id, attempt.topic_id),
    stage: optionalText(raw.topic_title, raw.stage, raw.section, raw.phase, raw.question_kind),
    question: optionalText(raw.question_prompt, raw.question, raw.question_text, raw.prompt, dict(raw.question).text),
    transcript: optionalText(raw.manual_transcript, raw.transcript, raw.answer_text, attempt.manual_transcript),
    originalTranscript: optionalText(raw.original_transcript, raw.raw_transcript, attempt.original_transcript),
    selfScore: optionalNumber(raw.self_score, evaluation.self_score, attempt.self_score),
    durationMs: optionalNumber(raw.duration_ms, attempt.duration_ms),
    expectedPoints: strings(raw.expected_points),
    missingPoints: strings(raw.missing_points ?? evaluation.missing_points),
    evidenceText: optionalText(dict(raw.project_follow_up).quote, raw.evidence_text, evaluation.evidence_text),
    hasAudio: optionalBoolean(raw.has_audio, raw.audio_available, attempt.has_audio) ?? Boolean(optionalText(raw.audio_url, attempt.audio_url, dict(raw.audio).url)),
    reviewResolved: optionalBoolean(raw.review_resolved, attempt.review_resolved) ?? false,
    createdAt: optionalText(raw.created_at, raw.started_at, attempt.created_at),
  };
}

export function normalizeReport(input: unknown): SessionReport {
  const root = dict(input);
  const raw = Object.keys(dict(root.report)).length ? { ...root, ...dict(root.report) } : root;
  const session = dict(raw.session);
  const mode = optionalText(session.mode, raw.mode);
  const scoreCounts = Object.fromEntries(Object.entries(dict(raw.score_counts)).map(([key, value]) => [key, optionalNumber(value) ?? 0]));
  return {
    sessionId: optionalText(raw.session_id, session.id, raw.id),
    title: optionalText(raw.title, session.title, session.scenario, `${sessionTitle(mode)}复盘`),
    status: optionalText(raw.status, session.status),
    startedAt: optionalText(raw.started_at, session.started_at, session.created_at),
    endedAt: optionalText(raw.ended_at, session.ended_at, session.completed_at, raw.completed_at),
    priorities: strings(raw.priorities ?? raw.top_priorities ?? raw.improvements ?? raw.fix_first),
    dimensions: collection(raw.dimensions ?? raw.dimension_scores ?? raw.rubric_scores, ['items']).map(normalizeDimension),
    scoreCounts,
    items: collection(raw.attempts ?? raw.items ?? raw.answers ?? raw.turns ?? raw.questions, ['items']).map(normalizeReportItem),
    nextTasks: collection(raw.next_tasks ?? raw.tasks, ['items']).map(normalizeTask),
    rubricVersion: optionalText(raw.rubric_version, raw.version, 'retest_v1'),
  };
}

export function normalizeModels(input: unknown): ModelStatus[] {
  const root = dict(input);
  let entries = collection(input, ['capabilities', 'models', 'items', 'services']);
  if (!entries.length) entries = Object.entries(root).filter(([, value]) => typeof value === 'object').map(([kind, value]) => ({ kind, ...dict(value) }));
  return entries.map((entry, index) => {
    const raw = dict(entry);
    const available = optionalBoolean(raw.available, raw.ready, raw.enabled, raw.status);
    const metrics = dict(raw.recent);
    const snapshot = dict(raw.queue);
    const [active, waiting, limit, rejected] = ['active', 'waiting', 'max_waiting', 'rejected']
      .map(key => optionalNumber(snapshot[key]));
    const expired = typeof snapshot.expired === 'number' && Number.isInteger(snapshot.expired)
      && snapshot.expired >= 0 && snapshot.expired < 2 ** 31 ? snapshot.expired : undefined;
    const queue = active !== null && waiting !== null && limit !== null && rejected !== null
      ? { active, waiting, limit, rejected, expired } : undefined;
    const wait50 = optionalNumber(metrics.queue_p50_ms);
    const wait95 = optionalNumber(metrics.queue_p95_ms);
    const wait = queue && wait50 !== null && wait95 !== null ? { p50: wait50, p95: wait95 } : undefined;
    const [samples, p50, p95, failed, fallbacks] = ['samples', 'p50_ms', 'p95_ms', 'failed', 'fallbacks']
      .map(key => optionalNumber(metrics[key]));
    const [calls, reused, features, languages] = ['encoder_calls', 'encoder_reuses', 'feature_reuses', 'language_reuses']
      .map(key => optionalNumber(metrics[key]));
    const compute = calls !== null && reused !== null && features !== null && languages !== null
      ? { calls, reused, features, languages } : undefined;
    const recent = samples && p50 !== null && p95 !== null && failed !== null && fallbacks !== null
      ? { samples, p50, p95, failed, fallbacks, compute, wait } : undefined;
    return {
      id: optionalText(raw.id, raw.capability, raw.kind, raw.name, String(index)),
      name: optionalText(raw.name, raw.purpose, raw.label, raw.kind, raw.capability, '未命名模型'),
      kind: optionalText(raw.kind, raw.capability, raw.type, raw.id),
      status: optionalText(raw.status, raw.state, available === true ? 'ready' : available === false ? 'unavailable' : 'unknown'),
      available,
      version: optionalText(raw.version, raw.revision, raw.model_revision),
      detail: optionalText(raw.detail, raw.reason, raw.message, raw.description),
      checkedAt: optionalText(raw.checked_at, raw.last_checked_at, root.checked_at),
      queue, recent,
    };
  });
}
