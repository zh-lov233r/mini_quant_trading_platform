import { describe, expect, it } from 'vitest';
import { hrefString, nextAfterClose, restoreTabs, tabRoute } from './workspaceTabState';
describe('workspace tab identities', () => {
  it('keeps view parameters within an object but separates objects and editors', () => {
    expect(tabRoute('/research/topic-a?tab=plan')?.key).toBe(tabRoute('/research/topic-a?tab=evidence')?.key);
    expect(tabRoute('/backtests/a')?.key).not.toBe(tabRoute('/backtests/b')?.key);
    expect(tabRoute('/strategies/a')?.key).not.toBe(tabRoute('/strategies/a/edit')?.key);
    expect(tabRoute('/strategies/a/edit?branch=one')?.key).not.toBe(tabRoute('/strategies/a/edit?branch=two')?.key);
    expect(tabRoute('/research/projects/p?draft_id=a')?.key).not.toBe(tabRoute('/research/projects/p?draft_id=b')?.key);
    expect(tabRoute('/backtests?q=x&page=2')?.key).toBe('/backtests');
    expect(tabRoute('/knowledge?section=items')?.key).toBe('/knowledge');
    expect(tabRoute('/knowledge?section=config')?.key).toBe('/knowledge');
    expect(tabRoute('/research/projects/p?project_tab=strategies')?.key).toBe(tabRoute('/research/projects/p?project_tab=paper')?.key);
  });
  it('normalizes new-form seeds and redirect entrypoints', () => {
    expect(tabRoute('/research')?.key).toBe(tabRoute('/research/new')?.key);
    expect(tabRoute('/research/new?source_id=a&source_type=strategy')?.key).toBe(tabRoute('/research/new?source_type=strategy&source_id=a')?.key);
    expect(tabRoute('/strategies/new?cloneFrom=a')?.key).not.toBe(tabRoute('/strategies/new?cloneFrom=b')?.key);
    expect(tabRoute('/')?.href).toBe('/');
    expect(tabRoute('/event-risk')?.key).toBe('/event-risk');
    expect(tabRoute('/strategy-allocations')?.href).toBe('/paper-trading#allocations');
  });
  it('formats route objects without losing repeated queries or dynamic IDs', () => {
    expect(hrefString({ pathname:'/research/[topicId]',query:{topicId:'a b',tab:'plan',tag:['a','b']},hash:'result' })).toBe('/research/a%20b?tab=plan&tag=a&tag=b#result');
    expect(tabRoute('/research/a%20b?tab=plan')?.query).toEqual({topicId:'a b',tab:'plan'});
  });
  it('restores only valid, unique internal routes and does not restore arbitrary data', () => {
    const restored=restoreTabs(JSON.stringify({activeId:'b',tabs:[{id:'a',href:'/strategies',password:'ignored'},{id:'b',href:'/research/t'},{id:'c',href:'/strategies?q=x'},{id:'x',href:'//evil.test'},{id:'d',href:'/unknown'},{id:'e',href:'/research/%ZZ'}]}));
    expect(restored).toEqual({activeId:'b',tabs:[{id:'a',href:'/strategies'},{id:'b',href:'/research/t'}]});
    expect(restoreTabs('{')).toBeNull();
    expect(restoreTabs(JSON.stringify({activeId:'x',tabs:[{id:'a',href:'/dashboard'}]}))?.activeId).toBe('a');
  });
  it('chooses the right neighbor, then left, then the default landing page', () => {
    const tabs=[{id:'a'},{id:'b'},{id:'c'}];
    expect(nextAfterClose(tabs,'b')).toBe('c');
    expect(nextAfterClose(tabs,'c')).toBe('b');
    expect(nextAfterClose([{id:'a'}],'a')).toBeUndefined();
  });
});
