type VoiceMode = 'fixture' | 'server-experiment';
type Mark = 'answerStopped' | 'answerConfirmed' | 'questionShown' | 'playRequested' | 'playing' | 'playbackStopped';

interface VoiceTiming {
  mode: VoiceMode;
  marks: Partial<Record<Mark, number>>;
  failedPlaybacks: number;
  routing?: string;
}

const prefix = 'retest-voice-timing:';

export function voiceClock() {
  return Math.round(performance.timeOrigin + performance.now());
}

function read(sessionId: string): VoiceTiming | null {
  try {
    const data = JSON.parse(sessionStorage.getItem(prefix + sessionId) ?? 'null') as VoiceTiming | null;
    return data?.marks && (data.mode === 'fixture' || data.mode === 'server-experiment') ? data : null;
  } catch {
    return null;
  }
}

export function clearVoiceTiming(sessionId: string) {
  try { sessionStorage.removeItem(prefix + sessionId); } catch { /* browser storage is optional */ }
}

export function markVoiceTiming(sessionId: string, mode: VoiceMode, mark: Mark | 'playbackFailed', at = voiceClock(), routing?: string) {
  const timing = read(sessionId) ?? { mode, marks: {}, failedPlaybacks: 0 };
  if (timing.mode !== mode) return;
  if (mark === 'playbackFailed') {
    timing.failedPlaybacks += 1;
  } else if (mark === 'playRequested' && timing.marks.playing === undefined) {
    timing.marks[mark] = at;
  } else {
    timing.marks[mark] ??= at;
  }
  if (mark === 'questionShown') timing.routing ??= routing;
  try { sessionStorage.setItem(prefix + sessionId, JSON.stringify(timing)); } catch { /* browser storage is optional */ }
}

export function voiceTimingReport(sessionId: string) {
  const timing = read(sessionId);
  if (!timing) return null;
  const { marks } = timing;
  const interval = (start: Mark, end: Mark) => {
    const from = marks[start];
    const to = marks[end];
    return from !== undefined && to !== undefined && to >= from ? to - from : null;
  };
  return {
    schema: 'retest-voice-timing-v1', session_id: sessionId, mode: timing.mode,
    routing: timing.routing ?? 'unknown',
    playback_started: marks.playing !== undefined,
    playback_stopped: marks.playbackStopped !== undefined,
    failed_playbacks: timing.failedPlaybacks,
    ms: {
      answer_stop_to_playing: interval('answerStopped', 'playing'),
      answer_confirm_to_playing: interval('answerConfirmed', 'playing'),
      question_shown_to_play_request: interval('questionShown', 'playRequested'),
      play_request_to_playing: interval('playRequested', 'playing'),
    },
  };
}

export function downloadVoiceTiming(report: NonNullable<ReturnType<typeof voiceTimingReport>>) {
  const blob = new Blob([JSON.stringify(report, null, 2) + '\n'], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `retest-voice-${report.session_id}.json`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
