const labels = ['音量规则', '原始模型', '增强模型'] as const;
const methods = ['energy', 'original', 'transients'] as const;
const conditions = [
  ['matched', '常规混合', 576, 288, [71, 1, 1], '混合统计白噪声、粉红噪声、合成风扇声和随时间变化的噪声。'],
  ['bursts', '突发噪声', 144, 72, [72, 59, 4], '每个窗口加入五次短促起伏。两版模型的训练窗口数相同，增强模型用间歇噪声替换了四分之一的训练噪声。'],
  ['taps', '模拟敲击', 144, 72, [72, 72, 36], '用衰减音调和噪声合成敲击声。短促的响声仍有可能被当成正常语音变化。'],
  ['sweep', '扫频声', 144, 72, [0, 72, 72], '扫频声的音高持续变化，音量相对平稳。检查模型是否会漏掉这种干扰。'],
  ['clean', '未加噪声', 24, 0, [0, 0, 0], '使用同一批中文语音的原声片段。这组只检查模型是否把正常输入误报为高噪声。'],
] as const;

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Expected object');
  return value as Record<string, unknown>;
}

function count(value: unknown, limit: number) {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0 || value > limit) {
    throw new Error('Invalid event count');
  }
  return value;
}

export function noiseReport(input?: unknown) {
  const report = input === undefined ? null : record(input);
  if (report && (report.protocol !== 'synthetic-noise-v1' || report.source_clips !== 24
    || report.seed !== 1729 || report.precision !== 'int8' || typeof report.elapsed_ms !== 'number'
    || !Number.isFinite(report.elapsed_ms) || report.elapsed_ms < 0 || report.elapsed_ms > 3600000)) {
    throw new Error('Unexpected noise experiment');
  }
  const sections = conditions.map(([id, name, total, high, missed, explanation]) => {
    const group = report && record(record(report.groups)[id]);
    const rows = methods.map((key, i) => {
      const row = group && record(group[key]);
      if (row && (row.windows !== total || row.high_noise !== high)) throw new Error('Unexpected denominator');
      const miss = row ? count(row.miss, high) : missed[i];
      const falseAlarm = row ? count(row.false_alarm, total - high) : 0;
      return { name: labels[i], miss, falseAlarm, hits: high - miss, correct: total - miss - falseAlarm };
    });
    return { id, name, explanation, rows, total, high };
  });
  return { elapsed: report ? Number(report.elapsed_ms) : null, sections };
}
