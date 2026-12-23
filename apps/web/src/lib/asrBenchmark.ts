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
};

type Counts = { samples: number; controls: number; tokens: number; terms: number; opportunities: number };
export type Comparison = Counts & { label: string; rows: Score[] };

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
    return {
      label: labels.get(arm)!,
      edits: count(value, 'token_edits'),
      hits: count(value, 'matched_term_occurrences', counts.terms),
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
  return { ...counts, rows, label: '本地报告' };
}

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
