import {it,expect} from 'vitest';
import {allocationPercentInput,allocationRatioFromInput} from './paperAllocations';
it('uses the global Paper percent input format and preserves an untouched stored ratio',()=>{
 expect(allocationPercentInput(.55)).toBe('55');
 expect(allocationPercentInput(.125)).toBe('12.5');
 expect(allocationPercentInput(.123456)).toBe('12.35');
 expect(allocationRatioFromInput('12.35',.123456)).toBe(.123456);
 expect(allocationRatioFromInput('55',.5)).toBe(.55);
});
