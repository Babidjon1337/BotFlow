/* Independent browser fixtures. No repo mock-api.js, live data or external traffic.
   Run from frontend: node ../backend/qa_fresh/browser_audit.cjs <playwright-package-path> */
const path=require('node:path');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const {chromium,webkit}=require(process.argv[2] || 'playwright');
const root=path.resolve('dist');
const engine=process.env.QA_BROWSER==='webkit'?webkit:chromium;
const sizes=process.env.QA_BROWSER==='webkit'?[[390,844,'max']]:[
  [320,568,'max'],[390,844,'telegram'],[768,1024,'max'],[1440,900,'telegram'],
];
const buyer={telegram_id:62014, first_name:'QA', subscription_status:'none',is_admin:true,billing_enabled:false};
const active={id:1001,displayName:'Fixture existing',platform:'telegram',username:'fixture_bot',status:'active',
              mediaSyncDone:true,usersCount:2,sales:1,revenue:590,hasPaymentCredentials:false};
const type={'.html':'text/html','.js':'application/javascript','.css':'text/css',
            '.svg':'image/svg+xml','.png':'image/png','.jpg':'image/jpeg','.webp':'image/webp'};
const submenu={
 'Интеграции': p=>p.getByRole('button',{name:p.platform==='max'?'Подключить MAX':'Подключить Telegram',exact:true}),
 'Сценарий': p=>p.getByRole('heading',{name:'Воронка продаж',exact:true}),
 'Тарифы': p=>p.getByRole('button',{name:/добавить тариф|создать тариф/i}).first(),
 'Аудитория': p=>p.getByText('Все подписчики',{exact:true}).first(),
 'Рассылки': p=>p.getByLabel('История рассылок'),
};
(async()=>{
const browser=await engine.launch({headless:true,timeout:8500,executablePath:process.env.QA_BROWSER_EXECUTABLE||undefined});
try {
  for(const [width,height,platform] of sizes){
    const page=await browser.newPage({viewport:{width,height},reducedMotion:'reduce',serviceWorkers:'block'});
    page.platform=platform;
    page.setDefaultTimeout(5200);
    const errors=[], endpoints=new Set();
    const bots=[{...active}];
    let made=0;
    page.on('pageerror',e=>errors.push(e.message));
    await page.addInitScript(()=>{
      localStorage.setItem('bot_father_theme','dark');
      window.Telegram={WebApp:{
        platform:'ios',initData:'offline-only',initDataUnsafe:{user:{id:62014,first_name:'QA'}},
        expand(){},ready(){},openLink(){},openTelegramLink(){},
        BackButton:{show(){},hide(){},onClick(){},offClick(){}}, HapticFeedback:{notificationOccurred(){}},
      }};
    });
    await page.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url()),p=url.pathname,m=req.method();
      if(url.hostname!=='127.0.0.1')return r.abort();
      const ok=(obj)=>r.fulfill({status:200,json:obj});
      if(p.startsWith('/api/')) endpoints.add(m+' '+p.replace(/\d+/g,':id'));
      if(p==='/api/auth') return ok({status:'ok',user:buyer,bots});
      if(p==='/api/bots'){
        if(m==='GET') return ok({bots});
        const data=req.postDataJSON(); assert.equal(data.platform,platform);
        assert.equal(data.displayName,'Fixture new');made++;
        const row={id:1002,displayName:data.displayName,platform:data.platform,status:'inactive',
                   username:null,mediaSyncDone:false,usersCount:0};
        bots.push(row);return ok(row);
      }
      if(p.startsWith('/api/bots/')){
        const [,id,suffix='']=p.match(/\/api\/bots\/(\d+)(?:\/(.+))?$/)||[];
        const bot=bots.find(b=>b.id===Number(id))||bots.at(-1);
        if(suffix==='funnel')return ok({version:2,nodes:[],funnelComplete:false});
        if(suffix==='stats')return ok({views:2,paid_users:1,sales:1,revenue:590,conversion:50});
        if(suffix==='stats/chart')return ok({points:[]});
        if(suffix==='readiness')return ok({isReady:false,reasons:[],reasonDetails:[]});
        if(suffix==='tariffs')return ok({tariffs:[]});
        if(suffix==='tariffs/stats')return ok({totalBuyers:0,totalRevenue:0,tariffs:[]});
        if(suffix==='connected-chats')return ok({chats:[]});
        if(suffix==='audience/summary')return ok({all:1,paid:1,unpaid:0});
        if(suffix==='audience')return ok({leads:[],total:0});
        if(suffix==='broadcasts')return ok({broadcasts:[]});
        if(suffix==='max')return ok({connected:false,maxBotId:null});
        if(suffix==='quote')return ok({scenarioType:'sales_funnel',platforms:[bot.platform],totalMinor:99000,lineItems:[],checkoutAvailable:false});
        return ok(bot);
      }
      if(p==='/api/billing/status')return ok(buyer);
      if(p==='/api/billing/catalog')return ok({products:[]});
      if(p==='/api/admin/overview')return ok({users_total:1,bots_total:1,operations_requiring_attention:0});
      if(p==='/api/admin/operations')return ok({operations:[],total:0});
      if(p==='/api/events')return r.fulfill({status:200,body:'',contentType:'text/event-stream'});
      if(p.startsWith('/api/'))return ok({});
      const f=path.resolve(root,'.'+(p==='/'?'/index.html':decodeURIComponent(p)));
      if(!f.startsWith(root+path.sep)||!fs.existsSync(f))return r.abort();
      return r.fulfill({path:f,contentType:type[path.extname(f)]});
    });
    const check=async label=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),label+' overflows '+width);
    try {
      await page.goto('http://127.0.0.1/');
      const visibleText=label=>page.getByText(label,{exact:true}).filter({visible:true}).first();
      await page.getByRole('button',{name:'Создать бота'}).first().click();
      const modal=page.getByRole('dialog'),submit=modal.getByRole('button',{name:'Создать черновик'});
      assert.ok(await submit.isDisabled());
      await modal.locator('input[name=displayName]').fill('Fixture new');
      assert.ok(await submit.isDisabled());
      await modal.getByText(platform==='max'?'MAX':'Telegram',{exact:true}).click();
      assert.ok(await submit.isEnabled());
      await check('create form');
      await submit.click();
      await visibleText('Fixture new').waitFor();
      assert.equal(made,1);
      const nav=page.getByRole('button',{name:/^Обзор$/}).first().locator('..');
      for(const [section,marker] of Object.entries(submenu)){
        await nav.getByRole('button',{name:section,exact:true}).click();
        await marker(page).waitFor();
        await check(section);
        if(section==='Рассылки'){
          if(width<1024)await page.getByRole('button',{name:'Новая рассылка'}).click();
          await page.getByText('Кому отправить',{exact:true}).filter({visible:true}).first().waitFor();
          await page.getByText('Когда отправить',{exact:true}).filter({visible:true}).first().waitFor();
          if(width<1024)await page.getByRole('dialog',{name:'Новая рассылка'}).getByRole('button',{name:/^(Назад|Закрыть)$/}).filter({visible:true}).first().click();
        }
      }
      await nav.getByRole('button',{name:'Интеграции',exact:true}).click();
      const mainButton=submenu['Интеграции'](page);await mainButton.click();
      await visibleText(platform==='max'?'Токен бота MAX':'Токен от @BotFather').waitFor();
      assert.equal(await page.getByRole('button',{name:platform==='max'?'Подключить Telegram':'Подключить MAX',exact:true}).count(),0);
      await page.getByRole('button',{name:'Отмена',exact:true}).filter({visible:true}).first().click();
      const account=label=>page.getByRole('button',{name:label,exact:true}).filter({visible:true}).first();
      await account('Профиль').click();
      await page.getByText('Администратор платформы',{exact:true}).waitFor();
      await check('profile');
      await account('Подписка').click();
      await page.getByRole('heading',{name:'Мои боты',exact:true}).waitFor();
      await check('billing');
      await account('Админка').click();
      await page.getByRole('navigation',{name:'Разделы администрирования'}).waitFor();
      await check('admin');
      assert.deepEqual(errors,[]);
      console.log(width+': '+platform+' / '+[...endpoints].join(', '));
    } catch(e) {
      console.error(width+'/'+platform, e.message, errors, (await page.locator('body').innerText()).slice(0,1200));
      throw e;
    }finally {await page.close();}
  }
}finally{await browser.close();}
})().catch(err=>{console.error(err.message);process.exitCode=1;});