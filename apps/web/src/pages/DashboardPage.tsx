import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { daysUntil, formatDate, formatMinutes, modeLabel, statusLabel } from '../lib/format';
import type { StudyTask } from '../types';
import { Icon } from '../components/Icons';
import { Badge, EmptyState, ErrorState, LoadingState, Meter, PageHeader, SectionTitle } from '../components/UI';

function taskTarget(task: StudyTask): string {
  if (task.sessionId) return `/sessions/${task.sessionId}`;
  if (task.topicId) return `/topics/${task.topicId}#self-test`;
  return '/simulation';
}

export function DashboardPage() {
  const { data, error, loading, reload } = useApi(async () => {
    const [dashboard, topics] = await Promise.all([api.dashboard(), api.topics()]);
    return {
      ...dashboard,
      stats: {
        ...dashboard.stats,
        topicsCompleted: topics.filter((topic) => (topic.attempts ?? 0) > 0).length,
        topicsTotal: topics.length,
      },
    };
  }, []);
  const [resolving, setResolving] = useState('');
  const [actionError, setActionError] = useState('');
  const resolveReview = async (attemptId: string) => {
    setResolving(attemptId);
    setActionError('');
    try {
      await api.reviewAttempt(attemptId, true);
      reload();
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : '复习状态保存失败。');
    } finally {
      setResolving('');
    }
  };
  const today = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date());

  if (loading) return <div className="page"><PageHeader title="今日" description={today} /><LoadingState /></div>;
  if (error || !data) return <div className="page"><PageHeader title="今日" description={today} /><ErrorState message={error || '暂无首页数据。'} onRetry={reload} /></div>;

  const remainingDays = daysUntil(data.profile.retestDate);
  const hasAnyTask = data.primaryTask || data.nextTasks.length || data.reviewQueue.length;

  return (
    <div className="page dashboard-page">
      <PageHeader
        title="今天，先留下一次完整回答"
        description={`${today}${data.profile.school ? ` · 目标：${data.profile.school}${data.profile.program ? ` ${data.profile.program}` : ''}` : ''}`}
        actions={<Link className="button button-secondary" to="/simulation"><Icon name="mic" size={18} />开始规则模拟</Link>}
      />
      {!hasAnyTask && (
        <div className="notice-band"><Icon name="alert" size={19} /><p>后端还没有安排今日任务。可以从学习地图任选一个主题开始，任务不会由前端虚构。</p><Link to="/topics">去选择主题<Icon name="arrow" size={16} /></Link></div>
      )}
      <div className="today-layout">
        <div className="today-main">
          <section className="primary-task">
            <div className="primary-task-copy">
              <span className="section-kicker"><span className="evidence-dot" />当前主任务</span>
              {data.primaryTask ? (
                <>
                  <h2>{data.primaryTask.title}</h2>
                  <p>{data.primaryTask.description || '完成一次口头回答，保留录音、人工转写和自评作为证据。'}</p>
                  <div className="task-meta">
                    {data.primaryTask.estimatedMinutes !== null && <span><Icon name="clock" size={17} />{formatMinutes(data.primaryTask.estimatedMinutes)}</span>}
                    {data.primaryTask.kind && <Badge tone="indigo">{data.primaryTask.kind}</Badge>}
                    {data.primaryTask.status && <Badge>{statusLabel(data.primaryTask.status)}</Badge>}
                  </div>
                  <Link className="button button-primary" to={taskTarget(data.primaryTask)}>继续这个任务<Icon name="arrow" size={18} /></Link>
                </>
              ) : (
                <EmptyState title="从一道题开始" description="学习地图中的每个主题都可以直接进行口头自测。" action={<Link className="button button-primary" to="/topics">打开学习地图<Icon name="arrow" size={18} /></Link>} />
              )}
            </div>
            <div className="target-date-block">
              <Icon name="calendar" size={22} />
              <span>复试日期</span>
              {data.profile.retestDate ? <><strong>{remainingDays !== null ? (remainingDays >= 0 ? `${remainingDays} 天` : `已过 ${Math.abs(remainingDays)} 天`) : '已设置'}</strong><small>{formatDate(data.profile.retestDate)}</small></> : <><strong>未设置</strong><small>目标日期未由后端提供</small></>}
              {data.profile.planMode && <Badge tone="indigo">{data.profile.planMode} 计划</Badge>}
            </div>
          </section>

          <section className="dashboard-section">
            <SectionTitle title="接下来" description="只显示后端安排的任务，完成证据比打卡次数更重要。" action={<Link className="text-link" to="/topics">全部主题<Icon name="arrow" size={15} /></Link>} />
            {data.nextTasks.length ? <div className="task-list">{data.nextTasks.map((task) => (
              <Link to={taskTarget(task)} className="task-row" key={task.id || task.title}>
                <span className="task-type-icon"><Icon name={task.kind.includes('英语') ? 'wave' : task.kind.includes('重答') ? 'history' : 'book'} size={19} /></span>
                <span className="task-row-copy"><strong>{task.title}</strong>{task.description && <small>{task.description}</small>}</span>
                <span className="task-row-meta">{task.estimatedMinutes !== null && `${task.estimatedMinutes} 分钟`}<Icon name="arrow" size={17} /></span>
              </Link>
            ))}</div> : <EmptyState title="没有排队任务" description="完成一次自测或模拟后，可在这里查看后端生成的下一步。" />}
          </section>

          <section className="dashboard-section recent-section">
            <SectionTitle title="最近模拟" description="先读需要修复的问题，再回听证据；不显示无依据的通过率。" action={<Link className="text-link" to="/reviews">全部复盘<Icon name="arrow" size={15} /></Link>} />
            {data.recentSessions.length ? <div className="recent-session-list">{data.recentSessions.slice(0, 3).map((session) => (
              <article className="recent-session" key={session.id}>
                <div className="recent-session-head"><div><Badge tone={session.status === 'completed' ? 'teal' : 'neutral'}>{statusLabel(session.status)}</Badge><h3>{session.title}</h3></div><time>{formatDate(session.startedAt, true)}</time></div>
                <p className="session-subline">{modeLabel(session.scenario || session.mode)}{session.questionCount !== null ? ` · ${session.questionCount} 题` : ''}</p>
                {session.priorities.length ? <ul className="priority-compact">{session.priorities.slice(0, 3).map((priority) => <li key={priority}>{priority}</li>)}</ul> : <p className="muted">这场尚未生成优先修复项，可进入复盘逐题检查。</p>}
                <Link className="text-link" to={`/reviews/${session.id}`}>查看逐题证据<Icon name="arrow" size={16} /></Link>
              </article>
            ))}</div> : <EmptyState title="还没有模拟记录" description="完成第一场规则模拟后，这里会显示逐题回答和优先修复项。" action={<Link className="text-link" to="/simulation">配置第一场模拟<Icon name="arrow" size={16} /></Link>} />}
          </section>
        </div>

        <aside className="today-aside">
          <section className="aside-section readiness-panel">
            <h2>准备状态</h2>
            <p>按可解释证据拆开记录，不合成神秘总分。</p>
            <Meter value={data.stats.topicsCompleted} max={data.stats.topicsTotal} label="高优先主题覆盖" />
            <div className="stat-grid">
              <div><span>待复习</span><strong>{data.stats.dueReviews ?? '—'}</strong><small>项</small></div>
              <div><span>作答记录</span><strong>{data.stats.spokenAttempts ?? '—'}</strong><small>次</small></div>
              <div><span>近 7 天练习</span><strong>{data.stats.weeklyMinutes ?? '—'}</strong><small>分钟</small></div>
            </div>
          </section>
          <section className="aside-section review-queue-panel">
            <div className="aside-heading"><h2>待复习</h2>{data.stats.dueReviews !== null && <Badge tone="amber">{data.stats.dueReviews} 项</Badge>}</div>
            {data.reviewQueue.length ? <div className="review-queue">{data.reviewQueue.map((task) => (
              <div className="review-queue-item" key={task.id || task.title}>
                <Link to={taskTarget(task)}><span><strong>{task.title}</strong><small>{task.dueDate ? `${formatDate(task.dueDate)}到期` : task.description || '等待复习'}</small></span><Icon name="arrow" size={16} /></Link>
                <button className="icon-button" aria-label={`将“${task.title}”标记为复习已解决`} title="标记复习已解决" disabled={resolving === task.id} onClick={() => void resolveReview(task.id)}><Icon name="check" size={17} /></button>
              </div>
            ))}</div> : <p className="aside-empty">暂无到期复习。新的自测和模拟会更新这里。</p>}
            {actionError && <p className="inline-error light" role="alert">{actionError}</p>}
          </section>
          <section className="aside-section privacy-panel"><Icon name="lock" size={19} /><div><h2>本地证据</h2><p>回答、录音与报告由本地服务保存。模型是否可用，以<Link to="/models">模型状态</Link>为准。</p></div></section>
        </aside>
      </div>
    </div>
  );
}
