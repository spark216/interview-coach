import { useRef, useState, type ChangeEvent } from 'react';
import { Link } from 'react-router-dom';
import { Icon } from '../components/Icons';
import { PageHeader } from '../components/UI';
import { experiments, parseReport, percentage, type Comparison, type Score } from '../lib/asrBenchmark';
import './benchmarks.css';

const metrics = ['混合错误率', '术语命中率', 'P95 耗时'] as const;
const findings = [
  '直接提示多找回 4 次术语，却也增加了 4 次编辑。只看术语命中会漏掉这部分代价。',
  '轻度噪声下，直接提示比普通解码少了 3 次编辑。双遍校验保留了普通稿。',
  '直接提示命中 16 次术语，普通稿和双遍校验各命中 8 次。三者的总错误率相差不到 1 个百分点。',
  '直接提示和双遍校验都是 131 次编辑，但前者多命中 9 次术语。总错误率相同，错的内容可能不同。',
  '噪声功率超过语音。普通解码没有命中术语，直接提示仍命中 9 次。三种方法的错误率都超过一半。',
];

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
    <p className="bench-caption">{metric === 0 ? '越低越好。把替换、删除和插入相加，再除以参考词元总数。'
      : metric === 1 ? '越高越好。按语音中术语出现的次数计算，同时检查未说术语误插入。'
      : '越低越好。只统计有计时的片段，未计入加载、上传和转码。'}</p>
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
    <p className="bench-caption">未说术语的分母按每条样本中未出现的受跟踪术语计数。缺少统计或分母为零时显示「—」。</p>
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
    <PageHeader title="语音评测" description="对同一组音频比较识别策略，权衡错词、术语命中和处理耗时。"
      actions={<>
        <Link to="/benchmarks/noise" className="button button-secondary"><Icon name="wave" size={17}/>噪声检测实验</Link>
        <input hidden ref={input} type="file" accept=".json,application/json" aria-label="选择评分报告" onChange={importFile}/>
        {local && <button type="button" className="button button-secondary" disabled={busy}
          onClick={() => { setError(''); setLocal(null); }}>返回公开示例</button>}
        <button type="button" className="button button-primary" disabled={busy} onClick={() => input.current?.click()}>
          <Icon name="file" size={17}/>{busy ? '正在校验' : '导入本地报告'}</button>
      </>} />
    {error && <div className="bench-error" role="alert"><Icon name="alert" size={19}/>{error} 当前图表未更换。</div>}
    <section className="bench-experiment" aria-label="评测条件">
      <div className="bench-experiment-head">
        <div>
          <div className="bench-kicker"><span />{local ? '本地导入 · 合成评测' : '公开合成实验 · 固定结果'}</div>
          <h2>{local ? '单模型配对报告' : '噪声怎样影响技术词识别？'}</h2>
          <p>{report.samples - report.controls} 条语音 · {report.controls} 条无语音对照
            {!local && ' · Whisper base · RTX 3060 Ti · FP16 · beam 5'}</p>
        </div>
        {!local && <div className="bench-levels" role="group" aria-label="信噪比">
          {experiments.map((example, i) => <button type="button" key={example.label} aria-pressed={selected === i}
            onClick={() => setSelected(i)}>{example.label}</button>)}
        </div>}
      </div>
      {!local && <p className="bench-hint">选择信噪比查看同一批语音的不同加噪版本。数值越低，噪声越强。0 dB 表示语音与噪声的平均功率相同。</p>}
      <CompareBars report={report} />
      <div className="bench-finding" role="status">
        <Icon name={local ? 'lock' : 'wave'} size={21}/>
        <p>{local ? '只在浏览器内查看汇总数字。图中名称指词表配置，具体解码策略以同次推理的 run.json 为准。' : findings[selected]}</p>
      </div>
    </section>
    <Counts report={report}/>
    <aside className="bench-notes">
      {!local && <div><h2>5 秒纯噪声为什么也要测？</h2>
        <p>在同一条纯噪声对照上，关闭语音检测后，双遍识别输出了 112 个词元。开启后输出为空。这个例子只能说明该次测试的结果。</p>
        <p>语音来自 Windows 合成器，参考文本未经人工听写。加噪使用固定白噪声，结果无法代表自然面试、口音或远场表现。</p></div>}
      <div><h2>复查自己的实验</h2>
        <p>选择配对评分脚本生成的单模型 report.json，最大 2 MiB。此页不上传文件、不显示文件名，不将导入结果写入本地存储。刷新或离开即清除。</p>
        <p>请使用合成报告。模型状态页展示当前服务的滚动计时，两处的计时范围不同。</p></div>
    </aside>
  </div>;
}
