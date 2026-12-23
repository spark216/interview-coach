import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Icon } from '../components/Icons';
import { PageHeader } from '../components/UI';
import { api } from '../lib/api';
import { percentage } from '../lib/asrBenchmark';
import { noiseReport } from '../lib/noiseLab';
import './benchmarks.css';

export function NoiseLabPage() {
  const [report, setReport] = useState(() => noiseReport());
  const [selected, select] = useState(1);
  const [recall, showRecall] = useState(false);
  const [available, setAvailable] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    let live = true;
    api.noiseAvailable().then(ok => { if (live) setAvailable(ok); })
      .catch(() => { if (live) setAvailable(false); });
    return () => { live = false; };
  }, []);

  async function run() {
    setBusy(true);
    setError(false);
    try {
      const response = await api.runNoiseLab();
      setReport(noiseReport(response));
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  const group = report.sections[selected];
  const denominator = recall ? group.high : group.total;
  return <div className="page bench-page noise-lab">
    <PageHeader title="噪声检测实验" description="同一批中文合成语音，比较音量规则和两种训练方式。"
      actions={<>
        <Link to="/benchmarks" className="button button-secondary">返回识别评测</Link>
        {available && <button type="button" className="button button-primary" disabled={busy} onClick={run}>
          <Icon name="refresh" size={17}/>{busy ? '正在本机运行' : '本机复测'}</button>}
      </>} />
    {error && <div className="bench-error" role="alert">复测未完成。请确认实验文件完整，稍后再试。原有图表已保留。</div>}
    <section className="bench-experiment" aria-label="合成噪声评测">
      <div className="bench-experiment-head">
        <div>
          <div className="bench-kicker" aria-live="polite"><span />{report.elapsed === null
            ? '公开合成实验 · 固定结果' : '本机实测 · 全部条件用时 ' + (report.elapsed / 1000).toFixed(2) + ' 秒'}</div>
          <h2>哪些干扰容易被漏掉？</h2>
          <p>24 条合成语音 · 每段 2 秒 · ONNX Runtime · CPU INT8</p>
        </div>
        <div className="bench-levels" role="group" aria-label="干扰类型">
          {report.sections.map((item, i) => <button type="button" key={item.id} aria-pressed={selected === i}
            onClick={() => select(i)}>{item.name}</button>)}
        </div>
      </div>
      <p className="bench-hint">高噪声组的信噪比为 −10、−5、0 dB，低噪声组为 10、15、20 dB。不同条件反复使用同一批录音。</p>
      <section className="bench-plot" aria-label="噪声检测结果">
        <div className="bench-plot-header">
          <h2>{group.name} · {group.total} 个窗口</h2>
          <div className="bench-tabs" role="group" aria-label="检测指标">
            <button type="button" aria-pressed={!recall} onClick={() => showRecall(false)}>总正确率</button>
            <button type="button" aria-pressed={recall} onClick={() => showRecall(true)}>高噪声检出率</button>
          </div>
        </div>
        <div className="bench-bars" aria-live="polite">
          {group.rows.map(row => {
            const value = recall ? row.hits : row.correct;
            return <div className="bench-bar" key={row.name}>
              <span>{row.name}</span>
              <div className="bench-track" aria-hidden="true">
                <div style={{ width: (denominator ? 100 * value / denominator : 0) + '%' }} />
              </div>
              <strong>{percentage(value, denominator)}</strong>
            </div>;
          })}
        </div>
        <p className="bench-caption">{recall ? (group.high ? '只计算高噪声组中被正确识别的比例。' : '本组没有高噪声样本，检出率不适用。')
          : '正确率同时计算高噪声检出和正常音频保留。下方可以分别检查漏检和误报。'}</p>
      </section>
      <div className="bench-finding" role="status"><Icon name="wave" size={21}/><p>{group.explanation}</p></div>
    </section>
    <section className="bench-record" aria-label="漏检与误报">
      <h2>漏检与误报</h2>
      <div className="bench-columns">
        {group.rows.map(row => <article key={row.name}>
          <h3>{row.name}</h3>
          <dl>
            <div><dt>高噪声漏检</dt><dd>{group.high ? row.miss + ' / ' + group.high : '—'}</dd></div>
            <div><dt>低噪声或原声误报</dt><dd>{row.falseAlarm} / {group.total - group.high}</dd></div>
          </dl>
        </article>)}
      </div>
    </section>
    <aside className="bench-notes">
      <div><h2>模型学到了什么？</h2>
        <p>音量规则比较短时能量的高低分位数。两个小型卷积网络使用相同结构和训练窗口数，增强版增加了间歇噪声。固定结果取预先选定的种子 1729。</p>
        <p>切换到「扫频声」可复查模型的弱点。该实验不会拦截录音，也不会替你修改转写。</p></div>
      <div><h2>在本机重跑</h2><p>{available === false
        ? '当前没有启用本机实验。按仓库中的训练说明生成模型后，在演示模式中复测。'
        : '本机复测只使用指定的合成样例和两份量化模型。用时包括加载、混音、特征计算和推理。'}</p>
        <p>手机录音、真实环境和其他说话人的效果仍需单独验证。<a href="https://github.com/spark216/interview-coach/blob/main/docs/38-noise-lab.md" target="_blank" rel="noreferrer">查看训练和复测说明</a></p></div>
    </aside>
  </div>;
}
