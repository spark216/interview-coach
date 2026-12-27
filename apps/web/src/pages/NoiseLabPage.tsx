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
    <PageHeader title="噪声检测"
      actions={<>
        <Link to="/benchmarks" className="button button-secondary">返回识别评测</Link>
        {available && <button type="button" className="button button-primary" disabled={busy} onClick={run}>
          <Icon name="refresh" size={17}/>{busy ? '正在本机运行' : '本机复测'}</button>}
      </>} />
    {error && <div className="bench-error" role="alert">复测未完成。请确认实验文件完整，稍后再试。原有图表已保留。</div>}
    <section className="surface bench-experiment" aria-label="合成噪声评测">
      <div className="bench-experiment-head">
        <div>
          <div className="bench-kicker" aria-live="polite">{report.elapsed === null
            ? '公开示例 · 合成语音' : '本机实测 · 全部条件用时 ' + (report.elapsed / 1000).toFixed(2) + ' 秒'}</div>
          <h2>高噪声检测</h2>
          <p>24 条合成语音 · 每段 2 秒 · ONNX Runtime · CPU INT8</p>
        </div>
        <div className="bench-levels" role="group" aria-label="干扰类型">
          {report.sections.map((item, i) => <button type="button" key={item.id} aria-pressed={selected === i}
            onClick={() => select(i)}>{item.name}</button>)}
        </div>
      </div>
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
          : '总正确率包含正确检出的高噪声和正确保留的正常片段。'}</p>
      </section>
      <p className="bench-caption" role="status">{group.explanation}</p>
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
    {available === false && <p className="bench-caption">
      当前没有启用本机实验。<a href="https://github.com/spark216/interview-coach/blob/main/docs/38-noise-lab.md"
        target="_blank" rel="noreferrer">查看复测步骤</a>
    </p>}
    <details className="bench-notes">
      <summary>检测方法与分组</summary>
      <p>高噪声组的信噪比为 −10、−5、0 dB，低噪声组为 10、15、20 dB。各组重复使用相同语音。</p>
      <p>音量规则比较短时能量的高低分位数。两个卷积网络采用相同结构和训练窗口数，增强版加入间歇噪声。固定结果使用种子 1729。</p>
      <p>本机复测仅使用指定的合成样例和两份量化模型。耗时包含加载、混音、特征提取和推理。</p>
    </details>
  </div>;
}
