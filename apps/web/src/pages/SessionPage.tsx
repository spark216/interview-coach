import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { useDraftRecording } from '../hooks/useDraftRecording';
import { api, ApiError } from '../lib/api';
import { formatDuration, modeLabel } from '../lib/format';
import { forgetPendingAudio, readPendingAudio, rememberPendingAudio } from '../lib/pendingAudio';
import { clearVoiceTiming, markVoiceTiming, voiceClock } from '../lib/voiceTiming';
import type { Attempt, InterviewSession, RecordingResult } from '../types';
import { AudioRecorder } from '../components/AudioRecorder';
import { AsrDraftPanel } from '../components/AsrDraftPanel';
import { Icon } from '../components/Icons';
import { QuestionAudio } from '../components/QuestionAudio';
import { RemoteAudio } from '../components/RemoteAudio';
import { ScoreInput } from '../components/ScoreInput';
import { Badge, EmptyState, ErrorState, LoadingState } from '../components/UI';

function isComplete(session: InterviewSession): boolean {
  return ['completed', 'complete', 'finished', 'ended'].includes(session.status);
}

const followUpFallbackLabels: Record<string, string> = {
  timeout: '模型服务超时',
  unavailable: '模型服务暂不可用',
  invalid_evidence: '引用未通过校验',
};

export function SessionPage() {
  const { sessionId = '' } = useParams();
  const request = useApi(() => api.session(sessionId), [sessionId]);
  const [session, setSession] = useState<InterviewSession | null>(null);

  useEffect(() => {
    if (request.data) setSession(request.data);
  }, [request.data]);

  if (request.loading && !session) return <div className="session-loading"><LoadingState label="正在恢复本地会话" /></div>;
  if ((request.error || !session) && !session) return <div className="session-loading"><ErrorState message={request.error || '会话不存在。'} onRetry={request.reload} /><Link className="back-link" to="/simulation"><Icon name="back" size={17} />返回模拟配置</Link></div>;
  if (!session) return null;
  return <SessionRoom key={`${session.id}:${session.currentQuestion?.id ?? session.currentQuestionIndex ?? 'done'}`} session={session} onSessionChange={setSession} />;
}

