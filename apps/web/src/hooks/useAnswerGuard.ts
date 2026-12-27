import { useEffect } from 'react';
import { useBlocker } from 'react-router-dom';

// In-app navigation can replace the recorder without unloading the document.
export function useAnswerGuard(dirty: boolean, busy: boolean) {
  const blocker = useBlocker(({ currentLocation: from, nextLocation: to }) =>
    (dirty || busy) && (from.pathname !== to.pathname ||
      new URLSearchParams(from.search).get('question') !== new URLSearchParams(to.search).get('question')));

  useEffect(() => {
    if (blocker.state !== 'blocked') return;
    if (busy) {
      blocker.reset();
      return;
    }
    if (window.confirm('还没保存本题，离开会丢失未保存的内容。确定离开？')) blocker.proceed();
    else blocker.reset();
  }, [blocker, busy]);

  useEffect(() => {
    if (!dirty && !busy) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty, busy]);
}
