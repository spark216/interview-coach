import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Icon } from './Icons';

export function RemoteAudio({ attemptId, hasAudio }: { attemptId: string; hasAudio: boolean }) {
  const [url, setUrl] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    setUrl('');
    setError('');
  }, [attemptId]);

  useEffect(() => {
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [url]);

  const load = async () => {
    setLoading(true);
    setError('');
    try {
      const blob = await api.audio(attemptId);
      if (url) URL.revokeObjectURL(url);
      setUrl(URL.createObjectURL(blob));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '录音读取失败。');
    } finally {
      setLoading(false);
    }
  };

  if (!attemptId || !hasAudio) return <p className="audio-unavailable"><Icon name="wave" size={17} />本次没有可回放的录音</p>;
  return (
    <div className="remote-audio">
      {url ? <audio controls preload="none" src={url}>当前浏览器不支持音频播放。</audio> : (
        <button className="button button-secondary" onClick={() => void load()} disabled={loading}>
          <Icon name="play" size={16} />{loading ? '正在读取录音…' : '加载并回放录音'}
        </button>
      )}
      {error && <div className="inline-error light" role="alert"><p>{error}</p><button className="text-button" onClick={() => void load()}>重试</button></div>}
    </div>
  );
}
