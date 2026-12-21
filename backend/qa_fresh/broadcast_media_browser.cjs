/* Only synthetic HTTP routes and input files. No running server or provider connections. */
const pw=require(process.argv[2]||"playwright"), fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
const dist=path.resolve("dist"), types={".html":"text/html",".js":"application/javascript",".css":"text/css",".png":"image/png",".jpg":"image/jpeg",".svg":"image/svg+xml"};
async function until(fn){for(let i=0;i<100;i++){if(fn())return;await new Promise(r=>setTimeout(r,150));}throw Error("Timed out waiting for fixture API");}
async function scenario(browser,width,platform,stale) {
  const page=await browser.newPage({viewport:{width,height:844},serviceWorkers:"block",reducedMotion:"reduce"});
  page.setDefaultTimeout(75000);
  const bot={id:712,displayName:"Sandbox media",platform,status:"draft",mediaSyncDone:true,usersCount:1};
  const user={telegram_id:10123,first_name:"Local",subscription_status:"none",billing_enabled:false};
  const uploads=[],creates=[],errors=[];
  let release; const waitUpload=new Promise(resolve=>release=resolve);
  page.on("pageerror",e=>errors.push(e.message));
  await page.addInitScript(()=>{
    localStorage.setItem("botflow_route_v1",JSON.stringify({level:"bot",view:"broadcasts"}));
    localStorage.setItem("bot_father_activeBotId","712");
    window.Telegram={WebApp:{initData:"fake",platform:"ios",expand(){},ready(){},openLink(){},openTelegramLink(){},
      BackButton:{show(){},hide(){},onClick(){},offClick(){}},HapticFeedback:{notificationOccurred(){}}}};
  });
  await page.route("**/*",async rt=>{
    const req=rt.request(),url=new URL(req.url()),p=url.pathname;
    if(url.hostname!=="127.0.0.1")return rt.abort();
    const j=body=>rt.fulfill({body:JSON.stringify(body),contentType:"application/json"});
    if(p==="/api/auth")return j({status:"ok",user,bots:[bot]});
    if(p==="/api/bots")return j({bots:[bot]});
    if(p==="/api/bots/712")return j(bot);
    if(p==="/api/billing/status")return j(user);
    if(p==="/api/bots/712/audience/summary")return j({all:1,paid:0,unpaid:1});
    if(p==="/api/bots/712/funnel")return j({version:2,nodes:[]});
    if(p==="/api/bots/712/broadcasts"){
      if(req.method()==="POST"){creates.push(req.postDataJSON());return j({id:"synthetic",status:"queued"})}
      return j({broadcasts:[]});
    }
    if(p==="/api/bots/712/media"&&req.method()==="POST"){
      uploads.push(url.searchParams.get("node_id")); if(stale)await waitUpload;
      return j({id:"local-only-uuid",nodeId:"broadcast",fileId:"local-only-ref",mediaType:"photo"});
    }
    if(p==="/api/events")return rt.fulfill({body:"",contentType:"text/event-stream"});
    if(p.startsWith("/api/"))return j({});
    const file=path.resolve(dist,"."+(p==="/"?"/index.html":p));
    if(!file.startsWith(dist+path.sep)||!fs.existsSync(file))return rt.abort();
    return rt.fulfill({path:file,contentType:types[path.extname(file)]});
  });
  try {
    await page.goto("http://127.0.0.1/");
    if(width<1024) await page.getByRole("button",{name:"Новая рассылка"}).click();
    const root=width<1024?page.getByRole("dialog"):page.locator("body");
    const input=root.locator('input[type="file"][id$="-media"]');
    if(platform==="max")assert.ok((await input.getAttribute("accept")).includes("image/png"));
    const submit=root.getByRole("button",{name:/Отправить .*подписчикам/});
    assert.equal(await submit.isEnabled(),false);
    await input.setInputFiles({name:"local.png",mimeType:"image/png",buffer:Buffer.from("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082","hex")});
    await root.getByRole("button",{name:"Удалить медиа"}).waitFor();
    assert.ok(await submit.isEnabled());
    await submit.click();
    await until(()=>uploads.length===1);
    if(stale) {
      // Closing while image upload is in flight must not create even the original broadcast.
      await root.getByRole("button",{name:"Назад"}).click(); release();
      await page.waitForTimeout(500); assert.deepEqual(creates,[]);
    } else {
      await until(()=>creates.length===1);
      assert.deepEqual(creates[0].mediaAssetIds,["local-only-uuid"]);assert.equal(creates[0].text,"");
    }
    assert.deepEqual(uploads,["broadcast"]);assert.deepEqual(errors,[]);
    console.log("OK",platform,width,stale?"closed while pending":"photo only");
  } finally {release();await page.close();}
}
(async()=>{const browser=await pw[process.env.QA_BROWSER||"chromium"].launch({executablePath:process.env.QA_BROWSER_EXECUTABLE||undefined});
try {for(const p of ["max","telegram"]){for(const w of [390,1440])await scenario(browser,w,p,false);}
await scenario(browser,390,"max",true);}finally{await browser.close()}})().catch(e=>{console.error(e.message);process.exitCode=1;});