function SessionRoom({ session, onSessionChange }: { session: InterviewSession; onSessionChange: (session: InterviewSession) => void }) {
  const navigate = useNavigate();
  const draftScope = session.currentQuestion ? `session:${session.id}:${session.currentQuestion.id}` : '';
  const {
    recording, transcript, setTranscript, setCapturedRecording, clearStoredDraft,
    restoreDraft, restoredDraft, panelKey,
  } = useDraftRecording(draftScope);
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
    if (!question || saving || alreadyAnswered) return;
    if (!transcript.trim()) {
      setError('请回听并填写实际回答的人工转写或要点。');
      return;
    }
    if (selfScore === null) {
      setError('请根据 rubric 选择你的 0 / 1 / 2 自评。');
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
          setAudioWarning('回答文字与自评已提交，但 API 未返回作答 ID，录音仍保留在本页。');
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
            setError('会话已刷新到最新状态，请再次保存；当前文字和录音仍保留。');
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
    if (saving || recoveringAudio || canRetryAudio || advancing) return;
    setAdvancing(true);
    setError('');
    try {
      const next = await api.advanceSession(session.id, session.revision, useEvidenceFollowUp);
      if (isComplete(next) || !next.currentQuestion) navigate(`/reviews/${session.id}`);
      else onSessionChange(next);
    } catch (reason) {
      if (reason instanceof ApiError && reason.code === 'session_revision_conflict') {
        try {
          const refreshed = await api.session(session.id);
          onSessionChange(refreshed);
          setError('会话已刷新到最新状态，请再次点击继续。');
        } catch (refreshReason) {
          setError(refreshReason instanceof Error ? refreshReason.message : '会话刷新失败，请检查本地服务。');
        }
      } else {
        setError(reason instanceof Error ? reason.message : '无法进入下一题。');
      }
      setAdvancing(false);
    }
  };

  const exit = () => {
    if (saving) return;
    if (!alreadyAnswered && (recording || transcript.trim()) && !window.confirm('当前回答尚未保存。退出后，本页未上传的录音和文字会丢失。确定退出吗？')) return;
    if (alreadyAnswered && audioWarning && recording && !pendingBlob
      && !window.confirm('录音仅保留在本页。退出会丢弃这段未上传录音。确定退出吗？')) return;
    navigate('/');
  };

  if (isComplete(session)) {
    return <div className="session-complete"><Icon name="check" size={34} /><h1>本场规则模拟已完成</h1><p>回答、录音和用户自评已保存在本地。接下来逐题回听，而不是只看一个总分。</p><Link className="button button-primary" to={`/reviews/${session.id}`}>查看证据化复盘<Icon name="arrow" size={18} /></Link></div>;
  }

  return (
    <div className="interview-shell">
      <header className="interview-topbar">
        <div className="interview-title"><span className="brand-seal small" aria-hidden="true"><span>聆</span><span>析</span></span><div><strong>{modeLabel(session.mode) || '规则模拟'}</strong><span>{session.currentStage || '当前环节由规则脚本控制'}</span></div></div>
        <div className="interview-clock"><span>从创建本场起计时</span><strong>{formatDuration(elapsed * 1000)}</strong></div>
        <div className="interview-privacy"><Icon name="lock" size={16} /><span>{session.agentModelExperiment ? '授权 GPU 实验 · 摄像头关闭' : '本地处理 · 摄像头关闭'}</span><button className="button button-ghost-dark" onClick={exit} disabled={saving}>退出</button></div>
      </header>
      <div className="interview-layout">
        <aside className="interview-progress">
          <h2>流程进度</h2>
          {session.stages.length ? <ol>{session.stages.map((stage, index) => <li className={`${stage.status} ${stage.title === session.currentStage ? 'current' : ''}`} key={stage.id || index}><span>{stage.status === 'completed' ? <Icon name="check" size={15} /> : index + 1}</span><div><strong>{stage.title}</strong><small>{stage.status === 'completed' ? '已完成' : stage.title === session.currentStage ? '当前环节' : '按脚本推进'}</small></div></li>)}</ol> : <div className="single-stage"><span>当前环节</span><strong>{session.currentStage || modeLabel(session.mode)}</strong><p>已完成 {session.answeredCount ?? 0} / {session.questionCount ?? '—'} 题。后续题目由后端脚本维护，不提前推断。</p></div>}
          <div className="script-seal"><Icon name="file" size={17} /><p><strong>{session.agentModelExperiment ? 'GPU 证据追问实验' : session.agentFixture ? 'Agent 联调模式' : '确定性规则脚本'}</strong>{session.agentFixture && <span>模拟追问与试听</span>}</p></div>
        </aside>

        <main className="interview-main">
          {question ? <>
            <section className="interviewer-question">
              <div className="question-state"><span className="state-light" />{alreadyAnswered ? '本题回答已保存' : '等待回答'}</div>
              <div className="question-index">{questionNumber !== null ? `第 ${questionNumber}${session.questionCount !== null ? ` / ${session.questionCount}` : ''} 题` : '当前问题'}{question.language && <Badge>{question.language}</Badge>}</div>
              <blockquote>{question.prompt}</blockquote>
              {followUp?.mode === 'anchored' && <p className="interview-source">{followUp.source === 'model' ? '模型证据追问' : '模拟证据追问'} · 引用已保存回答「{followUp.quote}」</p>}
              {followUp?.mode === 'clarify' && <p className="interview-source">{followUp.source === 'fixture' ? '模拟澄清' : '证据不足，先澄清'} · 请补充一个具体例子</p>}
              {followUp?.mode === 'fixed' && <p className="interview-source">已回到固定追问 · {followUp.source === 'fixture' && followUp.reason === 'timeout' ? '模拟服务超时' : followUpFallbackLabels[followUp.reason] ?? '证据追问不可用'}</p>}
              {session.agentFixture && followUp && <QuestionAudio src="/api/fixtures/question-audio" fixture {...playbackMarks} />}
              {session.agentQuestionAudio && question.id === 'project-baseline' && <QuestionAudio
                src={`/api/sessions/${encodeURIComponent(session.id)}/question-audio?question_id=${encodeURIComponent(question.id)}`} {...playbackMarks} />}
              {question.source && <p className="interview-source">题目来源：{question.source}</p>}
            </section>
            {alreadyAnswered && !attempt ? (
              <section className="existing-answer">
                <Icon name="check" size={24} /><h2>当前题已有保存记录</h2>
                {savedAttemptId && <RemoteAudio attemptId={savedAttemptId}
                  hasAudio={session.currentAttemptHasAudio || uploadedAudioFor === savedAttemptId} />}
                {recording && <AudioRecorder value={recording} onChange={setCapturedRecording} disabled />}
              </section>
            ) : <>
              <AudioRecorder value={recording} onChange={updateRecording} disabled={saving || alreadyAnswered}
                onCaptureEnded={at => { if (timingMode && timeIntro) markVoiceTiming(session.id, timingMode, 'answerStopped', at); }} />
              {!alreadyAnswered && <AsrDraftPanel key={panelKey} recording={recording} transcript={transcript}
                disabled={saving} onApply={setTranscript} tone="dark" scope={draftScope}
                questionText={question.prompt}
                restoredDraft={restoredDraft} onRestore={restoreDraft} />}
              <section className="interview-transcript">
                <label htmlFor="session-transcript">你的手动转写 <span>可生成草稿后修订</span></label>
                <textarea id="session-transcript" rows={5} value={transcript} disabled={saving || alreadyAnswered} onChange={(event) => setTranscript(event.target.value)} placeholder="回听后记录实际说出的内容，或使用上方 ASR 草稿再修订。保存以最终文字为准。" />
              </section>
              <ScoreInput value={selfScore} onChange={setSelfScore} disabled={saving || alreadyAnswered} />
            </>}
            {error && <p className="inline-error" role="alert">{error}</p>}
            {!saving && (audioWarning || pendingBlob) && (
              <div className="inline-warning" role="alert">
                <Icon name="alert" size={18} />
                <p>{audioWarning} {pendingBlob ? '本浏览器保留了待上传录音，保留期为七天。' : recording ? '录音仍保留在本页。' : ''}</p>
              </div>
            )}
            {alreadyAnswered && !saving && !recoveringAudio && !audioWarning && !pendingBlob
              && <p className="save-confirmation dark" role="status"><Icon name="check" size={18} />本题已保存。进入下一题不会覆盖这条记录。</p>}
            <div className="answer-actions">
              {!alreadyAnswered && <button className="button button-answer" onClick={() => void saveAnswer()} disabled={saving}><Icon name="check" size={18} />{saving ? '正在保存回答…' : '回答完毕，保存记录'}</button>}
              {canRetryAudio && <>
                <button className="button button-answer" onClick={() => void retryAudio()} disabled={saving}><Icon name="refresh" size={18} />补传录音</button>
                <button className="button button-ghost-dark" onClick={() => void discardAudio()} disabled={saving}>放弃待上传录音</button>
              </>}
              {alreadyAnswered && <button className="button button-answer" onClick={() => void advance()} disabled={saving || recoveringAudio || canRetryAudio || advancing}>{advancing ? '正在读取下一题…' : isLast ? '完成并查看复盘' : '进入下一题'}<Icon name="arrow" size={18} /></button>}
              {alreadyAnswered && offerFollowUp && <button className="button button-ghost-dark" onClick={() => void advance(true)} disabled={saving || recoveringAudio || canRetryAudio || advancing}>{session.agentModelExperiment ? '使用 GPU 证据追问' : '使用模拟证据追问'}</button>}
            </div>
            {alreadyAnswered && offerFollowUp && session.agentModelExperiment && <p className="interview-source">仅输入合成回答。选用 GPU 追问时，会将一段已保存的文字发送给授权模型。</p>}
          </> : <EmptyState title="规则脚本已没有后续问题" description="可以进入复盘，查看本场已经保存的回答。" action={<Link className="button button-primary" to={`/reviews/${session.id}`}>查看复盘</Link>} />}
        </main>

        <aside className="interview-context">
          <section><Badge tone="indigo">{modeLabel(session.mode)}</Badge><h2>规则脚本提示</h2>{question?.hint ? <p>{question?.hint}</p> : <ol className="generic-hints"><li>先用一句话给出结论。</li><li>再解释机制、原因或个人行动。</li><li>最后补一个例子、对照或适用边界。</li></ol>}<p>提示只帮助组织结构，不是完整答案，也不是自动内容评价。</p></section>
          <section className="rubric-mini"><h2>自评刻度</h2><dl><div><dt>0</dt><dd>未答出或核心不正确</dd></div><div><dt>1</dt><dd>方向正确，但覆盖不完整</dd></div><div><dt>2</dt><dd>准确、清楚、关键点完整</dd></div></dl><small>rubric：retest_v1 · 用户自评</small></section>
        </aside>
      </div>
      <footer className="interview-footer"><button className="text-button" onClick={exit} disabled={saving}><Icon name="back" size={16} />退出会话</button><p><span className="evidence-dot" />分段录音 · 手动端点 · 非全双工语音对话</p><span>{questionNumber !== null && session.questionCount !== null ? `${questionNumber} / ${session.questionCount}` : modeLabel(session.mode)}</span></footer>
    </div>
  );
}
