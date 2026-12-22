import {describe,expect,it} from 'vitest';
import {conversationHref,continuationHref,recentConversationIds,sourceConversationHref} from './researchNavigation';

const a='draft:00000000-0000-4000-8000-000000000001';
const b='topic:00000000-0000-4000-8000-000000000002';

describe('recent conversation identity',()=>{
  it('uses browser opening order, retains one copy and does not reorder a read',()=>{
    const visited=recentConversationIds(JSON.stringify([a]),b);
    expect(visited).toEqual([b,a]);
    expect(recentConversationIds(JSON.stringify(visited))).toEqual([b,a]);
    expect(recentConversationIds(JSON.stringify(visited),a)).toEqual([a,b]);
  });
  it('bounds the refresh request and never sends titles or malformed IDs from storage',()=>{
    const ids=Array.from({length:25},(_,index)=>`draft:00000000-0000-4000-8000-${String(index).padStart(12,'0')}`);
    expect(recentConversationIds('not-json')).toEqual([]);
    expect(recentConversationIds('{}',b)).toEqual([b]);
    expect(recentConversationIds(JSON.stringify([null,'draft:private text',42,{},...ids]))).toEqual(ids.slice(0,20));
  });
});

describe('conversation routes',()=>{
  it('starts with the selected source in either an independent conversation or the chosen project',()=>{
    expect(sourceConversationHref('strategy','s','Trend',null).query).toEqual({
      context_kind:'strategy',context_id:'s',context_title:'Trend'
    });
    expect(sourceConversationHref('backtest','b','Trend v2','p').query).toEqual({
      context_kind:'backtest',context_id:'b',context_title:'Trend v2',project_id:'p'
    });
  });
  it('keeps draft links on the intake route and opens the topic after promotion',()=>{
    const item={intake_project_id:'original',current_project_id:'new',draft_id:'draft',topic_id:null};
    expect(conversationHref(item)).toBe('/research/projects/original?draft_id=draft');
    expect(conversationHref({...item,topic_id:'promoted'})).toBe('/research/promoted');
  });
  it('carries the source without a project for independent continuations',()=>{
    expect(continuationHref('topic',null)).toEqual({pathname:'/research/new',query:{sourceTopicId:'topic'}});
    expect(continuationHref('topic','project').query).toEqual({sourceTopicId:'topic',project_id:'project'});
  });
});
