import {useEffect, useState} from 'react';

export function readPreference(key: string) {
  try { return window.localStorage.getItem(key); } catch { return null; }
}

export function writePreference(key: string, value: string | null) {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch { /* In private browsing the current React state is still usable. */ }
}

export function usePreference<T extends string | number | boolean | object>(key: string, initial: T, valid?: (v:T)=>boolean) {
  function read(): T {
    const raw = readPreference(key);
    if (raw === null) return initial;
    try {
      const parsed = JSON.parse(raw);
      if (typeof parsed === typeof initial && (!valid || valid(parsed))) return parsed;
    } catch { return initial; }
    return initial;
  }
  const [storageKey, setStorageKey] = useState(key);
  const [value, set] = useState<T>(read);
  // Read the next scope before effects can persist the prior view under its key.
  if (storageKey !== key) {
    setStorageKey(key);
    set(read());
  }
  useEffect(() => { writePreference(key, JSON.stringify(value)); }, [key,value]);
  return [value,set] as const;
}
