import { useEffect, useId, useState } from 'react';
import { api } from '../lib/api';
import type { AsrContextPreview } from '../types';

// Memory only: retain a project description across questions in this tab, and
// clear it on reload. It is never written to localStorage or a saved answer.
let rememberedResume = '';
let rememberedEnabled = false;
let rememberedConfirmed: string[] = [];
let rememberedQuestion = '';
let rememberedOpen = false;

export interface ContextSelection {
  enabled: boolean;
  ready: boolean;
  contextId?: string;
  profileHash?: string;
  languagePolicy?: string;
  effectiveHash?: string;
}

export function ResumeContextPanel({ questionText, disabled, onChange }: {
  questionText: string;
  disabled: boolean;
  onChange: (selection: ContextSelection) => void;
}) {
  const id = useId();
  const [resume, setResume] = useState(rememberedResume);
  const [enabled, setEnabled] = useState(rememberedEnabled);
  const [confirmed, setConfirmed] = useState<string[]>(rememberedQuestion === questionText ? rememberedConfirmed : []);
  const [preview, setPreview] = useState<AsrContextPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(rememberedOpen);

  useEffect(() => {
    rememberedResume = resume;
    rememberedEnabled = enabled;
    rememberedConfirmed = confirmed;
    rememberedQuestion = questionText;
    setError('');
    onChange({ enabled, ready: !enabled });
    if (!enabled) {
      setBusy(false);
      return;
    }
    let current = true;
    setBusy(true);
    const timer = window.setTimeout(() => {
      void api.asrContext(resume, questionText, confirmed).then(result => {
        if (!current) return;
        setPreview(result);
        onChange({ enabled: true, ready: true, contextId: result.contextId, profileHash: result.profileHash,
          languagePolicy: result.languagePolicy, effectiveHash: result.effectiveHash });
      }, reason => {
        if (current) setError(reason instanceof Error ? reason.message : '术语预览失败，请稍后重试。');
      }).finally(() => { if (current) setBusy(false); });
    }, 350);
    return () => { current = false; window.clearTimeout(timer); };
  }, [resume, questionText, enabled, confirmed, onChange]);

  const suggestions = [...new Set([...(preview?.suggestions.map(item => item.term) ?? []), ...confirmed])];

  return <details className="resume-context-panel" open={open} onToggle={event => {
    rememberedOpen = event.currentTarget.open;
    setOpen(event.currentTarget.open);
  }}>
    <summary>简历术语增强 <span>{enabled ? (busy ? '正在分析…' : '已启用') : '可选'}</span></summary>
    {open && <>
    <p>根据项目经历和当前题目准备中英文术语，帮助识别混合表达。请填写技术经历，省略姓名、电话和邮箱。</p>
    <label htmlFor={`${id}-resume`}>项目描述或简历技术部分</label>
    <textarea id={`${id}-resume`} rows={3} maxLength={24000} value={resume} disabled={disabled}
      placeholder="例如：使用 LoRA 微调语音识别模型，以 FastAPI 提供服务，用 Redis 缓存结果。"
      onChange={event => { setResume(event.target.value); setConfirmed([]); setPreview(null); }} />
    <label className="resume-context-toggle">
      <input type="checkbox" checked={enabled} disabled={disabled} onChange={event => setEnabled(event.target.checked)} />
      提取并使用简历术语
    </label>
    {enabled && busy && <p role="status">正在准备术语预览…</p>}
    {error && <p className="asr-draft-warning" role="alert">{error} 可关闭增强继续普通转写。</p>}
    {enabled && preview && !busy && <>
      <div className="resume-context-terms" aria-label="本次识别术语">
        {preview.hotwords.length ? preview.hotwords.map(word => <span key={word}>{word}</span>) : <p>当前描述没有匹配到术语。可以补充项目名称或技术栈。</p>}
      </div>
      {suggestions.length > 0 && <fieldset disabled={disabled}>
        <legend>相关术语建议：仅勾选本项目可能涉及的词</legend>
        {suggestions.map(term => <label key={term}>
          <input type="checkbox" checked={confirmed.includes(term)} onChange={event => setConfirmed(previous =>
            event.target.checked ? [...previous, term] : previous.filter(item => item !== term))} />{term}
        </label>)}
      </fieldset>}
      <p className="resume-context-note">{preview.agentStatus === 'catalog_only' ? '当前使用本地术语库。' : preview.agentStatus.includes('fallback') ? '术语模型未能提供建议，已使用本地术语库。' : '已检查术语模型候选的原文依据。'} 原简历不落盘、不随录音传给识别服务；显式配置的术语模型会收到移除邮箱、网址和电话后的技术描述。页面内描述在刷新后清除，请回听确认草稿。</p>
    </>}
    </>}
  </details>;
}
