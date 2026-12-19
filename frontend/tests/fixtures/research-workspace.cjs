const F=require('./terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
async function install(context,{locale='zh-CN',handle=()=>undefined}={}){
 const requests=[],errors=[];
 await context.addInitScript(value=>localStorage.setItem('quant-trading-system.locale',value),locale);
 await context.route('**/api/**',async route=>{
  const req=route.request(),url=new URL(req.url()),p=url.pathname,method=req.method(),input=req.postData()?JSON.parse(req.postData()):{};
  const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,PATCH,OPTIONS','content-type':'application/json'};
  if(method==='OPTIONS')return route.fulfill({status:204,headers});const call={url,p,method,input};requests.push(call);
  if(p.endsWith('/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
  const custom=handle(call),body=custom===undefined?F.response(url):custom;
  return route.fulfill({status:200,headers,body:JSON.stringify(body)});
 });
 const page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
 return {page,requests,errors};
}
module.exports={F,base,install};
