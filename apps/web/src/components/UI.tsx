import type { ReactNode } from 'react';
import { Icon } from './Icons';
import { scoreRubric } from './ScoreInput';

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

export function EmptyState({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return (
    <div className="empty-state">
      <span className="empty-mark" aria-hidden="true"><Icon name="wave" size={26} /></span>
      <h3>{title}</h3>
      {description && <p>{description}</p>}
      {action}
    </div>
  );
}

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: 'neutral' | 'indigo' | 'teal' | 'amber' }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function ScoreBadge({ score }: { score: number | null }) {
  if (score === null) return <Badge>未自评</Badge>;
  return <Badge tone={score === 2 ? 'teal' : score === 1 ? 'amber' : 'neutral'}>{score} · {scoreRubric[score]?.title ?? '已记录'}</Badge>;
}

export function LocalNote({ children = '录音和回答保存在本机' }: { children?: ReactNode }) {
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
