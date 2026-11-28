import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { formatDate, modeLabel, statusLabel } from '../lib/format';
import { Icon } from '../components/Icons';
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader } from '../components/UI';

export function ReviewsPage() {
  const { data, error, loading, reload } = useApi(() => api.sessions(), []);
  const [status, setStatus] = useState('all');
  const sessions = useMemo(() => data ?? [], [data]);
  const filtered = sessions.filter((session) => status === 'all' || session.status === status);
  const statuses = Array.from(new Set(sessions.map((session) => session.status).filter(Boolean)));

  return (
    <div className="page reviews-page">
      <PageHeader title="复盘成长" description="每一场都回到问题、实际回答、录音与自评。重答会新增证据，不覆盖历史。" actions={<Link className="button button-primary" to="/simulation"><Icon name="mic" size={18} />开始新模拟</Link>} />
      <div className="review-principle"><span className="evidence-dot" /><p>这里不展示“通过率”或 AI 能力总分。0 / 1 / 2 是用户依据 rubric 做出的自评，样本少时只作复盘线索。</p></div>
      {loading ? <LoadingState label="正在读取复盘记录" /> : error ? <ErrorState message={error} onRetry={reload} /> : (
        <>
          <div className="review-list-toolbar"><span>共 {sessions.length} 场已返回记录</span><div className="filter-chips" aria-label="按状态筛选"><button className={status === 'all' ? 'filter-chip active' : 'filter-chip'} onClick={() => setStatus('all')}>全部</button>{statuses.map((item) => <button key={item} className={status === item ? 'filter-chip active' : 'filter-chip'} onClick={() => setStatus(item)}>{statusLabel(item)}</button>)}</div></div>
          {filtered.length ? <div className="review-list">{filtered.map((session) => (
            <article className="review-row" key={session.id}>
              <div className="review-date"><time>{formatDate(session.startedAt)}</time><span>{formatDate(session.startedAt, true).split(' ').pop()}</span></div>
              <div className="review-row-main"><div className="topic-tags"><Badge tone={session.status === 'completed' ? 'teal' : 'neutral'}>{statusLabel(session.status)}</Badge><Badge>{modeLabel(session.scenario || session.mode)}</Badge></div><h2>{session.title}</h2><p>{session.questionCount !== null ? `共 ${session.questionCount} 题 · 已回答 ${session.answeredCount ?? 0} 题 · ` : ''}{session.endedAt ? `结束于 ${formatDate(session.endedAt, true)}` : '尚未完成'}</p>{session.priorities.length > 0 && <ul>{session.priorities.slice(0, 3).map((item) => <li key={item}>{item}</li>)}</ul>}</div>
              <Link className="button button-secondary" to={`/reviews/${session.id}`}>查看证据<Icon name="arrow" size={17} /></Link>
            </article>
          ))}</div> : <EmptyState title={sessions.length ? '没有符合筛选的记录' : '还没有复盘记录'} description={sessions.length ? '切换状态筛选查看其他记录。' : '完成一场规则模拟后，逐题证据会出现在这里。'} action={!sessions.length ? <Link className="button button-primary" to="/simulation">开始第一场模拟</Link> : undefined} />}
        </>
      )}
    </div>
  );
}
