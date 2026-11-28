import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { formatDate, formatDuration } from '../lib/format';
import { downloadVoiceTiming, voiceTimingReport } from '../lib/voiceTiming';
import type { ReportItem, SessionReport, StudyTask } from '../types';
import { Icon } from '../components/Icons';
import { RemoteAudio } from '../components/RemoteAudio';
import { Badge, EmptyState, ErrorState, LoadingState, ScoreBadge } from '../components/UI';

function taskLink(task: StudyTask): string {
  return task.topicId ? `/topics/${task.topicId}#self-test` : task.sessionId ? `/sessions/${task.sessionId}` : '/simulation';
}

export function ReviewDetailPage() {
  const { sessionId = '' } = useParams();
  const request = useApi(() => api.report(sessionId), [sessionId]);
  const [report, setReport] = useState<SessionReport | null>(null);
  const [selectedId, setSelectedId] = useState('');

  useEffect(() => {
    if (request.data) {
      setReport(request.data);
      setSelectedId((current) => current || request.data?.items[0]?.id || '');
    }
  }, [request.data]);

  if (request.loading && !report) return <div className="page"><LoadingState label="正在整理逐题证据" /></div>;
  if ((request.error || !report) && !report) return <div className="page"><Link className="back-link" to="/reviews"><Icon name="back" size={17} />返回复盘列表</Link><ErrorState message={request.error || '复盘不存在。'} onRetry={request.reload} /></div>;
  if (!report) return null;

  const selected = report.items.find((item) => item.id === selectedId) ?? report.items[0] ?? null;
  const updateItem = (updated: ReportItem) => setReport((current) => current ? { ...current, items: current.items.map((item) => item.id === updated.id ? updated : item) } : current);
  const scoreTotal = Object.values(report.scoreCounts).reduce((sum, count) => sum + count, 0);
  const timing = voiceTimingReport(sessionId);

  return (
    <div className="page report-page">
      <Link className="back-link" to="/reviews"><Icon name="back" size={17} />全部复盘</Link>
      <header className="report-header"><div><div className="topic-tags"><Badge tone="teal">证据化复盘</Badge><Badge>rubric {report.rubricVersion}</Badge></div><h1>{report.title}</h1><p>{formatDate(report.startedAt, true)}{report.endedAt ? ` 至 ${formatDate(report.endedAt, true)}` : ''} · {report.items.length} 条题目记录</p></div><Link className="button button-secondary" to="/simulation"><Icon name="mic" size={17} />开始新一场</Link></header>
      {timing && <button className="button button-secondary" type="button" onClick={() => downloadVoiceTiming(timing)}>导出时延记录</button>}

      <section className="fix-first"><div className="fix-first-heading"><span className="evidence-dot" /><h2>本次先改三件事</h2></div>{report.priorities.length ? <ol>{report.priorities.slice(0, 3).map((priority) => <li key={priority}>{priority}</li>)}</ol> : <p>后端没有自动分析回答内容，因此不会生成“优先问题”。请逐题回听，根据实际证据自行选择最值得重答的一题。</p>}</section>

      <section className="dimension-section"><div className="section-title"><div><h2>用户自评分布</h2><p>统一 0 / 1 / 2 刻度；只汇总用户选择，不推测技术正确性。样本少于 3 次时不放大微小变化。</p></div></div>
        {report.dimensions.length ? <div className="dimension-list">{report.dimensions.map((dimension) => <div className="dimension-row" key={dimension.id || dimension.name}><div><strong>{dimension.name}</strong><span>{dimension.answerCount ?? 0} 次作答{(dimension.answerCount ?? 0) < 3 ? ' · 证据较少' : ''}</span></div><div className="dimension-bar" role="img" aria-label={`${dimension.name}：${dimension.score === null ? '未评分' : `自评均值 ${dimension.score} / 2`}`}><span style={{ width: `${dimension.score === null ? 0 : Math.min(100, dimension.score / 2 * 100)}%` }} /><i /><i /></div><strong className="dimension-score">{dimension.score === null ? '—' : dimension.score.toFixed(1)}<small> / 2</small></strong></div>)}</div> : scoreTotal ? <div className="dimension-list">{[0, 1, 2].map((score) => { const count = report.scoreCounts[String(score)] ?? 0; const labels = ['还不能完成', '勉强完成但不稳定', '清楚完成']; return <div className="dimension-row" key={score}><div><strong>自评 {score} 分 · {labels[score]}</strong><span>{count} 次作答{scoreTotal < 3 ? ' · 证据较少' : ''}</span></div><div className="dimension-bar" role="img" aria-label={`自评 ${score} 分：${count} 次`}><span style={{ width: `${count / scoreTotal * 100}%` }} /><i /><i /></div><strong className="dimension-score">{count}<small> 次</small></strong></div>; })}</div> : <p className="section-empty">暂无可汇总的自评，可查看下方逐题记录。</p>}
      </section>

      <div className="evidence-report-layout">
        <aside className="answer-timeline"><h2>逐题时间线</h2>{report.items.length ? <nav aria-label="逐题记录">{report.items.map((item, index) => <button className={selected?.id === item.id ? 'active' : ''} key={item.id} onClick={() => setSelectedId(item.id)}><span className="timeline-number">{String(index + 1).padStart(2, '0')}</span><span><small>{item.stage || '问答记录'}</small><strong>{item.question || '未记录题目文本'}</strong><ScoreBadge score={item.selfScore} /></span></button>)}</nav> : <p>本场没有逐题记录。</p>}</aside>
        <section className="evidence-detail">{selected ? <ReviewItem key={selected.id} item={selected} onChange={updateItem} /> : <EmptyState title="没有可展示的回答" description="本场报告尚未关联逐题回答与录音。" />}</section>
      </div>

      <section className="next-actions"><div className="section-title"><div><h2>下一步任务</h2><p>重答保留原回答，不覆盖历史。复习解决状态由你主动标记。</p></div></div>{report.nextTasks.length ? <div className="next-task-grid">{report.nextTasks.map((task) => <Link to={taskLink(task)} key={task.id || task.title}><Icon name={task.kind.includes('重答') ? 'history' : task.kind.includes('表达') ? 'mic' : 'book'} size={21} /><span><strong>{task.title}</strong><small>{task.description || '打开任务，留下新的完成证据。'}</small></span><Icon name="arrow" size={17} /></Link>)}</div> : <EmptyState title="选择一题留下新证据" description="后端未自动生成任务。你可以从逐题记录进入相关主题，重答后再做一次自评。" />}</section>
    </div>
  );
}

