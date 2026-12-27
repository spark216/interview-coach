import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import type { SessionConfig } from '../types';

export function useStartSession() {
  const navigate = useNavigate();
  const running = useRef(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState('');
  const start = async (mode: SessionConfig['mode']) => {
    if (running.current) return;
    running.current = true;
    setStarting(true);
    setError('');
    try {
      const session = await api.createSession({ mode });
      if (!session.id) throw new Error('未能开始模拟，请重试。');
      navigate(`/sessions/${encodeURIComponent(session.id)}`);
    } catch (reason) {
      running.current = false;
      setStarting(false);
      setError(reason instanceof Error ? reason.message : '未能开始模拟，请重试。');
    }
  };
  return { start, starting, error };
}
