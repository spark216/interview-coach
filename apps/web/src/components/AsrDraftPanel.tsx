import { useEffect, useRef, useState } from 'react';
import { api, draftGap, mergeDraftSegment } from '../lib/api';
import { formatDuration } from '../lib/format';
import { readAsrDraft, rememberAsrDraft, type SavedAsrDraft } from '../lib/pendingAudio';
import type { AsrDraftResult, AsrDraftSegment, RecordingResult } from '../types';
import { Icon } from './Icons';
import { Badge } from './UI';

type DraftPhase = 'idle' | 'loading' | 'ready' | 'silence' | 'error';
const MAX_DRAFT_DURATION_MS = 120_000;
const SEGMENT_THRESHOLD_MS = 30_000;
const segmentLabels: Record<AsrDraftSegment['status'], string> = {
  ok: '已转写',
  silence: '静音',
  failed: '识别失败',
  not_attempted: '未尝试',
};

function formatOffset(milliseconds: number) {
  const wholeSeconds = milliseconds - milliseconds % 1000;
  return `${formatDuration(wholeSeconds)}.${String(milliseconds % 1000).padStart(3, '0')}`;
}

interface AsrDraftPanelProps {
  recording: RecordingResult | null;
  transcript: string;
  disabled?: boolean;
  tone?: 'light' | 'dark';
  onApply: (text: string) => void;
  scope: string;
  restoredDraft: AsrDraftResult | null;
  onRestore: (snapshot: SavedAsrDraft) => void;
}

