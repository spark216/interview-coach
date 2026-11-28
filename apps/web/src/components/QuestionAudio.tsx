import { useEffect, useRef, useState } from 'react';

interface QuestionAudioProps {
  src: string;
  fixture?: boolean;
  onRequested?: () => void;
  onPlaying?: () => void;
  onStopped?: () => void;
  onFailed?: () => void;
}

export function QuestionAudio({ src, fixture = false, onRequested, onPlaying, onStopped, onFailed }: QuestionAudioProps) {
  const player = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const audio = player.current;
    return () => audio?.pause();
  }, []);

  const play = async () => {
    if (!player.current) return;
    setError('');
    setPlaying(true);
    onRequested?.();
    try {
      await player.current.play();
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === 'AbortError') return;
      setPlaying(false);
      setError(fixture ? '试听音频无法播放，可以继续阅读题目。' : '暂时无法朗读，请继续阅读题目。');
      onFailed?.();
    }
  };

  const stop = () => {
    const audio = player.current;
    if (audio) {
      audio.pause();
      audio.currentTime = 0;
    }
    setPlaying(false);
  };

  return <div>
    <audio ref={player} src={src} preload="none" onPlaying={onPlaying} onEnded={stop} />
    {playing
      ? <button type="button" className="button button-ghost-dark" onClick={() => { stop(); onStopped?.(); }}>停止播放</button>
      : <button type="button" className="button button-ghost-dark" onClick={() => void play()}>{fixture ? '试听模拟音频' : '朗读题目'}</button>}
    {error && <p className="inline-error" role="alert">{error}</p>}
  </div>;
}
