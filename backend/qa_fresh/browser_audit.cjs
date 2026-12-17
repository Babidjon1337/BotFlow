/* Independent browser fixtures. No repo mock-api.js, live data or external traffic.
   Run from frontend: node ../backend/qa_fresh/browser_audit.cjs <playwright-package-path> */
const path=require('node:path');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const {chromium,webkit,devices}=require(process.argv[2] || 'playwright');
const root=path.resolve('dist');
const engine=process.env.QA_BROWSER==='webkit'?webkit:chromium;
const shellMode=process.env.QA_SHELL_MODE;
const shots=process.env.QA_SHELL_SHOTS;
if(shots)fs.mkdirSync(shots,{recursive:true});
const allSizes=shellMode?[[320,568,'max'],[390,844,'telegram'],[430,932,'max'],[1440,900,'telegram']]:process.env.QA_BROWSER==='webkit'?[[390,844,'max']]:[
  [320,568,'max'],[390,844,'telegram'],[768,1024,'max'],[1440,900,'telegram'],
];
const sizes=process.env.QA_ONLY_WIDTH?allSizes.filter(([width])=>String(width)===process.env.QA_ONLY_WIDTH):allSizes;
assert.ok(sizes.length,'No QA viewport selected');
const buyer={telegram_id:62014, first_name:'QA', subscription_status:'none',is_admin:true,billing_enabled:false};
const active={id:1001,displayName:'Fixture existing',platform:'telegram',username:'fixture_bot',status:'active',
              mediaSyncDone:true,usersCount:2,sales:1,revenue:590,hasPaymentCredentials:false};
