/* Offline browser check of the actual checkout route, with no external connections. */
const assert=require("node:assert/strict"), fs=require("node:fs"), http=require("node:http"), path=require("node:path");
const pw=require(process.argv[3] || "playwright");
const dist=path.resolve(process.argv[2] || "dist");
const types={".html":"text/html",".js":"application/javascript",".css":"text/css",".svg":"image/svg+xml",".png":"image/png"};
let origin;
const requests=[];
const server=http.createServer((req,res)=>{
  const p=new URL(req.url,"http://127.0.0.1").pathname;
  if (p.startsWith("/api/checkout/")) {
    assert.equal(req.method,"GET");
    const platform=p.split("/").at(-1);
    assert.ok(platform === "telegram" || platform === "max");
    requests.push(platform);
    res.writeHead(200,{"content-type":"application/json"}).end(JSON.stringify({
      payment_id:platform, bot_name:"Offline store", bot_username:"fake_max_or_tg", platform,
      tariff_name:"Тестовый тариф", status:"succeeded", lead_email:null, has_media:false,
    }));
    return;
  }
  const f=path.resolve(dist,"."+(p.startsWith("/checkout/")?"/index.html":p));
  if(!f.startsWith(dist+path.sep)||!fs.existsSync(f)||!fs.statSync(f).isFile()) return res.writeHead(404).end();
  res.writeHead(200,{"content-type":types[path.extname(f)]||"application/octet-stream"});
  fs.createReadStream(f).pipe(res);
});
async function checkTariffMenu(browser, platform) {
  const max=platform==="max";
  const bot={id:612,displayName:"Проверочный бот",platform,status:"active",mediaSyncDone:true};
  const user={telegram_id:61111,first_name:"Local",subscription_status:"none",billing_enabled:false};
  const tariff={id:"6304fb50-4618-4e8d-a5a2-fdc9bc171885",name:"Тестовый тариф",price:590,
    paymentType:"recurring",recurringPeriod:"1_month",salesMode:"auto",isActive:true,
    deliverables:[{type:"group",chatId:"6109",title:"Тестовая группа"},{type:"link",url:"https://max.example.test/only-config"}]};
  const page=await browser.newPage({viewport:{width:390,height:840},reducedMotion:"reduce",serviceWorkers:"block"});
  page.setDefaultTimeout(75000);
  await page.addInitScript(()=>{
    localStorage.setItem("botflow_route_v1",JSON.stringify({level:"bot",view:"tariffs"}));
    localStorage.setItem("bot_father_activeBotId","612");
    window.Telegram={WebApp:{initData:"offline",platform:"ios",expand(){},ready(){},openLink(){},
      BackButton:{show(){},hide(){},onClick(){},offClick(){}},HapticFeedback:{notificationOccurred(){}}}};
  });
  await page.route("**/*",route=>{
    const req=route.request(), url=new URL(req.url()), p=url.pathname;
    if(url.hostname!=="127.0.0.1")return route.abort("blockedbyclient");
    const json=data=>route.fulfill({status:200,json:data});
    if (p==="/api/auth")return json({status:"ok",user,bots:[bot]});
    if (p==="/api/events")return route.fulfill({status:200,body:"",contentType:"text/event-stream"});
    if (p.startsWith("/api/"))assert.equal(req.method(),"GET");
    if (p==="/api/bots")return json({bots:[bot]});
    if (p==="/api/bots/612")return json(bot);
    if (p==="/api/billing/status")return json(user);
    if (p==="/api/bots/612/funnel")return json({version:2,nodes:[]});
    if (p==="/api/bots/612/tariffs")return json({tariffs:[tariff]});
    if (p.startsWith("/api/"))return json({});
    const file=path.resolve(dist,"."+(p==="/"?"/index.html":decodeURIComponent(p)));
    if (!file.startsWith(dist+path.sep)||!fs.existsSync(file))return route.abort();
    return route.fulfill({path:file,contentType:types[path.extname(file)]});
  });
  try {
    await page.goto("http://127.0.0.1/");
    await page.getByText("Тестовая группа",{exact:false}).first().waitFor();
    if(max){
      await page.getByText(/Автодобавление в группу \(MAX\)/).first().waitFor();
      assert.equal(await page.getByText(/1 вход/).count(),0);
    } else await page.getByText(/1 вход/).first().waitFor();
    await page.locator('button[title="Редактировать"]').first().click();
    await page.getByRole("button",{name:"Добавить выдачу доступа",exact:true}).click();
    if(max){
      await page.getByRole("button",{name:/^Автодобавление в группу \(MAX\)/}).waitFor();
      assert.equal(await page.getByRole("button",{name:/^Канал Telegram/}).count(),0);
      await page.getByRole("button",{name:/^Обычная ссылка/}).click();
      await page.getByText(/ссылка придёт только после подтверждения участия, а не вместо него/).waitFor();
      assert.equal(await page.getByText(/снимайте доступ по окончании подписки вручную/).count(),1);
    } else {
      await page.getByRole("button",{name:/^Канал Telegram/}).waitFor();
      await page.getByRole("button",{name:/^Внешняя ссылка/}).waitFor();
      assert.equal(await page.getByRole("button",{name:/^Автодобавление в группу/}).count(),0);
    }
    console.log("TARIFF_WORDING_CLICKED",platform);
  } finally {await page.close();}
}
async function run(){
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  origin="http://127.0.0.1:"+server.address().port;
  const engine=process.env.QA_BROWSER||"webkit";
  const browser=await pw[engine].launch({headless:true,executablePath:process.env.QA_BROWSER_EXECUTABLE||undefined});
  try {
    for(const platform of ["max","telegram"]){
      const ctx=await browser.newContext({...pw.devices["iPhone 13"],serviceWorkers:"block"});
      const page=await ctx.newPage();
      try {
        await ctx.route("**/*",route=>new URL(route.request().url()).origin===origin ? route.continue() : route.abort("blockedbyclient"));
        await page.goto(origin+"/checkout/"+platform,{waitUntil:"commit",timeout:35000});
        const expected=platform==="max"
          ? "Платёж за тариф «Тестовый тариф» подтверждён. Результат выдачи проверьте в сообщениях бота."
          : "Тариф «Тестовый тариф» уже активирован. Электронный чек отправлен на указанную почту.";
        await page.getByText(expected,{exact:true}).waitFor({state:"visible",timeout:65000});
        assert.equal(await page.getByRole("link",{name:"Вернуться в бота"}).getAttribute("href"),
          `https://${platform==="max"?"max.ru":"t.me"}/fake_max_or_tg`);
        if(platform==="max") assert.equal(await page.getByText(/уже активирован|доступ открыт/i).count(),0);
        console.log("CHECKOUT_WORDING_RENDERED",platform);
      } finally {await ctx.close();}
    }
    assert.ok(requests.includes("max") && requests.includes("telegram"));
    for (const platform of ["max","telegram"]) await checkTariffMenu(browser, platform);
  } finally {await browser.close();}
}
run().catch(e=>{console.error(e.message,requests); process.exitCode=1;}).finally(()=>server.close());
