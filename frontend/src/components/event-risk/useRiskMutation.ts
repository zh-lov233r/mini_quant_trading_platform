import {useRef, useState} from 'react';

/** Keep the idempotency key for retries of the same user action. */
export function useRiskMutation() {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const locked = useRef(false), request = useRef({signature: '', key: ''});
  async function run<T>(signature: string, action: (key: string) => Promise<T>): Promise<T | undefined> {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError('');
    if (request.current.signature !== signature) request.current = {signature, key: crypto.randomUUID()};
    try {return await action(request.current.key);}
    catch (e) {setError(e instanceof Error ? e.message : String(e));}
    finally {locked.current = false; setBusy(false);}
  }
  return {busy, error, run};
}
