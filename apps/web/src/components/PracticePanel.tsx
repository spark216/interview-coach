import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useAnswerGuard } from '../hooks/useAnswerGuard';
import { useDraftRecording } from '../hooks/useDraftRecording';
import { api } from '../lib/api';
import type { Attempt, Question, RecordingResult } from '../types';
import { AudioRecorder } from './AudioRecorder';
import { AsrDraftPanel } from './AsrDraftPanel';
import { Icon } from './Icons';
import { ScoreInput } from './ScoreInput';
import { LocalNote, ScoreBadge } from './UI';

interface AnswerFieldsProps {
  id: string;
  scope: string;
  question: Question;
  draft: ReturnType<typeof useDraftRecording>;
  score: number | null;
  setScore: (value: number) => void;
  onCaptureChange: (active: boolean) => void;
  onRecording?: (value: RecordingResult | null) => void;
  onCaptureEnded?: (at: number) => void;
  saving: boolean;
  saved: boolean;
}

export function AnswerFields({
  id, scope, question, draft, score, setScore, onCaptureChange, onRecording,
  onCaptureEnded, saving, saved,
}: AnswerFieldsProps) {
  const editor = useRef<HTMLTextAreaElement>(null);
  const { recording, transcript, setTranscript } = draft;
  const apply = (text: string) => {
    setTranscript(text);
    editor.current?.focus();
  };

  return <>
    {(!saved || recording) && <AudioRecorder value={recording} onChange={onRecording ?? draft.setCapturedRecording}
      onCaptureChange={onCaptureChange} onCaptureEnded={onCaptureEnded} disabled={saving || saved} />}
    {saved ? <div className="saved-answer">
      <div className="row-between"><strong>我的回答</strong><ScoreBadge score={score} /></div>
      <p>{transcript}</p>
    </div> : <>
      <AsrDraftPanel key={draft.panelKey} recording={recording} transcript={transcript}
        disabled={saving} onApply={apply} scope={scope} questionText={question.prompt}
        restoredDraft={draft.restoredDraft} onRestore={draft.restoreDraft} />
      <div className="transcript-field">
        <label htmlFor={id}>回答内容</label>
        <textarea id={id} ref={editor} rows={3} value={transcript} required disabled={saving}
          onChange={e => setTranscript(e.target.value)}
          placeholder="直接输入回答，或录音后使用转写草稿" />
      </div>
      <ScoreInput value={score} onChange={setScore} disabled={saving} />
    </>}
  </>;
}

interface PracticePanelProps {
  topicId: string;
  question: Question;
  number: number;
  count: number;
  nextLink?: string;
}

export function PracticePanel({ topicId, question, number, count, nextLink }: PracticePanelProps) {
  const draftScope = `practice:${topicId}:${question.id}`;
  const draft = useDraftRecording(draftScope);
  const { recording, transcript, setTranscript, setCapturedRecording, clearStoredDraft } = draft;
  const [capturing, setCapturing] = useState(false);
  const [selfScore, setSelfScore] = useState<number | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [audioWarning, setAudioWarning] = useState('');
  const [showOutline, setShowOutline] = useState(false);

  const unsaved = !attempt && (capturing || Boolean(recording || transcript.trim()) || selfScore !== null);
  useAnswerGuard(unsaved || Boolean(audioWarning && recording), saving);

  const uploadAudio = async (savedAttempt: Attempt, audio: RecordingResult) => {
    setAudioWarning('');
    try {
      const withAudio = await api.uploadAttemptAudio(savedAttempt.id, audio.blob);
      setAttempt({ ...savedAttempt, ...withAudio, id: withAudio.id || savedAttempt.id, hasAudio: true });
    } catch (reason) {
      setAudioWarning(reason instanceof Error ? `文字与自评已保存，录音上传失败：${reason.message}` : '文字与自评已保存，录音上传失败。');
    }
  };

  const save = async () => {
    setError('');
    if (capturing || saving) return;
    if (!question.id) {
      setError('题目缺少编号，暂时无法保存。');
      return;
    }
    if (!transcript.trim()) {
      setError('请填写回答内容。');
      return;
    }
    if (selfScore === null) {
      setError('请选择自评分数。');
      return;
    }
    if (attempt) {
      if (recording && !attempt.hasAudio) {
        setSaving(true);
        await uploadAudio(attempt, recording);
        setSaving(false);
      }
      return;
    }
    setSaving(true);
    try {
      const created = await api.createPracticeAttempt({
        topicId,
        questionId: question.id,
        transcript: transcript.trim(),
        selfScore,
        durationMs: recording?.durationMs ?? 0,
      });
      if (!created.id) throw new Error('未收到保存结果，请检查练习记录。');
      clearStoredDraft();
      setAttempt(created);
      if (recording) await uploadAudio(created, recording);
      setShowOutline(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存失败，请重试。');
    } finally {
      setSaving(false);
    }
  };

  const reset = () => {
    setAttempt(null);
    setTranscript('');
    setSelfScore(null);
    setCapturedRecording(null);
    setError('');
    setAudioWarning('');
    setShowOutline(false);
    window.scrollTo({ top: 0, behavior: 'instant' });
  };

  return <article className="surface answer-card" id="self-test">
    <header className="practice-question">
      <div className="row-between">
        <div className="question-index">第 {number} / {count} 题</div>
        {question.difficulty && <small>{question.difficulty === 'main' ? '首问' : question.difficulty === 'follow_up' ? '追问' : question.difficulty}</small>}
      </div>
      <h2>{question.prompt}</h2>
    </header>
    {(question.outline.length > 0 || question.hint) && <div className="answer-outline">
      <button className="text-button" aria-expanded={showOutline} onClick={() => setShowOutline(!showOutline)}>
        <Icon name="list" size={16} />{showOutline ? '收起提纲' : '查看作答提纲'}<Icon name="down" size={14} />
      </button>
      {showOutline && (question.outline.length ? <ul>{question.outline.map(point => <li key={point}>{point}</li>)}</ul> : <p>{question.hint}</p>)}
    </div>}
    <AnswerFields id={'transcript-' + topicId} scope={draftScope} question={question} draft={draft}
      score={selfScore} setScore={setSelfScore} onCaptureChange={setCapturing} saving={saving} saved={Boolean(attempt)} />
    {error && <p className="inline-error" role="alert">{error}</p>}
    {audioWarning && <p className="inline-warning" role="alert"><Icon name="alert" size={18} />{audioWarning}</p>}
    <div className="answer-footer">
      {attempt && !saving && !audioWarning ? <p className="answer-saved" role="status"><Icon name="check" size={17} />本次回答已保存{nextLink && <Link className="text-link" to="/reviews?tab=practice">查看记录</Link>}</p> : <LocalNote />}
      <div className="practice-actions">
        {!attempt || saving || audioWarning ? <button className="button button-primary" onClick={() => void save()} disabled={saving || capturing}>
          <Icon name={audioWarning ? 'refresh' : 'check'} size={17} />
          {saving ? '正在保存…' : audioWarning ? '重试上传录音' : '保存回答与自评'}
        </button> : <>
          <button className="button button-secondary" onClick={reset}><Icon name="refresh" size={16} />再答一次</button>
          <Link className="button button-primary" to={nextLink ?? '/reviews?tab=practice'}>
            {nextLink ? '下一题' : '查看练习记录'}<Icon name="arrow" size={17} />
          </Link>
        </>}
      </div>
    </div>
    {question.followUps.length > 0 && <details className="extra-questions">
      <summary>相关追问</summary><ol>{question.followUps.map(q => <li key={q}>{q}</li>)}</ol>
    </details>}
  </article>;
}
