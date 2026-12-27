import { useEffect, useLayoutEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { useDraftRecording } from '../hooks/useDraftRecording';
import { api, ApiError } from '../lib/api';
import { formatDuration, modeLabel } from '../lib/format';
import { forgetPendingAudio, readPendingAudio, rememberPendingAudio } from '../lib/pendingAudio';
import { clearVoiceTiming, markVoiceTiming, voiceClock } from '../lib/voiceTiming';
import type { Attempt, InterviewSession, RecordingResult } from '../types';
import { useAnswerGuard } from '../hooks/useAnswerGuard';
import { AnswerFields } from '../components/PracticePanel';
import { Logo } from '../components/PracticeArt';
import { Icon } from '../components/Icons';
import { QuestionAudio } from '../components/QuestionAudio';
import { RemoteAudio } from '../components/RemoteAudio';
import { Badge, EmptyState, ErrorState, LoadingState, LocalNote, ScoreBadge } from '../components/UI';

function isComplete(session: InterviewSession): boolean {
  return ['completed', 'complete', 'finished', 'ended'].includes(session.status);
}

const followUpFallbackLabels: Record<string, string> = {
  timeout: '模型服务超时',
  unavailable: '模型服务暂不可用',
  invalid_evidence: '引用未通过校验',
};

function SavedAnswer({ sessionId, attemptId, hasAudio }: { sessionId: string; attemptId: string; hasAudio: boolean }) {
  const { data, loading, error, reload } = useApi(() => api.report(sessionId), [sessionId]);
  const answer = data?.items.find(item => item.attemptId === attemptId);
  if (loading) return <LoadingState label="正在读取已保存的回答" />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  return <>
    {answer && <div className="saved-answer">
      <div className="row-between"><strong>我的回答</strong><ScoreBadge score={answer.selfScore} /></div>
      <p>{answer.transcript}</p>
    </div>}
    <RemoteAudio attemptId={attemptId} hasAudio={hasAudio || Boolean(answer?.hasAudio)} />
  </>;
}

export function SessionPage() {
  const { sessionId = '' } = useParams();
  const request = useApi(() => api.session(sessionId), [sessionId]);
  const [updated, setSession] = useState<InterviewSession | null>(null);
  const session = updated?.id === sessionId ? updated : request.data;

  if (request.loading || (session && session.id !== sessionId && !request.error)) return <div className="session-loading"><LoadingState label="正在加载面试" /></div>;
  if (request.error || !session) return <div className="session-loading"><ErrorState message={request.error || '会话不存在。'} onRetry={request.reload} /><Link className="back-link" to="/simulation"><Icon name="back" size={17} />返回模拟面试</Link></div>;
  return <SessionRoom key={`${session.id}:${session.currentQuestion?.id ?? session.currentQuestionIndex ?? 'done'}`} session={session} onSessionChange={setSession} />;
}

function SessionRoom({ session, onSessionChange }: { session: InterviewSession; onSessionChange: (session: InterviewSession) => void }) {
  const navigate = useNavigate();
  const draftScope = session.currentQuestion ? `session:${session.id}:${session.currentQuestion.id}` : '';
  const draft = useDraftRecording(draftScope);
  const { recording, transcript, setCapturedRecording, clearStoredDraft } = draft;
  const [capturing, setCapturing] = useState(false);
  const [selfScore, setSelfScore] = useState<number | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [existingAnswer, setExistingAnswer] = useState(false);
  const [saving, setSaving] = useState(false);
  const [advancing, setAdvancing] = useState(false);
  const [error, setError] = useState('');
  const [audioWarning, setAudioWarning] = useState('');
  const [storedAudio, setStoredAudio] = useState<{ attemptId: string; blob: Blob } | null>(null);
  const [checkedAudioFor, setCheckedAudioFor] = useState('');
  const [uploadedAudioFor, setUploadedAudioFor] = useState('');
  const [elapsed, setElapsed] = useState(session.elapsedSeconds ?? 0);

  const savedAttemptId = attempt?.id || session.currentAttemptId;
  const pendingBlob = storedAudio?.attemptId === savedAttemptId ? storedAudio.blob : undefined;
  const recoveringAudio = Boolean(savedAttemptId && checkedAudioFor !== savedAttemptId);
  const canRetryAudio = Boolean(savedAttemptId && (pendingBlob || (audioWarning && recording)));
  const answeredAtCheckpoint = session.currentQuestionIndex !== null && (session.answeredCount ?? 0) > session.currentQuestionIndex;
  const alreadyAnswered = Boolean(attempt || existingAnswer || answeredAtCheckpoint || session.currentAnswerId || session.currentAttemptId);
  const unsaved = !alreadyAnswered && (capturing || Boolean(recording || transcript.trim()) || selfScore !== null);
  useAnswerGuard(unsaved || Boolean(audioWarning && recording && !pendingBlob), saving);

  useLayoutEffect(() => {
    document.title = modeLabel(session.mode) + ' · 聆析';
    window.scrollTo({ top: 0, behavior: 'instant' });
  }, [session.mode, session.currentQuestionIndex]);

  const question = session.currentQuestion;
  const followUp = session.projectFollowUp;
  const offerFollowUp = (session.agentFixture || session.agentModelExperiment)
    && session.mode === 'standard' && question?.id === 'project-main';
  const questionNumber = session.currentQuestionIndex !== null ? session.currentQuestionIndex + 1 : null;
  const isLast = questionNumber !== null && session.questionCount !== null && questionNumber >= session.questionCount;
  const timingMode = session.agentFixture ? 'fixture' : session.agentQuestionAudio ? 'server-experiment' : null;
  const timeIntro = timingMode !== null && offerFollowUp;
  const timePlayback = question?.id === 'project-baseline' && (session.agentQuestionAudio || Boolean(session.agentFixture && followUp));

  useEffect(() => {
    if (timingMode && timePlayback) markVoiceTiming(session.id, timingMode, 'questionShown', voiceClock(), followUp?.mode ?? 'rule');
  }, [session.id, timingMode, timePlayback, followUp?.mode]);

  const updateRecording = (result: RecordingResult | null) => {
    if (result === null && timeIntro) clearVoiceTiming(session.id);
    setCapturedRecording(result);
  };

  const playbackMarks = timingMode ? {
    onRequested: () => markVoiceTiming(session.id, timingMode, 'playRequested'),
    onPlaying: () => markVoiceTiming(session.id, timingMode, 'playing'),
    onStopped: () => markVoiceTiming(session.id, timingMode, 'playbackStopped'),
    onFailed: () => markVoiceTiming(session.id, timingMode, 'playbackFailed'),
  } : {};

  useEffect(() => {
    let active = true;
    void readPendingAudio(savedAttemptId).then(
      blob => {
        if (active && blob) setStoredAudio({ attemptId: savedAttemptId, blob });
      },
      () => undefined,
    ).finally(() => {
      if (active) setCheckedAudioFor(savedAttemptId);
    });
    return () => { active = false; };
  }, [savedAttemptId]);

  useEffect(() => {
    if (isComplete(session)) return;
    const createdAt = session.createdAt ? new Date(session.createdAt).getTime() : Date.now();
    const base = session.elapsedSeconds ?? Math.max(0, Math.floor((Date.now() - createdAt) / 1000));
    const started = Date.now();
    setElapsed(base);
    const timer = setInterval(() => setElapsed(base + Math.floor((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [session.id, session.createdAt, session.elapsedSeconds, session]);

  const uploadAudio = async (attemptId: string, blob: Blob) => {
    let stored = storedAudio?.attemptId === attemptId;
    if (!stored) {
      try {
        await rememberPendingAudio(attemptId, blob);
        setStoredAudio({ attemptId, blob });
        stored = true;
      } catch {
        // Keep uploading when private mode or disk quota blocks local persistence.
      }
    }
    try {
      await api.uploadAttemptAudio(attemptId, blob);
    } catch (reason) {
      const detail = reason instanceof Error ? reason.message : '请检查本地服务。';
      setAudioWarning(`回答已保存，录音上传失败。${detail}`);
      return;
    }
    setUploadedAudioFor(attemptId);
    setAttempt(current => current ? { ...current, hasAudio: true } : current);
    if (stored) {
      try {
        await forgetPendingAudio(attemptId);
      } catch {
        setAudioWarning('录音已上传，待上传副本暂未清理。');
        return;
      }
    }
    setStoredAudio(null);
  };

  const saveAnswer = async () => {
    setError('');
    if (!question || saving || capturing || alreadyAnswered) return;
    if (!transcript.trim()) {
      setError('请填写回答内容。');
      return;
    }
    if (selfScore === null) {
      setError('请选择自评分数。');
      return;
    }
    setSaving(true);
    const confirmedAt = voiceClock();
    try {
      const saved = await api.submitAnswer(session.id, {
        transcript: transcript.trim(),
        selfScore,
        durationMs: recording?.durationMs ?? 0,
        expectedRevision: session.revision,
      });
      if (timingMode && timeIntro) markVoiceTiming(session.id, timingMode, 'answerConfirmed', confirmedAt);
      clearStoredDraft();
      setAttempt(saved.attempt);
      onSessionChange(saved.session);
      if (recording) {
        if (!saved.attempt.id) {
          setAudioWarning('文字与自评已保存。无法关联录音，录音暂留在本页。');
        } else {
          await uploadAudio(saved.attempt.id, recording.blob);
        }
      }
    } catch (reason) {
      if (reason instanceof ApiError && (reason.code === 'answer_already_submitted' || reason.code === 'session_revision_conflict')) {
        try {
          const refreshed = await api.session(session.id);
          onSessionChange(refreshed);
          if (reason.code === 'answer_already_submitted') {
            setExistingAnswer(true);
            setError('');
          } else {
            setError('面试进度已更新，请重新保存本题。');
          }
        } catch (refreshReason) {
          setError(refreshReason instanceof Error ? refreshReason.message : '会话刷新失败，请检查本地服务。');
        }
      } else {
        setError(reason instanceof Error ? reason.message : '回答保存失败。');
      }
    } finally {
      setSaving(false);
    }
  };

  const retryAudio = async () => {
    const blob = pendingBlob ?? recording?.blob;
    if (!savedAttemptId || !blob || saving) return;
    setSaving(true);
    setAudioWarning('');
    try {
      await uploadAudio(savedAttemptId, blob);
    } finally {
      setSaving(false);
    }
  };

  const discardAudio = async () => {
    if (saving || !canRetryAudio) return;
    if (!window.confirm('清除当前浏览器里的待上传录音？已保存的作答和服务端录音会保留。')) return;
    setSaving(true);
    try {
      if (pendingBlob) await forgetPendingAudio(savedAttemptId);
      if (recording) URL.revokeObjectURL(recording.url);
      setStoredAudio(null);
      setCapturedRecording(null);
      setAudioWarning('');
    } catch {
      setAudioWarning('暂时无法清除待上传录音，请重试。');
    } finally {
      setSaving(false);
    }
  };

  const advance = async (useEvidenceFollowUp = false) => {
    if (!alreadyAnswered || saving || recoveringAudio || canRetryAudio || advancing) return;
    setAdvancing(true);
    setError('');
    try {
      const next = await api.advanceSession(session.id, session.revision, useEvidenceFollowUp);
      if (isComplete(next) || !next.currentQuestion) navigate(`/reviews/${session.id}`, { replace: true });
      else onSessionChange(next);
    } catch (reason) {
      if (reason instanceof ApiError && reason.code === 'session_revision_conflict') {
        try {
          const refreshed = await api.session(session.id);
          onSessionChange(refreshed);
          setError('面试进度已更新，请继续。');
        } catch (refreshReason) {
          setError(refreshReason instanceof Error ? refreshReason.message : '会话刷新失败，请检查本地服务。');
        }
      } else {
        setError(reason instanceof Error ? reason.message : '无法进入下一题。');
      }
      setAdvancing(false);
    }
  };

  const finished = isComplete(session) || !question;
  const remainingAudio = canRetryAudio || Boolean(recording && audioWarning && !savedAttemptId);
  const nextDisabled = saving || recoveringAudio || remainingAudio || advancing;
  const total = session.questionCount ?? 0;

  return <div className="interview-shell">
    <header className="interview-topbar">
      <h1><Logo />{modeLabel(session.mode) || '模拟面试'}</h1>
      <span className="interview-clock" title="从本场开始的总用时"><Icon name="clock" size={17} />{formatDuration(elapsed * 1000)}</span>
      <button className="button button-secondary" onClick={() => navigate('/')} disabled={saving || advancing}>退出</button>
    </header>
    <main className="interview-main">
      {finished ? <EmptyState title="本场已结束" action={<Link className="button button-primary" to={`/reviews/${session.id}`}>查看复盘</Link>} /> :
        <>
          <div className="session-progress">
            <div className="row-between">
              <h2>{session.currentStage || '当前题目'}</h2>
              {questionNumber !== null && <span>第 {questionNumber}{total ? ' / ' + total : ''} 题</span>}
            </div>
            {total > 0 && <div className="progress-bars" role="progressbar" aria-label="已保存题数"
              aria-valuemin={0} aria-valuemax={total} aria-valuenow={session.answeredCount ?? 0}>
              {Array.from({ length: total }, (_, i) => <span key={i}
                className={i < (session.answeredCount ?? 0) ? 'done' : questionNumber === i + 1 ? 'current' : ''} />)}
            </div>}
          </div>
          <section className="surface answer-card">
            <header className="practice-question">
              {question.language && <Badge tone="indigo">{question.language}</Badge>}
              <blockquote>{question.prompt}</blockquote>
              {followUp?.mode === 'anchored' && <p className="interview-source">{followUp.source === 'model' ? '模型证据追问' : '模拟证据追问'} · 引用已保存回答「{followUp.quote}」</p>}
              {followUp?.mode === 'clarify' && <p className="interview-source">{followUp.source === 'fixture' ? '模拟澄清' : '证据不足，先澄清'} · 请补充一个具体例子</p>}
              {followUp?.mode === 'fixed' && <p className="interview-source">已回到固定追问 · {followUp.source === 'fixture' && followUp.reason === 'timeout' ? '模拟服务超时' : followUpFallbackLabels[followUp.reason] ?? '证据追问不可用'}</p>}
              {session.agentFixture && followUp && <QuestionAudio src="/api/fixtures/question-audio" fixture {...playbackMarks} />}
              {session.agentQuestionAudio && question.id === 'project-baseline' && <QuestionAudio
                src={`/api/sessions/${encodeURIComponent(session.id)}/question-audio?question_id=${encodeURIComponent(question.id)}`} {...playbackMarks} />}
            </header>
            {question.hint && <details className="answer-outline"><summary>答题提示</summary><p>{question.hint}</p></details>}
            {alreadyAnswered && !attempt ? <SavedAnswer sessionId={session.id} attemptId={savedAttemptId}
              hasAudio={session.currentAttemptHasAudio || uploadedAudioFor === savedAttemptId} /> :
              <AnswerFields id="session-transcript" scope={draftScope} question={question} draft={draft}
                score={selfScore} setScore={setSelfScore} saving={saving} saved={alreadyAnswered}
                onRecording={updateRecording} onCaptureChange={setCapturing}
                onCaptureEnded={at => { if (timingMode && timeIntro) markVoiceTiming(session.id, timingMode, 'answerStopped', at); }} />}
            {error && <p className="inline-error" role="alert">{error}</p>}
            {!saving && (audioWarning || pendingBlob) && <div className="inline-warning" role="alert">
              <Icon name="alert" size={18} /><p>{audioWarning} {pendingBlob ? '本浏览器保留了待上传录音，有效期七天。' : recording ? '录音仅保留在本页。' : ''}</p>
            </div>}
            {alreadyAnswered && offerFollowUp && session.agentModelExperiment &&
              <p className="interview-source">GPU 追问会把部分回答发给已授权的模型。请仅使用合成回答。</p>}
            <div className="answer-footer">
              {!alreadyAnswered ? <LocalNote /> : saving || recoveringAudio ?
                <small role="status">{saving ? '正在保存…' : '正在检查录音…'}</small> :
                !audioWarning && !pendingBlob && <p className="answer-saved" role="status"><Icon name="check" size={17} />本题已保存。</p>}
              <div className="answer-actions">
                {!alreadyAnswered && <button className="button button-answer" onClick={() => void saveAnswer()} disabled={saving || capturing}>
                  <Icon name="check" size={17} />{saving ? '正在保存…' : '回答完毕，保存记录'}
                </button>}
                {canRetryAudio && !saving && <>
                  <button className="button button-primary" onClick={() => void retryAudio()}><Icon name="refresh" size={17} />补传录音</button>
                  <button className="button button-secondary" onClick={() => void discardAudio()}>放弃待上传录音</button>
                </>}
                {alreadyAnswered && offerFollowUp && <button className="button button-secondary" onClick={() => void advance(true)} disabled={nextDisabled}>
                  {session.agentModelExperiment ? '使用 GPU 证据追问' : '使用模拟证据追问'}
                </button>}
                {alreadyAnswered && <button className="button button-answer" onClick={() => void advance()} disabled={nextDisabled}>
                  {advancing ? '加载中…' : isLast ? '完成并查看复盘' : '进入下一题'}<Icon name="arrow" size={17} />
                </button>}
              </div>
            </div>
          </section>
        </>}
    </main>
  </div>;
}
