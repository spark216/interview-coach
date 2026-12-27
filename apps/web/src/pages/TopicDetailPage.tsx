import { useLayoutEffect } from 'react';
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { practiceLink } from '../lib/practice';
import type { Topic } from '../types';
import { Icon } from '../components/Icons';
import { TopicIcon } from '../components/PracticeArt';
import { PracticePanel } from '../components/PracticePanel';
import { EmptyState, ErrorState, LoadingState } from '../components/UI';

function ReadingNotes({ topic }: { topic: Topic }) {
  const coverage = topic.coverageLabel || (topic.coverageCount !== null
    ? `样本覆盖 ${topic.coverageCount}${topic.coverageTotal !== null ? ' / ' + topic.coverageTotal : ''} 场` : '');
  const summary = topic.summary && !topic.materials.some(m => m.content.trim() === topic.summary.trim());
  if (!summary && !topic.materials.length && !topic.commonErrors.length && !topic.relatedTopics.length && !coverage) return null;
  return <details className="surface reading-notes">
    <summary><Icon name="book" size={18} />学习资料<Icon name="down" size={16} /></summary>
    {summary && <p>{topic.summary}</p>}
    {topic.materials.map((m, index) => <section key={m.id || index}>
      {m.title && m.title !== topic.title && <h3>{m.title}</h3>}
      <p>{m.content}</p>
      {m.source && <small>{m.source}</small>}
    </section>)}
    {topic.commonErrors.length > 0 && <section><h3>常见错误</h3><ul>{topic.commonErrors.map(item => <li key={item}>{item}</li>)}</ul></section>}
    {topic.relatedTopics.length > 0 && <section><h3>相关主题</h3><p>{topic.relatedTopics.join('、')}</p></section>}
    {coverage && <small>{coverage}</small>}
  </details>;
}

export function TopicDetailPage() {
  const { topicId = '' } = useParams();
  const { data: topic, loading, error, reload } = useApi(() => api.topic(topicId), [topicId]);
  const [search] = useSearchParams();
  const { hash } = useLocation();
  const navigate = useNavigate();
  const wanted = search.get('question');
  const index = topic?.questions.findIndex(q => q.id === wanted) ?? -1;
  const selected = Math.max(index, 0);
  const question = topic?.questions[selected];
  const next = topic?.questions[selected + 1];
  const back = <Link className="back-link" to="/topics"><Icon name="back" size={17} />专项练习</Link>;

  useLayoutEffect(() => {
    if (topic?.id !== topicId || loading) return;
    document.title = topic.title + ' · 聆析';
    if (hash === '#self-test') window.scrollTo({ top: 0, behavior: 'instant' });
  }, [topic, topicId, loading, hash, wanted]);

  if (loading || (!error && topic && topic.id !== topicId)) return <div className="page"><LoadingState /></div>;
  if (error || !topic) return <div className="page">{back}<ErrorState message={error || '未找到主题'} onRetry={reload} /></div>;

  return <div className="page topic-detail">
    {back}
    <header className="topic-title">
      <TopicIcon topic={topic} /><h1>{topic.title}</h1>
      {topic.questions.length > 1 && <select className="question-jump" aria-label="切换题目" value={question?.id}
        onChange={event => navigate(practiceLink(topic.id, event.target.value))}>
        {topic.questions.map((q, i) => <option value={q.id} key={q.id}>第 {i + 1} 题</option>)}
      </select>}
    </header>
    {wanted && index < 0 && <p className="inline-warning" role="alert">原题已移出题库。{question && '当前显示本主题的第一题。'}</p>}
    <div className="study-grid">
      {question ? <PracticePanel key={topic.id + ':' + question.id}
        topicId={topic.id} question={question} number={selected + 1} count={topic.questions.length}
        nextLink={next ? practiceLink(topic.id, next.id) : undefined} />
        : <EmptyState title="当前主题没有练习题" />}
      <aside className="study-side">
        {topic.questions.length > 1 && <nav aria-label="本节题目" className="surface question-list">
          <h2>题目列表</h2>
          {topic.questions.map((q, i) => <Link to={practiceLink(topic.id, q.id)} key={q.id}
            aria-current={i === selected ? 'step' : undefined}>
            <span>{i + 1}</span><span>{q.prompt}</span>
          </Link>)}
        </nav>}
        <ReadingNotes topic={topic} />
      </aside>
    </div>
  </div>;
}
