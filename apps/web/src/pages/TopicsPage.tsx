import { useState } from 'react';
import { Link, Outlet, useLocation, useOutletContext } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { formatDate } from '../lib/format';
import { practiceLink } from '../lib/practice';
import type { Topic } from '../types';
import { Icon } from '../components/Icons';
import { TopicIcon } from '../components/PracticeArt';
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader, ScoreBadge } from '../components/UI';

const initialFilters = { query: '', tier: '', progress: '全部' };

// Filters survive visiting a question, without putting search text in the URL or disk storage.
export function TopicsArea() {
  const { state } = useLocation();
  const [filters, setFilters] = useState(() => state?.practiced
    ? { ...initialFilters, progress: '已练习' } : initialFilters);
  return <Outlet context={{ filters, setFilters }} />;
}

function practiceStatus(topic: Topic) {
  if (!topic.attempts) return '未练习';
  if (topic.lastSelfScore === null) return '未自评';
  return topic.lastSelfScore === 2 ? '回答完整' : '待加强';
}

export function TopicsPage() {
  const { data, error, loading, reload } = useApi(() => api.topics(), []);
  const { filters, setFilters } = useOutletContext<{
    filters: typeof initialFilters;
    setFilters: (next: typeof initialFilters) => void;
  }>();
  const { query, tier, progress } = filters;
  const terms = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const tiers = Array.from(new Set(data?.map(topic => topic.tier).filter(Boolean)));
  const groups = ['全部', '未练习', '已练习', '待加强', '回答完整'];
  if (data?.some(topic => practiceStatus(topic) === '未自评')) groups.push('未自评');

  const filtered = (data ?? []).flatMap(topic => {
    if (tier && topic.tier !== tier) return [];
    if (progress === '已练习' ? !topic.attempts : progress !== '全部' && progress !== practiceStatus(topic)) return [];
    const text = [topic.title, topic.summary, topic.category].join(' ').toLowerCase();
    const matches = terms.length ? topic.questions.filter(q => {
      const question = q.prompt.toLowerCase();
      return terms.every(term => text.includes(term) || question.includes(term));
    }) : [];
    if (!matches.length && !terms.every(term => text.includes(term))) return [];
    return [{ topic, matches }];
  });

  return <div className="page topics-page">
    <PageHeader title="专项练习" actions={data?.length ? <>
      {tiers.length === 1 && <Badge>{tiers[0]}</Badge>}
      <span className="muted">{data.length} 个主题 · {data.reduce((sum, t) => sum + (t.questionCount ?? t.questions.length), 0)} 道题</span>
    </> : null} />
    {loading ? <LoadingState /> : error ? <ErrorState message={error} onRetry={reload} /> :
      !data?.length ? <EmptyState title="题库为空" /> : <>
        <div className="topic-toolbar">
          <div className="search-field">
            <Icon name="search" size={19} />
            <input aria-label="搜索主题和题目" placeholder="搜索主题和题目" autoComplete="off"
              value={query} onChange={e => setFilters({ ...filters, query: e.target.value })} />
            {query && <button className="icon-button" aria-label="清空搜索" onClick={() => setFilters({ ...filters, query: '' })}><Icon name="close" size={17} /></button>}
          </div>
          {tiers.length > 1 && <select aria-label="筛选分类" value={tier} onChange={e => setFilters({ ...filters, tier: e.target.value })}>
            <option value="">全部分类</option>
            {tiers.map(t => <option key={t}>{t}</option>)}
          </select>}
          <div className="filter-chips" role="group" aria-label="按最近一次自评筛选">
            {groups.map(group => <button key={group} aria-pressed={group === progress}
              className={'filter-chip' + (group === progress ? ' active' : '')}
              onClick={() => setFilters({ ...filters, progress: group })}>{group}</button>)}
          </div>
        </div>
        <span className="sr-only" role="status">{filtered.length} 个匹配主题</span>
        {filtered.length > 0 ? <div className="surface row-list topic-list">
          {filtered.map(({ topic, matches }) => <article key={topic.id}>
            <Link className="topic-row" to={practiceLink(topic.id, matches[0]?.id)}>
              <TopicIcon topic={topic} />
              <div className="topic-info">
                <h2>{topic.title}</h2>
                <p>{matches.length === 1 ? matches[0].prompt : topic.summary}</p>
              </div>
              <div className="topic-count">
                <span>{topic.questionCount ?? topic.questions.length} 题</span>
                {Boolean(topic.attempts) && <small>{topic.attempts} 次作答</small>}
              </div>
              <div className="topic-status">
                {topic.attempts ? <ScoreBadge score={topic.lastSelfScore} /> : <span className="muted">未练习</span>}
                {topic.lastPracticedAt && <time dateTime={topic.lastPracticedAt}>{formatDate(topic.lastPracticedAt, true)}</time>}
              </div>
              <span className="row-go">{topic.questions.length ? '练习' : '阅读'}<Icon name="right" size={16} /></span>
            </Link>
            {matches.length > 1 && <div className="matching-questions">
              {matches.map(q => <Link to={practiceLink(topic.id, q.id)} key={q.id}>{q.prompt}<Icon name="right" size={16} /></Link>)}
            </div>}
          </article>)}
        </div> : <EmptyState title="没有匹配的主题" action={<button className="button button-secondary" onClick={() => setFilters(initialFilters)}>清除筛选</button>} />}
      </>}
  </div>;
}
