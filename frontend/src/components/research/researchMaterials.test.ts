import {expect,it} from 'vitest';
import {imageSelectionCount,referenceKey,parameterDifferences} from './ResearchMaterials';
import {tableCell} from './ResearchDocumentEditor';
it('counts selected pages across all files and keeps strategy versions distinct by exact id',()=>{
 expect(imageSelectionCount([{kind:'file',id:'a',pages:[1,2,3,4,5]},{kind:'file',id:'b',pages:[2,3,4,5]}])).toBe(9);
 expect(referenceKey({kind:'strategy',id:'version-1'})).not.toBe(referenceKey({kind:'strategy',id:'version-2'}));
});
it('preserves table scalar types and rejects nonfinite numbers rather than changing metrics',()=>{
 expect(tableCell('0','number')).toBe(0);expect(tableCell('','number')).toBeNull();expect(tableCell('false','boolean')).toBe(false);expect(tableCell('001','string')).toBe('001');expect(()=>tableCell('Infinity','number')).toThrow();
});
it('compares selected nested parameters against current defaults without treating metadata as a rule',()=>{
 expect(parameterDifferences({signal:{left:5,right:3},risk:{stop:null},metadata:{description:'old'}},{signal:{left:3,right:3},risk:{stop:2},metadata:{description:'new'}})).toEqual([
  {path:'risk.stop',current:2,selected:null},{path:'signal.left',current:3,selected:5},
 ]);
});
