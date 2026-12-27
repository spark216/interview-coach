import type { SessionConfig, SessionSummary, StudyTask } from '../types';

export const modes = [
  { id: 'quick', title: '快速练习', count: 3, duration: '5–8 分钟', stages: ['英文自我介绍', '注意力机制', '项目经历'] },
  { id: 'standard', title: '标准模拟', count: 8, duration: '15–20 分钟', stages: ['英文自我介绍', 'C++', '排序算法', '概率', '注意力机制', '原理追问', '项目经历', '项目追问'] },
] satisfies { id: SessionConfig['mode']; title: string; count: number; duration: string; stages: string[] }[];

export function practiceLink(topicId: string, questionId = '') {
  const query = questionId ? `?question=${encodeURIComponent(questionId)}` : '';
  return `/topics/${encodeURIComponent(topicId)}${query}#self-test`;
}

export function taskLink(task: StudyTask) {
  if (task.topicId) return practiceLink(task.topicId, task.questionId);
  if (task.sessionId) return `/sessions/${encodeURIComponent(task.sessionId)}`;
  return '/simulation';
}

export function resumable(session: SessionSummary) {
  return !session.endedAt && ['active', 'in_progress', 'ready', 'pending'].includes(session.status);
}

export function sessionLink(session: SessionSummary) {
  return `/${resumable(session) ? 'sessions' : 'reviews'}/${encodeURIComponent(session.id)}`;
}
