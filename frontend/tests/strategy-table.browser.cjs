/* Isolated strategy-table regression: no API writes or strategy execution. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {strategyFamily}=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
const out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-strategy-gradient-ui';
const id=n=>`00000000-0000-4000-8000-${String(n).padStart(12,'0')}`;
const categories=['trend','mean_reversion','support_resistance'];
const items=Array.from({length:6},(_,i)=>({id:id(i+1),strategy_key:'family-'+i,name:i===0?'Unique short strategy':`策略 ${i} · ${'Long strategy name '.repeat(i)}`,strategy_type:categories[i%categories.length],version:1,status:i%2?'active':'draft',description:'说明 Description '.repeat(i*5+1),params:{universe:{symbols:[]},risk:{max_positions:10,position_size_pct:.1},execution:{rebalance:'daily',run_at:'close'}},created_at:'2026-09-18T00:00:00Z',updated_at:'2026-09-18T00:00:00Z'}));
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});try{const context=await browser.newContext({reducedMotion:'reduce'});const errors=[];
fs.mkdirSync(out,{recursive:true});
const families = items.map(strategyFamily);
const older = {...families[0].matched_version, id:id(42), version:2, origin:'adopted'};
Object.assign(families[0], {version_count:2, matched_version_count:2, latest_version:2, origins:['adopted','unknown']});
await context.route('**/api/**', async route => {
 const req=route.request(), url=new URL(req.url()), path=url.pathname;
 assert(['GET','OPTIONS'].includes(req.method()));
 const headers={'access-control-allow-origin':base, 'access-control-allow-credentials':'true','content-type':'application/json'};
 if(req.method()==='OPTIONS') return route.fulfill({status:204, headers});
 let body={};
 if(path==='/api/strategies/families') {
  const query=url.searchParams.get('q') || '';
  let matches=families.filter(f=>f.name.toLowerCase().includes(query.toLowerCase()));
  if(query==='historical candidate') matches=[{...families[0], matched_version:older, matched_version_count:1}];
  body={items:matches, total:matches.length, total_versions:matches.reduce((n,f)=>n+f.version_count,0),
   category_counts:{trend:2,mean_reversion:2,support_resistance:2}, limit:20,offset:0};
 } else if(path==='/api/strategies/catalog') {
  body=categories.map(strategy_type=>({strategy_type,label:strategy_type,defaults:{},parameter_schema:{}}));
 } else if(path==='/api/strategies/evidence') {
  body={items:items.map((s,i)=>({strategy_id:s.id,evidence_status:i===0?'available':'missing',backtest_id:i===0?id(99):null,window_start:'2024-01-01',window_end:'2024-12-31',total_return:.1,sharpe:1.1,max_drawdown:-.12,trade_count:20,source_match:i===0?'historical':'none',source_topic_id:i===0?id(88):null,source_topic_title:'研究证据及历史来源',experiment_id:null,verification_status:null,verification_run_id:null,issues:[]}))};
 }
 await route.fulfill({status:200, headers, body:JSON.stringify(body)});
});
const page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));
for(const locale of ['zh-CN','en-US']){await page.addInitScript(value=>localStorage.setItem('quant-trading-system.locale',value),locale);for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});await page.goto(base+'/strategies');const rows=page.locator('tbody tr');await rows.nth(5).waitFor();await rows.first().getByText(locale==='zh-CN'?'同版本回测可用':'Same-version backtest available',{exact:false}).waitFor();
assert.equal(await rows.count(),6);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
const gradients=[];
for(let i=0;i<categories.length;i++){const row=rows.nth(i),cell=row.locator('td').first();const gradient=await cell.evaluate(el=>getComputedStyle(el).backgroundImage);const dot=await row.locator('td').nth(1).locator('span span').evaluate(el=>getComputedStyle(el).backgroundColor);assert(gradient.startsWith('radial-gradient('),'name cell has an upper-left gradient');assert(gradient.replace(/\s/g,'').includes(dot.replace(/\s/g,'').replace('rgb(','rgba(').replace(')',',0.28)')),'gradient uses the category color at 28% opacity');assert.equal(await row.locator('td').nth(1).evaluate(el=>getComputedStyle(el).backgroundImage),'none','category cell keeps the ordinary row background');await cell.hover();assert.equal(await cell.evaluate(el=>getComputedStyle(el).backgroundImage),gradient,'hover retains the category gradient');gradients.push(gradient);}
assert.equal(new Set(gradients).size,categories.length,'distinct categories retain distinct gradients');
if(width===1440||width===390){await page.mouse.move(0,0);await page.screenshot({path:`${out}/${locale}-${width}.png`,fullPage:true});}
const name=rows.nth(5).getByRole('button',{name:items[5].name,exact:true});await name.focus();await page.keyboard.press('Enter');const dialog=page.getByRole('dialog');await dialog.getByText(items[5].description.trim(), {exact:false}).waitFor();await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});assert.equal(await name.evaluate(el=>el===document.activeElement),true);
await page.getByRole('textbox').first().fill('Unique short strategy');await rows.nth(1).waitFor({state:'hidden'});assert.equal(await rows.count(),1);assert(await rows.first().getByRole('link',{name:locale==='zh-CN'?'创建新版本':'Create version',exact:true}).getAttribute('href'));
const remove=rows.first().getByRole('button',{name:locale==='zh-CN'?'删除策略':'Delete',exact:true});
await remove.evaluate(el=>el.scrollIntoView({block:'center',inline:'center',behavior:'instant'}));
await remove.click();await dialog.waitFor();await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});assert.equal(await page.evaluate(()=>document.body.hasAttribute('data-scroll-locked')),false);
await page.getByRole('textbox').first().fill('historical candidate');
const historical=rows.first().locator('a[href="/strategies/'+older.id+'"]');
await historical.waitFor();
assert.match(await historical.innerText(),/v2/i);
console.log(`${locale} ${width}px: category gradients, compact table, full description, filtering, keyboard preview and delete cancellation`);
}}
assert.deepEqual(errors,[]);}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
