import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { formatDate, formatDuration } from '../lib/format';
import { practiceLink } from '../lib/practice';
import { downloadVoiceTiming, voiceTimingReport } from '../lib/voiceTiming';
import type { ReportItem } from '../types';
import { Icon } from '../components/Icons';
import { RemoteAudio } from '../components/RemoteAudio';
import { scoreRubric } from '../components/ScoreInput';
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader, ScoreBadge } from '../components/UI';

export function ReviewDetailPage() {
  const { sessionId = '' } = useParams();
  const { data: report, loading, error, reload } = useApi(() => api.report(sessionId), [sessionId]);
  const [params, setParams] = useSearchParams();
  const [changed, setChanged] = useState<Record<string, boolean>>({});
  const back = <Link className="back-link" to="/reviews?tab=sessions"><Icon name="back" size={17} />模拟记录</Link>;

  if (loading) return <div className="page"><LoadingState /></div>;
  if (error || !report) return <div className="page">{back}<ErrorState message={error || '未找到本场模拟。'} onRetry={reload} /></div>;

  const items = report.items.map(item => ({ ...item, reviewResolved: changed[item.attemptId] ?? item.reviewResolved }));
  const selected = items.find(item => item.attemptId === params.get('attempt')) ?? items[0];
  const timing = voiceTimingReport(sessionId);
  const complete = Boolean(report.endedAt || report.status === 'completed');
  const action = complete
    ? <Link className="button button-secondary" to="/simulation"><Icon name="mic" size={17} />新建模拟</Link>
    : <Link className="button button-primary" to={'/sessions/' + encodeURIComponent(sessionId)}>继续作答<Icon name="arrow" size={16} /></Link>;

  return <div className="page report-page">
    {back}
    <PageHeader title={report.title} description={formatDate(report.startedAt, true) + ' · 已答 ' + items.length + ' 题'}
      actions={<>{timing && <button className="button button-secondary" onClick={() => downloadVoiceTiming(timing)}>导出时延记录</button>}{action}</>} />
    {!selected ? <EmptyState title="本场还没有回答" /> : <>
      <div className="score-summary" aria-label="本场自评分布">
        {scoreRubric.map(({ score, title }) => <div className={'surface score-summary-item score-' + score} key={score}>
          <span>{title}</span>
          <strong>{items.filter(item => item.selfScore === score).length}<small> 题</small></strong>
        </div>)}
      </div>
      <div className="report-layout">
        <nav className="surface review-index" aria-label="逐题记录">
          {items.map((item, index) => <button key={item.attemptId} aria-label={`第 ${index + 1} 题 · ${item.stage} · ${item.question}`} aria-current={selected.attemptId === item.attemptId ? 'step' : undefined}
            onClick={() => setParams({ attempt: item.attemptId }, { replace: true })}>
            <span className="review-number">{index + 1}</span>
            <span>{item.stage || '第 ' + (index + 1) + ' 题'}</span>
            {item.reviewResolved ? <Badge tone="teal">已复习</Badge> : <ScoreBadge score={item.selfScore} />}
          </button>)}
        </nav>
        <section className="surface report-detail">
          <header>
            <div className="row-between">
              <span className="question-index">{selected.stage}</span>
              <ScoreBadge score={selected.selfScore} />
            </div>
            <h2>{selected.question}</h2>
          </header>
          <ReviewItem key={selected.attemptId} item={selected} onChange={updated =>
            setChanged(previous => ({ ...previous, [updated.attemptId]: updated.reviewResolved }))} />
        </section>
      </div>
    </>}
  </div>;
}

export function ReviewItem({ item, onChange, showSession = false }: {
  item: ReportItem;
  onChange: (item: ReportItem) => void;
  showSession?: boolean;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const toggle = async () => {
    if (saving) return;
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

  return <div className="review-content">
    <section className="saved-answer">
      <div className="row-between">
        <strong>我的回答</strong>
        {item.hasAudio && item.durationMs ? <small><Icon name="wave" size={15} /> {formatDuration(item.durationMs)}</small> : null}
      </div>
      <p>{item.transcript || '未填写文字'}</p>
      {item.hasAudio && <RemoteAudio attemptId={item.attemptId} hasAudio />}
    </section>
    {item.originalTranscript && item.originalTranscript !== item.transcript &&
      <details><summary>原始转写</summary><p>{item.originalTranscript}</p></details>}
    {item.evidenceText && <section><h3>追问依据</h3><p>{item.evidenceText}</p></section>}
    {item.expectedPoints.length > 0 && <section><h3>作答提纲</h3><ul>{item.expectedPoints.map(point => <li key={point}>{point}</li>)}</ul></section>}
    {item.missingPoints.length > 0 && <section><h3>待补要点</h3><ul>{item.missingPoints.map(point => <li key={point}>{point}</li>)}</ul></section>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    <footer className="review-item-actions">
      {showSession && item.sessionId &&
        <Link className="text-link" to={`/reviews/${encodeURIComponent(item.sessionId)}?attempt=${encodeURIComponent(item.attemptId)}`}>查看本场</Link>}
      {item.attemptId && item.selfScore !== null && item.selfScore < 2 &&
        <button className="button button-secondary" onClick={() => void toggle()} disabled={saving}>
          <Icon name={item.reviewResolved ? 'undo' : 'check'} size={16} />
          {saving ? '正在保存…' : item.reviewResolved ? '恢复待复习' : '完成复习'}
        </button>}
      {item.topicId && <Link className="button button-primary" to={practiceLink(item.topicId, item.questionId)}>
        <Icon name="refresh" size={16} />{item.customPrompt ? '练习同类题' : '重练此题'}
      </Link>}
    </footer>
  </div>;
}
