/* Context and document acceptance. All APIs are intercepted; no database/model writes. */
const {test}=require('node:test');const assert=require('node:assert/strict');const {chromium}=require('playwright');const fs=require('node:fs');const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000',out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-research-context-ui';
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/gAAAAABJRU5ErkJggg==','base64');
test('context survives first-send retry, document conflicts preserve edits, and drawers retain chat at all widths',async()=>{
 fs.mkdirSync(out,{recursive:true});const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{for(const locale of ['zh-CN','en-US']){
 const zh=locale==='zh-CN',context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'}),errors=[],writes=[];let refs=[],revision=0,failStart=true,hasArtifact=false,conflict=true,visualAllowed=true;
 const draft={id:F.id(750),project_id:F.project.id,current_project_id:null,codex_promoted:false,source_topic_id:null,revision:1,research_kind:null,subjects:[],initial_text:'Review attached materials',proposal:null,topic_id:null,initial_turn_id:null,handoff_status:'intake',handoff_error:null,created_at:F.now,updated_at:F.now};
 const strategy={reference:{kind:'strategy',id:F.strategy.id},title:'Alpha configuration · v2',status:'ready',strategy_type:'mean_reversion',version:2,description:'A bounded strategy description.',summary:{version:2,params:{window:20}}},files=new Map();
 let doc={id:F.id(760),kind:'markdown',title:'Context findings',revision:1,current_revision:1,content:'# Evidence\n\nOriginal findings',sources:[strategy.reference],language:null,created_by:'codex',turn_id:F.id(751),created_at:F.now,editable:true};const versions=new Map([[1,{...doc}]]);
 const item=ref=>ref.kind==='file'?{reference:ref,title:files.get(ref.id)?.filename||ref.id,status:'ready',summary:{}}:ref.kind==='document'?{reference:ref,title:doc.title,status:'ready',summary:{kind:'markdown'}}:{...strategy,reference:ref};
 await context.addInitScript(value=>localStorage.setItem('quant-trading-system.locale',value),locale);
 await context.route('**/api/**',async route=>{
  const req=route.request(),url=new URL(req.url()),p=url.pathname,method=req.method(),raw=req.postData()||'',input=raw&&req.headers()['content-type']?.includes('application/json')?JSON.parse(raw):{};
  const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,PUT,PATCH,OPTIONS','content-type':'application/json'};
  if(method==='OPTIONS')return route.fulfill({status:204,headers});if(method!=='GET')writes.push({p,input,key:req.headers()['idempotency-key']});
  if(p.endsWith('/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
  let body,status=200;
  if(p==='/api/research/context-files'&&method==='POST'){assert(req.headers()['content-type'].includes('multipart/form-data; boundary='));const name=/filename="([^"]+)"/.exec(raw)?.[1]||'notes.txt',id=F.id(800+files.size),kind=name.endsWith('.pdf')?'pdf':name.endsWith('.png')?'image':'text';body={id,filename:name,kind,media_type:kind==='image'?'image/png':kind==='pdf'?'application/pdf':'text/plain',size_bytes:30,sha256:'a'.repeat(64),status:'ready',metadata:{page_count:kind==='pdf'?3:1,text_available:kind==='text',width:1,height:1},created_at:F.now,expires_at:null};files.set(id,body);}
  else if(p.includes('/context-files/')){const id=p.split('/')[4];if(p.includes('/pages/'))return route.fulfill({status:200,headers:{...headers,'content-type':'image/png'},body:png});body=p.endsWith('/content')?{file_id:id,kind:files.get(id)?.kind||'text',offset:0,total:2,text:'Attached reference text\nCost assumptions',next_offset:null}:files.get(id);}
  else if(p==='/api/research/context/objects')body={items:[strategy],total:1,offset:0,limit:20};
  else if(p.match(/\/context\/draft\/[^/]+$/)){if(method==='PUT'){assert.equal(input.revision,revision);refs=input.references;revision++;}body={scope_kind:'draft',scope_id:draft.id,revision,items:refs.map(item),documents:hasArtifact?[{id:doc.id,kind:'markdown',title:doc.title,revision:doc.revision,status:'ready',reference:{kind:'document',id:doc.id,revision:doc.revision}}]:[]};}
  else if(p.endsWith('/documents')&&method==='POST'){doc={...doc,...input,id:F.id(doc.kind==='table'?762:761),revision:1,current_revision:1};versions.clear();versions.set(1,{...doc});body=doc;}
  else if(p.includes('/documents/')){if(method==='PUT'){if(conflict){conflict=false;doc={...doc,revision:2,current_revision:2,content:'Updated remotely'};versions.set(2,{...doc});status=409;body={detail:'revision_conflict'};}else{assert.equal(input.base_revision,2);doc={...doc,...input,revision:3,current_revision:3};versions.set(3,{...doc});body=doc;}}else body={...(versions.get(Number(url.searchParams.get('revision')))||doc),current_revision:doc.revision};}
  else if(p.endsWith('/read'))body={reference:input.reference,content:strategy.summary};
  else if(p==='/api/research/codex/status')body={...F.codexStatus,authenticated:true,models:F.codexStatus.models.map(model=>({...model,inputModalities:visualAllowed?['text','image']:['text']}))};
  else if(p.endsWith('/projects/start')){if(failStart){failStart=false;status=503;body={detail:'Lost start response'};}else{refs=input.context_references;revision=1;body={project_id:F.project.id,draft_id:draft.id,turn_id:F.id(751)};}}
  else if(p.endsWith(`/drafts/${draft.id}/workspace`))body={draft,conversation_id:F.project.id,conversation_kind:'project',chat:{...F.chatState,current_turn:null}};
  else if(p.endsWith(`/drafts/${draft.id}/messages`)){if(method==='POST'){assert.deepEqual(input.context_references,refs);assert.equal(input.context_revision,revision);hasArtifact=true;body={id:F.id(752),status:'queued'};}else body={items:[{id:F.id(751),status:'completed',kind:'chat',user_text:draft.initial_text,assistant_text:'Reviewed attached materials.',context_references:refs,artifacts:hasArtifact?[{reference:{kind:'document',id:doc.id,revision:1},title:doc.title,status:'ready',summary:{kind:'markdown'}}]:[],usage:null}],total:1,limit:10,offset:0};}
  else if(p.endsWith('/drafts'))body={items:[draft],total:1,limit:20,offset:0};
  else body=F.response(url);
  return route.fulfill({status,headers,body:JSON.stringify(body)});
 });
 const page=await context.newPage();page.setDefaultTimeout(20000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error'&&!/503|409/.test(m.text()))errors.push(m.text());});
 await page.goto(`${base}/research/new`);const question=page.locator('[data-workspace-tab]:not([hidden]) [id$=research-question]');await page.getByText(zh?'账号与模型已就绪':'Account and model are ready',{exact:true}).waitFor();await question.fill('Review attached materials @');await page.getByRole('dialog').waitFor();const searchInput=page.getByRole('textbox',{name:zh?'搜索参考材料':'Search reference materials',exact:true});await page.waitForFunction(()=>document.activeElement?.getAttribute('placeholder')?.includes('Search name')||document.activeElement?.getAttribute('placeholder')?.includes('搜索名称'));assert(await searchInput.evaluate(el=>el===document.activeElement));await page.keyboard.type('Alpha');assert.equal(await searchInput.inputValue(),'Alpha');const alpha=page.getByRole('list',{name:zh?'搜索参考材料':'Search reference materials',exact:true}).getByRole('listitem').filter({hasText:'Alpha configuration'});await alpha.waitFor();await alpha.getByRole('button',{name:zh?'添加':'Add',exact:true}).focus();await page.keyboard.press('Enter');await alpha.getByRole('button',{name:zh?'移除':'Remove',exact:true}).waitFor();await page.getByRole('button',{name:zh?'关闭':'Close',exact:true}).click();
 await page.locator('input[type=file]').setInputFiles({name:'notes.txt',mimeType:'text/plain',buffer:Buffer.from('Evidence')});await page.getByRole('button',{name:/notes.txt/}).first().waitFor();
 const drag=await page.evaluateHandle(()=>{const transfer=new DataTransfer();transfer.items.add(new File(['scan fixture'],'scan.pdf',{type:'application/pdf'}));return transfer;});await question.dispatchEvent('drop',{dataTransfer:drag});await page.getByRole('button',{name:/scan.pdf/}).first().waitFor();await page.getByRole('button',{name:/scan.pdf/}).first().click();const dialog=page.getByRole('dialog');await dialog.getByRole('spinbutton',{name:zh?'页码':'Page',exact:true}).fill('2');await dialog.getByRole('checkbox').click();await page.waitForFunction(()=>document.querySelector('[role=dialog] input[type=checkbox]')?.checked);await page.getByRole('button',{name:zh?'关闭':'Close',exact:true}).click();
 await question.evaluate(el=>{const data=new DataTransfer();data.items.add(new File(['paste fixture'],'clipboard.png',{type:'image/png'}));el.dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));});await page.getByRole('button',{name:/clipboard.png/}).first().waitFor();
 assert.equal(writes.filter(request=>request.p.endsWith('/projects/start')).length,0,'Uploads do not create projects');await page.reload();await page.getByRole('button',{name:/notes.txt/}).first().waitFor();assert((await question.inputValue()).startsWith('Review attached materials'));
 const send=page.getByRole('button',{name:zh?'发送并开始讨论':'Send and start discussion',exact:true});visualAllowed=false;await page.reload();await page.getByText(zh?'当前模型不支持图片，请修改选页或模型配置。':'This model does not support images. Change the selected pages or model configuration.',{exact:true}).waitFor();assert(await send.isDisabled());visualAllowed=true;await page.reload();await send.click();await page.getByRole('alert').filter({hasText:'Lost start response'}).waitFor();await page.reload();await send.click();await page.waitForURL(`**/research/projects/${F.project.id}?draft_id=${draft.id}`);await page.getByText('Reviewed attached materials.',{exact:true}).waitFor();
 const starts=writes.filter(request=>request.p.endsWith('/projects/start'));assert.equal(starts.length,2);assert.equal(starts[0].key,starts[1].key);assert.equal(starts[1].input.context_references.length,4);assert(starts[1].input.context_references.some(ref=>ref.pages?.includes(2)));
 const composer=page.locator('[data-workspace-tab]:not([hidden]) [id$=research-discussion-body] textarea');await composer.fill('Create a research note');await page.getByRole('button',{name:zh?'发送':'Send',exact:true}).click();await page.getByRole('button',{name:/Context findings/}).first().waitFor();await composer.fill('Keep this unsent question');await page.getByRole('button',{name:/Context findings/}).first().click();await page.getByRole('button',{name:zh?'编辑':'Edit',exact:true}).click();const editor=page.getByRole('dialog').getByRole('textbox',{name:zh?'研究文档':'Research document',exact:true});await editor.fill('# My local edits');await page.getByRole('button',{name:zh?'保存新修订':'Save new revision',exact:true}).click();await page.getByRole('alert').filter({hasText:zh?'未保存的编辑仍保留':'unsaved edits are preserved'}).waitFor();assert.equal(await editor.inputValue(),'# My local edits');await page.getByRole('button',{name:zh?'查看最新修订':'View latest revision',exact:true}).click();await page.getByRole('button',{name:zh?'已审阅，以此版本为基础保存我的修改':'Reviewed: use this revision as the base for my edits'}).click();await page.getByRole('button',{name:zh?'保存新修订':'Save new revision',exact:true}).click();await page.getByText('My local edits',{exact:true}).waitFor();
 for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});await page.waitForFunction(expectedInline=>{const panel=document.querySelector('[role=dialog]'),bounds=panel?.getBoundingClientRect();return !!panel&&panel.className.includes('inlineDrawer')===expectedInline&&Math.abs(bounds.bottom-innerHeight)<1&&(expectedInline?bounds.top>0:Math.abs(bounds.top)<1)&&document.documentElement.scrollWidth<=innerWidth+1;},width>=1280);await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));const geometry=await page.evaluate(()=>({width:innerWidth,height:innerHeight,bodyHeight:document.body.scrollHeight,documentHeight:document.documentElement.scrollHeight,scrollY}));assert(geometry.documentHeight<=geometry.height+1,JSON.stringify(geometry));assert.equal(geometry.scrollY,0,JSON.stringify(geometry));assert.equal(await page.getByRole('dialog').count(),1);assert.equal(await page.locator('[data-workspace-tab]:not([hidden]) [id^=workspace-sidebar-]').count(),1);await page.screenshot({path:`${out}/${locale}-${width}-artifact.png`,fullPage:false});}
 await page.getByRole('button',{name:zh?'关闭':'Close',exact:true}).click();assert.equal(await composer.inputValue(),'Keep this unsent question');await page.getByRole('button',{name:/Context findings/}).first().click();await page.getByText('Original findings',{exact:true}).waitFor();await page.getByRole('button',{name:zh?'关闭':'Close',exact:true}).click();await page.reload();await page.waitForFunction(()=>document.querySelector('[data-workspace-tab]:not([hidden]) [id$=research-discussion-body] textarea')?.value==='Keep this unsent question');
 await page.getByRole('button',{name:/^(研究报告|Research reports)/}).click();await page.getByRole('button',{name:zh?'创建研究笔记':'Create research note',exact:true}).click();await page.getByRole('dialog').getByRole('textbox',{name:zh?'标题':'Title',exact:true}).fill('Typed evidence');await page.getByRole('dialog').getByRole('combobox',{name:zh?'研究文档':'Research document',exact:true}).click();
 await page.getByRole('option',{name:zh?'结构化表格':'Structured table',exact:true}).click();
 await page.getByRole('combobox',{name:zh?'列类型':'Column type',exact:true}).click();
 await page.getByRole('option',{name:zh?'数字':'Number',exact:true}).click();
 await page.getByRole('spinbutton',{name:'Column 1 1',exact:true}).fill('0');await page.getByRole('button',{name:zh?'保存新修订':'Save new revision',exact:true}).click();await page.getByRole('dialog').getByRole('cell',{name:'0',exact:true}).waitFor();await page.getByRole('button',{name:zh?'关闭':'Close',exact:true}).click();
 await page.getByRole('button',{name:/^(研究报告|Research reports)/}).click();await page.getByRole('button',{name:zh?'创建研究笔记':'Create research note',exact:true}).click();await page.getByRole('dialog').getByRole('textbox',{name:zh?'标题':'Title',exact:true}).fill('Signal code draft');await page.getByRole('dialog').getByRole('combobox',{name:zh?'研究文档':'Research document',exact:true}).click();
 await page.getByRole('option',{name:zh?'代码草稿':'Code draft',exact:true}).click();
 await page.getByRole('textbox',{name:zh?'代码语言':'Code language',exact:true}).fill('python');await page.getByRole('dialog').getByRole('textbox',{name:zh?'研究文档':'Research document',exact:true}).fill('def signal(history):\n    return history[-1]');await page.getByRole('button',{name:zh?'保存新修订':'Save new revision',exact:true}).click();await page.getByText('def signal(history): return history[-1]',{exact:true}).waitFor();assert(writes.some(request=>request.p.endsWith('/documents')&&request.input.kind==='table'&&request.input.content.rows[0].column_1===0));assert(writes.some(request=>request.p.endsWith('/documents')&&request.input.kind==='code'&&request.input.language==='python'));
 assert(!writes.some(request=>/approve|adopt|engineering/.test(request.p)));assert.deepEqual(errors,[]);await context.close();
 }}finally{await browser.close();}
 fs.writeFileSync(`${out}/result.json`,JSON.stringify({passed:true,locales:['zh-CN','en-US'],widths:[1440,1024,390],realWrites:0},null,2));
});

