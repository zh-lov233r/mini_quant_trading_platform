import { createContext, useContext, useEffect } from 'react';
import { useRouter as useNextRouter, type NextRouter } from 'next/router';
import type { ResearchNotice } from '@/utils/researchNavigationStatus';
import type { TabRoute } from './workspaceTabState';
export interface TabContextValue {
  id: string;
  active: boolean;
  route: TabRoute;
  router: NextRouter;
  title: (value: string) => void;
  researchStatus: (value: ResearchNotice | undefined) => void;
  alias: (href: string) => void;
  dirty: (owner: string, value: boolean) => void;
  replacePage: (href: string) => Promise<boolean>;
}
export const WorkspaceTabContext = createContext<TabContextValue | null>(null);
export function useWorkspaceRouter(): NextRouter {
  const router = useNextRouter();
  return useContext(WorkspaceTabContext)?.router || router;
}
export function useWorkspaceActive() { return useContext(WorkspaceTabContext)?.active ?? true; }
export function useWorkspaceTab() { return useContext(WorkspaceTabContext); }
export function useWorkspaceDirty(owner: string, dirty: boolean) {
  const tab = useWorkspaceTab();
  const update = tab?.dirty;
  useEffect(() => { update?.(owner, dirty); return () => update?.(owner, false); }, [update, owner, dirty]);
}
export function useWorkspaceDomId() {
  const tab = useWorkspaceTab();
  return (id: string) => tab ? `${tab.id}-${id}` : id;
}
