import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { formatDate } from '../lib/format';
import { Icon } from '../components/Icons';
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader } from '../components/UI';

export function TopicsPage() {
  const { data, error, loading, reload } = useApi(() => api.topics(), []);
  const [query, setQuery] = useState('');
  const [tier, setTier] = useState('all');
  const tiers = useMemo(() => Array.from(new Set((data ?? []).map((topic) => topic.tier).filter(Boolean))), [data]);
  const filtered = (data ?? []).filter((topic) => {
    const matchesTier = tier === 'all' || topic.tier === tier;
    const haystack = `${topic.title} ${topic.summary} ${topic.category}`.toLowerCase();
    return matchesTier && haystack.includes(query.trim().toLowerCase());
  });

  return (
    <div className="page topics-page">
      <PageHeader title="准备复试" description="按真实样本范围组织学习。覆盖场次只描述当前资料，不代表学校命题概率。" actions={<Link className="button button-secondary" to="/simulation"><Icon name="mic" size={18} />进入规则模拟</Link>} />
      <div className="topic-toolbar">
        <label className="search-field"><Icon name="search" size={19} /><span className="sr-only">搜索主题</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索主题、概念或方向" /></label>
        <div className="filter-chips" aria-label="按主题层级筛选">
          <button className={tier === 'all' ? 'filter-chip active' : 'filter-chip'} onClick={() => setTier('all')}>全部</button>
          {tiers.map((item) => <button key={item} className={tier === item ? 'filter-chip active' : 'filter-chip'} onClick={() => setTier(item)}>{item}</button>)}
        </div>
      </div>
      {loading ? <LoadingState label="正在读取学习地图" /> : error ? <ErrorState message={error} onRetry={reload} /> : !data?.length ? <EmptyState title="学习地图还是空的" description="后端尚未发布主题。前端不会用内置示例题替代真实资料。" /> : (
        <>
          <div className="list-summary"><span>显示 {filtered.length} / {data.length} 个主题</span><span>样本口径由后端资料包提供</span></div>
          {filtered.length ? <div className="topic-list">{filtered.map((topic) => (
            <article className="topic-row" key={topic.id}>
              <div className="topic-row-main">
                <div className="topic-tags">{topic.tier && <Badge tone="indigo">{topic.tier}</Badge>}{topic.mastery && <Badge tone={topic.mastery === 'C' ? 'teal' : topic.mastery === 'B' ? 'amber' : 'neutral'}>掌握状态 {topic.mastery}</Badge>}{topic.lastSelfScore !== null && <Badge tone={topic.lastSelfScore === 2 ? 'teal' : 'amber'}>最近自评 {topic.lastSelfScore} 分</Badge>}</div>
                <h2><Link to={`/topics/${topic.id}`}>{topic.title}</Link></h2>
                <p>{topic.summary || '该主题尚未提供摘要，可进入详情查看已发布的问题与资料。'}</p>
                <div className="topic-row-facts"><span>{topic.questionCount ?? '—'} 个已发布问题</span><span>{topic.attempts ?? 0} 次作答记录</span><span>最近练习：{topic.lastPracticedAt ? formatDate(topic.lastPracticedAt) : '尚无记录'}</span></div>
              </div>
              <div className="topic-coverage">
                <span>样本覆盖</span>
                <strong className={topic.coverageCount === null ? 'coverage-text' : ''}>{topic.coverageCount !== null ? <>{topic.coverageCount}{topic.coverageTotal !== null ? ` / ${topic.coverageTotal}` : ''}<small> 场</small></> : topic.coverageLabel || '未报告'}</strong>
                <p>只表示出现记录<br />不是“必考率”</p>
              </div>
              <div className="topic-row-actions"><Link className="button button-secondary" to={`/topics/${topic.id}`}><Icon name="book" size={17} />阅读</Link><Link className="button button-primary" to={`/topics/${topic.id}#self-test`}><Icon name="mic" size={17} />口头自测</Link></div>
            </article>
          ))}</div> : <EmptyState title="没有匹配的主题" description="换一个关键词或清除层级筛选。" action={<button className="button button-secondary" onClick={() => { setQuery(''); setTier('all'); }}>清除筛选</button>} />}
        </>
      )}
    </div>
  );
}
