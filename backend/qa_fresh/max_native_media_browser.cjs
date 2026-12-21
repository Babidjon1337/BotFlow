/* Run from frontend after build. Every request is fulfilled by deterministic fixtures. */
const pw = require(process.argv[2] || 'playwright');
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const local = path.resolve('dist');
const files = Object.fromEntries(Object.entries({mp3:'audio/mpeg',pdf:'application/pdf',txt:'text/plain',mp4:'video/mp4',png:'image/png'}).map(
  ([ext,mimeType]) => [ext,{name:'пример.'+ext,mimeType,buffer:Buffer.from('local fixture bytes, not a provider test')}]));
async function waitFor(fn){for(let i=0;i<700;i++){if(fn())return;await new Promise(r=>setTimeout(r,80))}throw Error('fixture request not observed');}
async function run(browser,view,width) {
  console.log('Checking native MAX',view,width);
  const page=await browser.newPage({viewport:{width,height:844},serviceWorkers:'block',reducedMotion:'reduce'});
  page.setDefaultTimeout(90000);
  const bot={id:812,platform:'max',name:'local',displayName:'local',status:'draft',mediaSyncDone:true,usersCount:2};
  const user={telegram_id:10123,first_name:'Local',subscription_status:'none',billing_enabled:false};
  const uploads=[],creates=[],errors=[],previews=[];
  let firstListFailure=view==='broadcasts' && width===390;
  const nodes=[{id:'start',kind:'message',step:'Приветствие',content:'Начало',buttonText:'Дальше'},
    {id:'push1',kind:'reminder',step:'Дожим 1',content:'Напоминание',buttonText:'Тарифы',delay:'1ч'},
    {id:'payment',kind:'payment',step:'Оплата',tariffs:[]}];
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(view=>{localStorage.setItem('botflow_route_v1',JSON.stringify({level:'bot',view}));localStorage.setItem('bot_father_activeBotId','812');
    window.Telegram={WebApp:{initData:'fixture',platform:'ios',expand(){},ready(){},openLink(){},openTelegramLink(){},
      BackButton:{show(){},hide(){},onClick(){},offClick(){}},HapticFeedback:{notificationOccurred(){}}}}}, view);
  await page.route('**/*',async r=>{
    const url=new URL(r.request().url()),p=url.pathname,m=r.request().method();
    if(url.hostname!=='127.0.0.1')return r.abort();
    const json=(data,status=200)=>r.fulfill({status,contentType:'application/json; charset=utf-8',body:JSON.stringify(data)});
    if(p==='/api/auth')return json({status:'ok',user,bots:[bot]});
    if(p==='/api/bots')return json({bots:[bot]}); if(p==='/api/bots/812')return json(bot);
    if(p==='/api/billing/status')return json(user);
    if(p.endsWith('/audience/summary'))return json({all:2,paid:0,unpaid:2});
    if(p.endsWith('/funnel'))return json({version:2,nodes});
    if(p.endsWith('/media')&&m==='POST') {
      const nodeId=url.searchParams.get('node_id'),body=r.request().postDataBuffer().toString();
      const ext=Object.keys(files).find(key=>body.includes('.'+key+'"'));
      assert.ok(ext); uploads.push([nodeId,ext]);
      const id='00000000-0000-4000-8000-'+String(uploads.length).padStart(12,'0');
      return json({id,nodeId,fileId:'max:'+id,mediaType:ext==='mp4'?'video':ext==='png'?'photo':'document'});
    }
    if(p.endsWith('/broadcasts')&&m==='POST') {creates.push(r.request().postDataJSON());return json({id:'local',status:'queued'})}
    if(p.endsWith('/broadcasts')) { if(firstListFailure){firstListFailure=false;return json({detail:'fixture read unavailable'},503);} return json({broadcasts:[]}); }
    if(p.endsWith('/preview')){previews.push(p);return r.abort()}
    if(p==='/api/events')return r.fulfill({body:'',contentType:'text/event-stream'});
    if(p.startsWith('/api/'))return json({});
    const name=path.resolve(local,'.'+(p==='/'?'/index.html':p));if(!name.startsWith(local+path.sep)||!fs.existsSync(name))return r.abort();
    return r.fulfill({path:name,contentType:({'.js':'application/javascript','.css':'text/css','.html':'text/html','.svg':'image/svg+xml','.png':'image/png'})[path.extname(name)]})
  });
  try {
    await page.goto('http://127.0.0.1/');
    if(view==='broadcasts') {
      if(width<1024) { await page.getByRole('button',{name:'Повторить загрузку',exact:true}).click(); await page.getByRole('button',{name:'Новая рассылка'}).click(); }
      const root=width<1024?page.getByRole('dialog'):page.locator('body');
      const picker=root.locator('input[type=file]').last(),send=root.getByRole('button',{name:/Отправить .*подписчикам/});
      const accept=await picker.getAttribute('accept');assert.ok(accept.includes('audio/mpeg') && accept.includes('video/mp4') && accept.includes('.pdf'));
      await picker.setInputFiles(files.mp3);await root.getByText('пример.mp3',{exact:true}).waitFor();
      assert.equal(await root.getByRole('button',{name:'Консультация',exact:true}).isEnabled(),false);
      await root.getByRole('button',{name:'Удалить медиа'}).click();
      if(width<1024) await picker.setInputFiles(files.mp3);
      else await picker.setInputFiles([files.mp4,files.png]);
      await send.click();await waitFor(()=>creates.length===1);
      const wanted=width<1024?['mp3']:['mp4','png'];
      assert.deepEqual(uploads,wanted.map(ext=>['broadcast',ext]));
      assert.equal(creates[0].mediaAssetIds.length,wanted.length);
      assert.equal(creates[0].text,'');
    } else {
      for(const [id,ext] of [['start','pdf'],['push1','mp4']]){
        const toggle=page.locator('button[aria-controls="funnel-step-'+id+'"]');
        if(await toggle.getAttribute('aria-expanded')!=='true')await toggle.click();
        const panel=page.locator('#funnel-step-'+id),picker=panel.locator('input[type=file]').first();
        const accept=await picker.getAttribute('accept');assert.ok(!accept.includes('mp3') && accept.includes('video/mp4') && accept.includes('.pdf'));
        await picker.setInputFiles(files.mp3);await panel.getByRole('alert').filter({hasText:'MP3'}).waitFor();
        await picker.setInputFiles(files[ext]);
        await waitFor(()=>uploads.some(([n,k])=>n===id&&k===ext));
        await panel.getByText('пример.'+ext,{exact:true}).first().waitFor();
        if(id==='start'){
          await picker.setInputFiles(files.png);await panel.getByRole('alert').filter({hasText:'по одному'}).waitFor();
        }
      }
      assert.deepEqual(uploads,[['start','pdf'],['push1','mp4']]);assert.deepEqual(previews,[]);
    }
    assert.deepEqual(errors,[]); console.log('OK native MAX',view,width);
  } catch (err) {
    console.error('fixture state:', view, width, 'errors:', errors, 'upload attempts:', uploads,
                  'UI:', (await page.locator('body').innerText()).slice(0,1000)); throw err;
  } finally {await page.close();}
}
(async()=>{const engine=process.env.QA_BROWSER||'chromium'; const browser=await pw[engine].launch({executablePath:process.env.QA_BROWSER_EXECUTABLE||undefined});
  try {for(const view of process.env.QA_VIEW ? [process.env.QA_VIEW] : ['broadcasts','scenario'])for(const width of process.env.QA_WIDTH ? [Number(process.env.QA_WIDTH)] : [390,1440])await run(browser,view,width);}
  finally{await browser.close()}})().catch(err=>{console.error(err.message);process.exitCode=1});
