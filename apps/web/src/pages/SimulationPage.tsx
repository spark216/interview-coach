import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import type { SessionConfig } from '../types';
import { Icon } from '../components/Icons';
import { LocalNote, PageHeader } from '../components/UI';

const modes = [
  { id: 'quick' as const, title: '快速练习', count: '3 题', duration: '约 5–8 分钟', description: '英语自我介绍、Transformer 核心原理、项目个人贡献。适合完成一次最短语音闭环。', icon: 'play' as const },
  { id: 'standard' as const, title: '标准模拟', count: '8 题', duration: '约 15–20 分钟', description: '按固定脚本覆盖英语、C++、算法、概率、Transformer 和项目证据追问。', icon: 'history' as const },
];

export function SimulationPage() {
  const navigate = useNavigate();
  const [config, setConfig] = useState<SessionConfig>({ mode: 'quick' });
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState('');
  const selected = modes.find((mode) => mode.id === config.mode) ?? modes[0];

  const start = async () => {
    setStarting(true);
    setError('');
    try {
      const session = await api.createSession(config);
      if (!session.id) throw new Error('API 未返回会话 ID，无法进入面试间。');
      navigate(`/sessions/${session.id}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '无法创建会话。');
      setStarting(false);
    }
  };

  return (
    <div className="page simulation-page">
      <PageHeader title="规则模拟" description="按脚本进行练习。已启用证据追问时，可在标准模拟的项目题中选用。" actions={<Link className="text-link" to="/models">查看模型状态<Icon name="arrow" size={16} /></Link>} />
      <div className="simulation-layout">
        <div className="config-main">
          <section className="config-section">
            <div className="config-heading"><h2>选择规则脚本</h2><p>两种模式对应后端已发布的固定题目序列，不由前端随机抽题或临时生成。</p></div>
            <div className="scenario-grid" role="radiogroup" aria-label="规则脚本">
              {modes.map((mode) => <button key={mode.id} role="radio" aria-checked={config.mode === mode.id} className={config.mode === mode.id ? 'scenario-option active' : 'scenario-option'} onClick={() => setConfig({ mode: mode.id })}><Icon name={mode.icon} size={22} /><span><strong>{mode.title} · {mode.count}</strong><small>{mode.description}</small></span><span className="radio-mark" /></button>)}
            </div>
          </section>
          <section className="config-section">
            <div className="config-heading"><h2>本场如何记录证据</h2><p>每一题都经过同一条可核查流程，模型不可用时也不会跳过诚实边界。</p></div>
            <div className="script-flow">
              <div><span>1</span><Icon name="file" size={20} /><strong>读取规则题目</strong><p>题目和思路提示来自本地规则包。</p></div>
              <div><span>2</span><Icon name="mic" size={20} /><strong>录音并手动转写</strong><p>MediaRecorder 保存真实声音，文本由你回听填写。</p></div>
              <div><span>3</span><Icon name="check" size={20} /><strong>完成用户自评</strong><p>按 0 / 1 / 2 rubric 自评，再推进下一题。</p></div>
            </div>
          </section>
          <section className="config-section">
            <div className="config-heading"><h2>设备与隐私</h2><p>只有点击录音按钮后，浏览器才会请求麦克风权限。摄像头不参与，也不进行外貌、情绪或眼神分析。</p></div>
            <div className="device-facts"><span><Icon name="mic" size={18} />麦克风：使用时授权</span><span><Icon name="lock" size={18} />数据：本地 API 与存储</span><span><Icon name="wave" size={18} />交互：分段轮流作答</span></div>
          </section>
        </div>
        <aside className="config-summary">
          <span className="summary-icon"><Icon name="mic" size={25} /></span>
          <h2>{selected.title}</h2>
          <dl><div><dt>脚本 ID</dt><dd>{selected.id}</dd></div><div><dt>题目数量</dt><dd>{selected.count}</dd></div><div><dt>建议时长</dt><dd>{selected.duration}</dd></div><div><dt>评价方式</dt><dd>用户自评</dd></div></dl>
          <div className="rules-disclosure"><h3>固定脚本，不是自由对话</h3><ol><li>后端按顺序给出当前问题。</li><li>保存回答时校验会话 revision，避免重复覆盖。</li><li>完成后可逐题回听、查看自评和标记复习。</li></ol></div>
          <p className="honest-boundary"><Icon name="alert" size={17} />没有 AI 面试官语音，没有自动内容分析。建议时长不是后端测得的学习效果。</p>
          {error && <p className="inline-error" role="alert">{error}</p>}
          <button className="button button-answer button-wide" onClick={() => void start()} disabled={starting}><Icon name="play" size={18} />{starting ? '正在创建会话…' : `开始${selected.title}`}</button>
          <LocalNote>仅请求麦克风权限；摄像头始终关闭。</LocalNote>
        </aside>
      </div>
    </div>
  );
}
