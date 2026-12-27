import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { useStartSession } from '../hooks/useStartSession';
import { api } from '../lib/api';
import { daysUntil, formatDate } from '../lib/format';
import { modes, practiceLink, resumable, sessionLink, taskLink } from '../lib/practice';
import type { DashboardData, Topic } from '../types';
import { Icon } from '../components/Icons';
import { StudioMic, TopicIcon } from '../components/PracticeArt';
import { Badge, ErrorState, LoadingState, PageHeader, SectionTitle } from '../components/UI';

function StartCard({ dashboard }: { dashboard: DashboardData }) {
  const { start, starting, error } = useStartSession();
  const resume = dashboard.activeSession ?? dashboard.recentSessions.find(resumable);
  const mode = modes.find(m => m.id === resume?.mode) ?? modes[0];
  const task = dashboard.primaryTask;
  const next = !resume && task && !dashboard.reviewQueue.some(t => t.id === task.id) ? task : null;
  return <section className="start-card">
    <StudioMic />
    <div className="start-copy">
      <div className="start-meta">
        {resume ? <><span><i />进行中</span><span>已答 {resume.answeredCount ?? 0} / {resume.questionCount ?? mode.count} 题</span></>
          : next ? <><span>待完成</span>{next.estimatedMinutes != null && <span>约 {next.estimatedMinutes} 分钟</span>}</>
          : <><span><Icon name="list" size={16}/>{mode.count} 题</span><span><Icon name="clock" size={15}/>{mode.duration}</span></>}
      </div>
      <h2>{resume?.title || next?.title || mode.title}</h2>
      <p>{next ? next.description : resume && resume.questionCount !== null && resume.answeredCount === resume.questionCount
        ? '全部题目已作答' : mode.stages.slice(0, 3).join(' · ') + (mode.id === 'standard' ? ' 等' : '')}</p>
      <div className="start-actions">
        {resume || next
          ? <Link className="button start-go" to={resume ? sessionLink(resume) : taskLink(next!)}>{resume ? '继续模拟' : '继续练习'}<Icon name="arrow" size={18}/></Link>
          : <button className="button start-go" type="button" disabled={starting} onClick={() => void start('quick')}>
              <Icon name="play" fill="currentColor" size={17} />{starting ? '正在开始…' : '开始练习'}
            </button>}
        <Link to="/simulation" className="start-more">{resume ? '新建模拟' : '选择模式'}<Icon name="right" size={15}/></Link>
      </div>
      {error && <p className="start-error" role="alert">{error}</p>}
    </div>
  </section>;
}

function Progress({ dashboard, topics }: { dashboard: DashboardData; topics: Topic[] }) {
  const { stats } = dashboard;
  const done = topics.filter(topic => (topic.attempts ?? 0) > 0).length;
  const ratio = topics.length ? done / topics.length : 0;
  return <section className="surface progress-card">
    <h2>练习进度</h2>
    <div className="progress-body">
      <Link className="progress-ring" to="/topics" state={{ practiced: done > 0 }} aria-label={`已练 ${done} 个主题，共 ${topics.length} 个`}>
        <svg viewBox="0 0 120 120" aria-hidden="true">
          <circle cx="60" cy="60" r="52" />
          {ratio > 0 && <circle className="done-ring" cx="60" cy="60" r="52" pathLength="100" strokeDasharray={`${100 * ratio} 100`}/>}
        </svg>
        <span><strong>{done}</strong><span> / {topics.length}</span><small>已练主题</small></span>
      </Link>
      <div className="progress-stats">
        <Link to="/reviews?tab=answers"><i/>作答次数<b>{stats.spokenAttempts ?? '—'}</b></Link>
        <Link to="/reviews?status=completed"><i/>完成模拟<b>{stats.completedSessions ?? '—'}</b></Link>
        <Link to="/reviews?tab=review"><i/>待复习<b>{stats.dueReviews ?? '—'}</b></Link>
      </div>
    </div>
  </section>;
}

