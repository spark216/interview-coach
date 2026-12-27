import { useRef, useState, type ChangeEvent } from 'react';
import { Link } from 'react-router-dom';
import { Icon } from '../components/Icons';
import { PageHeader } from '../components/UI';
import { experiments, parseReport, percentage, type Comparison, type Score } from '../lib/asrBenchmark';
import './benchmarks.css';

const metrics = ['混合错误率', '术语命中率', 'P95 耗时'] as const;

function CompareBars({ report }: { report: Comparison }) {
  const [metric, setMetric] = useState(0);
  const amount = (row: Score) => metric === 0 ? 100 * row.edits / report.tokens
    : metric === 1 ? (report.terms ? 100 * row.hits / report.terms : null) : row.p95Ms;
  const maximum = Math.max(metric === 2 ? 1 : 100, ...report.rows.map(row => amount(row) ?? 0));
  const display = (row: Score) => metric === 0 ? percentage(row.edits, report.tokens)
    : metric === 1 ? percentage(row.hits, report.terms) : row.p95Ms === null ? '—' : row.p95Ms + ' ms';
  return <section className="bench-plot" aria-label="识别策略对比">
    <div className="bench-plot-header">
      <h2>{report.label} · 策略对比</h2>
      <div className="bench-tabs" role="group" aria-label="比较指标">
        {metrics.map((name, i) => <button type="button" key={name} aria-pressed={metric === i}
          onClick={() => setMetric(i)}>{name}</button>)}
      </div>
    </div>
    <div className="bench-bars" aria-live="polite">
      {report.rows.map(row => <div className="bench-bar" key={row.label}>
        <span>{row.label}</span>
        <div className="bench-track" aria-hidden="true">
          <div style={{ width: ((amount(row) ?? 0) / maximum * 100) + '%' }} />
        </div>
        <strong>{display(row)}</strong>
      </div>)}
    </div>
    <p className="bench-caption">{metric === 0 ? '混合错误率 =（替换 + 删除 + 插入）÷ 参考词元数，越低越好。'
      : metric === 1 ? '术语命中次数 ÷ 术语出现次数，越高越好。'
      : '95% 的已计时片段耗时不超过此值，不含加载、上传和转码。'}</p>
  </section>;
}

function Counts({ report }: { report: Comparison }) {
  const speech = report.samples - report.controls;
  return <section className="bench-record" aria-label="计数明细">
    <h2>计数明细</h2>
    <div className="bench-columns">
      {report.rows.map(row => <article key={row.label}>
        <h3>{row.label}</h3>
        <dl>
          <div><dt>编辑 / 参考词元</dt><dd>{row.edits} / {report.tokens}</dd></div>
          <div><dt>术语命中</dt><dd>{report.terms ? row.hits + ' / ' + report.terms : '—'}</dd></div>
          <div><dt>未说术语误插入</dt><dd>{report.opportunities ? row.insertions + ' / ' + report.opportunities : '—'}</dd></div>
          <div><dt>语音判为静音</dt><dd>{row.missed === null ? '—' : row.missed + ' / ' + speech}</dd></div>
          <div><dt>无语音却有文字</dt><dd>{report.controls ? row.falseAlarms + ' / ' + report.controls : '—'}</dd></div>
          <div><dt>失败 / 总请求</dt><dd>{row.failed} / {report.samples}</dd></div>
          <div><dt>有计时的请求</dt><dd>{row.timed} / {report.samples}</dd></div>
        </dl>
      </article>)}
    </div>
    <p className="bench-caption">误插入的分母为各样本中未出现的目标术语数之和。缺少统计或分母为零时显示「—」。</p>
  </section>;
}

export function BenchmarksPage() {
  const [selected, setSelected] = useState(3);
  const [local, setLocal] = useState<Comparison | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const report = local ?? experiments[selected];
  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    setBusy(true);
    setError('');
    try {
      if (file.size > 2 * 1024 * 1024) {
        setError('报告超过 2 MiB。请仅选择评分脚本生成的单模型汇总文件。');
        return;
      }
      setLocal(parseReport(JSON.parse(await file.text())));
    } catch {
      setError('文件未通过校验。请选择包含完整对照、同一模型和一致分母的合成评测 report.json。');
    } finally {
      setBusy(false);
    }
  }

  return <div className="page bench-page">
    <PageHeader title="语音评测" actions={<>
      <Link to="/benchmarks/noise" className="button button-secondary"><Icon name="noise" size={17} />噪声检测实验</Link>
      <input hidden ref={input} type="file" accept=".json,application/json" aria-label="选择评分报告" onChange={importFile} />
      {local && <button type="button" className="button button-secondary" disabled={busy}
        onClick={() => { setError(''); setLocal(null); }}>返回公开示例</button>}
      <button type="button" className="button button-primary" disabled={busy} onClick={() => input.current?.click()}>
        <Icon name="file" size={17} />{busy ? '正在校验' : '导入本地报告'}
      </button>
    </>} />
    {error && <p className="bench-error" role="alert"><Icon name="alert" size={18} />{error}</p>}
    <section className="surface bench-experiment" aria-label="评测条件">
      <div className="bench-experiment-head">
        <div>
          <div className="bench-kicker">{local ? '本地导入 · 合成评测' : '公开示例 · 合成语音'}</div>
          <h2>{local ? '单模型配对报告' : 'Whisper base'}</h2>
          <p>{report.samples - report.controls} 条语音 · {report.controls} 条静音或噪声对照
            {!local && ' · RTX 3060 Ti · FP16 · beam 5'}</p>
        </div>
        {!local && <div className="bench-levels" role="group" aria-label="信噪比">
          {experiments.map((example, i) => <button type="button" key={example.label} aria-pressed={selected === i}
            onClick={() => setSelected(i)}>{example.label}</button>)}
        </div>}
      </div>
      <CompareBars report={report} />
      {local && <p className="bench-caption"><Icon name="lock" size={14} /> 报告仅在当前页面读取，离开后清除。</p>}
    </section>
    <Counts report={report} />
    <details className="bench-notes">
      <summary>评测条件与报告格式</summary>
      {!local && <>
        <p>Windows 合成语音叠加固定白噪声，参考文本来自合成脚本。信噪比越低，噪声越强。0 dB 时语音与噪声平均功率相同。</p>
        <p>5 秒纯噪声对照中，双遍识别关闭语音检测时输出了 112 个词元，开启后输出为空。合成结果不能代表真实面试表现。</p>
      </>}
      <p>导入单模型的配对评分文件 report.json，最大 2 MiB。每组须有相同的模型版本和统计分母，解码设置可查同批次的 run.json。</p>
    </details>
  </div>;
}
