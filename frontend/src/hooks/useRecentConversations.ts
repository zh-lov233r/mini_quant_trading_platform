import {useEffect,useRef,useState} from 'react';
import {useWorkspaceActive} from '@/components/workspace/WorkspaceTabContext';
import {recentConversationIds} from '@/utils/researchNavigation';

export const recentConversationsKey = 'quant-trading-system.recent-conversations';

export function useRecentConversations(entryId: string | undefined) {
  const active = useWorkspaceActive();
  const [ids,setIds] = useState<string[]>([]);
  const [storageError,setStorageError] = useState(false);
  const recorded = useRef<string>();
  const landing = useRef(true);
  useEffect(() => {
    if (!active) {
      landing.current=false;
      recorded.current=undefined;
      return;
    }
    // A reload in this tab must not outrank a later visit in a different tab.
    if (entryId && landing.current) {
      const [navigation] = performance.getEntriesByType('navigation');
      if (navigation && 'type' in navigation && navigation.type==='reload' &&
          new URL(navigation.name).pathname===location.pathname) recorded.current=entryId;
      landing.current=false;
    }
    function read() {
      try {
        const stored = localStorage.getItem(recentConversationsKey);
        const opened = recorded.current!==entryId && !document.hidden ? entryId : undefined;
        const next = recentConversationIds(stored,opened);
        if(opened)recorded.current=opened;
        setIds(previous => previous.join() === next.join() ? previous : next);
        const json = JSON.stringify(next);
        if (opened && stored !== json) localStorage.setItem(recentConversationsKey,json);
        setStorageError(false);
      } catch {
        setStorageError(true);
      }
    }
    function sync(event: StorageEvent) {
      if (event.key === recentConversationsKey || event.key === null) read();
    }
    read();
    window.addEventListener('storage',sync);
    document.addEventListener('visibilitychange',read);
    return () => {
      window.removeEventListener('storage',sync);
      document.removeEventListener('visibilitychange',read);
    };
  },[entryId,active]);
  return {ids,storageError};
}
