/* From frontend, after build: node ../backend/qa_fresh/bot_card_revenue_browser.cjs <playwright package> <synthetic auth JSON> */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium, devices } = require(process.argv[2] || 'playwright');
const source = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const root = path.resolve('dist');
const shots = process.env.QA_TREND_SHOTS;
if (shots) fs.mkdirSync(shots,{recursive:true});
const mime = {'.html':'text/html','.js':'application/javascript','.css':'text/css',
              '.svg':'image/svg+xml','.png':'image/png','.jpg':'image/jpeg','.webp':'image/webp'};
const vars = {left:'Ровный старт', right:'Поздние продажи', zero:'Пустая неделя', undated:'Нет даты оплаты',
              draft:'Черновик без кассы', malformed:'Повреждённые даты', old:'Ответ без истории'};
const sizes = [[320,568],[390,844],[1440,900]];

(async()=>{
const browser=await chromium.launch({headless:true,timeout:8500,executablePath:process.env.QA_BROWSER_EXECUTABLE||undefined});
try{
  for(const [width,height] of sizes){
    const mobile=width<768;
    const page=await browser.newPage({...(mobile?devices['iPhone 13']:{}),viewport:{width,height},
      deviceScaleFactor:1,reducedMotion:'reduce',timezoneId:'America/Los_Angeles',serviceWorkers:'block'});
    page.setDefaultTimeout(7500);
    const errors=[];
    const requests=[];
    const fixture=structuredClone(source);
    const a=fixture.bots.find(b=>b.displayName===vars.left);
    const bad=structuredClone(a); bad.id=99050;bad.displayName=vars.malformed;
    bad.revenue7d[1].date=bad.revenue7d[0].date;
    const older=structuredClone(a);older.id=99051;older.displayName=vars.old;delete older.revenue7d;
    fixture.bots.unshift(...fixture.bots.splice(fixture.bots.indexOf(a),1));
    fixture.bots.push(bad,older);
    page.on('pageerror',err=>errors.push(err.message));
    await page.addInitScript(()=>{
      localStorage.setItem('bot_father_theme','dark');
      window.Telegram={WebApp:{
        platform:'ios',initData:'synthetic-fixture-only',
        initDataUnsafe:{user:{id:94421,first_name:'QA'}},expand(){},ready(){},
        BackButton:{show(){},hide(){},onClick(){},offClick(){}},HapticFeedback:{notificationOccurred(){}},
      }};
    });
    await page.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url()),p=url.pathname,m=req.method();
      if(url.hostname!=='127.0.0.1')return r.abort();
      const ok=obj=>r.fulfill({status:200,json:obj});
      if(p.startsWith('/api/'))requests.push(m+' '+p);
      if(p==='/api/auth')return ok(fixture);
      if(p==='/api/bots')return ok({bots:fixture.bots});
      if(p==='/api/events')return r.fulfill({status:200,body:'',contentType:'text/event-stream'});
      if(/^\/api\/bots\/\d+\/leads$/.test(p)&&m==='DELETE'){
        const target=fixture.bots.find(b=>String(b.id)===p.split('/')[3]);
        assert.ok(target&&(target.displayName===vars.left||target.displayName===vars.undated));
        target.revenue7d=a.revenue7d.map(day=>({...day,revenueMinor:0}));
        target.revenue=0;
        target.sales=0;
        target.usersCount=0;
        return ok({status:'ok',archivedCount:1,archivedBroadcasts:0,revenue7d:target.revenue7d});
      }
      if(p==='/api/bots/'+a.id&&(m==='PUT'||m==='PATCH')){
        assert.equal(req.postDataJSON().offerUrl,'https://example.invalid/oferta');
        a.offerUrl=req.postDataJSON().offerUrl;
        return ok({...a,revenue7d:null,revenue:0,sales:0});
      }
      if(p.endsWith('/funnel'))return ok({version:2,nodes:[],funnelComplete:false});
      if(p.startsWith('/api/'))return ok({});
      const f=path.resolve(root,'.'+(p==='/'?'/index.html':decodeURIComponent(p)));
      if(!f.startsWith(root+path.sep)||!fs.existsSync(f))return r.abort();
      return r.fulfill({path:f,contentType:mime[path.extname(f)]});
    });
    const card=name=>page.getByRole('article',{name,exact:true});
    const graph=name=>card(name).getByRole('img',{name:/Выручка за 7 дней \(МСК\)/});
    const bars=name=>graph(name).locator('rect');
    try{
      await page.goto('http://127.0.0.1/');
      const left=card(vars.left),right=card(vars.right);
      await left.waitFor();
      await right.waitFor();
      const leftGraph=graph(vars.left),rightGraph=graph(vars.right);
      const positions=locator=>locator.evaluateAll(nodes=>nodes.map(el=>Number(el.getAttribute('x'))));
      assert.deepEqual(await positions(bars(vars.left)),[3,17]);
      assert.deepEqual(await positions(bars(vars.right)),[73,87]);
      assert.deepEqual(await bars(vars.left).evaluateAll(nodes=>nodes.map(e=>Number(e.getAttribute('height'))).map(Math.round)),[22,4]);
      await left.getByText(/^17,5\s*₽$/).waitFor();
      await right.getByText(/^36\s*₽$/).first().waitFor();
      assert.match(await leftGraph.getAttribute('aria-label'),/11\.12.*14,75.*17\.12.*0\s*₽/);
      assert.match(await rightGraph.getAttribute('aria-label'),/17\.12.*32,23\s*₽/);
      await card(vars.zero).getByText('Нет выручки',{exact:true}).waitFor();
      for(const name of [vars.undated,vars.malformed,vars.old]){
        await card(name).getByText('Нет данных',{exact:true}).waitFor();
        assert.equal(await graph(name).count(),0);
      }
      assert.equal(await graph(vars.zero).count(),0);
      await card(vars.draft).getByText('Нет кассы',{exact:true}).waitFor();
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1));
      for(const c of [left,right,card(vars.zero),card(vars.undated)]){
        const {border,inner}=await c.evaluate(e=>({border:e.getBoundingClientRect().right,inner:e.querySelector('figure').getBoundingClientRect().right}));
        assert.ok(inner<=border+1);
      }
      assert.ok(requests.every(x=>!x.includes('/stats/chart')));
      if(shots)await page.screenshot({path:path.join(shots,width+'-revenue-trend.png'),animations:'disabled'});
      if(width===390){
        await left.getByRole('button',{name:'Открыть бота',exact:true}).click();
        await page.getByRole('navigation',{name:'Разделы бота'}).getByRole('button',{name:'Интеграции',exact:true}).click();
        const offer=page.getByRole('region',{name:'Оферта'});
        await offer.getByRole('button',{name:/Указать ссылку/}).click();
        await offer.getByRole('textbox',{name:'Ссылка на оферту'}).fill('https://example.invalid/oferta');
        await offer.getByRole('button',{name:'Сохранить',exact:true}).click();
        await offer.getByText('https://example.invalid/oferta',{exact:true}).waitFor();
        await page.getByRole('button',{name:'К списку ботов',exact:true}).click();
        await leftGraph.waitFor();
        assert.deepEqual(await positions(bars(vars.left)),[3,17]);
        await left.getByRole('button',{name:/Открыть меню бота/}).click();
        await page.getByRole('menuitem',{name:'Очистить CRM',exact:true}).click();
        await page.getByRole('alertdialog').getByRole('button',{name:'Сбросить',exact:true}).click();
        await left.getByText('Нет выручки',{exact:true}).waitFor();
        assert.equal(await leftGraph.count(),0);
        await rightGraph.waitFor();
        const done=page.getByRole('dialog',{name:'CRM очищена'});
        await done.getByRole('button',{name:'Готово',exact:true}).click();
        await done.waitFor({state:'hidden'});
        await card(vars.undated).getByRole('button',{name:/Открыть меню бота/}).click();
        await page.getByRole('menuitem',{name:'Очистить CRM',exact:true}).click();
        await page.getByRole('alertdialog').getByRole('button',{name:'Сбросить',exact:true}).click();
        await card(vars.undated).getByText('Нет выручки',{exact:true}).waitFor();
      }
      assert.deepEqual(errors,[]);
      console.log(width+': chart, isolated series, zero, unavailable, layout'+(width===390?', settings save and CRM clear':''));
    }catch(error){
      console.error(width,error.message,errors,(await page.locator('body').innerText()).slice(0,1200));
      throw error;
    }finally{await page.close();}
  }
}finally{await browser.close();}
})().catch(err=>{console.error(err.message);process.exitCode=1;});
