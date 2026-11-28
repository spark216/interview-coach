import { Link } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { api } from '../lib/api';
import { Icon } from '../components/Icons';
import { Badge, EmptyState, ErrorState, LoadingState, PageHeader } from '../components/UI';

const capabilityNotes = [
  { title: '浏览器录音', body: '使用 MediaRecorder 采集真实音频，AudioContext 显示当前输入波形和电平。', status: '前端可用' },
  { title: '人工转写', body: '由用户回听并填写。当前页面不会把录音伪装成自动识别文本。', status: '前端可用' },
  { title: '规则模拟', body: '题目、阶段和追问由后端确定性脚本提供，分数由用户自评。', status: '规则驱动' },
];

function modelStatusLabel(status: string, available: boolean | null): string {
  if (available === true) return '可用';
  if (available === false) return '不可用';
  const labels: Record<string, string> = { ready: '可用', available: '可用', online: '在线', loaded: '已加载', unavailable: '不可用', not_configured: '未配置', disabled: '未启用', loading: '加载中', error: '错误' };
  return labels[status] ?? status ?? '未报告';
}

export function ModelsPage() {
  const { data, error, loading, reload } = useApi(() => api.models(), []);
  return (
    <div className="page models-page">
      <PageHeader title="模型状态" description="只展示后端实际报告的能力与版本。目标指标、历史实验和当前可用状态不会混为一谈。" actions={<button className="button button-secondary" onClick={reload} disabled={loading}><Icon name="refresh" size={17} />刷新状态</button>} />
      <div className="model-boundary"><Icon name="lock" size={21} /><div><h2>当前 MVP 不依赖模型完成闭环</h2><p>录音、人工转写、规则脚本和用户自评可以独立工作。ASR、LLM、TTS 未就绪时，不会出现自动文本、智能评价或面试官声音。</p></div><Link to="/simulation">使用规则模拟<Icon name="arrow" size={16} /></Link></div>
      <section className="capability-section"><div className="section-title"><div><h2>无需模型的真实能力</h2><p>这些能力由当前前端和规则后端直接提供。</p></div></div><div className="capability-grid">{capabilityNotes.map((item) => <article key={item.title}><Badge tone="teal">{item.status}</Badge><h3>{item.title}</h3><p>{item.body}</p></article>)}</div></section>
      <section className="model-status-section"><div className="section-title"><div><h2>后端模型适配器</h2><p>状态来自 <code>GET /api/models/status</code>，不由前端推测。</p></div></div>
        {loading ? <LoadingState label="正在检查模型适配器" /> : error ? <ErrorState message={error} onRetry={reload} /> : data?.length ? <div className="model-table-wrap"><table className="model-table"><thead><tr><th>能力</th><th>状态</th><th>模型 / 版本</th><th>后端说明</th><th>检查时间</th></tr></thead><tbody>{data.map((model) => <tr key={model.id}><td><strong>{model.name}</strong>{model.kind && <small>{model.kind}</small>}</td><td><Badge tone={model.available === true ? 'teal' : model.available === false ? 'amber' : 'neutral'}>{modelStatusLabel(model.status, model.available)}</Badge></td><td>{model.version || '未报告'}</td><td>{model.detail || '后端未提供补充说明'}</td><td>{model.checkedAt || '未报告'}</td></tr>)}</tbody></table></div> : <EmptyState title="后端未返回模型条目" description="这不影响录音与规则练习。模型接入后，状态会显示在这里。" />}
      </section>
      <section className="model-notes"><h2>读数边界</h2><ul><li>“接口可用”不等于识别质量或学习效果已通过独立测试。</li><li>浏览器降噪、回声消除和自动增益只是采集配置，不表示自研音频算法。</li><li>后续接入流式能力时，应分别标注离线、分段、流式与全双工，不能提前宣称。</li></ul></section>
    </div>
  );
}
