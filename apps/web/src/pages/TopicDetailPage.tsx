import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { Icon } from '../components/Icons';
import { PracticePanel } from '../components/PracticePanel';
import { Badge, EmptyState, ErrorState, LoadingState } from '../components/UI';

export function TopicDetailPage() {
  const { topicId = '' } = useParams();
  const topicRequest = useApi(() => api.topic(topicId), [topicId]);
  const topicsRequest = useApi(() => api.topics(), []);
  const [selectedQuestionId, setSelectedQuestionId] = useState('');

  useEffect(() => setSelectedQuestionId(''), [topicId]);

  const topic = topicRequest.data;
  const selectedQuestion = topic?.questions.find((question) => question.id === selectedQuestionId) ?? topic?.questions[0] ?? null;

  if (topicRequest.loading) return <div className="page"><LoadingState label="正在读取主题资料" /></div>;
  if (topicRequest.error || !topic) return <div className="page"><Link className="back-link" to="/topics"><Icon name="back" size={17} />返回学习地图</Link><ErrorState message={topicRequest.error || '主题不存在。'} onRetry={topicRequest.reload} /></div>;

  return (
    <div className="topic-workbench">
      <aside className="topic-contents">
        <Link className="back-link" to="/topics"><Icon name="back" size={17} />学习地图</Link>
        <h2>主题目录</h2>
        <nav aria-label="主题目录">
          {topicsRequest.data?.map((item) => <Link className={item.id === topic.id ? 'active' : ''} to={`/topics/${item.id}`} key={item.id}><span>{item.title}</span>{item.mastery && <Badge>{item.mastery}</Badge>}</Link>)}
        </nav>
        {topicsRequest.error && <p className="muted">目录加载失败，不影响当前主题。</p>}
      </aside>

      <article className="topic-reader">
        <header className="reader-header">
          <div className="topic-tags">{topic.tier && <Badge tone="indigo">{topic.tier}</Badge>}{topic.category && topic.category !== topic.tier && <Badge>{topic.category}</Badge>}</div>
          <h1>{topic.title}</h1>
          <p>{topic.summary || '本主题暂无摘要。以下展示后端已发布的资料与问题。'}</p>
          <div className="reader-evidence-meta">
            <span><Icon name="file" size={16} />{topic.coverageLabel || `${topic.coverageCount ?? '—'}${topic.coverageTotal !== null ? ` / ${topic.coverageTotal}` : ''} 场样本出现`}</span>
            <span><Icon name="mic" size={16} />{topic.questionCount ?? topic.questions.length} 个问题</span>
          </div>
        </header>

        {topic.materials.length ? <div className="reading-sections">{topic.materials.map((material, index) => (
          <section className="reading-section" key={material.id || index}>
            {material.title && <h2>{material.title}</h2>}
            <p>{material.content}</p>
            {material.source && <footer><Icon name="file" size={14} />来源范围：{material.source}</footer>}
          </section>
        ))}</div> : <div className="reader-notice"><Icon name="file" size={20} /><p>后端尚未提供正文资料。你仍可以使用右侧已发布问题进行口头自测。</p></div>}

        {topic.commonErrors.length > 0 && <section className="common-errors"><h2>常见断点</h2><ul>{topic.commonErrors.map((item) => <li key={item}>{item}</li>)}</ul></section>}

        <section className="question-chain">
          <div className="section-title"><div><h2>真实问法与追问链</h2><p>问题与提纲来自后端规则包。先回答，再展开提纲；不把提纲当逐字稿。</p></div></div>
          {topic.questions.length ? topic.questions.map((question, index) => (
            <article className={`reader-question ${selectedQuestion?.id === question.id ? 'selected' : ''}`} key={question.id || index}>
              <button className="question-select" onClick={() => { setSelectedQuestionId(question.id); document.getElementById('self-test')?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }}>
                <span>问题 {index + 1}</span><strong>{question.prompt}</strong><span className="question-select-action">自测此题<Icon name="arrow" size={16} /></span>
              </button>
              {(question.source || question.difficulty) && <div className="question-source">{question.source && <span>来源：{question.source}</span>}{question.difficulty && <span>问法：{question.difficulty === 'main' ? '首问' : question.difficulty === 'follow_up' ? '规则追问' : question.difficulty}</span>}</div>}
              {question.followUps.length > 0 && <div className="followup-chain"><span>规则追问</span><ol>{question.followUps.map((followUp) => <li key={followUp}>{followUp}</li>)}</ol></div>}
            </article>
          )) : <EmptyState title="尚未发布问题" description="请等待后端资料包发布此主题的问题。" />}
        </section>
        {topic.relatedTopics.length > 0 && <section className="related-topics"><h2>相邻知识</h2><p>{topic.relatedTopics.join('、')}</p></section>}
      </article>

      <aside className="self-test-column" id="self-test">
        <PracticePanel key={`${topic.id}:${selectedQuestion?.id ?? 'topic'}`} topicId={topic.id} question={selectedQuestion} />
      </aside>
    </div>
  );
}
