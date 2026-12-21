/* node max_native_media_rules.cjs (Node 20 with project's TypeScript); no temp files or network. */
const assert=require('node:assert/strict'), fs=require('node:fs'),path=require('node:path');
const frontend=path.resolve(__dirname,'../../frontend');
const ts=require(require.resolve('typescript',{paths:[frontend]}));
const code=ts.transpileModule(fs.readFileSync(path.join(frontend,'src/utils/maxNativeMedia.ts'),'utf8'),
  {compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}, reportDiagnostics:true});
assert.equal(code.diagnostics.length,0);
(async()=>{const {maxSelectionIssue:issue, maxFileKind:kind, MAX_BROADCAST_ACCEPT,MAX_STEP_ACCEPT} =
  await import('data:text/javascript;base64,'+Buffer.from(code.outputText).toString('base64'));
const f=(name,type,size=10)=>({name,type,size});
assert.ok(MAX_BROADCAST_ACCEPT.includes('.mp3')&&!MAX_STEP_ACCEPT.includes('.mp3'));assert.equal(kind('TEST.MP4'),'video');
assert.equal(issue([f('a.mp4','video/mp4'),f('b.jpg','image/jpeg')],[],'step',true),null);
assert.equal(issue([f('a.pdf','application/pdf')],[],'step',true),null);
assert.equal(issue([f('файл.txt','application/octet-stream')],[],'broadcast',true),null);
assert.equal(issue([f('a.mp3','audio/mpeg')],[],'broadcast',false),null);
assert.match(issue([f('a.mp3','audio/mpeg')],[],'step',true),/без кнопки/);
assert.match(issue([f('a.mp3','audio/mpeg')],[],'broadcast',true),/без кнопки/);
assert.match(issue([f('a.pdf','application/pdf')],['video'],'step',true),/по одному/);
assert.match(issue([f('a.pdf','application/pdf')],[],'payment',true),/только фото/);
assert.match(issue([f('a.mp4','audio/mpeg')],[],'step',true),/расширению/);
assert.match(issue([f('a.mp4','video/mp4',10*1024*1024+1)],[],'broadcast',true),/10 МБ/);
assert.match(issue([f('a.jpg','image/jpeg',0)],[],'broadcast',true),/пуст/);
assert.match(issue([f('a.mp4','')],Array(10).fill('photo'),'step',true),/до 10/);
assert.match(issue([f('a.mkv','video/x-matroska')],[],'step',true),/MP4/);
assert.match(issue([f('x.constructor','')],[],'broadcast',false),/Выберите/);
assert.equal(kind('x.constructor'),undefined);
console.log('OK: 17 MAX picker rules; no files or HTTP');
})().catch(err=>{console.error(err.message);process.exitCode=1;});