function ReviewItem({ item, onChange }: { item: ReportItem; onChange: (item: ReportItem) => void }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const toggleResolved = async () => {
    setSaving(true);
    setError('');
    try {
      const result = await api.reviewAttempt(item.attemptId, !item.reviewResolved);
      onChange({ ...item, reviewResolved: result.reviewResolved });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '复习状态保存失败。');
    } finally {
      setSaving(false);
    }
  };

  return <article className="evidence-item">
    <header><div><span className="evidence-pin"><Icon name="file" size={15} />{item.stage || '问答证据'}</span><h2>{item.question || '未记录题目文本'}</h2></div><div className="review-item-badges"><ScoreBadge score={item.selfScore} />{item.reviewResolved && <Badge tone="teal">复习已解决</Badge>}</div></header>
    <div className="evidence-audio"><div><Icon name="wave" size={19} /><span>回答录音</span><small>{formatDuration(item.durationMs)}</small></div><RemoteAudio attemptId={item.attemptId} hasAudio={item.hasAudio} /></div>
    <section className="transcript-evidence"><div className="evidence-section-heading"><h3>人工转写</h3><Badge>用户填写</Badge></div><blockquote>{item.transcript || '未填写人工转写。'}</blockquote></section>
    {item.originalTranscript && <details className="original-transcript"><summary>查看原始转写记录</summary><p>{item.originalTranscript}</p></details>}
    {item.evidenceText && <section className="evidence-quote"><h3>关联依据</h3><p>{item.evidenceText}</p></section>}
    {item.expectedPoints.length > 0 && <section className="expected-points"><h3>规则包作答提纲</h3><ul>{item.expectedPoints.map((point) => <li key={point}>{point}</li>)}</ul><p>供你人工对照，不是系统从回答中识别出的覆盖点或遗漏点。</p></section>}
    {item.missingPoints.length > 0 && <section className="missing-points"><h3>待补要点</h3><ul>{item.missingPoints.map((point) => <li key={point}>{point}</li>)}</ul></section>}
    {error && <p className="inline-error light review-error" role="alert">{error}</p>}
    <footer className="evidence-item-footer"><span><Icon name="lock" size={15} />{item.createdAt ? formatDate(item.createdAt, true) : '本地作答记录'}</span><div className="review-item-actions"><button className="button button-secondary" onClick={() => void toggleResolved()} disabled={saving || !item.attemptId}><Icon name="check" size={16} />{saving ? '正在保存…' : item.reviewResolved ? '恢复为待复习' : '标记复习已解决'}</button>{item.topicId ? <Link className="button button-secondary" to={`/topics/${item.topicId}#self-test`}><Icon name="history" size={17} />去主题重答</Link> : <Link className="text-link" to="/topics">选择相关主题重答<Icon name="arrow" size={16} /></Link>}</div></footer>
  </article>;
}
