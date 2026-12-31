import { dict, type Dict } from './normalize';

export type Score = {
  label: string;
  edits: number;
  hits: number;
  insertions: number;
  missed: number | null;
  falseAlarms: number;
  failed: number;
  p95Ms: number | null;
  timed: number;
  predicted?: number;
  breakdown?: number[];
};

type Counts = { samples: number; controls: number; tokens: number; terms: number; opportunities: number };
type Change = { label: string; delta: number; bounds: number[]; valid: number };
export type Comparison = Counts & {
  label: string; rows: Score[];
  paired?: { sources: number; draws: number; changes: Change[] };
};

const labels = new Map([
  ['baseline', '普通解码'], ['grounded', '相关词表'], ['overexpanded_control', '过度扩展'],
  ['distractor_control', '无关词表'], ['budgeted_related', '受限扩展'],
]);

function ensure(value: unknown): asserts value {
  if (!value) throw new Error('Invalid paired report');
}

function count(row: Dict, key: string, max = 100_000_000) {
  const n = row[key];
  ensure(typeof n === 'number' && Number.isSafeInteger(n) && n >= 0 && n <= max);
  return n;
}

function readCounts(row: Dict): Counts {
  const samples = count(row, 'samples');
  const controls = count(row, 'nonspeech_cases', samples);
  return { samples, controls, tokens: count(row, 'reference_tokens'),
    terms: count(row, 'reference_term_occurrences'), opportunities: count(row, 'unspoken_term_case_opportunities') };
}

// Only fixed labels and numeric aggregate fields cross the import boundary.
// A report may contain arbitrary text, filenames and per-source annotations.
export function parseReport(data: unknown): Comparison {
  const report = dict(data);
  ensure(report.schema_version === 1 && report.models === 1 && report.holdout_accessed === false
    && report.is_human_gold_accuracy === false);
  const results = report.results;
  const arms = report.arms;
  ensure(Array.isArray(results) && results.length >= 2 && results.length <= labels.size
    && Array.isArray(arms) && arms.length === results.length && new Set(arms).size === arms.length
    && arms.includes('baseline') && arms.every(arm => labels.has(arm)));
  const first = dict(results[0]);
  ensure(typeof first.model_id === 'string' && first.model_id.length > 0
    && typeof first.model_revision === 'string' && first.model_revision.length > 0);
  const counts = readCounts(dict(first.overall));
  ensure(counts.samples === report.paired_cases && counts.samples > counts.controls && counts.tokens > 0);
  const seen = new Set<string>();
  const rows = results.map(item => {
    const result = dict(item);
    const arm = result.arm;
    ensure(typeof arm === 'string' && arms.includes(arm) && !seen.has(arm)
      && result.model_id === first.model_id && result.model_revision === first.model_revision);
    seen.add(arm);
    const value = dict(result.overall);
    const totals = readCounts(value);
    ensure((Object.keys(counts) as (keyof Counts)[]).every(key => counts[key] === totals[key]));
    const speech = counts.samples - counts.controls;
    if (value.speech_cases !== undefined) ensure(value.speech_cases === speech);
    const timed = count(value, 'latency_samples', counts.samples);
    const p95 = value.decode_p95_s;
    ensure(timed ? typeof p95 === 'number' && Number.isFinite(p95) && p95 >= 0 && p95 <= 86400 : p95 === null);
    const hits = count(value, 'matched_term_occurrences', counts.terms);
    const edits = count(value, 'token_edits');
    const predicted = value.surplus_term_occurrences === undefined ? undefined
      : hits + count(value, 'surplus_term_occurrences');
    if (value.predicted_term_occurrences !== undefined) ensure(value.predicted_term_occurrences === predicted);
    const breakdown = editBreakdown(value, edits, 'token_');
    return {
      label: labels.get(arm)!,
      edits, hits, predicted, breakdown,
      insertions: count(value, 'unspoken_term_case_insertions', counts.opportunities),
      missed: value.speech_marked_silent === undefined ? null : count(value, 'speech_marked_silent', speech),
      falseAlarms: count(value, 'nonspeech_nonempty', counts.controls),
      failed: count(value, 'failed_predictions', counts.samples),
      p95Ms: typeof p95 === 'number' ? Math.round(p95 * 1000) : null,
      timed,
    };
  });
  const order = Array.from(labels.values());
  rows.sort((a, b) => order.indexOf(a.label) - order.indexOf(b.label));
  const paired = readGroundedChanges(report, first.model_id, rows, counts);
  return { ...counts, rows, label: '本地报告', paired };
}

