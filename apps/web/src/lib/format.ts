export function formatDate(value: string, includeTime = false): string {
  if (!value) return '未记录';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('zh-CN', includeTime
    ? { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' }
    : { year: 'numeric', month: 'long', day: 'numeric' }).format(date);
}

export function formatDuration(milliseconds: number | null | undefined): string {
  if (milliseconds === null || milliseconds === undefined) return '未计时';
  const totalSeconds = Math.max(0, Math.round(milliseconds / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

export function formatMinutes(minutes: number | null): string {
  return minutes === null ? '时长未记录' : `约 ${minutes} 分钟`;
}

export function daysUntil(value: string): number | null {
  if (!value) return null;
  const target = new Date(`${value.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(target.getTime())) return null;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.ceil((target.getTime() - today.getTime()) / 86_400_000);
}

export function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    completed: '已完成',
    complete: '已完成',
    in_progress: '进行中',
    active: '进行中',
    ready: '待开始',
    pending: '待完成',
    due: '待复习',
    mastered: '已掌握',
    learning: '学习中',
    unknown: '状态未报告',
  };
  return labels[status] ?? status ?? '状态未报告';
}

export function modeLabel(mode: string): string {
  const labels: Record<string, string> = {
    quick: '快速规则模拟',
    standard: '标准规则模拟',
    practice: '练习模式',
    exam: '考试模式',
    english: '英语专项',
    fundamentals: '专业基础',
    project: '项目深挖',
    comprehensive: '综合问答',
    full: '全流程',
  };
  return labels[mode] ?? mode;
}
