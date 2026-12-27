export interface Profile {
  school: string;
  program: string;
  retestDate: string;
  planMode: string;
}

export interface DashboardStats {
  completedSessions: number | null;
  topicsCompleted: number | null;
  topicsTotal: number | null;
  dueReviews: number | null;
  spokenAttempts: number | null;
  weeklyMinutes: number | null;
}

export interface StudyTask {
  customPrompt: boolean;
  questionId: string;
  id: string;
  title: string;
  description: string;
  kind: string;
  estimatedMinutes: number | null;
  dueDate: string;
  topicId: string;
  sessionId: string;
  status: string;
}

export interface SessionSummary {
  id: string;
  title: string;
  mode: string;
  scenario: string;
  status: string;
  startedAt: string;
  endedAt: string;
  questionCount: number | null;
  answeredCount: number | null;
  priorities: string[];
}

export interface DashboardData {
  activeSession: SessionSummary | null;
  profile: Profile;
  stats: DashboardStats;
  primaryTask: StudyTask | null;
  nextTasks: StudyTask[];
  reviewQueue: StudyTask[];
  recentSessions: SessionSummary[];
}

export interface Question {
  id: string;
  prompt: string;
  hint: string;
  outline: string[];
  followUps: string[];
  source: string;
  language: string;
  difficulty: string;
}

export interface TopicMaterial {
  id: string;
  title: string;
  content: string;
  source: string;
}

export interface Topic {
  id: string;
  title: string;
  tier: string;
  category: string;
  summary: string;
  coverageLabel: string;
  coverageCount: number | null;
  coverageTotal: number | null;
  mastery: string;
  questionCount: number | null;
  attempts: number | null;
  lastSelfScore: number | null;
  lastPracticedAt: string;
  questions: Question[];
  materials: TopicMaterial[];
  commonErrors: string[];
  relatedTopics: string[];
}

export interface Attempt {
  id: string;
  topicId: string;
  questionId: string;
  transcript: string;
  originalTranscript: string;
  selfScore: number | null;
  durationMs: number | null;
  createdAt: string;
  hasAudio: boolean;
  reviewResolved: boolean;
}

export interface SessionConfig {
  mode: 'quick' | 'standard';
}

export interface SessionStage {
  id: string;
  title: string;
  status: string;
}

export interface InterviewSession {
  id: string;
  revision: number;
  createdAt: string;
  status: string;
  mode: string;
  scenario: string;
  currentStage: string;
  currentQuestionIndex: number | null;
  questionCount: number | null;
  answeredCount: number | null;
  elapsedSeconds: number | null;
  durationMinutes: number | null;
  currentQuestion: Question | null;
  currentAnswerId: string;
  currentAttemptId: string;
  currentAttemptHasAudio: boolean;
  agentFixture: boolean;
  agentModelExperiment: boolean;
  agentQuestionAudio: boolean;
  projectFollowUp: { mode: 'anchored' | 'clarify' | 'fixed'; reason: string; quote: string; source: string } | null;
  stages: SessionStage[];
  hints: string[];
}

export interface ReportDimension {
  id: string;
  name: string;
  score: number | null;
  answerCount: number | null;
  rubricVersion: string;
}

export interface ReportItem {
  customPrompt: boolean;
  sessionId: string;
  questionId: string;
  id: string;
  attemptId: string;
  topicId: string;
  stage: string;
  question: string;
  transcript: string;
  originalTranscript: string;
  selfScore: number | null;
  durationMs: number | null;
  expectedPoints: string[];
  missingPoints: string[];
  evidenceText: string;
  hasAudio: boolean;
  reviewResolved: boolean;
  createdAt: string;
}

export interface SessionReport {
  sessionId: string;
  title: string;
  status: string;
  startedAt: string;
  endedAt: string;
  priorities: string[];
  dimensions: ReportDimension[];
  scoreCounts: Record<string, number>;
  items: ReportItem[];
  nextTasks: StudyTask[];
  rubricVersion: string;
}

export interface ModelStatus {
  id: string;
  name: string;
  kind: string;
  status: string;
  available: boolean | null;
  version: string;
  detail: string;
  checkedAt: string;
  queue?: { active: number; waiting: number; limit: number; rejected: number; expired?: number };
  recent?: { samples: number; p50: number; p95: number; failed: number; fallbacks: number;
    wait?: { p50: number; p95: number };
    compute?: { calls: number; reused: number; features: number; languages: number } };
}

export interface AsrDraftSegment {
  id: string;
  startMs: number;
  endMs: number;
  status: 'ok' | 'silence' | 'failed' | 'not_attempted';
  text: string;
  languageGuess: string;
  needsReview: boolean;
  errorMessage: string;
  contextApplied?: boolean;
  contextHash?: string;
  contextLanguagePolicy?: string;
  contextWireHash?: string;
  contextDecision?: string;
  contextEffectiveHash?: string;
  selectedCandidate?: string;
}

export type AsrEngine = 'whisper' | 'sensevoice';

export interface AsrDraftResult {
  engine?: AsrEngine;
  engineVersion?: string;
  requestId: string;
  segmentId: string;
  status: 'ok' | 'silence' | 'partial' | 'failed';
  text: string;
  languageGuess: string;
  needsReview: boolean;
  segments: AsrDraftSegment[];
  contextId?: string;
  contextApplied?: boolean;
  contextHash?: string;
  contextLanguagePolicy?: string;
  contextWireHash?: string;
  contextDecision?: string;
  contextEffectiveHash?: string;
  selectedCandidate?: string;
}

export interface AsrContextPreview {
  contextId: string;
  expiresInSeconds: number;
  hotwords: string[];
  suggestions: { term: string; reason: string }[];
  profileHash: string;
  agentStatus: string;
  languagePolicy: string;
  effectiveHash: string;
}

export interface RecordingResult {
  blob: Blob;
  url: string;
  durationMs: number;
  mimeType: string;
}
