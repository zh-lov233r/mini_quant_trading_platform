/* All requests are fixtures. No model, research or broker work is submitted. */
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {mkdirSync} = require('node:fs');
const {chromium} = require('playwright');
const {F, base, install} = require('./fixtures/research-workspace.cjs');

const output = process.env.QUANT_UI_TEST_OUTPUT || '/tmp/quant-token-efficiency-browser';

for (const locale of ['zh-CN', 'en-US']) {
  test('fixed selection shows exact evidence and masks sealed results · ' + locale, async () => {
    const zh = locale === 'zh-CN';
    const browser = await chromium.launch({channel:'chrome',headless:true});
    const context = await browser.newContext({viewport:{width:1440,height:1000}});
    let hidden = false;
    const selection = {
      status:'qualified',policy:{kind:'oos_cost_robustness',cost_scenarios:['base','stress']},
      policy_hash:'policy',experiment_id:F.experimentId,baseline_candidate_id:F.id(810),
      baseline_strategy_id:F.strategyId,baseline_params_hash:'baseline',
      baseline_trial_id:F.id(811),baseline_run_id:F.runId,
      selected_candidate_id:F.id(812),selected_params_hash:'winner-parameter-hash',selected_at:F.now,
      candidates:[{candidate_id:F.id(812),params_hash:'winner-parameter-hash',status:'qualified',
        stress_excess_return:.02,checks:[
          {metric:'excess_return',cost_scenario:'stress',operator:'gt',reference:0,value:.02,
            passed:true,reason:null,trial_id:F.id(813),run_id:F.runId}]}],
    };
    const {page,errors} = await install(context,{locale,handle:call=>{
      if (call.p.endsWith('/panels/conclusion')) return {...F.response(call.url),
        steps:[{id:F.id(814),plan_id:F.planId,sequence:1,step_type:'experiment',executor_type:'quant',
          status:'completed',experiment_id:F.experimentId,error_code:null,error_detail:null,
          started_at:F.now,completed_at:F.now,selection:hidden?null:selection,
          selection_unavailable_reason:hidden?'sealed_holdout':null}]};
    }});
    try {
      await page.goto(base+'/research/'+F.topicId+'?tab=conclusion');
      const region=page.getByRole('region',{name:zh?'固定候选筛选结果':'Fixed candidate selection',exact:true});
      await region.locator('a[href="/strategies/'+F.strategyId+'"]').waitFor();
      await region.locator('summary').filter({hasText:'winner-param'}).click();
      await region.locator('a[href="/backtests/'+F.runId+'"]').waitFor();
      assert.match(await region.innerText(),/stress/);
      hidden=true;
      await page.reload();
      await region.getByRole('status').waitFor();
      assert.equal(await region.locator('a').count(),0);
      assert.equal(await region.getByText('winner-parameter-hash',{exact:false}).count(),0);
      assert.deepEqual(errors,[]);
    } finally {
      await context.close();
      await browser.close();
    }
  });

  test('automatic token budget and manual chat stay independent · ' + locale, async () => {
    const zh = locale === 'zh-CN';
    mkdirSync(output, {recursive:true});
    const browser = await chromium.launch({channel:'chrome', headless:true});
    const context = await browser.newContext({viewport:{width:1440,height:1000}});
    let state = {...F.chatState, paused:true, block_reason:'ai_token_budget_exhausted',
      config:{...F.chatState.config, max_auto_tokens:100},
      approved_config:{...F.chatState.approved_config,max_auto_tokens:100},
      token_usage:{
        automatic:{turns:2,total_tokens:110,unknown_turns:0},
        manual:{turns:1,total_tokens:20,unknown_turns:0},
        total:{turns:3,total_tokens:130,unknown_turns:0},
        max_auto_tokens:100,remaining_tokens:0,overrun_tokens:10,
      }};
    let revision = 1;
    const {page,requests,errors} = await install(context, {locale, handle:call => {
      if (call.p.endsWith('/chat/configuration') && call.method === 'POST') {
        state = {...state,config:{...state.config,...call.input,id:F.id(950 + ++revision),revision}};
        return state.config;
      }
      if (call.p.endsWith('/chat')) return state;
    }});
    try {
      await page.goto(base + '/research/' + F.topicId + '?tab=discussion');
      const usage = page.locator('details[aria-label="' + (zh?'本课题 Token 用量':'Research token usage') + '"]');
      await usage.locator('summary').click();
      assert.match(await usage.innerText(), /130/);
      const overrun = usage.locator('div').filter({has:page.locator('dt').getByText(zh?'超额':'Overrun',{exact:true})});
      assert.match(await overrun.innerText(), /10/);
      const composer = page.locator('[data-workspace-tab]:not([hidden]) [id$=research-chat] textarea');
      await composer.fill('Manual review remains available');
      assert(await page.getByRole('button',{name:zh?'发送':'Send',exact:true}).isEnabled());
      await page.locator('summary').filter({hasText:zh?/^设置 ·/:/^Settings ·/}).click();
      const limit = page.getByLabel(zh?'自动分析 Token 上限':'Automatic analysis token limit',{exact:true});
      await limit.fill('250');
      const saved = page.waitForResponse(r => r.url().endsWith('/chat/configuration') && r.request().method()==='POST');
      await page.getByRole('button',{name:zh?'保存模型设置':'Save model settings',exact:true}).click();
      await saved;
      assert.equal(requests.filter(r=>r.p.endsWith('/chat/configuration')).at(-1).input.max_auto_tokens,250);
      await page.waitForFunction(label=>[...document.querySelectorAll('button')].some(b=>b.textContent===label&&b.disabled),
        zh?'保存模型设置':'Save model settings');
      await limit.fill('');
      const cleared = page.waitForResponse(r => r.url().endsWith('/chat/configuration') && r.request().method()==='POST');
      await page.getByRole('button',{name:zh?'保存模型设置':'Save model settings',exact:true}).click();
      await cleared;
      assert.equal(requests.filter(r=>r.p.endsWith('/chat/configuration')).at(-1).input.max_auto_tokens,null);
      state = {...state,block_reason:'ai_token_usage_unknown',token_usage:{...state.token_usage,
        automatic:{turns:3,total_tokens:110,unknown_turns:1},
        total:{turns:4,total_tokens:130,unknown_turns:1},remaining_tokens:null,overrun_tokens:null}};
      await page.reload();
      const unknown = page.getByRole('alert').filter({hasText:zh?/用量未知/:/unknown/i});
      await unknown.waitFor();
      for (const width of [1440,390]) {
        await page.setViewportSize({width,height:1000});
        await page.screenshot({path:output+'/token-budget-'+locale+'-'+width+'.png',fullPage:true});
        const overflow = await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth,
          elements:[...document.querySelectorAll('main *')].filter(el=>el.getBoundingClientRect().right>innerWidth+1)
            .slice(0,6).map(el=>({tag:el.tagName,classes:el.className,right:el.getBoundingClientRect().right}))}));
        assert(overflow.scroll<=width+1,JSON.stringify(overflow));
      }
      assert.deepEqual(errors,[]);
      assert.equal(requests.filter(r=>r.method==='POST' && !r.p.endsWith('/chat/configuration')
        && !r.p.endsWith('/browser-session')).length,0);
    } finally {
      await context.close();
      await browser.close();
    }
  });
}