test('compact picker preserves browsing, applies category colors, and retries reference updates without duplicate writes',async()=>{
 fs.mkdirSync(out,{recursive:true});const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 const categories=[
  ['trend','趋势跟随','Trend Following','45, 212, 191'],['mean_reversion','均值回归','Mean Reversion','167, 139, 250'],
  ['momentum_breakout','动量突破','Momentum Breakout','251, 191, 36'],['island_reversal','岛形反转底','Island Reversal Bottom','251, 113, 133'],
  ['double_bottom','双底形态','Double Bottom','56, 189, 248'],['head_shoulders_bottom','头肩底','Head And Shoulders Bottom','129, 140, 248'],
  ['rounded_bottom','圆弧底','Rounded Bottom','52, 211, 153'],['v_reversal','V 型反转','V Reversal','244, 114, 182'],
  ['support_resistance','支撑 / 压力区域','Support / Resistance Zones','251, 146, 60']
 ];
 const kinds=[['strategy_type','策略类型','Strategy type'],['strategy','策略配置版本','Strategy configuration version'],['backtest','回测结果','Backtest result'],['plan','研究方案','Research plan'],['analysis','分析结论','Analysis conclusion'],['study','比较与统计报告','Comparison and statistical report'],['document','研究文档','Research document']];
 try{for(const locale of ['zh-CN','en-US']){
  const zh=locale==='zh-CN',context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'}),writes=[],errors=[];
  const strategies=Array.from({length:22},(_,i)=>({
   reference:{kind:'strategy',id:F.id(900+i)},title:`Alpha ${String(i).padStart(2,'0')} ${i===8?'Long title '.repeat(12):'configuration'}`,
   status:i===19?'unavailable':'ready',unavailable_reason:i===19?'Source archived':null,strategy_type:categories[i%9][0],version:i>=20?2:1,
   description:i===9?null:'Research description with scope, sample conditions and limitations. '.repeat(4).slice(0,240),summary:{truncated:true,internal_payload:'TECHNICAL_CONTEXT_SHOULD_NOT_RENDER'}
  }));
  strategies[9].strategy_type='future_strategy';strategies[19]={...strategies[19],title:strategies[19].reference.id,strategy_type:null,version:null,description:null};
  const otherItems=kinds.filter(([kind])=>kind!=='strategy').map(([kind],i)=>({reference:kind==='strategy_type'?{kind,strategy_type:'trend'}:{kind,id:F.id(940+i),revision:1},title:`Fixture ${kind}`,status:'ready',strategy_type:kind==='strategy_type'?'trend':null,version:kind==='strategy_type'?null:1,description:null,summary:{internal_payload:'TECHNICAL_CONTEXT_SHOULD_NOT_RENDER'}}));
  const currentDocument=otherItems.find(item=>item.reference.kind==='document');currentDocument.reference.revision=2;currentDocument.version=2;
  let saved=[strategies[0],{...currentDocument,reference:{...currentDocument.reference,revision:1},version:1}],revision=1,failNext=false,saveGate=null;
  await context.addInitScript(value=>localStorage.setItem('quant-trading-system.locale',value),locale);
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname,method=req.method(),input=req.postData()?JSON.parse(req.postData()):{};
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,PUT,OPTIONS','content-type':'application/json'};
   if(method==='OPTIONS')return route.fulfill({status:204,headers});
   if(method!=='GET')writes.push({p,input,key:req.headers()['idempotency-key']});
   if(p.endsWith('/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
   let body,status=200;
   if(p==='/api/research/context/objects'){
    const kind=url.searchParams.get('kind'),q=(url.searchParams.get('q')||'').toLowerCase(),offset=Number(url.searchParams.get('offset'));
    const matches=(kind==='strategy'?strategies:otherItems.filter(item=>item.reference.kind===kind)).filter(item=>item.title.toLowerCase().includes(q));
    body={items:matches.slice(offset,offset+20),total:matches.length,offset,limit:20};
   }else if(p===`/api/research/context/topic/${F.topic.id}`){
    if(method==='PUT'){
     assert.equal(input.revision,revision);
     const gate=saveGate;if(gate){gate.started();await gate.response;}
     if(failNext){failNext=false;status=503;body={detail:'Fixture context save failed'};}
     else{saved=input.references.map(ref=>[...strategies,...otherItems].find(item=>JSON.stringify(item.reference)===JSON.stringify(ref)));assert(saved.every(Boolean));revision++;}
    }
    body??={scope_kind:'topic',scope_id:F.topic.id,revision,items:saved,documents:[]};
   }else if(p.endsWith('/read'))body={reference:input.reference,content:{overview:'Full preview remains available'}};
   else body=F.response(url);
   return route.fulfill({status,headers,body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.setDefaultTimeout(20000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error'&&!/503/.test(m.text()))errors.push(m.text());});
  await page.goto(`${base}/research/${F.topic.id}?tab=discussion`);const launch=page.getByRole('button',{name:zh?'＋ 添加上下文':'＋ Add context',exact:true});await launch.click();
  const dialog=page.getByRole('dialog'),search=dialog.getByRole('textbox',{name:zh?'搜索参考材料':'Search reference materials',exact:true}),type=dialog.getByRole('combobox',{name:zh?'材料类别':'Material type',exact:true});
  const row=index=>dialog.getByRole('list',{name:zh?'搜索参考材料':'Search reference materials',exact:true}).getByRole('listitem').filter({hasText:index===19?'Source archived':strategies[index].title});
  await row(0).getByRole('button',{name:zh?'移除':'Remove',exact:true}).waitFor();assert.equal(await row(0).getByRole('button',{name:zh?'移除':'Remove',exact:true}).isDisabled(),false);
  for(let i=0;i<categories.length;i++){
   const label=row(i).getByText(categories[i][zh?1:2],{exact:true});await label.waitFor();
   assert.equal(await label.evaluate(el=>getComputedStyle(el).color),`rgb(${categories[i][3]})`);
  }
  const unknownColor=await row(9).getByText(zh?'策略配置版本':'Strategy configuration version',{exact:true}).evaluate(el=>getComputedStyle(el).color);assert(!categories.some(category=>unknownColor===`rgb(${category[3]})`),'Unknown strategy types stay neutral');assert.equal(await row(9).locator('p').count(),0,'Missing descriptions are not invented');
  const listText=await dialog.innerText();assert(!listText.includes('TECHNICAL_CONTEXT_SHOULD_NOT_RENDER'));assert(!listText.includes(strategies[0].reference.id));assert(!listText.includes(strategies[19].reference.id),'Unavailable sources must not display their internal ID as a title');assert(!listText.includes('ready'));
  assert(await row(19).getByRole('button',{name:zh?'添加':'Add',exact:true}).isDisabled());await row(19).getByText('Source archived',{exact:true}).waitFor();
  for(const width of [1440,1024,390]){
   await page.setViewportSize({width,height:1000});await page.waitForFunction(inline=>document.querySelector('[role=dialog]')?.className.includes('inlineDrawer')===inline,width>=1280);await row(0).waitFor();await row(0).scrollIntoViewIfNeeded();
   await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1);
   const description=row(0).getByText(strategies[0].description,{exact:true});
   const geometry=await description.evaluate(el=>({height:el.getBoundingClientRect().height,lineHeight:parseFloat(getComputedStyle(el).lineHeight),scroll:el.scrollHeight,client:el.clientHeight}));
   assert(geometry.height<=geometry.lineHeight*2+1,JSON.stringify(geometry));assert(geometry.scroll>geometry.client,'Long descriptions are clamped');
   if(width<1280){await dialog.getByRole('button',{name:zh?'关闭':'Close',exact:true}).focus();for(let i=0;i<8;i++){await page.keyboard.press('Tab');assert(await page.evaluate(()=>!!document.activeElement?.closest('[role=dialog]')));}}
   await page.screenshot({path:`${out}/${locale}-${width}-picker.png`,fullPage:false});
   await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});await page.waitForFunction(label=>document.activeElement?.textContent?.trim()===label,zh?'＋ 添加上下文':'＋ Add context');await launch.click();await row(0).waitFor();
  }
  await page.setViewportSize({width:1440,height:1000});
  for(const [kind,zhLabel,enLabel] of kinds){
   await type.click();assert.equal(await page.getByRole('option').count(),7);await page.getByRole('option',{name:zh?zhLabel:enLabel,exact:true}).click();
   if(kind==='strategy')await row(0).waitFor();else await dialog.getByRole('list',{name:zh?'搜索参考材料':'Search reference materials',exact:true}).getByText(`Fixture ${kind}`,{exact:true}).waitFor();
  }
  const documentRow=dialog.getByRole('list',{name:zh?'搜索参考材料':'Search reference materials',exact:true}).getByRole('listitem').filter({hasText:'Fixture document'});
  failNext=true;await documentRow.getByRole('button',{name:zh?'更新引用':'Update reference',exact:true}).click();
  await dialog.getByRole('alert').filter({hasText:'Fixture context save failed'}).waitFor();assert.equal(await documentRow.getByRole('button',{name:zh?'移除':'Remove',exact:true}).count(),0,'A failed save must not appear successful');
  await dialog.getByRole('button',{name:zh?'重试':'Retry',exact:true}).click();await documentRow.getByRole('button',{name:zh?'移除':'Remove',exact:true}).waitFor();
  const updates=writes.filter(call=>call.p===`/api/research/context/topic/${F.topic.id}`);assert.equal(updates.length,2);assert.equal(updates[0].key,updates[1].key);assert.deepEqual(updates[0].input,updates[1].input);assert.equal(saved.length,2);assert.equal(saved.find(item=>item.reference.kind==='document').version,2);
  await type.click();await page.getByRole('option',{name:zh?'策略配置版本':'Strategy configuration version',exact:true}).click();await row(0).waitFor();
  const filtered=page.waitForResponse(response=>{const url=new URL(response.url());return url.pathname==='/api/research/context/objects'&&url.searchParams.get('q')==='Alpha';});await search.fill('Alpha');await filtered;await row(18).waitFor();
  await dialog.getByRole('button',{name:zh?'下一页':'Next',exact:true}).click();await row(21).waitFor();await row(21).getByText('v2',{exact:true}).waitFor();
  await row(21).getByRole('button',{name:zh?'添加':'Add',exact:true}).click();await row(21).getByRole('button',{name:zh?'移除':'Remove',exact:true}).waitFor();assert.equal(saved.length,3);assert.equal(await search.inputValue(),'Alpha');
  await row(21).getByRole('button',{name:zh?'预览':'Preview',exact:true}).click();await dialog.getByText(/Full preview remains available/).waitFor();await page.waitForFunction(label=>document.activeElement?.textContent?.trim()===label,zh?'← 返回列表':'← Back to list');await dialog.getByRole('button',{name:zh?'← 返回列表':'← Back to list',exact:true}).click();await row(21).waitFor();assert.equal(await search.inputValue(),'Alpha');assert(await dialog.getByRole('button',{name:zh?'下一页':'Next',exact:true}).isDisabled());
  await dialog.getByRole('button',{name:zh?'上一页':'Previous',exact:true}).click();
  let releaseSave,markStarted;const started=new Promise(resolve=>{markStarted=resolve;});saveGate={started:markStarted,response:new Promise(resolve=>{releaseSave=resolve;})};
  await row(8).getByRole('button',{name:zh?'添加':'Add',exact:true}).click();await started;
  try{
   await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});await page.waitForFunction(label=>document.activeElement?.textContent?.trim()===label,zh?'＋ 添加上下文':'＋ Add context');
   await launch.click();await row(8).waitFor();assert(await row(8).getByRole('button',{name:zh?'添加':'Add',exact:true}).isDisabled(),'Pending mutations stay disabled after reopening');
  }finally{releaseSave();saveGate=null;}
  await row(8).getByRole('button',{name:zh?'移除':'Remove',exact:true}).waitFor();
  await row(8).getByRole('button',{name:zh?'预览':'Preview',exact:true}).scrollIntoViewIfNeeded();
  const scrollBefore=await row(8).evaluate(el=>{for(let p=el.parentElement;p;p=p.parentElement)if(getComputedStyle(p).overflowY==='auto')return p.scrollTop;return 0;});assert(scrollBefore>0);
  await row(8).getByRole('button',{name:zh?'预览':'Preview',exact:true}).click();await dialog.getByRole('button',{name:zh?'← 返回列表':'← Back to list',exact:true}).click();await row(8).waitFor();
  await page.waitForFunction(expected=>{const result=document.querySelector('[role=dialog] ul[class*=results] li');for(let p=result?.parentElement;p;p=p.parentElement)if(getComputedStyle(p).overflowY==='auto')return Math.abs(p.scrollTop-expected)<2;return false;},scrollBefore);
  await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});
  const addedTag=page.getByRole('button').filter({hasText:strategies[8].title}).first();assert.equal(await addedTag.getByText(categories[8][zh?1:2],{exact:true}).evaluate(el=>getComputedStyle(el).color),`rgb(${categories[8][3]})`);
  assert.equal(writes.filter(call=>call.p===`/api/research/context/topic/${F.topic.id}`).length,4,'Only one update per add plus the explicit failed-request retry');
  assert(!writes.some(call=>/messages|approve|experiments|projects\/start/.test(call.p)));assert.deepEqual(errors,[]);await context.close();
 }}finally{await browser.close();}
});
