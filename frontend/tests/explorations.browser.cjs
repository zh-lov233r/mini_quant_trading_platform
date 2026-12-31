const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {base,install}=require('./fixtures/research-workspace.cjs');

function dateBox(el) {
  const [start,end]=el.querySelectorAll('time');
  const first=start.getBoundingClientRect(),last=end.getBoundingClientRect();
  return {left:first.left,right:last.right,oneLine:first.top===last.top &&
    start.getClientRects().length===1 && end.getClientRects().length===1};
}

async function checkJoinedMenu(page,side) {
  const menu=page.getByRole('listbox');
  await menu.locator('[role=option]:focus').waitFor();
  // Radix mounts the menu offscreen before measuring the available space.
  await page.waitForFunction(()=>{
    const m=document.querySelector('[role=listbox]');
    const f=document.querySelector('[role=combobox][aria-expanded=true]').getBoundingClientRect();
    const box=m.getBoundingClientRect();
    return m.dataset.side==='bottom' ? Math.abs(f.bottom-box.top-1)<1 : Math.abs(box.bottom-f.top-1)<1;
  });
  const trigger=page.locator('button[role=combobox][aria-expanded=true]');
  assert.equal(await menu.getAttribute('data-side'),side);
  const [field,options]=await Promise.all([trigger.boundingBox(),menu.boundingBox()]);
  const below=side==='bottom';
  assert.ok(Math.abs(field.x-options.x)<1 && Math.abs(field.width-options.width)<1);
  const overlap=below ? field.y+field.height-options.y : options.y+options.height-field.y;
  assert.ok(overlap>0 && overlap<2);
  const corners=el=>[getComputedStyle(el).borderTopLeftRadius,getComputedStyle(el).borderBottomLeftRadius];
  assert.deepEqual(await (below?trigger:menu).evaluate(corners),['10px','0px']);
  assert.deepEqual(await (below?menu:trigger).evaluate(corners),['0px','10px']);
}

test('archive filters join the menu above or below and support keyboard selection and reset',async()=>{
  const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
  try{
    const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce'});
    const rows=['support_resistance','trend'].map((strategy,i)=>({
      id:String(i),title:'Sample '+i,strategy,status:'completed',source:'platform',decision:'pending',
      origins:[{batch:'Run '+i,name:'Sample '+i}],params:{},metrics:{},
      conditions:{start:'2018-01-01',end:i?'2026-12-18':'2022-12-31',commission:1,slippage:2,minimum:0},
    }));
    const {page,errors}=await install(context,{handle:({p})=>p==='/api/research/explorations'?rows:undefined});
    await page.goto(base+'/research/explorations');
    const second=page.getByText('Sample 1',{exact:true});
    await second.waitFor();
    const filter=name=>page.getByRole('combobox',{name,exact:true});
    for(const name of ['策略','创建来源','研究批次','回测区间','佣金 / 滑点 · 最低佣金','评估状态']){
      assert.equal(await filter(name).evaluate(el=>getComputedStyle(el).borderRadius),'10px');
    }
    const strategy=filter('策略');
    await strategy.press('Space');
    await checkJoinedMenu(page,'bottom');
    const menu=page.getByRole('listbox');
    await page.keyboard.press('ArrowDown');
    await menu.locator('[role=option]:focus').filter({hasText:'支撑 / 压力区域'}).waitFor();
    await page.keyboard.press('Enter');
    await second.waitFor({state:'hidden'});
    assert.equal(await strategy.innerText(),'支撑 / 压力区域');
    await page.getByRole('button',{name:'清空筛选',exact:true}).click();
    await second.waitFor();
    assert.equal(await strategy.innerText(),'全部');
    const dates=filter('回测区间');
    await dates.press('Space');
    await checkJoinedMenu(page,'bottom');
    const chosen=menu.locator('[role=option]:focus');
    const [outline,background]=await chosen.evaluate(el=>[getComputedStyle(el).outlineStyle,getComputedStyle(el).backgroundColor]);
    assert.equal(outline,'none');
    assert.notEqual(background,'rgba(0, 0, 0, 0)');
    assert.match(await chosen.innerText(),/✓/);
    const range=menu.getByRole('option',{name:'2018-01-01 → 2022-12-31'});
    const option=await range.evaluate(dateBox);
    assert.ok(option.oneLine);
    await range.click();
    await second.waitFor({state:'hidden'});
    const field=await dates.evaluate(dateBox);
    assert.ok(field.oneLine && Math.abs(field.left-option.left)<1);
    assert.ok(field.right<=(await dates.locator('svg').boundingBox()).x);
    const status=filter('评估状态');
    // Keep the trigger in view with less than one option below it. Playwright
    // would otherwise scroll an offscreen trigger toward the viewport center.
    const rect=await status.boundingBox();
    await page.setViewportSize({width:1440,height:Math.ceil(rect.y+rect.height+24)});
    await status.click();
    await checkJoinedMenu(page,'top');
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
    assert.equal(await status.evaluate(el=>getComputedStyle(el).borderRadius),'10px');
    assert.deepEqual(errors,[]);
  }finally{await browser.close();}
});

