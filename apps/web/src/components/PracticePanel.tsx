import { useState } from 'react';
import { useDraftRecording } from '../hooks/useDraftRecording';
import { api } from '../lib/api';
import type { Attempt, Question, RecordingResult } from '../types';
import { AudioRecorder } from './AudioRecorder';
import { AsrDraftPanel } from './AsrDraftPanel';
import { Icon } from './Icons';
import { ScoreInput } from './ScoreInput';
import { LocalNote } from './UI';

interface PracticePanelProps {
  topicId: string;
  question: Question | null;
  onSaved?: (attempt: Attempt) => void;
}

export function PracticePanel({ topicId, question, onSaved }: PracticePanelProps) {
  const draftScope = question?.id ? `practice:${topicId}:${question.id}` : '';
  const {
    recording, transcript, setTranscript, setCapturedRecording, clearStoredDraft,
    restoreDraft, restoredDraft, panelKey,
  } = useDraftRecording(draftScope);
  const [selfScore, setSelfScore] = useState<number | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [audioWarning, setAudioWarning] = useState('');
  const [showOutline, setShowOutline] = useState(false);

  const uploadAudio = async (savedAttempt: Attempt, audio: RecordingResult) => {
    setAudioWarning('');
    try {
      const withAudio = await api.uploadAttemptAudio(savedAttempt.id, audio.blob);
      setAttempt({ ...savedAttempt, ...withAudio, id: withAudio.id || savedAttempt.id, hasAudio: true });
      return true;
    } catch (reason) {
      setAudioWarning(reason instanceof Error ? `文字与自评已保存，录音上传失败：${reason.message}` : '文字与自评已保存，录音上传失败。');
      return false;
    }
  };

  const save = async () => {
    setError('');
    if (!question?.id) {
      setError('当前主题没有已发布的问题 ID，无法保存自测。');
      return;
    }
    if (!transcript.trim()) {
      setError('请先手动记录回答内容或要点，再保存这次自测。');
      return;
    }
    if (selfScore === null) {
      setError('请选择 0、1 或 2 分作为你的自评。');
      return;
    }
    if (attempt) {
      if (recording && !attempt.hasAudio) {
        setSaving(true);
        const uploaded = await uploadAudio(attempt, recording);
        setSaving(false);
        if (uploaded) onSaved?.({ ...attempt, hasAudio: true });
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
      if (!created.id) throw new Error('API 未返回作答 ID，无法关联录音。');
      clearStoredDraft();
      setAttempt(created);
      const uploaded = recording ? await uploadAudio(created, recording) : true;
      setShowOutline(true);
      if (uploaded) onSaved?.({ ...created, hasAudio: Boolean(recording) });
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
  };

  return (
    <div className="practice-panel">
      <div className="practice-question">
        <span className="evidence-pin"><Icon name="mic" size={16} />口头自测</span>
        <h3>{question?.prompt || '围绕本主题做一次口头回答'}</h3>
        <p>先组织自己的回答。系统不会监听内容后自动打分，保存的是你的录音、人工转写和自评。</p>
      </div>
      <AudioRecorder value={recording} onChange={setCapturedRecording} disabled={saving || Boolean(attempt)} />
      {!attempt && <AsrDraftPanel key={panelKey} recording={recording} transcript={transcript}
        disabled={saving} onApply={setTranscript} tone="light" scope={draftScope}
        questionText={question?.prompt}
        restoredDraft={restoredDraft} onRestore={restoreDraft} />}
      <div className="transcript-field">
        <label htmlFor={`transcript-${topicId}`}>手动转写与回答要点 <span>必填</span></label>
        <textarea
          id={`transcript-${topicId}`}
          value={transcript}
          onChange={(event) => setTranscript(event.target.value)}
          placeholder="回听后，在这里记录你的实际回答。不要填写希望说出的答案。"
          rows={6}
          disabled={saving || Boolean(attempt)}
        />
        <small>可主动生成 ASR 草稿；此处保留可编辑文本，保存以修订后内容为准。</small>
      </div>
      <ScoreInput value={selfScore} onChange={setSelfScore} disabled={saving || Boolean(attempt)} />
      {error && <p className="inline-error light" role="alert">{error}</p>}
      {audioWarning && (
        <div className="inline-warning" role="alert">
          <Icon name="alert" size={18} /><p>{audioWarning} 录音仍保留在上方播放器中。</p>
        </div>
      )}
      {attempt && !audioWarning && <p className="save-confirmation" role="status"><Icon name="check" size={18} />本次回答已保存，作答提纲现在可以展开。</p>}
      <div className="practice-actions">
        <button className="button button-primary" onClick={() => void save()} disabled={saving || !question || Boolean(attempt?.hasAudio) || Boolean(attempt && !recording)}>
          <Icon name={attempt && recording && !attempt.hasAudio ? 'refresh' : 'check'} size={18} />
          {saving ? '正在保存…' : attempt && recording && !attempt.hasAudio ? '重试上传录音' : attempt ? '已保存' : '保存回答与自评'}
        </button>
        {attempt && <button className="button button-secondary" onClick={reset}>保留原回答，再答一次</button>}
      </div>
      {question && question.outline.length > 0 && (
        <div className="answer-outline">
          <button className="text-button" aria-expanded={showOutline} onClick={() => setShowOutline((shown) => !shown)}>
            <Icon name="chevron" size={17} />{showOutline ? '收起来自考纲的作答提纲' : '查看作答提纲'}
          </button>
          {showOutline && <ul>{question.outline.map((point) => <li key={point}>{point}</li>)}</ul>}
        </div>
      )}
      <LocalNote />
    </div>
  );
}
