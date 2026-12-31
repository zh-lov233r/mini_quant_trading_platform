/* Local UI only. All data and research actions are intercepted. */
const {test} = require("node:test");
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const {F, base, install} = require("./fixtures/research-workspace.cjs");

test("portfolio approval, unsaved sections and filtered replay in both locales", async () => {
  const browser = await chromium.launch({channel:process.env.QUANT_UI_BROWSER || "chrome", headless:true});
  try {
    for (const locale of ["zh-CN","en-US"]) {
      const context = await browser.newContext({viewport:{width:1360,height:900}});
      const zh = locale==="zh-CN", path="/api/research/portfolios";
      const cases = [];
      const times = {created_at:"2024-01-04T20:00:00Z",updated_at:"2024-01-04T20:00:01Z"};
      const daily = ["2024-01-02","2024-01-03","2024-01-04"].map((date,i)=>
        ({day:738887+i,date,equity:100000+i,linked:100000+i,cash:1000,spy:450+i,fills_hash:"a"}));
      const fill = {member:"M01",qty:-100,mark:10,internal:60,fee:1,flow:999,
        day:daily[2].day,date:daily[2].date,instrument:137,symbol:"TEST"};
      let approval;
      const {page,requests,errors}=await install(context,{locale,handle:({p,method,input,url})=>{
        if(p==="/api/strategies") return [];
        if(p==="/api/strategies/catalog") return ["trend","island_reversal","rounded_bottom"].map(strategy_type=>
          ({strategy_type,defaults:{signal:{min_strength_score:45},risk:{max_positions:10}}}));
        if(!p.startsWith(path)) return;
        if(p===path+"/preview") {
          approval={review:"a".repeat(64),estimated_rows:1000,binary:"kernel",engine:"engine",excluded_figis:["BBG005ZVDK57"],
            members:input.members.map(m=>({...m,algorithm_revision:1,budget:input.capital/2,weight:.5,params:{}})),
            periods:[{start:input.start,end:input.end,active:[137],coverage:[137]}]};
          return approval;
        }
        if(p===path&&method==="GET")return cases;
        if(p===path&&method==="POST"){
          cases.unshift({id:F.id(705),name:input.plan.name,snapshot:approval,status:"completed",spec:input.plan,
            persist:"summary",fee_policy:"capped",commission_bps:1,minimum:1,slippage_bps:2,
            ...times,summary:{members:[],metrics:{total:.00002},spy:{},years:{},regimes:{},counts:{},rows:{daily:3}}});
          return cases[0];
        }
        const source=cases.find(r=>p.startsWith(path+"/"+r.id));
        if(p.endsWith("/replay")) {
          cases.unshift({...source,id:F.id(706),persist:"full",source_id:source.id,
            summary:{...source.summary,matched_source:true,rows:{daily:3,fills:1}}});
          return cases[0];
        }
        if(p.includes("/rows/")) {
          const items=(p.endsWith("/daily")?daily:[fill]).filter(row=>!url.searchParams.has("day")||url.searchParams.get("day")===row.date);
          return {items,total:items.length,offset:0,limit:1000};
        }
        return source;
      }});
      page.setDefaultTimeout(45000);
      const click=name=>page.getByRole("button",{name,exact:true}).click();
      await page.goto(base+"/research/portfolios");
      await click(zh?"预览方案":"Review plan");
      const approve=page.getByRole("button",{name:zh?"确认并加入队列":"Confirm and queue"});
      await approve.waitFor();
      await page.getByText(/BBG005ZVDK57/).waitFor();
      await page.getByLabel(zh?"初始资金（美元）":"Initial capital (USD)",{exact:true}).fill("200000");
      assert.equal(await approve.count(),0);
      await click(zh?"预览方案":"Review plan");
      await approve.click();
      await click(zh?"成交":"Fills");
      await page.getByText(zh?"此档未保存逐笔明细，可复跑完整版本。":"Replay in full to inspect individual events.",{exact:true}).waitFor();
      await click(zh?"复跑完整明细":"Replay in full");
      await page.getByText(zh?"逐日复算一致":"Daily replay matched",{exact:true}).waitFor();
      await page.getByText("TEST",{exact:true}).waitFor();
      await Promise.all([
        page.waitForResponse(r=>r.url().includes("/rows/fills")&&r.url().includes("instrument=137")),
        click("2024-01-04"),
      ]);
      assert.equal(cases[0].spec.capital,200000);
      assert.equal(requests.filter(r=>r.method==="POST"&&r.p===path).length,1);
      assert(requests.some(r=>r.url.searchParams.get("day")==="2024-01-04"&&r.url.searchParams.get("instrument")==="137"));
      const windowLength=page.getByRole("combobox",{name:zh?"窗口长度":"Window length",exact:true});
      await windowLength.click();
      await page.getByRole("option",{name:/^1 ·/}).click();
      await page.getByRole("combobox",{name:zh?"对照方案":"Compare with",exact:true}).click();
      await page.getByRole("option").last().click();
      await page.getByText(zh?"共同交易日的成交校验值一致":"Fill checksums match on common sessions",{exact:true}).waitFor();
      assert.match(await windowLength.innerText(),/^1 ·/);
      assert.deepEqual(errors,[]);
      await context.close();
    }
  } finally {await browser.close();}
});
