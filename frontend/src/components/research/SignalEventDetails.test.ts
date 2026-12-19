import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import {I18nProvider} from '@/i18n/provider';
import type {SignalStudyStatistic} from '@/types/research-topics';
import {AllEventStatistics} from './SignalEventDetails';
const inference:SignalStudyStatistic={key:'signal:bullish:20',definition_key:'signal',direction:'bullish',horizon:20,primary:true,event_bearing_blocks:1,count:999,mean:.9,lower95:null,upper95:null,p_value:null,adjusted_p_value:null,rejected:null,inference_status:'insufficient',reasons:[]};
const render=(row:SignalStudyStatistic)=>renderToStaticMarkup(createElement(I18nProvider,null,createElement(AllEventStatistics,{rows:[row]})));
it('describes all valid events without substituting the inference sample or mean',()=>{
 const html=render({...inference,all_events:{count:43,mean:.04,median:.03,positive_fraction:.75}});
 expect(html).toContain('<td>43</td>');expect(html).toContain('<td>4%</td>');expect(html).toContain('<td>3%</td>');expect(html).toContain('<td>75%</td>');expect(html).not.toContain('999');expect(html).not.toContain('<td>90%</td>');
});
it('keeps unavailable historical descriptions missing instead of zero or inference values',()=>{
 const html=render(inference);expect(html.match(/<td>—<\/td>/g)).toHaveLength(4);expect(html).not.toContain('999');
});
