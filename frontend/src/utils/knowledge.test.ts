import {describe,it,expect} from 'vitest';
import {parseKnowledgePages,knowledgeBlockReason,historyCandidateSelectable} from './knowledge';

describe('explicit knowledge page selection',()=>{
 it('allows fresh and stale research while excluding queued, extracted and protected sources',()=>{
  expect((['unprocessed','stale','queued','extracted','protected'] as const).map(historyCandidateSelectable)).toEqual([true,true,false,false,false]);
 });
 it('accepts at most eight distinct available pages and never expands an empty selection',()=>{
  expect(parseKnowledgePages('',20)).toEqual([]);
  expect(parseKnowledgePages('8, 2,1',8)).toEqual([1,2,8]);
  for(const text of ['1,1','0','-1','1.2','1e2','1,','9','1,2,3,4,5,6,7,8,9'])expect(parseKnowledgePages(text,8)).toBeNull();
  expect(parseKnowledgePages('3',null)).toEqual([3]);
 });
 it('explains budget pauses in both locales without concealing an unknown backend reason',()=>{
  expect(knowledgeBlockReason('ai_token_usage_unknown','zh-CN')).toContain('未知');
  expect(knowledgeBlockReason('ai_budget_exhausted','en-US')).toContain('job');
  expect(knowledgeBlockReason('new_reason','en-US')).toBe('new_reason');
 });
});