const second={...active,id:1010,displayName:'Fixture draft',platform:'max',status:'inactive',
              username:null,mediaSyncDone:false,usersCount:0};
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
    const mobile=width<768, safeTop=mobile&&shellMode?56:0;
    const page=await browser.newPage({
      ...(mobile&&shellMode?devices['iPhone 13']:{}),
      viewport:{width,height},deviceScaleFactor:1,reducedMotion:'reduce',serviceWorkers:'block',
    });
    page.platform=platform;
    page.setDefaultTimeout(5200);
    const errors=[], endpoints=new Set();
    const bots=[{...active},...(shellMode?[{...second}]:[])];
    let made=0;
    page.on('pageerror',e=>errors.push(e.message));
    await page.addInitScript(({mobile,safeTop,height,sseFixture})=>{
      const nativeBack=new Set();
      if(sseFixture){
        const browserFetch=window.fetch.bind(window);
        // Keep only the test SSE connection open without network. Ending it immediately would schedule repeated requests during checkout navigation.
        window.fetch=(input,init)=>{
          const url=new URL(typeof input==='string'||input instanceof URL?input:input.url,location.href);
          if(url.origin===location.origin&&url.pathname==='/api/events'&&init?.method==='POST'){
            const body=new ReadableStream({
              start(controller){
                controller.enqueue(new TextEncoder().encode(': offline browser fixture\n\n'));
                init.signal?.addEventListener('abort',()=>controller.close(),{once:true});
              },
            });
            return Promise.resolve(new Response(body,{status:200,headers:{'Content-Type':'text/event-stream'}}));
          }
          return browserFetch(input,init);
        };
      }
      localStorage.setItem('bot_father_theme','dark');
      window.Telegram={WebApp:{
        platform:mobile?'ios':'tdesktop',viewportHeight:height,contentSafeAreaInset:{top:safeTop,bottom:safeTop?20:0,left:0,right:0},initData:'offline-only',initDataUnsafe:{user:{id:62014,first_name:'QA'}},
        expand(){},ready(){},openLink(){},openTelegramLink(){},
        BackButton:{show(){},hide(){},onClick(cb){nativeBack.add(cb);},offClick(cb){nativeBack.delete(cb);}},
        fixtureNativeBack(){for(const cb of [...nativeBack])cb();}, HapticFeedback:{notificationOccurred(){}},
      }};
    },{mobile,safeTop,height,sseFixture:Boolean(shellMode)});
    await page.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url()),p=url.pathname,m=req.method();
      if(url.hostname!=='127.0.0.1')return r.abort();
      const ok=(obj)=>r.fulfill({status:200,json:obj});
      if(p.startsWith('/api/')) endpoints.add(m+' '+p.replace(/\d+/g,':id'));
      if(p==='/api/checkout/mobile-fixture'){
        return ok({payment_id:'mobile-fixture',bot_name:'Fixture existing',bot_username:'fixture_bot',
          platform:'telegram',tariff_name:'Тестовый тариф',tariff_description_html:'Только тестовая покупка',
          price:590,old_price:0,is_subscription:true,has_media:false,payment_provider:'yookassa',
          status:'pending',offer_url:'https://example.invalid/fixture-offer'});
      }
      if(p==='/api/checkout/mobile-fixture/pay'){
        assert.equal(req.postDataJSON().email,'buyer@example.invalid');
        return ok({status:'already_paid'});
      }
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
        if(suffix==='stats')return ok({views:2,clicks:1,paid_users:1,sales:1,revenue:590,conversion:50});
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
      if(p==='/checkout/mobile-fixture')return r.fulfill({path:path.join(root,'index.html'),contentType:'text/html'});
      if(!f.startsWith(root+path.sep)||!fs.existsSync(f))return r.abort();
      return r.fulfill({path:f,contentType:type[path.extname(f)]});
    });
    const check=async label=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),label+' overflows '+width);
    try {
      await page.goto('http://127.0.0.1/');
      const visibleText=label=>page.getByText(label,{exact:true}).filter({visible:true}).first();
      if(shellMode){
        const open=page.getByRole('button',{name:'Открыть бота',exact:true}).first();
        const botNav=page.getByRole('navigation',{name:'Разделы бота'});
        const contents=page.locator('main[data-app-scroll-container]');
        const back=page.getByRole('button',{name:'К списку ботов'});
        const switcher=page.getByRole('button',{name:'Выбрать другого бота'});
        const section=name=>botNav.getByRole('button',{name,exact:true});
        const settled=()=>page.waitForFunction(()=>{
          const screen=document.querySelector('main[data-app-scroll-container] > div');
          if(!screen)return false;
          const style=getComputedStyle(screen);
          return style.opacity==='1'&&(style.transform==='none'||Math.abs(new DOMMatrixReadOnly(style.transform).m42)<0.5);
        });
        const list=()=>page.getByRole('heading',{name:'Мои боты',exact:true}).waitFor();
        const snap=label=>shots?page.screenshot({path:path.join(shots,width+'-'+label+'.png'),animations:'disabled'}):Promise.resolve();
        const activeFullyVisible=async name=>{
          const selected=section(name);
          assert.equal(await selected.getAttribute('aria-current'),'page');
          await page.waitForFunction(label=>{
            const nav=document.querySelector('nav[aria-label="Разделы бота"]');
            const b=[...nav.querySelectorAll('button')].find(x=>x.textContent.trim()===label);
            const nr=nav.getBoundingClientRect(), br=b.getBoundingClientRect();
            return br.left>=nr.left-1&&br.right<=nr.right+1;
          },name);
        };
        await open.click();
        await section('Обзор').waitFor();
        await contents.getByRole('heading',{name:'Обзор бота',exact:true}).waitFor();
        await settled();
        await page.evaluate(()=>document.fonts.ready);
        await snap('overview');
        const metrics=await page.evaluate(()=>{
          const nav=document.querySelector('nav[aria-label="Разделы бота"]');
          const main=document.querySelector('main[data-app-scroll-container]');
          const header=main.parentElement.querySelector(':scope > header');
          const heading=main.querySelector('h1,h2,h3');
          const box=e=>e.getBoundingClientRect();
          return {safeTop:+getComputedStyle(header).paddingTop.slice(0,-2),header:Math.round(box(header).height),
            tabs:Math.round(box(nav).height),contentTop:Math.round(box(main).top),firstHeading:Math.round(box(heading).top),
            scrollWidth:nav.scrollWidth,clientWidth:nav.clientWidth,
            minTab:Math.min(...[...nav.querySelectorAll('button')].map(e=>box(e).height))};
        });
        console.log('SHELL '+width+' '+JSON.stringify(metrics));
        if(shellMode==='before'){
          await back.click();
          await list();
          await page.getByRole('button',{name:'Создать бота'}).first().click();
          const type=page.getByRole('dialog',{name:/Создайте основу|Создать бота/});
          await type.waitFor();
          await page.waitForFunction(()=>getComputedStyle(document.querySelector('[role=dialog]')).opacity==='1');
          const bb=await type.boundingBox();
          console.log('SHEET '+width+' '+JSON.stringify({height:Math.round(bb.height),top:Math.round(bb.y)}));
          await snap('create');
          continue;
        }
        assert.equal(metrics.safeTop,safeTop);
        assert.ok(metrics.contentTop<=(mobile?152:105));
        if(mobile){
          assert.ok(metrics.minTab>=44);
          for(const b of [back,switcher]){
            const bb=await b.boundingBox();
            assert.ok(bb.height>=44&&bb.width>=44);
          }
          assert.ok(metrics.clientWidth<metrics.scrollWidth);
          await page.waitForFunction(()=>document.querySelector('nav[aria-label="Разделы бота"]').parentElement.dataset.canScrollEnd==='true');
          const nextTabPeeks=await botNav.evaluate(nav=>{
            const edge=nav.getBoundingClientRect().right;
            return [...nav.querySelectorAll('button')].some(b=>{
              const rect=b.getBoundingClientRect();
              return rect.left<=edge-8 && rect.right>edge;
            });
          });
          assert.ok(nextTabPeeks,'Part of the next tab should hint at a swipe');
          if(process.env.QA_BROWSER!=='webkit'){
            const cdp=await page.context().newCDPSession(page);
            const {x,y,width:navWidth,height:navHeight}=await botNav.boundingBox();
            const start=Math.floor(x+navWidth*0.76), cy=Math.floor(y+navHeight/2);
            await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:start,y:cy}]});
            for(let step=1;step<=5;step++){
              await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:start-step*36,y:cy}]});
            }
            await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
            await page.waitForFunction(()=>document.querySelector('nav[aria-label="Разделы бота"]').scrollLeft>40);
            await cdp.detach();
          }
        }
        // This fixture opens installed bot, not the wizard-created draft below.
        for(const name of ['Интеграции','Сценарий','Тарифы','Аудитория','Рассылки','Обзор']){
          await section(name).click();
          await activeFullyVisible(name);
          if(name==='Интеграции'){
            await contents.getByRole('heading',{name:'Интеграции',exact:true}).waitFor();
          }else if(submenu[name]){
            await submenu[name](page).waitFor();
          }else{
            await contents.getByRole('heading',{name:'Обзор бота',exact:true}).waitFor();
          }
          await check(name);
          if(name==='Рассылки'){
            await page.getByText('Создайте первую рассылку, чтобы отправить сообщение подписчикам.',{exact:true}).waitFor();
            await settled();
            await snap('broadcasts');
          }
        }
        await section('Обзор').focus();
        for(const name of ['Интеграции','Сценарий','Тарифы','Аудитория','Рассылки']){
          await page.keyboard.press('Tab');
          assert.ok(await section(name).evaluate(e=>e===document.activeElement&&e.matches(':focus-visible')));
        }
        await page.keyboard.press('Enter');
        await activeFullyVisible('Рассылки');
        await switcher.click();
        await page.getByRole('dialog',{name:'Выбор бота'}).getByRole('button',{name:/Fixture draft/}).first().click();
        await page.getByRole('button',{name:'Выбрать другого бота'}).getByText('Fixture draft',{exact:true}).waitFor();
        await section('Обзор').click();
        await activeFullyVisible('Обзор');
        await check('switch bot');
        await page.evaluate(()=>window.Telegram.WebApp.fixtureNativeBack());
        await list();
        for(let round=0;round<5;round++){
          await open.click();
          await back.click();
          await list();
          // Header can update before old content exits. Require the actual list CTA after each fast back.
          await contents.getByRole('button',{name:'Создать бота'}).first().waitFor();
          assert.equal(await contents.getByRole('heading',{name:'Обзор бота',exact:true}).count(),0);
        }
      }
      await page.getByRole('button',{name:'Создать бота'}).first().click();
      const modal=page.getByRole('dialog'),submit=modal.getByRole('button',{name:'Создать черновик'});
      if(shellMode){
        await modal.waitFor();
        await page.waitForFunction(()=>getComputedStyle(document.querySelector('[role=dialog]')).opacity==='1');
        const bb=await modal.boundingBox();
        console.log('SHEET '+width+' '+JSON.stringify({height:Math.round(bb.height),top:Math.round(bb.y)}));
        if(shots)await page.screenshot({path:path.join(shots,width+'-create.png'),animations:'disabled'});
        if(mobile){
          assert.ok(bb.height<=height-80&&bb.y>=safeTop);
          const lowerCard=await modal.getByText('В закрытые каналы — вручную.',{exact:true}).boundingBox();
          const footerBefore=await modal.locator('footer').boundingBox();
          assert.ok(lowerCard.y+lowerCard.height<=footerBefore.y,'MAX limitations must be visible before keyboard opens');
          const input=modal.getByRole('textbox',{name:'Название бота'});
          await input.focus();
          await page.evaluate(()=>{
            const vv=window.visualViewport;
            Object.defineProperties(vv,{
              height:{value:300,configurable:true},
              offsetTop:{value:22,configurable:true},
            });
            vv.dispatchEvent(new Event('resize'));
          });
          await page.waitForFunction(()=>document.querySelector('[role=dialog]').getBoundingClientRect().bottom<=323);
          const submitInViewport=await submit.boundingBox();
          assert.ok(submitInViewport.height>=44&&submitInViewport.y+submitInViewport.height<=302);
          const overflow=await modal.locator('form > div').first().evaluate(e=>e.scrollHeight>e.clientHeight);
          assert.ok(overflow);
          // Both the input and the lower platform control remain reachable with the keyboard open.
          await input.fill('Fixture new');
          await modal.getByRole('radio',{name:platform==='max'?'MAX':'Telegram',exact:true}).focus();
          await page.keyboard.press('Space');
          assert.ok(await submit.isEnabled());
          await page.evaluate(()=>{
            const vv=window.visualViewport;
            delete vv.height;
            delete vv.offsetTop;
            vv.dispatchEvent(new Event('resize'));
          });
          // Continue the normal create flow from a fresh closed form.
          await page.keyboard.press('Escape');
          await modal.waitFor({state:'hidden'});
          await page.getByRole('button',{name:'Создать бота'}).first().click();
        }
      }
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
      const adminResponses=shellMode?Promise.all(['/api/admin/overview','/api/admin/operations'].map(
        path=>page.waitForResponse(r=>new URL(r.url()).pathname===path&&r.ok())
      )):null;
      await account('Админка').click();
      await page.getByRole('navigation',{name:'Разделы администрирования'}).waitFor();
      await check('admin');
      if(adminResponses){
        // Finish the fixture responses before leaving this document for checkout; WebKit aborts pending requests on navigation.
        for(const response of await adminResponses)await response.finished();
      }
      if(shellMode){
        await page.goto('http://127.0.0.1/checkout/mobile-fixture');
        await page.getByRole('heading',{name:'Тестовый тариф',exact:true}).waitFor();
        const pay=page.getByRole('button',{name:/оплатить/i});
        assert.ok(await pay.isDisabled());
        await page.getByPlaceholder('name@example.com').fill('buyer@example.invalid');
        assert.ok(await pay.isDisabled());
        await page.getByRole('checkbox').check();
        await check('checkout');
        await pay.click();
        await page.getByRole('heading',{name:'Счёт успешно оплачен!'}).waitFor();
        assert.equal(await page.getByRole('link',{name:'Вернуться в бота'}).getAttribute('href'),'https://t.me/fixture_bot');
      }
      assert.deepEqual(errors,[]);
      console.log(width+': '+platform+' / '+[...endpoints].join(', '));
    } catch(e) {
      console.error(width+'/'+platform, e.message, errors, (await page.locator('body').innerText()).slice(0,1200));
      throw e;
    }finally {await page.close();}
  }
}finally{await browser.close();}
})().catch(err=>{console.error(err.message);process.exitCode=1;});