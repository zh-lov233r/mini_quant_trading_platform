import {ApiError} from '@/api/client';
import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import { useCallback, useEffect, useRef, useState } from 'react';

/** One request at a time; obsolete routes and hidden/terminal pages never poll. */
export function useResearchQuery<T>(fetcher: () => Promise<T>, terminal: (data: T) => boolean, enabled = true, {refreshOnVisible=false, pollMs=5000}: {refreshOnVisible?:boolean;pollMs?:number|((data:T|null)=>number)} = {}) {
  const enabledRef=useRef(enabled);enabledRef.current=enabled;
  const active = useWorkspaceActive(); const activeRef = useRef(active); activeRef.current = active;
  const [data, setData] = useState<T | null>(null); const [error, setError] = useState('');
  const [loading, setLoading] = useState(false); const generation = useRef(0); const inFlight = useRef<number | null>(null);
  const terminalRef = useRef(terminal); terminalRef.current = terminal;
  const dataRef = useRef<T | null>(null); const stopPolling = useRef(false);
  const refresh = useCallback(async () => {
    const epoch = generation.current;
    if (!enabledRef.current || inFlight.current === epoch) return;
    inFlight.current = epoch; setLoading(true);
    try { const next = await fetcher(); if (generation.current === epoch) { stopPolling.current = false; dataRef.current = next; setData(next); setError(''); } }
    catch (err) {
      if (generation.current === epoch) {
        stopPolling.current = err instanceof ApiError && (
          (err.status === 503 && !!err.code?.endsWith('_schema_missing')) || [400,403,404,413,422].includes(err.status)
        );
        setError(err instanceof Error ? err.message : String(err));
      }
    }
    finally { if (generation.current === epoch) { inFlight.current = null; setLoading(false); } }
  }, [fetcher]);
  useEffect(() => {
    const epoch = ++generation.current; dataRef.current = null; stopPolling.current = false; setData(null); setError(''); if (activeRef.current) void refresh();
    return () => { generation.current = epoch + 1; };
  }, [refresh]);
  const intervalMs = typeof pollMs === "function" ? pollMs(data) : pollMs;
  useEffect(() => {
    if (active && enabled && !document.hidden) void refresh();
  }, [refresh, active, enabled]);
  useEffect(() => {
    if (!active || !enabled) return;
    const poll = () => { if (!stopPolling.current && !document.hidden && (!dataRef.current || !terminalRef.current(dataRef.current))) void refresh(); };
    const visible = refreshOnVisible ? () => {
      if (!document.hidden && !stopPolling.current) void refresh();
    } : poll;
    const timer = window.setInterval(poll, intervalMs); document.addEventListener('visibilitychange', visible);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', visible); };
  }, [refresh, active, enabled, refreshOnVisible, intervalMs]);
  return { data, error, loading, refresh };
}