test('the archive isolates expired rejections and opens a replacement outside the current batch',async()=>{
  const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
  try{
    const context=await browser.newContext({viewport:{width:1280,height:820},reducedMotion:'reduce'});
    const rows=['Original','Control','New'].map((title,i)=>({
      id:title,key:title,status:'completed',strategy:'support_resistance',source:'srlab',title,
      decision:i===2?'baseline':'reject',stale:i===0,audit:i===0?{superseded_by:'New'}:{},
      origins:[{name:title,batch:i?'current':'old',path:title+'/results.json'}],params:{},
      screening:{decision:i===2?'baseline':'reject',reason:'Limits',source:'srlab',evidence:title+'/report.html#test-'+i},
      conditions:{start:'2020-01-01',end:'2025-12-31',commission:1,slippage:5,minimum:0},
      metrics:i===2?{win:.42,payoff:3.1,util:.23}:i===1?{win:.35,payoff:3.5,util:.18}:{},
    }));
    const {page,errors}=await install(context,{handle:({p})=>p==='/api/research/explorations'?rows:undefined});
    await page.goto(base+'/research/explorations');
    const filter=async(name,value)=>{
      await page.getByRole('combobox',{name,exact:true}).click();
      await page.getByRole('option',{name:value,exact:true}).click();
    };
    const table=page.getByRole('table');
    const first=table.locator('tbody tr').first();
    await table.getByText('历史结论 已淘汰',{exact:false}).waitFor();
    await page.setViewportSize({width:1280,height:720});
    const bounds=await first.evaluate(row=>{
      const pane=row.closest('table').parentElement;
      const button=row.querySelector('button').getBoundingClientRect();
      const box=pane.getBoundingClientRect();
      return [button.left>=box.left,button.right<=box.right,pane.scrollLeft];
    });
    assert.deepEqual(bounds,[true,true,0]);
    await filter('排序指标','胜率');
    assert.match(await first.innerText(),/New/);
    for(const value of ['42.00%','3.10','23.00%'])await first.getByText(value,{exact:true}).waitFor();
    await filter('排序指标','盈亏比');
    assert.match(await first.innerText(),/Control/);
    await filter('评估状态','已淘汰');
    assert.equal(await table.locator('tbody tr').count(),1);
    assert.match(await first.innerText(),/Control/);
    await page.getByRole('button',{name:'清空筛选',exact:true}).click();
    await filter('研究批次','old');
    await first.getByRole('button',{name:'查看',exact:true}).click();
    const report=page.getByRole('link',{name:/打开研究报告/});
    assert.match(await report.getAttribute('href'),/\/api\/research\/explorations\/Original\/report#test-0$/);
    await page.getByRole('button',{name:'查看新版复测'}).click();
    await page.getByText('参数与依据 · New',{exact:true}).waitFor();
    assert.match(await first.innerText(),/New/);
    assert.deepEqual(errors,[]);
  }finally{await browser.close();}
});
