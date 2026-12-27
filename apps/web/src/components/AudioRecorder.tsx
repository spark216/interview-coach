import { useEffect, useRef, useState } from 'react';
import type { RecordingResult } from '../types';
import { formatDuration } from '../lib/format';
import { Icon } from './Icons';

type RecorderStatus = 'idle' | 'requesting' | 'recording' | 'processing' | 'recorded';

function supportedMimeType(): string {
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
  return candidates.find((type) => MediaRecorder.isTypeSupported(type)) ?? '';
}

interface AudioRecorderProps {
  value: RecordingResult | null;
  onChange: (recording: RecordingResult | null) => void;
  disabled?: boolean;
  onCaptureChange?: (capturing: boolean) => void;
  onCaptureEnded?: (at: number) => void;
}

export function AudioRecorder({ value, onChange, disabled = false, onCaptureChange, onCaptureEnded }: AudioRecorderProps) {
  const [status, setStatus] = useState<RecorderStatus>(value ? 'recorded' : 'idle');
  const [error, setError] = useState('');
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const contextRef = useRef<AudioContext | null>(null);
  const animationRef = useRef<number>(0);
  const chunksRef = useRef<Blob[]>([]);
  const startedAtRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const mountedRef = useRef(false);
  const valueRef = useRef(value);
  const onChangeRef = useRef(onChange);
  const onCaptureEndedRef = useRef(onCaptureEnded);
  const captureEndedAt = useRef<number | null>(null);
  valueRef.current = value;
  onChangeRef.current = onChange;
  onCaptureEndedRef.current = onCaptureEnded;

  const capturing = status === 'recording' || status === 'requesting' || status === 'processing';
  useEffect(() => { onCaptureChange?.(capturing); }, [capturing, onCaptureChange]);

  const stopCapture = () => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (contextRef.current && contextRef.current.state !== 'closed') void contextRef.current.close();
    contextRef.current = null;
    cancelAnimationFrame(animationRef.current);
    if (timerRef.current) clearInterval(timerRef.current);
    timerRef.current = null;
    setLevel(0);
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (recorderRef.current?.state === 'recording') {
        recorderRef.current.onstop = null;
        recorderRef.current.stop();
      }
      streamRef.current?.getTracks().forEach((track) => track.stop());
      if (contextRef.current && contextRef.current.state !== 'closed') void contextRef.current.close();
      cancelAnimationFrame(animationRef.current);
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, []);

  useEffect(() => {
    return () => {
      if (value) URL.revokeObjectURL(value.url);
    };
  }, [value]);

  useEffect(() => {
    if (value && status === 'idle') {
      setStatus('recorded');
      setElapsed(value.durationMs);
    } else if (!value && status === 'recorded') {
      setStatus('idle');
      setElapsed(0);
      const canvas = canvasRef.current;
      canvas?.getContext('2d')?.clearRect(0, 0, canvas.width, canvas.height);
    }
  }, [value, status]);

  const drawWave = (analyser: AnalyserNode) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const samples = new Uint8Array(analyser.fftSize);
    const waveColor = getComputedStyle(canvas).getPropertyValue('--teal-bright').trim() || '#79BFC2';
    let lastLevelUpdate = 0;

    const draw = (time: number) => {
      const bounds = canvas.getBoundingClientRect();
      const ratio = window.devicePixelRatio || 1;
      const width = Math.max(1, Math.round(bounds.width * ratio));
      const height = Math.max(1, Math.round(bounds.height * ratio));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      analyser.getByteTimeDomainData(samples);
      let sumSquares = 0;
      for (const sample of samples) {
        const normalized = (sample - 128) / 128;
        sumSquares += normalized * normalized;
      }
      const rms = Math.sqrt(sumSquares / samples.length);
      if (time - lastLevelUpdate > 120) {
        setLevel(Math.min(100, Math.round(rms * 320)));
        lastLevelUpdate = time;
      }

      const context = canvas.getContext('2d');
      if (context) {
        context.clearRect(0, 0, width, height);
        context.strokeStyle = waveColor;
        context.lineWidth = Math.max(1.5, ratio * 1.5);
        context.beginPath();
        samples.forEach((sample, index) => {
          const x = (index / (samples.length - 1)) * width;
          const y = (sample / 255) * height;
          if (index === 0) context.moveTo(x, y);
          else context.lineTo(x, y);
        });
        context.stroke();
      }
      animationRef.current = requestAnimationFrame(draw);
    };
    animationRef.current = requestAnimationFrame(draw);
  };

  const start = async () => {
    setError('');
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('当前浏览器无法录音。请用 Chrome 或 Edge，或直接填写回答。');
      return;
    }
    setStatus('requesting');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
      if (!mountedRef.current) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      streamRef.current = stream;
      const context = new AudioContext();
      contextRef.current = context;
      await context.resume();
      if (!mountedRef.current) return;
      const analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.72;
      context.createMediaStreamSource(stream).connect(analyser);

      const mimeType = supportedMimeType();
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      recorderRef.current = recorder;
      chunksRef.current = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data);
      };
      recorder.onerror = () => {
        setError('录音中断，请重录。已填写的文字仍保留。');
        stopCapture();
        setStatus('idle');
      };
      recorder.onstop = () => {
        if (!mountedRef.current) return;
        stopCapture();
        const type = recorder.mimeType || mimeType || chunksRef.current[0]?.type || 'audio/webm';
        const blob = new Blob(chunksRef.current, { type });
        if (!blob.size) {
          setError('没有采集到音频数据，请检查麦克风后重试。');
          setStatus('idle');
          return;
        }
        const result = {
          blob,
          url: URL.createObjectURL(blob),
          durationMs: Date.now() - startedAtRef.current,
          mimeType: type,
        };
        onChangeRef.current(result);
        if (captureEndedAt.current !== null) onCaptureEndedRef.current?.(captureEndedAt.current);
        setElapsed(result.durationMs);
        setStatus('recorded');
      };

      startedAtRef.current = Date.now();
      captureEndedAt.current = null;
      setElapsed(0);
      recorder.start(250);
      onChangeRef.current(null);
      setStatus('recording');
      drawWave(analyser);
      timerRef.current = setInterval(() => {
        const current = Date.now() - startedAtRef.current;
        setElapsed(current);
        if (current >= 600_000 && recorder.state === 'recording') {
          setError('已录满 10 分钟，录音已停止。');
          setStatus('processing');
          captureEndedAt.current = Math.round(performance.timeOrigin + performance.now());
          recorder.stop();
          stopCapture();
        }
      }, 500);
    } catch (reason) {
      if (!mountedRef.current) return;
      stopCapture();
      setStatus('idle');
      const name = reason instanceof DOMException ? reason.name : '';
      if (name === 'NotAllowedError' || name === 'SecurityError') {
        setError('麦克风权限未开启。请在浏览器中允许录音，或直接填写回答。');
      } else if (name === 'NotFoundError' || name === 'OverconstrainedError') {
        setError('未找到麦克风。请连接设备或直接填写回答。');
      } else {
        setError(reason instanceof Error ? `无法开始录音：${reason.message}` : '无法开始录音，请检查设备后重试。');
      }
    }
  };

  const stop = () => {
    if (recorderRef.current?.state !== 'recording') return;
    setStatus('processing');
    captureEndedAt.current = Math.round(performance.timeOrigin + performance.now());
    recorderRef.current.stop();
    stopCapture();
  };

  const reset = () => {
    if (valueRef.current) onChangeRef.current(null);
    setElapsed(0);
    setError('');
    setStatus('idle');
    const canvas = canvasRef.current;
    canvas?.getContext('2d')?.clearRect(0, 0, canvas.width, canvas.height);
  };

  const live = status === 'recording';

  return <section className={'audio-recorder' + (live ? ' is-recording' : '')} aria-label="回答录音">
    <div className="recorder-bar">
      {live ? <button type="button" className="button button-record-stop" onClick={stop}>
        <Icon name="square" size={16} />停止录音
      </button> : !(disabled && value) && <button type="button" className="button button-record"
        onClick={() => void start()} disabled={disabled || capturing}>
        <Icon name="mic" size={18} />
        {status === 'processing' ? '处理中…' : status === 'requesting' ? '等待授权…' : value ? '重新录音' : '开始录音'}
      </button>}
      <div className="record-level" hidden={!live}>
        <canvas ref={canvasRef} className="waveform" aria-label="实时波形" />
        <meter aria-label="麦克风输入电平" min={0} max={100} value={level} />
      </div>
      {live && <span className="recorder-time"><i />{formatDuration(elapsed)}</span>}
      {!capturing && !value && <small>录音上限 10 分钟 · 转写上限 2 分钟</small>}
      {!capturing && value && <>
        <audio aria-label="回听本次回答" controls preload="metadata" src={value.url} />
        {!disabled && <button type="button" className="icon-button" onClick={reset} title="移除录音" aria-label="移除录音"><Icon name="close" size={17} /></button>}
      </>}
    </div>
    {error && <p className="inline-error" role="alert">{error}</p>}
  </section>;
}