// Earlier exports lack paired confidence intervals. Do not estimate them
// from the overall counts: the underlying source groups are needed.
function readGroundedChanges(report: Dict, model: string, rows: Score[], counts: Counts) {
  const trial = rows.find(row => row.label === labels.get('grounded'));
  if (!trial || !Array.isArray(report.comparisons)) return;
  const items = report.comparisons.map(dict).filter(c => c.arm === 'grounded');
  if (!items.length || items[0].paired_deltas === undefined) return;
  const item = items[0];
  ensure(items.length === 1 && item.model_id === model && item.baseline_arm === 'baseline');
  const sources = count(item, 'source_clusters', counts.samples);
  const draws = count(item, 'requested_draws', 100_000);
  const metrics = dict(item.paired_deltas);
  const changes: Change[] = [];
  const baseline = rows[0];
  for (const [key, label, numerator, denominator] of [
    ['mixed_TER', '混合错误率', trial.edits - baseline.edits, counts.tokens],
    ['term_recall', '术语召回率', trial.hits - baseline.hits, counts.terms],
    ['unspoken_insertion', '未说术语误插入率', trial.insertions - baseline.insertions, counts.opportunities],
  ] as const) {
    const metric = dict(metrics[key]);
    const valid = count(metric, 'valid_draws', draws);
    if (!denominator) {
      ensure(metric.delta === null && metric.ci95 === null && !valid);
      continue;
    }
    const delta = numerator / denominator;
    ensure(Math.abs(finite(metric.delta, -1e8) - delta) < 1e-8);
    if (valid) {
      ensure(sources >= 2);
      const bounds = key === 'mixed_TER' ? interval(metric.ci95, -1e8) : interval(metric.ci95, -1, 1);
      changes.push({ label, delta, bounds, valid });
    } else ensure(metric.ci95 === null);
  }
  return changes.length ? { sources, draws, changes } : undefined;
}

function editBreakdown(row: Dict, edits: number, prefix = '') {
  const keys = ['substitutions', 'deletions', 'insertions'].map(k => prefix + k);
  if (keys.every(k => row[k] === undefined)) return undefined;
  const parts = keys.map(k => count(row, k, edits));
  ensure(parts.reduce((a, b) => a + b, 0) === edits);
  return parts;
}

function finite(value: unknown, min = 0, max = 1e8) {
  ensure(typeof value === 'number' && Number.isFinite(value) && value >= min && value <= max);
  return value;
}

function interval(value: unknown, min = 0, max = 1e8) {
  ensure(Array.isArray(value) && value.length === 2);
  const low = finite(value[0], min, max);
  return [low, finite(value[1], low, max)];
}

const strategies = [['reference', '原流程'], ['vectorized', '音量向量化'], ['prefix', '向量化 + 语音预检']] as const;

