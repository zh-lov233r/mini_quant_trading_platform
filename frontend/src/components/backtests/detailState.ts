import {createContext, useContext, useEffect, useRef} from 'react';
import {readPreference, writePreference} from '@/components/workspace/preferences';
import {BACKTEST_REVIEW_TABS, DEFAULT_BACKTEST_REVIEW_TAB, type BacktestReviewTab} from '@/utils/backtestReviewTabs';

export const DetailKey = createContext('');
export const useDetailKey = () => useContext(DetailKey);

export function useReviewSection(key:string, previous?:BacktestReviewTab) {
  const stored = readPreference(key+'.section');
  return previous ?? BACKTEST_REVIEW_TABS.find(t=>t===stored) ?? DEFAULT_BACKTEST_REVIEW_TAB;
}

// Keep the requested position until asynchronous charts and tables have occupied their space.
export function useSavedScroll(key:string, enabled=true) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const el=ref.current;
    if(!el || !enabled || !key) return;
    const [x,y]=(readPreference(key+'.scroll')||'0,0').split(',').map(Number);
    let restoring=Number.isFinite(x)&&Number.isFinite(y)&&!!(x||y);
    function restore(){
      if(!el || !restoring || !el.clientHeight) return;
      el.scrollTo(x,y);
      if(Math.abs(el.scrollLeft-x)<1 && Math.abs(el.scrollTop-y)<1) restoring=false;
    }
    const observer=new ResizeObserver(restore);
    const watch=()=>{for(const node of Array.from(el.children))observer.observe(node);restore();};
    const changes=new MutationObserver(watch);
    changes.observe(el,{childList:true});
    observer.observe(el);
    watch();
    const cancel=()=>{restoring=false};
    const save=()=>{
      if(!restoring && el.clientHeight) writePreference(key+'.scroll',`${el.scrollLeft},${el.scrollTop}`);
    };
    el.addEventListener('scroll',save);
    el.addEventListener('wheel',cancel);
    el.addEventListener('pointerdown',cancel);
    el.addEventListener('keydown',cancel);
    return ()=>{
      observer.disconnect();changes.disconnect();
      el.removeEventListener('scroll',save);
      el.removeEventListener('wheel',cancel);
      el.removeEventListener('pointerdown',cancel);
      el.removeEventListener('keydown',cancel);
    };
  },[key,enabled]);
  return ref;
}