export function DashboardPage() {
  const { data, error, loading, reload } = useApi(async () => {
    const [dashboard, topics] = await Promise.all([api.dashboard(), api.topics()]);
    return { dashboard, topics };
  }, []);
  const [resolved, setResolved] = useState('');
  const [resolving, setResolving] = useState(false);
  const [actionError, setActionError] = useState('');
  const resolve = async (id: string, done: boolean) => {
    setResolving(true);
    setActionError('');
    try {
      await api.reviewAttempt(id, done);
      setResolved(done ? id : '');
      reload();
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : '更新失败，请重试。');
    } finally { setResolving(false); }
  };
  const today = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date());
  const heading = <PageHeader title="练习台" actions={<span className="today-date"><Icon name="calendar" size={17}/>{today}</span>}/>;
  if (loading && !data) return <div className="page">{heading}<LoadingState /></div>;
  if (error || !data) return <div className="page">{heading}<ErrorState message={error} onRetry={reload}/></div>;

  const { dashboard, topics } = data;
  const { profile, nextTasks, reviewQueue, recentSessions, stats } = dashboard;
  const days = daysUntil(profile.retestDate);
  return <div className="page dashboard-page">
    {heading}
    {(profile.school || profile.program || days !== null) && <p className="profile-line">
      {profile.school} {profile.program} {days !== null && (days >= 0 ? `距复试 ${days} 天` : formatDate(profile.retestDate))}
    </p>}
    <div className="dashboard-top"><StartCard dashboard={dashboard}/><Progress dashboard={dashboard} topics={topics}/></div>
    {(!!reviewQueue.length || resolved || actionError) && <section className="dashboard-section">
      <SectionTitle title="待复习" action={<Link className="text-link" to="/reviews?tab=review">查看全部{stats.dueReviews ? ' (' + stats.dueReviews + ')' : ''}<Icon name="right" size={16}/></Link>}/>
      {resolved && <div className="notice-inline" role="status"><Icon name="check" size={17}/>已完成复习
        <button type="button" className="text-button" disabled={resolving || loading} onClick={() => void resolve(resolved, false)}>撤销</button>
      </div>}
      {actionError && <p className="inline-error" role="alert">{actionError}</p>}
      {!!reviewQueue.length && <div className="surface row-list">{reviewQueue.slice(0, 3).map(task =>
        <div className="due-row" key={task.id}>
          <Link className="grow-link" to={taskLink(task)}>
            <span>{task.description && <small>{task.description}</small>}<strong>{task.title}</strong></span>
            <span className="text-link">{task.customPrompt ? '练同类题' : '重练'}<Icon name="right" size={16}/></span>
          </Link>
          <button type="button" className="icon-button" title="完成复习" aria-label={`完成复习 · ${task.title}`}
            disabled={loading || resolving || !task.id} onClick={() => void resolve(task.id, true)}><Icon name="check" size={18}/></button>
        </div>)}</div>}
    </section>}

    {nextTasks.length > 0 && <section className="dashboard-section">
      <SectionTitle title="待办任务" />
      <div className="surface row-list">{nextTasks.map(task => <Link className="simple-row" to={taskLink(task)} key={task.id || task.title}>
        <span>{task.title}</span><Icon name="right" size={17}/>
      </Link>)}</div>
    </section>}

    {topics.length > 0 && <section className="dashboard-section">
      <SectionTitle title="专项练习" action={<Link className="text-link" to="/topics">全部主题<Icon name="right" size={16}/></Link>} />
      <div className="topic-grid">{topics.slice(0, 6).map(topic =>
        <Link className="surface topic-card" key={topic.id} to={topic.questions.length || topic.questionCount ? practiceLink(topic.id) : '/topics/' + encodeURIComponent(topic.id)}>
          <div className="topic-card-top">
            <TopicIcon topic={topic}/>
            <div><h3>{topic.title}</h3><small>{topic.questionCount ?? topic.questions.length} 题
              <span className="dot-separator">·</span>{topic.attempts ? '已练 ' + topic.attempts + ' 次' : '未练习'}</small></div>
            <Icon name="right" size={17}/>
          </div>
          {topic.summary && <p>{topic.summary}</p>}
        </Link>)}</div>
    </section>}
    {recentSessions.length > 0 && <section className="dashboard-section">
      <SectionTitle title="最近模拟" action={<Link className="text-link" to="/reviews?tab=sessions">全部记录<Icon name="right" size={16} /></Link>} />
      <div className="surface row-list">{recentSessions.slice(0, 3).map(session =>
        <Link className="simple-row recent-row" to={sessionLink(session)} key={session.id}>
          <span className="recent-title">{session.title}<Badge tone={resumable(session) ? 'indigo' : 'teal'}>{resumable(session) ? '进行中' : '已完成'}</Badge></span>
          <time>{formatDate(session.startedAt, true)}</time>
          <span className="text-link">{resumable(session) ? '继续' : '复盘'}<Icon name="right" size={16}/></span>
        </Link>)}</div>
    </section>}
  </div>;
}