export function AsrDraftPanel({
  recording, transcript, disabled = false, tone = 'light', onApply, scope, restoredDraft, onRestore,
}: AsrDraftPanelProps) {
  const [phase, setPhase] = useState<DraftPhase>(restoredDraft ? (restoredDraft.status === 'silence' ? 'silence' : 'ready') : 'idle');
  const [draft, setDraft] = useState<AsrDraftResult | null>(restoredDraft);
  const [recoverable, setRecoverable] = useState<SavedAsrDraft | null>(null);
  const [persistence, setPersistence] = useState<'idle' | 'saving' | 'saved' | 'failed'>('idle');
  const [error, setError] = useState('');
  const [applied, setApplied] = useState(false);
  const [retryingId, setRetryingId] = useState('');
  const [retryError, setRetryError] = useState<{ id: string; message: string } | null>(null);
  const generationRef = useRef(0);
  const inFlightRef = useRef(false);
  const controllerRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const recordingRef = useRef(recording);
  recordingRef.current = recording;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      generationRef.current += 1;
      controllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (recording || !scope) return;
    let active = true;
    void readAsrDraft(scope).then(snapshot => {
      if (active) setRecoverable(snapshot);
    }, () => undefined);
    return () => { active = false; };
  }, [recording, scope]);

  useEffect(() => {
    if (!recording || !draft?.segments.length || !scope) return;
    let active = true;
    setPersistence('saving');
    const { blob, durationMs, mimeType } = recording;
    void rememberAsrDraft(scope, { recording: { blob, durationMs, mimeType }, draft, transcript }).then(
      () => { if (active) setPersistence('saved'); },
      () => { if (active) setPersistence('failed'); },
    );
    return () => { active = false; };
  }, [draft, recording, scope, transcript]);

  const generate = async () => {
    if (!recording || disabled || inFlightRef.current) return;
    if (recording.durationMs > MAX_DRAFT_DURATION_MS) {
      setPhase('error');
      setError('单次转写最多支持 120 秒。可缩短后重录，或保留录音并手动填写。');
      return;
    }
    const controller = new AbortController();
    const generation = ++generationRef.current;
    const requestedBlob = recording.blob;
    controllerRef.current = controller;
    inFlightRef.current = true;
    setPhase('loading');
    setDraft(null);
    setError('');
    setApplied(false);
    setRetryError(null);

    const isCurrent = () => mountedRef.current
      && generationRef.current === generation
      && recordingRef.current?.blob === requestedBlob;

    try {
      const result = await api.asrDraft(requestedBlob, controller.signal, recording.durationMs > SEGMENT_THRESHOLD_MS);
      if (!isCurrent()) return;
      if (result.status === 'silence') {
        setDraft(result);
        setPhase('silence');
      } else if (result.status === 'failed') {
        setDraft(result);
        setError('这次分段转写未生成可用文本。请检查下方状态，可继续回听并手动填写。');
        setPhase('error');
      } else if (!result.text.trim() && result.status === 'ok') {
        setPhase('error');
        setError('识别服务返回了空白草稿。请回听录音，重试或手动填写。');
      } else {
        setDraft(result);
        setPhase('ready');
      }
    } catch (reason) {
      if (!isCurrent() || (reason instanceof Error && reason.name === 'AbortError')) return;
      setPhase('error');
      setError(reason instanceof Error ? reason.message : '转写失败，请重试或手动填写。');
    } finally {
      if (isCurrent()) {
        inFlightRef.current = false;
        controllerRef.current = null;
      }
    }
  };

  const retry = async (part: AsrDraftSegment) => {
    if (!recording || !draft || disabled || inFlightRef.current) return;
    const controller = new AbortController();
    const generation = ++generationRef.current;
    const blob = recording.blob;
    const isCurrent = () => mountedRef.current && generationRef.current === generation
      && recordingRef.current?.blob === blob;
    controllerRef.current = controller;
    inFlightRef.current = true;
    setRetryingId(part.id);
    setRetryError(null);
    try {
      const recovered = await api.retryAsrSegment(blob, part.id, controller.signal);
      if (!isCurrent()) return;
      const result = mergeDraftSegment(draft, recovered);
      setDraft(result);
      setError('');
      setApplied(false);
      setPhase(result.status === 'silence' ? 'silence' : 'ready');
    } catch (reason) {
      if (!isCurrent() || (reason instanceof Error && reason.name === 'AbortError')) return;
      setRetryError({ id: part.id, message: reason instanceof Error ? reason.message : '补转失败，请稍后重试。' });
    } finally {
      if (isCurrent()) {
        inFlightRef.current = false;
        controllerRef.current = null;
        setRetryingId('');
      }
    }
  };

  const canApply = draft && Boolean(draft.text.trim())
    && (draft.status === 'ok' || (draft.status === 'partial' && draft.segments.some(part => part.status === 'ok')));

  const apply = () => {
    if (!draft || !canApply || disabled) return;
    if (transcript.trim() && !window.confirm('使用草稿将替换当前手动转写。确定继续吗？')) return;
    onApply(draft.text);
    setApplied(true);
  };

  const tooLong = (recording?.durationMs ?? 0) > MAX_DRAFT_DURATION_MS;

  return (
    <section className={`asr-draft-panel asr-draft-${tone}`} aria-live="polite">
      <div className="asr-draft-heading">
        <div><Icon name="wave" size={19} /><strong>语音转写草稿</strong><span>最长 120 秒</span></div>
        <button type="button" className="button button-secondary" onClick={() => void generate()} disabled={!recording || disabled || tooLong || phase === 'loading' || Boolean(retryingId)}>
          <Icon name={phase === 'error' ? 'refresh' : 'wave'} size={17} />{phase === 'loading' ? '正在生成…' : phase === 'error' ? '重试生成' : '生成转写'}
        </button>
      </div>
      {phase === 'idle' && !recoverable && <p className="asr-draft-hint">{recording ? '主动生成可编辑初稿，不会自动覆盖手动文字。' : '停止录音后即可生成转写；也可以直接手动填写。'}</p>}
      {recoverable && !recording && (
        <button type="button" className="button button-secondary asr-draft-recover" disabled={disabled}
          onClick={() => onRestore(recoverable)}>恢复上次长答草稿</button>
      )}
      {tooLong && <p className="asr-draft-warning">录音超过 120 秒。可缩短后重录，或保留录音并手动填写。</p>}
      {phase === 'loading' && <p className="asr-draft-hint"><span className="loading-dot" />正在上传并生成草稿。期间可以重录，旧结果会被丢弃。</p>}
      {phase === 'silence' && <div className="asr-draft-warning"><Icon name="alert" size={17} />未检测到有效录音。请检查麦克风、重录或手动填写；数字静音检测不代表所有环境噪声。</div>}
      {phase === 'error' && <div className={`inline-error ${tone === 'light' ? 'light' : ''}`} role="alert"><Icon name="alert" size={17} /><p>{error}</p></div>}
      {draft && (phase === 'ready' || draft.segments.length > 0) && (
        <div className="asr-draft-preview">
          {draft.segments.length > 0 && persistence === 'saved' && <p className="asr-draft-storage">已在本浏览器暂存七天，刷新后可恢复。</p>}
          {draft.segments.length > 0 && persistence === 'failed' && <p className="asr-draft-warning">浏览器未能暂存。可以留在当前页面继续修订并保存。</p>}
          {draft.segments.length > 0 && (
            <ol className="asr-draft-segments" aria-label="分段转写结果">
              {draft.segments.map(part => (
                <li key={part.id}>
                  <span className="asr-segment-time">{formatOffset(part.startMs)} 至 {formatOffset(part.endMs)}</span>
                  <strong>{segmentLabels[part.status]}</strong>
                  {part.errorMessage && <span>{part.errorMessage}</span>}
                  {(part.status === 'failed' || part.status === 'not_attempted') && (
                    <button type="button" className="text-button" disabled={disabled || Boolean(retryingId)}
                      onClick={() => void retry(part)}>
                      {retryingId === part.id ? '正在补转…' : '补转此段'}
                    </button>
                  )}
                  {(part.status === 'ok' || part.status === 'silence') && transcript.includes(draftGap(part)) && (
                    <button type="button" className="text-button" disabled={disabled}
                      onClick={() => onApply(transcript.replace(draftGap(part), part.text))}>
                      {part.status === 'ok' ? '填入此段' : '移除静音标记'}
                    </button>
                  )}
                  {retryError?.id === part.id && <span role="alert">{retryError.message}</span>}
                </li>
              ))}
            </ol>
          )}
          {draft.status === 'partial' && <p className="asr-draft-warning">部分录音未识别。请按时间范围回听并补写缺口。</p>}
          {canApply && (
            <>
              <div className="asr-draft-meta">
                <Badge tone={draft.status === 'partial' ? 'amber' : 'teal'}>
                  {draft.status === 'partial' ? '部分草稿 · 有缺口' : 'ASR 草稿 · 未保存'}
                </Badge>
                {draft.languageGuess && <Badge>{draft.languageGuess}</Badge>}
                {draft.needsReview && <Badge tone="amber">需回听复核</Badge>}
              </div>
              <blockquote>{draft.text}</blockquote>
              <div className="asr-draft-actions">
                <button type="button" className="button button-primary" onClick={apply} disabled={disabled}><Icon name="check" size={17} />{applied ? '已应用草稿' : '使用草稿并修订'}</button>
                <span>{applied ? '草稿已进入手动文本区，请回听修改后再保存。' : '应用后可继续编辑。'}</span>
              </div>
            </>
          )}
        </div>
      )}
    </section>
  );
}
