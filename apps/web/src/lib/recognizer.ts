import type { AsrEngine } from '../types';

// Tab memory only. A new visit always starts with the configured default.
let selected: AsrEngine = 'sensevoice';

export function preferredEngine() { return selected; }
export function chooseEngine(engine: AsrEngine) { selected = engine; }

export function recognizerLabel(version?: string) {
  if (version === 'sensevoice-small-cpu-int8-v1') return 'SenseVoice Small · CPU INT8';
  const match = /^faster-whisper-(cuda|cpu)-(float16|int8_float16|float32|int8)-context-v[23]$/.exec(version ?? '');
  if (!match) return '';
  const precision = match[2].replace('float', 'fp').replace('_', '/').toUpperCase();
  return `Whisper · ${match[1] === 'cuda' ? 'GPU' : 'CPU'} ${precision}`;
}
