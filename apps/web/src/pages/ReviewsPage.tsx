import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { formatDate, modeLabel } from '../lib/format';
import { resumable, sessionLink } from '../lib/practice';
import type { ReportItem } from '../types';
import { Icon } from '../components/Icons';
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader, ScoreBadge } from '../components/UI';
import { ReviewItem } from './ReviewDetailPage';

const tabs = [
  { key: 'answers', label: '全部作答' }, { key: 'practice', label: '单题练习' },
  { key: 'sessions', label: '模拟记录' }, { key: 'review', label: '待复习' },
] as const;
const filters = [
  { key: '', label: '全部' }, { key: 'in_progress', label: '进行中' }, { key: 'completed', label: '已完成' },
];
const pageSize = 12;

function Sessions() {
  const { data, error, loading, reload } = useApi(() => api.sessions(), []);
  const [params, setParams] = useSearchParams();
  const status = filters.find(f => f.key === params.get('status'))?.key ?? '';
  const rows = (data ?? []).filter(session => !status || (status === 'in_progress' ? resumable(session) : !resumable(session)));

  if (loading) return <LoadingState />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data?.length) return <EmptyState title="还没有模拟记录"
    action={<Link className="button button-primary" to="/simulation">开始模拟<Icon name="arrow" size={16} /></Link>} />;

  return <>
    <div className="row-between history-toolbar">
      <div className="filter-chips" role="group" aria-label="按模拟状态筛选">
        {filters.map(f => <button key={f.key} className={'filter-chip' + (status === f.key ? ' active' : '')} aria-pressed={status === f.key}
          onClick={() => setParams(f.key ? { status: f.key } : { tab: 'sessions' })}>{f.label}</button>)}
      </div>
      <small>{rows.length} 场</small>
    </div>
    {rows.length ? <div className="surface row-list">
      {rows.map(session => {
        const ongoing = resumable(session);
        return <article key={session.id} className="history-session">
          <span className={'session-symbol ' + (ongoing ? 'ongoing' : '')}><Icon name={ongoing ? 'mic' : 'check'} size={21} /></span>
          <div className="session-name">
            <h2>{modeLabel(session.mode) || session.title}<Badge tone={ongoing ? 'indigo' : 'teal'}>{ongoing ? '进行中' : '已完成'}</Badge></h2>
            <time dateTime={session.startedAt}>{formatDate(session.startedAt, true)}</time>
          </div>
          <span className="session-result">已答 {session.answeredCount ?? 0}{session.questionCount ? ' / ' + session.questionCount : ''} 题</span>
          <div className="page-actions">
            {ongoing && Boolean(session.answeredCount) && <Link className="text-link" to={'/reviews/' + encodeURIComponent(session.id)}>查看已答</Link>}
            <Link className="button button-secondary" to={sessionLink(session)}>{ongoing ? '继续作答' : '查看复盘'}<Icon name="right" size={16} /></Link>
          </div>
        </article>;
      })}
    </div> : <EmptyState title={status === 'completed' ? '没有已完成的模拟' : '没有进行中的模拟'}
      action={<button className="text-button" onClick={() => setParams({ tab: 'sessions' })}>查看全部模拟</button>} />}
  </>;
}

type Scope = Parameters<typeof api.attempts>[0];

function AnswerHistory({ scope }: { scope: Scope }) {
  const [params, setParams] = useSearchParams();
  const rawPage = Number(params.get('page'));
  const page = Number.isInteger(rawPage) && rawPage > 1 && rawPage <= 1000000 ? rawPage : 1;
  const { data, loading, error, reload } = useApi(() => api.attempts(scope, (page - 1) * pageSize, pageSize), [scope, page]);
  const [open, setOpen] = useState('');
  const [lastResolved, setLastResolved] = useState('');
  const [undoError, setUndoError] = useState('');
  const [undoing, setUndoing] = useState(false);
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / pageSize));
  const queue = scope === 'review';

  useEffect(() => {
    if (!loading && !error && data && page > pages) {
      setParams({ tab: scope, page: String(pages) }, { replace: true });
    }
  }, [data, page, pages, loading, error, scope, setParams]);

  const go = (number: number) => {
    setOpen('');
    setParams({ tab: scope, page: String(number) });
    window.scrollTo({ top: 0, behavior: 'instant' });
  };
  const update = (item: ReportItem) => {
    if (queue && item.reviewResolved) {
      setOpen('');
      setLastResolved(item.attemptId);
      setUndoError('');
    }
    reload();
  };
  const undo = async () => {
    setUndoing(true);
    setUndoError('');
    try {
      await api.reviewAttempt(lastResolved, false);
      setLastResolved('');
      reload();
    } catch (reason) {
      setUndoError(reason instanceof Error ? reason.message : '撤销失败，请重试。');
    } finally { setUndoing(false); }
  };

  if (loading) return <LoadingState />;
  if (error || !data) return <ErrorState message={error} onRetry={reload} />;
  return <>
    {lastResolved && <div className="notice-inline" role="status"><Icon name="check" size={17} />
      已完成复习<button className="text-button" disabled={undoing} onClick={() => void undo()}>撤销</button>
    </div>}
    {undoError && <p className="inline-error" role="alert">{undoError}</p>}
    {data.items.length ? <>
      <div className="row-between history-toolbar">
        <small>共 {data.total} 条</small>
        {queue && <small>自评 0 分或 1 分</small>}
      </div>
      <div className="surface row-list attempt-list">
        {data.items.map(item => {
          const expanded = open === item.id;
          return <article key={item.id}>
            <button className="attempt-toggle" aria-expanded={expanded} onClick={() => setOpen(expanded ? '' : item.id)}>
              <span>
                <small>{item.stage} · {item.sessionId ? '模拟' : '单题'} · {formatDate(item.createdAt, true)}
                  {item.hasAudio && <><Icon name="headphones" size={16} /><span className="sr-only">有录音</span></>}
                </small>
                <strong>{item.question || item.stage}</strong>
              </span>
              <span className="review-item-badges">
                {item.reviewResolved && <Badge tone="teal">已复习</Badge>}
                <ScoreBadge score={item.selfScore} />
              </span>
              <Icon name="down" size={18} />
            </button>
            {expanded && <ReviewItem item={item} onChange={update} showSession />}
          </article>;
        })}
      </div>
      {pages > 1 && <nav className="pagination" aria-label="作答记录分页">
        <button className="button button-secondary" disabled={page <= 1} onClick={() => go(page - 1)}>上一页</button>
        <span>{page} / {pages}</span>
        <button className="button button-secondary" disabled={page >= pages} onClick={() => go(page + 1)}>下一页</button>
      </nav>}
    </> : <EmptyState title={queue ? '没有待复习的题目' : scope === 'answers' ? '还没有作答记录' : '还没有单题练习记录'}
      action={<Link className="button button-secondary" to="/topics">去专项练习<Icon name="arrow" size={16} /></Link>} />}
  </>;
}

export function ReviewsPage() {
  const [params] = useSearchParams();
  const tab = tabs.find(t => t.key === params.get('tab'))?.key ?? (params.has('status') ? 'sessions' : 'answers');
  return <div className="page reviews-page">
    <PageHeader title="练习记录" />
    <nav className="history-tabs" aria-label="记录类型">
      {tabs.map(({ key, label }) => <Link key={key} aria-current={tab === key ? 'page' : undefined}
        to={'?tab=' + key}>{label}</Link>)}
    </nav>
    {tab === 'sessions' ? <Sessions /> : <AnswerHistory key={tab} scope={tab} />}
  </div>;
}
