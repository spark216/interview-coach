import { useState } from 'react';
import { forgetAsrDraft, type SavedAsrDraft } from '../lib/pendingAudio';
import type { AsrDraftResult, RecordingResult } from '../types';

export function useDraftRecording(scope: string) {
  const [recording, setRecording] = useState<RecordingResult | null>(null);
  const [transcript, setTranscript] = useState('');
  const [restoredDraft, setRestoredDraft] = useState<AsrDraftResult | null>(null);
  const [captureVersion, setCaptureVersion] = useState(0);

  const clearStoredDraft = () => {
    if (scope) void forgetAsrDraft(scope).catch(() => undefined);
  };

  const setCapturedRecording = (next: RecordingResult | null) => {
    clearStoredDraft();
    setRestoredDraft(null);
    setRecording(next);
    setCaptureVersion(version => version + 1);
  };

  const restoreDraft = (snapshot: SavedAsrDraft) => {
    const { blob } = snapshot.recording;
    setRecording({ ...snapshot.recording, url: URL.createObjectURL(blob) });
    setRestoredDraft(snapshot.draft);
    setTranscript(current => current.trim() ? current : snapshot.transcript);
  };

  return {
    recording, transcript, setTranscript, setCapturedRecording, clearStoredDraft,
    restoreDraft, restoredDraft, panelKey: `${captureVersion}:${recording?.url ?? 'no-recording'}`,
  };
}
