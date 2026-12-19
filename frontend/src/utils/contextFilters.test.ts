import {describe,it,expect} from 'vitest';
import {contextDateRange,categoryKinds,versionKinds} from './contextFilters';
describe('context filtering',()=>{
 it('converts inclusive local dates into an exclusive UTC boundary',()=>{
  const range=contextDateRange('2026-10-01','2026-10-02');
  expect(range.valid).toBe(true);
  expect(new Date(range.created_from!).getDate()).toBe(1);
  expect(new Date(range.created_before!).getDate()).toBe(3);
  expect(new Date(range.created_before!).getHours()).toBe(0);
 });
 it('rejects reversed ranges and preserves open boundaries',()=>{
  expect(contextDateRange('2026-10-03','2026-10-01').valid).toBe(false);
  expect(contextDateRange('','').created_from).toBeUndefined();
  expect(contextDateRange('','2026-10-02').created_before).toBeDefined();
  expect(categoryKinds).not.toContain('document');expect(versionKinds).not.toContain('study');
 });
});