// Accept only full, counterbalanced reports. Recompute displayed ratios and the
// decision from matched counts. Ignore all other annotations and file paths.
export function parseFrontendReport(data: unknown) {
  const report = dict(data);
  ensure(report.protocol === 'fleurs-cmn-frontend-v1' && report.split === 'cmn_hans_cn/test'
    && report.complete === true && report.samples === 945 && report.reference_chars === 35655
    && report.segments === 946 && report.sentence_clusters === 349 && report.bootstrap_draws === 10000
    && report.warmup_recordings_per_arm === 1 && report.audio_s === 11065.18
    && Number.isSafeInteger(report.seed)
    && typeof report.revision === 'string' && /^[0-9a-f]{64}$/.test(report.revision));
  const source = dict(report.data_sha256);
  ensure(source['test.tsv'] === '5734461648f816181d7dab5fc79204b18c4b9bc2cd5138225b25c72d18385d21'
    && source['test.tar.gz'] === '09d19ad18f5d7e91076880807e866cd16abd924c7052b55f71cdae91714fc166');
  const { samples, reference_chars: chars, audio_s: seconds } = report;
  const gpu = report.engine === 'whisper-cuda';
  ensure(gpu || report.engine === 'whisper-cpu');
  const arms = dict(report.arms);
  const configs = dict(report.configs);
  ensure(Object.keys(arms).length === 3 && Object.keys(configs).length === 3);
  const base = finite(dict(arms.reference).total_s, .001);
  const rows = strategies.map(([key, label]) => {
    const config = dict(configs[key]);
    ensure(config.audio_frontend === key && config.device === (gpu ? 'cuda' : 'cpu')
      && config.precision === (gpu ? 'float16' : 'int8') && config.beam_size === 5
      && config.cpu_threads === 4 && config.temperature === 0 && config.condition_on_previous_text === false
      && config.vad_filter === false && config.prompt_token_limit === 192
      && config.reuse_encoder === gpu && config.reuse_frontend === gpu && config.speech_gate === true
      && config.gate === (key === 'prefix' ? 'silero_prefix_v1' : 'silero_whole_clip_v1'));
    const row = dict(arms[key]);
    const errors = count(row, 'errors');
    const breakdown = editBreakdown(row, errors);
    const exact = count(row, 'exact', samples);
    const empty = count(row, 'empty', samples - exact);
    ensure(breakdown && breakdown[0] + breakdown[1] <= chars && empty <= breakdown[1]
      && errors >= samples - exact && (errors === 0) === (exact === samples));
    const p50 = finite(row.p50_ms, .001);
    const p95 = finite(row.p95_ms, p50);
    const total = finite(row.total_s, .001);
    const reduction = 1 - total / base;
    const rtf = total / seconds;
    const cer = errors / chars;
    ensure(Math.abs(finite(row.time_reduction, -1e8, 1) - reduction) < 1e-8
      && Math.abs(finite(row.rtf) - rtf) < 1e-8 && Math.abs(finite(row.cer) - cer) < 1e-8);
    const delta = interval(row.cer_delta_ci95, -1e8);
    const different = count(row, 'different_recordings', samples);
    if (!different) ensure(delta.every(n => n === 0));
    return { label, errors, exact, empty, breakdown, cer, p50, p95, total, rtf, reduction,
      cerCI: interval(row.cer_ci95), timeCI: interval(row.time_reduction_ci95, -1e8, 1),
      failed: count(row, 'with_failed_parts', samples), different };
  });
  ensure(rows[0].different === 0 && rows[0].timeCI.every(n => n === 0)
    && rows.every(row => row.different > 0 || (row.exact === rows[0].exact && row.empty === rows[0].empty
      && row.failed === rows[0].failed && row.cerCI.every((n, i) => n === rows[0].cerCI[i])
      && row.breakdown.every((n, i) => n === rows[0].breakdown[i]))));
  const matched = rows.every(row => row.failed === 0 && row.different === 0);
  const passed = matched && rows[2].timeCI[0] > 0 && rows[2].p95 <= rows[0].p95;
  ensure(report.outputs_match === matched && report.passed === passed);
  return { device: gpu ? 'CUDA FP16' : 'CPU INT8', samples, chars, rows, passed, matched };
}

export type FrontendReport = ReturnType<typeof parseFrontendReport>;

export function percentage(n: number, d: number) {
  return d ? (100 * n / d).toFixed(2) + '%' : '—';
}

// Only aggregates from the standalone public generator. No waveform, model,
// transcript or per-case prediction is bundled. See docs/35-local-whisper.md.
type Measurement = [edits: number, hits: number, p95Ms: number];
function example(label: string, plain: Measurement, hinted: Measurement, guarded: Measurement): Comparison {
  const row = (label: string, [edits, hits, p95Ms]: Measurement): Score =>
    ({ label, edits, hits, p95Ms, insertions: 0, missed: 0, falseAlarms: 0, failed: 0, timed: 26 });
  return { label, samples: 26, controls: 2, tokens: 330, terms: 18, opportunities: 86,
    rows: [row('普通解码', plain), row('直接提示', hinted), row('双遍校验', guarded)] };
}

export const experiments = [
  example('原始', [34, 8, 201], [38, 12, 179], [34, 8, 366]),
  example('20 dB', [35, 9, 197], [32, 12, 179], [35, 9, 348]),
  example('10 dB', [40, 8, 196], [37, 16, 184], [40, 8, 356]),
  example('0 dB', [137, 2, 212], [131, 14, 205], [131, 5, 375]),
  example('−5 dB', [221, 0, 209], [195, 9, 183], [219, 1, 364]),
];
