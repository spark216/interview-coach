import { Link } from 'react-router-dom';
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
  const asr = data?.find(model => model.kind === 'asr');
  const recent = asr?.recent;
  const queue = asr?.queue;
  return (
    <div className="page models-page">
      <PageHeader title="模型状态" description="检查本机识别服务是否就绪，查看近期转写耗时和失败次数。" actions={<button className="button button-secondary" onClick={reload} disabled={loading}><Icon name="refresh" size={17} />刷新状态</button>} />
      <div className="model-boundary"><Icon name="lock" size={21} /><div><h2>录音和自主练习可离线使用</h2><p>识别服务暂不可用时，仍可回听录音、手动填写回答并完成自评。</p></div><Link to="/simulation">使用规则模拟<Icon name="arrow" size={16} /></Link></div>
      {!loading && !error && asr?.status === 'ready' && (
        <section className="asr-metrics" aria-labelledby="asr-metrics-title">
          <h2 id="asr-metrics-title">本机转写表现</h2>
          {queue && <div className="asr-queue" aria-label="本机推理队列">
            <Badge tone={queue.active ? 'amber' : 'teal'}>{queue.active ? '正在转写' : '模型空闲'}</Badge>
            <span>等待 {queue.waiting} / {queue.limit}</span>
            <span>启动以来因忙拒绝 {queue.rejected} 次</span>
            {queue.expired !== undefined && <span>排队超时 {queue.expired} 次</span>}
          </div>}
          {recent ? <>
            <p>最近 {recent.samples} 个音频片段，最多保留 100 次计时。转写耗时包含语音检测和术语对照，未计入上传、排队和转码。</p>
            <dl>
              <div><dt>中位耗时</dt><dd>{Math.round(recent.p50)} <small>ms</small></dd></div>
              <div><dt>P95 耗时</dt><dd>{Math.round(recent.p95)} <small>ms</small></dd></div>
              <div><dt>转写失败</dt><dd>{recent.failed} <small>次</small></dd></div>
              <div><dt>增强失败后回退</dt><dd>{recent.fallbacks} <small>次</small></dd></div>
            </dl>
            {recent.wait && <p className="asr-waits">进入模型前的排队时间单独统计。中位数 {recent.wait.p50.toFixed(1)} ms，P95 为 {recent.wait.p95.toFixed(1)} ms。</p>}
            {recent.compute && <p className="encoder-totals">编码器执行 {recent.compute.calls} 次，复用编码结果 {recent.compute.reused} 次。
              同一片段内还复用了 {recent.compute.features} 次声学特征和 {recent.compute.languages} 次语言判定。不同请求之间不共享这些结果。</p>}
          </> : <p>服务已连接，暂无计时数据。完成一次转写后刷新此页。</p>}
        </section>
      )}
      <section className="model-status-section"><div className="section-title"><div><h2>服务连接</h2><p>刷新时会检查本机识别接口，模型版本以服务报告为准。</p></div></div>
        {loading ? <LoadingState label="正在检查模型适配器" /> : error ? <ErrorState message={error} onRetry={reload} /> : data?.length ? <div className="model-table-wrap"><table className="model-table"><thead><tr><th>能力</th><th>状态</th><th>模型 / 版本</th><th>后端说明</th><th>检查时间</th></tr></thead><tbody>{data.map((model) => <tr key={model.id}><td><strong>{model.name}</strong>{model.kind && <small>{model.kind}</small>}</td><td><Badge tone={model.available === true ? 'teal' : model.available === false ? 'amber' : 'neutral'}>{modelStatusLabel(model.status, model.available)}</Badge></td><td data-label="版本">{model.version || '未报告'}</td><td data-label="说明">{model.detail || '后端未提供补充说明'}</td><td data-label="检查时间">{model.checkedAt ? new Date(model.checkedAt).toLocaleTimeString('zh-CN') : '—'}</td></tr>)}</tbody></table></div> : <EmptyState title="后端未返回模型条目" description="这不影响录音与规则练习。模型接入后，状态会显示在这里。" />}
      </section>
      <section className="model-notes"><h2>如何理解这些数据</h2><p>语音识别按片段处理。一条长回答可能产生多次计时，静音片段也会计入。服务重启后计数清零。要判断转写是否准确，请回听原录音。</p></section>
    </div>
  );
}
