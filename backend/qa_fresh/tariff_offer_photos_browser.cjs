/* node this.cjs /path/to/playwright; cwd: built frontend. All HTTP intercepted. */
const assert=require("node:assert/strict"), fs=require("node:fs"), path=require("node:path");
const pw=require(process.argv[2]||"playwright"), root=path.resolve("dist");
const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUAAScY42YAAAAASUVORK5CYII=","base64");
const id="c61d04b5-7404-4d53-850f-96740b7ce18f", tariffId="6304fb50-4618-4e8d-a5a2-fdc9bc171885";
async function run(browser,platform,width){
  const max=platform==="max", bot={id:401,displayName:"Проверочный бот",platform,username:"offline_fixture_bot",
      status:"active",mediaSyncDone:true,usersCount:0,hasPaymentCredentials:false};
  const page=await browser.newPage({viewport:{width,height:840},reducedMotion:"reduce",serviceWorkers:"block"});
  page.setDefaultTimeout(90000);
  const a={telegram_id:61111,first_name:"Local",subscription_status:"none",billing_enabled:false};
  let saved=null, writes=0, release, uploadHit=0, errs=[];
  const gate=new Promise(r=>release=r);
  page.on("pageerror", e=>errs.push(e.message));
  // WebKit's intercepted POST buffer omits multipart file bodies. Read the actual
  // File passed to fetch (fixture browser only), then perform the unmodified request.
  await page.addInitScript(()=>{
    const realFetch=window.fetch;
    window.fetch=async function(input,init){
      if(init?.body instanceof FormData && String(input).includes("/media?")){
        const file=init.body.get("file");
        window.fixtureTariffFile={name:file.name,mime:file.type,bytes:Array.from(new Uint8Array(await file.arrayBuffer()))};
      }
      return realFetch.call(this,input,init);
    };
  });
  await page.addInitScript(()=>{localStorage.setItem("botflow_route_v1",JSON.stringify({level:"bot",view:"tariffs"}));
    localStorage.setItem("bot_father_activeBotId","401");
    window.Telegram={WebApp:{initData:"offline",platform:"ios",expand(){},ready(){},openLink(){},
      BackButton:{show(){},hide(){},onClick(){},offClick(){}},HapticFeedback:{notificationOccurred(){}}}};});
  await page.route("**/*",async route=>{
    const req=route.request(), url=new URL(req.url()),p=url.pathname;
    if(url.hostname!=="127.0.0.1")return route.abort();
    const json=(obj,status=200)=>route.fulfill({status,json:obj});
    if(p==="/api/auth")return json({status:"ok",user:a,bots:[bot]});
    if(p==="/api/bots")return json({bots:[bot]});
    if(p==="/api/bots/401")return json(bot);
    if(p==="/api/billing/status")return json(a);
    if(p==="/api/billing/catalog")return json({products:[]});
    if(p==="/api/bots/401/funnel")return json({version:2,nodes:[]});
    if(p==="/api/bots/401/tariffs"&&req.method()==="GET")return json({tariffs:saved?[saved]:[]});
    if(p==="/api/bots/401/media"&&req.method()==="POST"){
      assert.equal(url.searchParams.get("node_id"),"tariff:new");
      assert.match(req.headers()["content-type"]||"",/^multipart\/form-data;/); uploadHit++;await gate;
      return json({id,nodeId:"tariff:new",mediaType:"photo",fileId:max?"max:"+id:"tg-ref"});}
    if(p==="/api/bots/401/tariffs"&&req.method()==="POST"){saved={...req.postDataJSON(),id:tariffId};writes++;return json(saved);}
    if(p==="/api/bots/401/tariffs/"+tariffId&&req.method()==="PUT"){saved={...req.postDataJSON(),id:tariffId};writes++;return json(saved);}
    if(p==="/api/events")return route.fulfill({status:200,body:"",contentType:"text/event-stream"});
    if(p.endsWith("/preview"))return route.fulfill({status:200,body:png,contentType:"image/png"});
    if(p.startsWith("/api/"))return json({});
    const file=path.resolve(root,"."+(p==="/"?"/index.html":decodeURIComponent(p)));
    if(!file.startsWith(root+path.sep)||!fs.existsSync(file))return route.abort();
    return route.fulfill({path:file,contentType:({".js":"application/javascript",".css":"text/css",".html":"text/html",".svg":"image/svg+xml",".png":"image/png"})[path.extname(file)]});
  });
  try {
    await page.goto("http://127.0.0.1/");
    await page.getByText("Нет созданных тарифов",{exact:true}).waitFor();
    await page.getByRole("button",{name:"Создать тариф",exact:true}).last().click();
    const photo=page.getByRole("button",{name:"Фото тарифа",exact:true});
    await photo.waitFor(); const input=page.locator('input[type="file"]').first();
    if(max)assert.equal(await input.getAttribute("accept"),"image/jpeg,image/png");
    await page.locator('input[placeholder*="например"]').first().fill("Тестовая карточка");
    await page.getByPlaceholder("0",{exact:true}).fill("590");
    if(max){await input.setInputFiles({name:"video.mp4",mimeType:"video/mp4",buffer:Buffer.from([1,2])});
      await page.getByText("Для MAX выберите фото JPG или PNG до 10 МБ.",{exact:true}).waitFor();assert.equal(uploadHit,0);}
    const chooser=page.waitForEvent("filechooser");
    await photo.click();await (await chooser).setFiles({name:"fixture.png",mimeType:"image/png",buffer:png});
    const uploading=page.getByRole("button",{name:"Загрузка вложения…",exact:true});await uploading.waitFor();
    assert.equal(await uploading.isDisabled(),true);assert.equal(writes,0);release();
    await page.getByRole("button",{name:"Сохранить тариф",exact:true}).click();
    await page.getByText("Тестовая карточка",{exact:true}).first().waitFor();
    const upload=await page.evaluate(()=>window.fixtureTariffFile);
    assert.equal(upload.name,"fixture.png");assert.equal(upload.mime,"image/png");assert.ok(Buffer.from(upload.bytes).equals(png));
    assert.equal(writes,1);assert.equal(uploadHit,1);assert.equal(saved.mediaAssets.length,1);
    assert.equal(saved.mediaAssets[0].mediaFileId,max?"max:"+id:"tg-ref");assert.deepEqual(saved.deliverables,[]);
    await page.locator('button[title="Редактировать"]').first().click();
    const del=page.getByRole("button",{name:/Удалить медиа|Удалить файл|Убрать медиа|Удалить вложение/}).first();
    await del.click();await page.getByRole("button",{name:"Сохранить тариф",exact:true}).click();
    await page.getByText("Тестовая карточка",{exact:true}).first().waitFor();
    assert.equal(writes,2);assert.deepEqual(saved.mediaAssets,[]);assert.deepEqual(errs,[]);
    console.log("OK",platform,width,"picker, delayed save, persisted media, reopen, remove");
  } catch(e) {console.error("fixture page:",(await page.locator("body").innerText()).slice(0,2000));throw e;} finally {release();await page.close();}
}
(async()=>{const engine=process.env.QA_BROWSER||"chromium";
  const browser=await pw[engine].launch({headless:true,executablePath:process.env.QA_BROWSER_EXECUTABLE||undefined});
  try {for(const p of ["telegram","max"])for(const w of [390,1280])await run(browser,p,w);}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
