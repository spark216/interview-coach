import type { ModelStatus } from '../types';
import { recognizerLabel } from '../lib/recognizer';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { Icon } from '../components/Icons';
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader } from '../components/UI';

function modelStatusLabel(status: string, available: boolean | null): string {
  if (status === 'fixture') return '合成演示';
  if (status === 'not_configured') return '未配置';
  if (status === 'configured_unverified') return '待验证';
  if (available === true) return '可用';
  if (available === false) return '不可用';
  const labels: Record<string, string> = { ready: '可用', available: '可用', online: '在线', loaded: '已加载', unavailable: '不可用', not_configured: '未配置', disabled: '未启用', loading: '加载中', error: '错误' };
  return labels[status] ?? status ?? '未报告';
}

export function ModelsPage() {
  const { data, error, loading, reload } = useApi(() => api.models(), []);
  const engines = data?.filter(model => model.kind === 'asr') ?? [];
  return <div className="page models-page">
    <PageHeader title="模型状态" actions={<button className="button button-secondary" onClick={reload} disabled={loading}>
      <Icon name="refresh" size={17} />刷新状态
    </button>} />
    {loading ? <LoadingState label="正在检查本机服务" /> : error ? <ErrorState message={error} onRetry={reload} /> :
      !data?.length ? <EmptyState title="暂无模型" /> : <>
        <div className="surface model-table-wrap">
          <table className="model-table">
            <thead><tr><th>服务</th><th>状态</th><th>模型与版本</th><th>检查时间</th></tr></thead>
            <tbody>{data.map(model => <tr key={model.id}>
              <td><strong>{model.name}</strong></td>
              <td><Badge tone={model.status === 'fixture' ? 'indigo' : model.available ? 'teal' :
                ['not_configured', 'disabled'].includes(model.status) ? 'neutral' : 'amber'}>
                {modelStatusLabel(model.status, model.available)}
              </Badge></td>
              <td>
                {model.version && <span>{model.version}</span>}
                {model.detail && model.status !== 'not_configured' && <small>{model.detail}</small>}
                {!model.version && (!model.detail || model.status === 'not_configured') && '—'}
              </td>
              <td>{model.checkedAt ? <time dateTime={model.checkedAt}>{new Date(model.checkedAt).toLocaleTimeString('zh-CN')}</time> : '—'}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {engines.map(model => model.status === 'ready' && <RecognitionStats key={model.id} model={model} dual={engines.length > 1} />)}
        {!!engines.length && engines.every(model => !model.available && model.status !== 'fixture') && <p className="inline-warning">
          <Icon name="alert" size={17} />暂时无法自动转写。仍可录音或打字作答。
        </p>}
      </>}
  </div>;
}

function RecognitionStats({ model: asr, dual }: { model: ModelStatus; dual: boolean }) {
  const { recent, queue } = asr;
  const titleId = `asr-metrics-${asr.id}`;
  const label = recognizerLabel(asr.version);
  return <section className="surface asr-metrics" aria-labelledby={titleId}>
    <div className="section-title">
      <h2 id={titleId}>{dual && label ? label : '转写性能'}</h2>
      {recent && <small>最近 {recent.samples} 个片段</small>}
    </div>
    {queue && <div className="asr-queue" aria-label="本机推理队列">
      <Badge tone={queue.active ? 'amber' : 'teal'}>{queue.active ? '正在转写' : '模型空闲'}</Badge>
      <span>排队 {queue.waiting} / {queue.limit}</span>
      <span>队满拒绝 {queue.rejected} 次</span>
      {queue.expired !== undefined && <span>排队超时 {queue.expired} 次</span>}
    </div>}
    {recent ? <>
      <dl>
        <div><dt>中位耗时</dt><dd>{Math.round(recent.p50)} <small>ms</small></dd></div>
        <div><dt>P95 耗时</dt><dd>{Math.round(recent.p95)} <small>ms</small></dd></div>
        <div><dt>转写失败</dt><dd>{recent.failed} <small>次</small></dd></div>
        {asr.id !== 'asr_sensevoice' && <div><dt>术语增强回退</dt><dd>{recent.fallbacks} <small>次</small></dd></div>}
      </dl>
      {recent.wait && <p className="asr-waits">排队时间 · 中位数 {recent.wait.p50.toFixed(1)} ms · P95 {recent.wait.p95.toFixed(1)} ms</p>}
      {recent.compute && <p className="encoder-totals">编码器执行 {recent.compute.calls} 次 · 编码复用 {recent.compute.reused} 次 · 特征复用 {recent.compute.features} 次 · 语言判定复用 {recent.compute.languages} 次</p>}
      <details><summary>统计范围</summary>
        <p>最近 100 个片段，含静音。计时包含语音检测与解码，上传、排队和转码另计。队列计数从启动时累计，重启后清零。</p>
      </details>
    </> : <p>暂无转写计时</p>}
  </section>;
}
