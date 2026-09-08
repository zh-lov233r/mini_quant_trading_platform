import { useCallback, useEffect, useRef, useState } from 'react';

/** One request at a time; obsolete routes and hidden/terminal pages never poll. */
export function useResearchQuery<T>(fetcher: () => Promise<T>, terminal: (data: T) => boolean, enabled = true) {
  const [data, setData] = useState<T | null>(null); const [error, setError] = useState('');
  const [loading, setLoading] = useState(false); const generation = useRef(0); const inFlight = useRef<number | null>(null);
  const terminalRef = useRef(terminal); terminalRef.current = terminal;
  const dataRef = useRef<T | null>(null);
  const refresh = useCallback(async () => {
    const epoch = generation.current;
    if (!enabled || inFlight.current === epoch) return;
    inFlight.current = epoch; setLoading(true);
    try { const next = await fetcher(); if (generation.current === epoch) { dataRef.current = next; setData(next); setError(''); } }
    catch (err) { if (generation.current === epoch) setError(err instanceof Error ? err.message : String(err)); }
    finally { if (generation.current === epoch) { inFlight.current = null; setLoading(false); } }
  }, [fetcher, enabled]);
  useEffect(() => {
    const epoch = ++generation.current; dataRef.current = null; setData(null); setError(''); void refresh();
    const poll = () => { if (!document.hidden && (!dataRef.current || !terminalRef.current(dataRef.current))) void refresh(); };
    const timer = window.setInterval(poll, 5000); document.addEventListener('visibilitychange', poll);
    return () => { generation.current = epoch + 1; window.clearInterval(timer); document.removeEventListener('visibilitychange', poll); };
  }, [refresh]);
  return { data, error, loading, refresh };
}
