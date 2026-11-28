import type { ReactNode } from 'react';
import { Icon } from './Icons';

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

export function LoadingState({ label = '正在读取本地数据' }: { label?: string }) {
  return <div className="state-panel" role="status"><span className="loading-dot" />{label}</div>;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="state-panel state-error" role="alert">
      <Icon name="alert" size={24} />
      <div><strong>本地数据暂不可用</strong><p>{message}</p></div>
      {onRetry && <button className="button button-secondary" onClick={onRetry}><Icon name="refresh" size={17} />重新连接</button>}
    </div>
  );
}

export function EmptyState({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return (
    <div className="empty-state">
      <span className="empty-mark" aria-hidden="true"><Icon name="wave" size={26} /></span>
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  );
}

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: 'neutral' | 'indigo' | 'teal' | 'amber' }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function Meter({ value, max, label }: { value: number | null; max: number | null; label: string }) {
  const percent = value !== null && max && max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  return (
    <div className="meter-block">
      <div className="meter-label"><span>{label}</span><strong>{value === null || max === null ? '暂无数据' : `${value} / ${max}`}</strong></div>
      <div className="meter-track" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={max ?? 0} aria-valuenow={value ?? 0}>
        <span style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}

export function ScoreBadge({ score }: { score: number | null }) {
  if (score === null) return <Badge>未自评</Badge>;
  const labels = ['需重新学习', '部分覆盖', '回答完整'];
  return <Badge tone={score === 2 ? 'teal' : score === 1 ? 'amber' : 'neutral'}>自评 {score} 分 · {labels[score] ?? '已记录'}</Badge>;
}

export function LocalNote({ children = '录音与文字仅发送到本地 API，不调用云端模型。' }: { children?: ReactNode }) {
  return <p className="local-note"><Icon name="lock" size={15} />{children}</p>;
}

export function SectionTitle({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return (
    <div className="section-title">
      <div><h2>{title}</h2>{description && <p>{description}</p>}</div>
      {action}
    </div>
  );
}
