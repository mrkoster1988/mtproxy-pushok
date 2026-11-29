// Actual fleet component and styles against synthetic HTTP responses only.
// The small host below supplies the application's documented globals; no live API is used.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'..'),output=process.env.FLEET_UI_OUTPUT||'/tmp';
const origin='https://mini.pushok.test',clone=value=>JSON.parse(JSON.stringify(value));
const probeToken='fixture-probe-key-not-a-real-secret-67890';
const planToken='gAAAAA-fixture-opaque-plan-token-not-a-real-secret-1234567890==';
fs.mkdirSync(output,{recursive:true});

function planFixture(row,payload,blocked=false){
 const now=1800000000;
 return {schema_version:1,source_server_id:row.id,source_version:row.version,policy_version:1,generated_at:now,expires_at:now+120,
  read_only:true,capacity_reserved:false,mode:payload.lost?'lost':'planned',deadline:now+(payload.lost?0:payload.deadline_hours*3600),can_start:!blocked,
  counts:{primary_active:7,primary_pending:1,technical_devices:5,ready_standby:3,standby_preparing:1,busy_accounts:0,new_slots_needed:4,capacity_shortfall:blocked?2:0,standby_only_accounts:1,peers_to_revoke:12},
  targets:[{id:row.id==='server-1'?'server-2':'server-1',name:'Резервный узел',current_used:7,capacity:500,existing_reservations:3,new_reservations:4,free_after:489}],
  blockers:blocked?[{code:'capacity_shortfall',count:2}]:[],warnings:['peer_preparation_required','client_receipt_unknown','remaining_reserve_unconfirmed','standby_separation_unconfirmed','standby_only_affected','remote_revocation_required'],
  plan_token:planToken};
}

function fixture(){
 const row={id:'server-1',name:'Амстердам',location:'Нидерланды',domain:'wg1.pushok.shop',endpoint_ip:'8.8.8.8',
  topology:{provider:'Provider A',failure_domain:'Amsterdam host'},resilience:{subscriptions:7,standby_ready:3,standby_pending:1,standby_missing:3,standby_non_independent:2},
  dns_state:'ready',state:'draining',health:'ok',traffic_verified:false,probe_status:'unhealthy',archived:false,has_additional_endpoints:true,
  load_score:.25,capacity:500,occupied:10,primary_count:7,standby_count:3,version:1,
  api_checked_at:1799996400,checked_at:1800000000,error_code:null,
  readiness:{can_activate:false,eligible_for_new:false,activation_blockers:['probe_unhealthy'],allocation_blockers:['probe_unhealthy','node_inactive'],configuration_scope:'standard'},
  observer:{registered:true,probe_id:'probe-1',generation:7,status:'unhealthy',failure_code:'https_failed',checked_at:1800000000,received_at:1800000001,report_expires_at:1800000180},
  settings:{api:'wgdashboard',url:'https://panel.example.invalid',configuration:'wg0',panel_timezone:'Europe/Moscow',schedule_expiry:true,token_configured:true}};
 return {nodes:[row,{...clone(row),id:'server-2',name:'Хельсинки',location:'Финляндия',domain:'wg2.pushok.shop',
  state:'disabled',health:'unknown',probe_status:'unregistered',capacity:0,load_score:null,dns_state:'pending',checked_at:null,api_checked_at:null,has_additional_endpoints:false,
  readiness:{can_activate:false,eligible_for_new:false,activation_blockers:['api_unchecked','dns_pending','probe_unregistered'],allocation_blockers:['node_inactive'],configuration_scope:'standard'},
  observer:{registered:false,probe_id:null,generation:null,status:'unregistered',failure_code:null,checked_at:null,received_at:null,report_expires_at:null}}],
  operations:[{id:'move-1',source_server_id:'server-1',state:'revoking',total:7,completed:7,failed:0,error:'RemoteRevokeUnconfirmed',pending_revocations:3,deadline:1800086400,lost:false}],
  policy:{enabled:true,standby_count:1,version:1,standby_separation:'different_provider'},
  capabilities:{drain_plan:true,standby_separation:true,topology:true}};
}
function setup(row){
 const report='https://pushok.shop/shop/api/admin/wg-fleet/probes/report';
 return {schema_version:1,report_url:report,assignment_url:'https://pushok.shop/shop/api/admin/wg-fleet/probes/assignment',
  config_template:{schema_version:1,server_id:row.id,server_version:row.version,probe_id:row.observer.probe_id,generation:row.observer.generation,
   namespace:'<NAMESPACE>',interface:'<INTERFACE>',server_public_key:'<PUBLIC_KEY>',dns_server:'<DNS>',https_url:'<HTTPS_URL>',https_status:200,
   bandwidth_capacity_bps:'<CAPACITY>',metrics_ssh:{host:'<HOST>',port:22,user:'<USER>',private_key_file:'<KEY_FILE>',known_hosts_file:'<HOSTS_FILE>',interface:'<INTERFACE>'},
   report_url:report,token_file:'<TOKEN_FILE>',state_file:'<STATE_FILE>'},required_inputs:['namespace','token_file'],instructions:['Заполните шаблон на независимом узле проверки.']};
}
const shell=`'use strict';
let me=null,token='',errors={};
const hasDeveloperAccess=user=>Boolean(user?.is_developer||user?.is_owner);
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node;}
function notice(message){document.getElementById('notice').textContent=message;}
async function api(url,options={}){
 let response;try{response=await fetch('/api'+url,{method:options.method||'GET',headers:{'Content-Type':'application/json'},body:options.body?JSON.stringify(options.body):undefined});}
 catch{throw new Error(errors.wg_fleet_change_unconfirmed);}
 const value=await response.json();if(!response.ok)throw new Error(errors[value.detail]||errors.wg_fleet_unknown_error);return value;
}
`;
const html='<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'+
 '<link rel="stylesheet" href="/styles.css"><link rel="stylesheet" href="/vpn-fleet.css"><link rel="stylesheet" href="/observer-hosts.css">'+
 '<title>Проверка компонента серверов</title><body><main id="fleet-target" style="max-width:1200px;margin:auto;padding:16px"></main><p id="notice" role="status"></p>'+
 '<script src="/fixture-shell.js"></script><script src="/observer-hosts.js"></script><script src="/vpn-fleet.js"></script></body></html>';

async function contains(page,selector,text){await page.waitForFunction(({selector,text})=>document.querySelector(selector)?.textContent.includes(text),{selector,text});}
async function layout(page){
 const widths=await page.evaluate(()=>({viewport:innerWidth,page:document.documentElement.scrollWidth,section:document.getElementById('fleet-target').scrollWidth,client:document.getElementById('fleet-target').clientWidth}));
 assert.ok(widths.page<=widths.viewport+1&&widths.section<=widths.client+1,'Fleet must fit viewport: '+JSON.stringify(widths));
}

async function run(browser,width){
 const context=await browser.newContext({viewport:{width,height:900},locale:'ru-RU',timezoneId:'Europe/Moscow',reducedMotion:'reduce'});
 const page=await context.newPage();page.setDefaultTimeout(10000);await page.clock.install();
 const state=fixture(),writes=[],unexpected=[],errors=[],consoleText=[],receipts=new Map(),revocations=new Map();
 let actor={role:'advertiser',is_developer:true},snapshots=0,firstEnroll=true,mixedEnrollment=true,enrollments=0,failSnapshot=false,replaceDuringRevoke=false;
 const plans=[],drainReceipts=new Map();let planBlocked=false,firstDrain=true;
 page.on('pageerror',error=>errors.push(error.message));page.on('console',message=>consoleText.push(message.text()));
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url()),p=url.pathname,method=request.method();
  if(url.origin!==origin){unexpected.push(url.origin+p);return route.abort();}
  if(p==='/')return route.fulfill({contentType:'text/html',body:html});
  if(p==='/fixture-shell.js')return route.fulfill({contentType:'text/javascript',body:shell});
  if(['/styles.css','/vpn-fleet.css','/vpn-fleet.js','/observer-hosts.css','/observer-hosts.js'].includes(p))return route.fulfill({contentType:p.endsWith('.js')?'text/javascript':'text/css',body:fs.readFileSync(root+'/api/web'+p)});
  if(p==='/favicon.ico')return route.fulfill({status:204,body:''});
  if(p==='/api/vpn/fleet'&&method==='GET'){
   snapshots++;if(failSnapshot)return route.fulfill({status:503,json:{detail:'wg_fleet_node_unavailable'}});
   const data=clone(state);data.can_manage=!!(actor.is_developer||actor.is_owner);
   if(!data.can_manage)data.nodes.forEach(row=>delete row.settings);
   return route.fulfill({json:data});
  }
  if(p.startsWith('/api/vpn/fleet/')&&method==='POST'){
   const action=p.split('/').at(-1),body=request.postDataJSON(),{payload}=body;
   if(action==='drain_plan'){assert.equal('request_id' in body,false);plans.push(clone(body));const row=state.nodes.find(node=>node.id===payload.id);return route.fulfill({json:{plan:planFixture(row,payload,planBlocked)}});}
   writes.push({action,...body});
   if(!(actor.is_developer||actor.is_owner))return route.fulfill({status:403,json:{detail:'wg_fleet_role_required'}});
   if(action==='deploy_approve'||action==='deploy_reject'){
    const job=state.deploy_jobs?.find(row=>row.id===payload.id);
    if(!job||job.decision!=='pending'||job.version!==payload.version||job.ip!==payload.confirm_ip)return route.fulfill({status:409,json:{detail:'deploy_offer_changed'}});
    job.decision=action==='deploy_approve'?'approved':'rejected';job.version++;
    return route.fulfill({json:{job:clone(job)}});
   }
   const row=state.nodes.find(node=>node.id===payload.id);
   if(action==='policy'){state.policy={...state.policy,...payload,version:state.policy.version+1};return route.fulfill({json:{policy:state.policy}});}
   if(action==='update'){
    for(const key of ['name','location','capacity'])if(key in payload)row[key]=payload[key];
    for(const key of ['provider','failure_domain'])if(key in payload)row.topology[key]=payload[key];row.version++;
    return route.fulfill({json:{node:clone(row)}});
   }
   if(action==='drain'){
    assert.equal(payload.plan_token,planToken);
    if(!drainReceipts.has(body.request_id)){
     const operation={id:'move-2',source_server_id:payload.id,state:'preparing',total:3,completed:0,failed:0,error:null,pending_revocations:3,deadline:1800086400,lost:payload.lost};
     state.operations.unshift(operation);drainReceipts.set(body.request_id,{payload:clone(payload),operation});
    }else assert.deepEqual(drainReceipts.get(body.request_id).payload,payload);
    if(firstDrain){firstDrain=false;return route.abort('timedout');}
    return route.fulfill({status:202,json:{operation:drainReceipts.get(body.request_id).operation}});
   }
   if(action==='probe_setup')return route.fulfill({json:{setup:setup(row)}});
   if(action==='check'){row.api_checked_at++;return route.fulfill({json:{node:clone(row)}});}
   if(action==='probe_enroll'){
    if(!receipts.has(body.request_id)){
     assert.equal(payload.version,row.version);row.version++;enrollments++;
     row.observer={registered:true,probe_id:'new-probe-'+enrollments,generation:(row.observer.generation||0)+1,status:'never_reported',failure_code:null,checked_at:null,received_at:null,report_expires_at:null};
     row.readiness={can_activate:false,eligible_for_new:false,activation_blockers:['probe_never_reported'],allocation_blockers:['probe_never_reported','node_inactive'],configuration_scope:'standard'};
     receipts.set(body.request_id,{payload:clone(payload),probe_id:row.observer.probe_id,generation:row.observer.generation});
    }
    const receipt=receipts.get(body.request_id);assert.deepEqual(receipt.payload,payload);
    if(firstEnroll){firstEnroll=false;return route.abort('timedout');}
    const result={node:clone(row),enrollment:{server_id:row.id,server_version:row.version,probe_id:receipt.probe_id,generation:receipt.generation,token:probeToken},setup:setup(row)};
    if(mixedEnrollment){mixedEnrollment=false;result.setup.config_template.probe_id='wrong-probe';result.setup.config_template.generation++;}
    return route.fulfill({json:result});
   }
   if(action==='probe_revoke'){
    if(!revocations.has(body.request_id)){
     assert.equal(payload.version,row.version);assert.equal(payload.probe_id,row.observer.probe_id);assert.equal(payload.generation,row.observer.generation);
     revocations.set(body.request_id,clone(payload));row.version++;row.observer.registered=false;row.observer.status='revoked';
     if(replaceDuringRevoke){replaceDuringRevoke=false;row.version++;row.observer={...row.observer,registered:true,probe_id:'replacement-after-revoke',generation:row.observer.generation+1,status:'never_reported'};return route.abort('timedout');}
    }else assert.deepEqual(revocations.get(body.request_id),payload);
    return route.fulfill({json:{node:clone(row)}});
   }
  }
  unexpected.push(method+' '+p);return route.fulfill({status:404,json:{detail:'Unexpected fixture request'}});
 });
 async function open(user=actor){
  actor=user;await page.evaluate(async user=>{location.hash='#/management/vpn-fleet';me=user;token=crypto.randomUUID();await window.pushokVpnFleet.show(document.getElementById('fleet-target'));},user);
 }
 async function enrollment(){
  const missed=firstEnroll,first=page.locator('[data-node-id="server-1"]');
  await first.getByRole('button',{name:/^(Подключить проверку трафика|Заменить доступ проверки)$/}).click();
  const confirm=first.getByRole('button',{name:'Выдать новый доступ',exact:true});if(await confirm.isVisible())await confirm.click();
  if(missed){
   await contains(page,'[data-node-id="server-1"] > .vpn-fleet-feedback','не подтвердил');
   const version=state.nodes[0].version;await page.clock.runFor(12050);await contains(page,'[data-node-id="server-1"] .vpn-fleet-observer-status','Ожидается первый отчёт');
   await first.getByRole('button',{name:'Повторить получение доступа',exact:true}).click();
   await contains(page,'[data-node-id="server-1"] > .vpn-fleet-feedback','не подтвердил');
   assert.equal(await page.getByLabel('Секрет проверки',{exact:true}).count(),0,'Mixed identity must not expose credentials');
   assert.equal(await first.locator('.vpn-fleet-setup').count(),0,'Mixed identity must not expose a template');
   await first.getByRole('button',{name:'Повторить получение доступа',exact:true}).click();
   const attempts=writes.filter(row=>row.action==='probe_enroll');assert.equal(attempts.length,3);
   for(const item of attempts){assert.equal(item.request_id,attempts[0].request_id);assert.deepEqual(item.payload,attempts[0].payload);}
   assert.equal(receipts.size,1);assert.equal(state.nodes[0].version,version);
  }
  const secret=page.getByLabel('Секрет проверки',{exact:true});await secret.waitFor({state:'visible'});
  assert.equal(await secret.getAttribute('type'),'password');assert.ok(await secret.evaluate(input=>input.readOnly));
  assert.equal((await secret.inputValue())===probeToken,true);
  assert.equal(await page.evaluate(value=>document.body.textContent.includes(value)||JSON.stringify({...localStorage,...sessionStorage}).includes(value),probeToken),false);
  return secret.elementHandle();
 }
 async function exercisePlan(card){
  const before=writes.length;
  await card.getByRole('button',{name:'Перенести пользователей',exact:true}).click();
  const form=card.locator('.vpn-fleet-plan-form'),start=form.getByRole('button',{name:'Начать перенос',exact:true}),refresh=form.getByRole('button',{name:'Рассчитать перенос',exact:true});
  await contains(page,'[data-node-id="'+await card.getAttribute('data-node-id')+'"] .vpn-fleet-plan','Можно начать перенос');
  assert.equal(writes.length,before,'Preview must not execute a mutation');assert.equal(await start.isEnabled(),true);
  assert.match(await form.textContent(),/Основные подписки7.*Технические профили5.*Резерв подготовлен3/);
  await form.getByLabel('Время на переход, часов',{exact:true}).fill('48');assert.equal(await start.isDisabled(),true);
  await refresh.click();await start.waitFor({state:'visible'});await page.waitForFunction(()=>!document.querySelector('.vpn-fleet-plan-form button[type=submit]').disabled);
  const id=await card.getAttribute('data-node-id');state.nodes.find(row=>row.id===id).version++;
  await page.clock.runFor(12050);await contains(page,'[data-node-id="'+id+'"] .vpn-fleet-plan-form > .vpn-fleet-feedback','изменились');
  assert.equal(await start.isDisabled(),true);
  planBlocked=true;await refresh.click();await contains(page,'[data-node-id="'+id+'"] .vpn-fleet-plan','не хватает мест');
  assert.equal(await start.isDisabled(),true);await layout(page);
  await form.screenshot({path:path.join(output,'vpn-fleet-'+width+'-plan-blocked.png')});
  planBlocked=false;await refresh.click();await contains(page,'[data-node-id="'+id+'"] .vpn-fleet-plan','Можно начать перенос');
  await page.clock.runFor(120100);await contains(page,'[data-node-id="'+id+'"] .vpn-fleet-plan-form > .vpn-fleet-feedback','устарел');
  assert.equal(await start.isDisabled(),true);
  await refresh.click();await contains(page,'[data-node-id="'+id+'"] .vpn-fleet-plan','Можно начать перенос');
  await form.getByLabel('Аварийный перенос без ожидания клиентов',{exact:true}).check();assert.equal(await start.isDisabled(),true);
  await refresh.click();await contains(page,'[data-node-id="'+id+'"] .vpn-fleet-plan','Аварийный перенос: без переходного периода');
  assert.equal(plans.at(-1).payload.lost,true);assert.equal(plans.at(-1).payload.deadline_hours,48);
  await layout(page);await form.screenshot({path:path.join(output,'vpn-fleet-'+width+'-plan-ready.png')});
  assert.equal(await page.evaluate(value=>document.documentElement.outerHTML.includes(value)||JSON.stringify({...localStorage,...sessionStorage}).includes(value),planToken),false);
  await start.click();await contains(page,'[data-node-id="'+id+'"] .vpn-fleet-plan-form > .vpn-fleet-feedback','не подтвердил');
  const retry=form.getByRole('button',{name:'Повторить подтверждение',exact:true});
  assert.equal(await form.getByLabel('Время на переход, часов',{exact:true}).isDisabled(),true);
  await page.clock.runFor(120100);assert.equal(await retry.isEnabled(),true,'A lost ACK can be reconciled after the preview expires');
  await retry.click();await contains(page,'[data-operation-id="move-2"]','Готовятся новые подключения');
  const attempts=writes.filter(row=>row.action==='drain');assert.equal(attempts.length,2);assert.deepEqual(attempts[0],attempts[1]);assert.equal(drainReceipts.size,1);
 }

 try{
  await page.goto(origin+'/#/management/vpn-fleet');
  for(const user of [{role:'advertiser'},{role:'developer'}]){
   const before=snapshots;await open(user);assert.equal(snapshots,before);assert.equal(await page.locator('.vpn-fleet-card').count(),0);
  }
  await open({role:'advertiser',is_developer:true});await layout(page);
  assert.equal(await page.locator('body').evaluate(node=>getComputedStyle(node).backgroundColor),'rgb(11, 23, 40)');
  assert.equal(await page.locator('.observer-hosts').count(),1);
  const first=page.locator('[data-node-id="server-1"]');
  assert.match(await first.locator('.vpn-fleet-health').textContent(),/Панель отвечает/);
  assert.match(await first.locator('.vpn-fleet-readiness').textContent(),/Узел пока не готов/);
  assert.match(await first.locator('.vpn-fleet-observer').textContent(),/Не прошла проверка HTTPS/);
  assert.match(await first.locator('.vpn-fleet-observer-facts').textContent(),/Проверка завершена.*Отчёт получен.*Проверка действует до/);
  assert.match(await page.locator('[data-operation-id="move-1"]').textContent(),/Отключаются прежние подключения/);
  await page.screenshot({path:path.join(output,'vpn-fleet-'+width+'-overview.png'),fullPage:true});
  assert.equal(await page.locator('.vpn-fleet-add .vpn-fleet-endpoint-version-note').count(),0);
  const second=page.locator('[data-node-id="server-2"]');
  await second.getByRole('button',{name:'Изменить',exact:true}).click();
  assert.equal(await second.locator('.vpn-fleet-endpoint-version-note').count(),0);
  await second.getByRole('button',{name:'Отмена',exact:true}).click();
  await first.getByRole('button',{name:'Изменить',exact:true}).click();
  assert.match(await first.locator('.vpn-fleet-endpoint-version-note').textContent(),/включая провайдера и группу отказа.*заново подключите наблюдателей дополнительных адресов/);
  await layout(page);
  await first.locator('.vpn-fleet-editor form').screenshot({path:path.join(output,'vpn-fleet-'+width+'-endpoint-edit-notice.png')});
  await first.getByLabel('Провайдер',{exact:true}).fill(' Provider B ');
  await first.getByLabel('Группа отказа',{exact:true}).fill('');
  await first.getByRole('button',{name:'Сохранить параметры',exact:true}).click();
  await contains(page,'[data-node-id="server-1"] .vpn-fleet-topology','Provider B');
  const topologyWrite=writes.find(row=>row.action==='update').payload;
  assert.equal(topologyWrite.provider,'Provider B');assert.equal(topologyWrite.failure_domain,'');assert.equal('settings' in topologyWrite,false);
  const policy=page.locator('.vpn-fleet-policy');
  await policy.getByLabel('Разделение основного и резервного узла',{exact:true}).selectOption('different_failure_domain');
  await policy.getByRole('button',{name:'Сохранить распределение',exact:true}).click();
  await contains(page,'#notice','Распределение включено');
  assert.equal(writes.filter(row=>row.action==='policy').at(-1).payload.standby_separation,'different_failure_domain');
  assert.equal(await policy.getByLabel('Разделение основного и резервного узла',{exact:true}).inputValue(),'different_failure_domain');
  await first.getByRole('button',{name:'Режим',exact:true}).click();
  // isDisabled() follows an enclosing label to its SELECT, so inspect the OPTION itself.
  assert.equal(await first.locator('option[value="active"]').evaluate(option=>option.disabled),true);
  await first.getByRole('button',{name:'Проверить панель',exact:true}).click();
  await contains(page,'[data-node-id="server-1"] > .vpn-fleet-feedback','Работа интернета оценивается отдельно');
  assert.match(await first.locator('.vpn-fleet-readiness').textContent(),/Узел пока не готов/);
  state.nodes[0].state='active';state.nodes[0].readiness={can_activate:true,eligible_for_new:false,activation_blockers:[],allocation_blockers:['policy_disabled'],configuration_scope:'guest'};
  await page.clock.runFor(12050);await contains(page,'[data-node-id="server-1"] .vpn-fleet-readiness','Распределение подключений выключено');
  assert.match(await first.locator('.vpn-fleet-readiness-title').textContent(),/Проверки пройдены/);
  assert.match(await first.locator('.vpn-fleet-readiness').textContent(),/Гостевой пул/);
  assert.equal(await first.locator('.vpn-fleet-readiness').getAttribute('data-ready'),'false');
  await first.getByRole('button',{name:'Режим',exact:true}).click();assert.equal(await first.locator('option[value="active"]').evaluate(option=>option.disabled),false);
  failSnapshot=true;await page.clock.runFor(12050);await contains(page,'[data-node-id="server-1"] .vpn-fleet-readiness-title','Статус требует обновления');
  assert.equal(await first.locator('.vpn-fleet-readiness').getAttribute('data-ready'),'unknown');
  failSnapshot=false;await page.clock.runFor(12050);await contains(page,'[data-node-id="server-1"] .vpn-fleet-readiness-title','Проверки пройдены');

  await exercisePlan(first);

  let secret=await enrollment();await page.getByRole('button',{name:'Закрыть реквизиты',exact:true}).click();
  assert.equal(await secret.evaluate(input=>input.value),'');await secret.dispose();
  secret=await enrollment();await first.getByRole('button',{name:'Изменить',exact:true}).click();
  assert.equal(await secret.evaluate(input=>input.value),'');await secret.dispose();
  secret=await enrollment();state.nodes[0].version++;state.nodes[0].observer.probe_id='changed-by-another-owner';state.nodes[0].observer.generation++;
  await page.clock.runFor(12050);
  // Advancing timers starts the poll; wait for its asynchronous response and paint.
  await page.waitForFunction(input=>input.value==='',secret);
  assert.equal(await secret.evaluate(input=>input.value),'');await secret.dispose();
  assert.equal(await page.getByLabel('Секрет проверки',{exact:true}).count(),0);
  await first.getByRole('button',{name:'Отозвать доступ проверки',exact:true}).click();const staleConfirm=first.getByRole('button',{name:'Подтвердить отзыв',exact:true});
  const beforeRevoke=writes.filter(row=>row.action==='probe_revoke').length;
  state.nodes[0].version++;state.nodes[0].observer.probe_id='another-current-observer';state.nodes[0].observer.generation++;
  await page.clock.runFor(12050);
  await contains(page,'[data-node-id="server-1"] .vpn-fleet-editor .vpn-fleet-feedback','Наблюдатель уже изменился');
  assert.equal(await staleConfirm.isDisabled(),true);
  assert.equal(writes.filter(row=>row.action==='probe_revoke').length,beforeRevoke);
  await first.getByRole('button',{name:'Отмена',exact:true}).click();
  await first.getByRole('button',{name:'Отозвать доступ проверки',exact:true}).click();replaceDuringRevoke=true;
  await first.getByRole('button',{name:'Подтвердить отзыв',exact:true}).click();
  await contains(page,'[data-node-id="server-1"] .vpn-fleet-editor .vpn-fleet-feedback','не подтвердил');
  await first.getByRole('button',{name:'Подтвердить отзыв',exact:true}).click();
  await contains(page,'[data-node-id="server-1"] > .vpn-fleet-feedback','Сейчас подключён другой наблюдатель');
  assert.equal(state.nodes[0].observer.registered,true);assert.equal(state.nodes[0].observer.probe_id,'replacement-after-revoke');
  const revoked=writes.filter(row=>row.action==='probe_revoke');assert.equal(revoked.length,2);assert.equal(revoked[0].request_id,revoked[1].request_id);
  const generation=state.nodes[0].observer.generation;await first.getByRole('button',{name:'Настройка наблюдателя',exact:true}).click();
  await first.locator('.vpn-fleet-setup[open]').waitFor({state:'visible'});assert.equal(state.nodes[0].observer.generation,generation);
  assert.equal(await page.getByLabel('Секрет проверки',{exact:true}).count(),0);await layout(page);
  await page.screenshot({path:path.join(output,'vpn-fleet-'+width+'-observer-setup.png'),fullPage:true});
  secret=await enrollment();await page.getByRole('link',{name:'Подписки',exact:true}).click();
  await page.waitForFunction(()=>!document.querySelector('.vpn-fleet-card'));assert.equal(await secret.evaluate(input=>input.value),'');await secret.dispose();

  const deployId='00000000-0000-4000-8000-000000000001';
  state.deploy_jobs=[{id:deployId,ip:'8.8.4.4',name:'Новый VPS',location:'Финляндия',capacity:100,
    image:'ghcr.io/wgdashboard/wgdashboard@sha256:'+'a'.repeat(64),
    caddy_image:'docker.io/library/caddy@sha256:'+'b'.repeat(64),
    decision:'pending',stage:null,version:1,created:1800000000,updated:1800000000}];
  await open({role:'advertiser',is_owner:true});
  const deployCard=page.locator('[data-deploy-job-id="'+deployId+'"]');
  const approve=deployCard.getByRole('button',{name:'Развернуть сервер',exact:true});
  const confirm=deployCard.getByLabel('Подтвердите IP нового VPS',{exact:true});
  assert.equal(await approve.isDisabled(),true);
  await confirm.fill('1.1.1.1');assert.equal(await approve.isDisabled(),true);
  await confirm.fill('8.8.4.4');assert.equal(await approve.isEnabled(),true);
  await deployCard.locator('details summary').click();await layout(page);
  await page.screenshot({path:path.join(output,'vpn-fleet-'+width+'-deploy-approval.png'),fullPage:true});
  const beforeDeploy=writes.length;await approve.click();
  await contains(page,'[data-deploy-job-id="'+deployId+'"]','Подтверждено');
  assert.equal(writes.length,beforeDeploy+1);assert.equal(writes.at(-1).action,'deploy_approve');
  assert.deepEqual(writes.at(-1).payload,{id:deployId,version:1,confirm_ip:'8.8.4.4'});
  state.deploy_jobs[0].stage='tls_pending';state.deploy_jobs[0].version++;
  await page.clock.runFor(12050);await contains(page,'[data-deploy-job-id="'+deployId+'"]','Ожидается SSL-сертификат');
  assert.equal(await approve.count(),0);
  state.deploy_jobs.push({...clone(state.deploy_jobs[0]),id:'00000000-0000-4000-8000-000000000002',ip:'9.9.9.9',decision:'pending',stage:null,version:1});
  const before=writes.length;await open({role:'admin'});await layout(page);
  assert.equal(await page.locator('.vpn-deploy-job').count(),2);
  assert.equal(await page.locator('.vpn-deploy-job input,.vpn-deploy-job button').count(),0);
  delete state.deploy_jobs;
  assert.equal(await page.locator('.vpn-fleet-add').count(),0);assert.equal(await page.locator('.vpn-fleet-actions button').count(),0);
  assert.equal(await page.locator('input[type=password]').count(),0);assert.match(await page.locator('#fleet-target').textContent(),/Просмотр серверов/);
  await first.getByRole('button',{name:'План переноса',exact:true}).click();await first.locator('.vpn-fleet-plan[data-state=ready]').waitFor();
  assert.equal(await first.getByRole('button',{name:'Начать перенос',exact:true}).count(),0);assert.equal(writes.length,before);await layout(page);
  await first.locator('.vpn-fleet-plan-form').screenshot({path:path.join(output,'vpn-fleet-'+width+'-plan-readonly.png')});
  await first.getByRole('button',{name:'Закрыть',exact:true}).click();
  await page.screenshot({path:path.join(output,'vpn-fleet-'+width+'-readonly.png'),fullPage:true});

  const supported=state.capabilities,oldPlans=plans.length;delete state.capabilities;
  await open({role:'advertiser',is_owner:true});
  assert.match(await page.locator('.vpn-fleet-upgrade').textContent(),/Обновите Shop до 2\.035/);
  assert.equal(await page.getByLabel('Разделение основного и резервного узла',{exact:true}).count(),0);
  assert.equal(await page.locator('.vpn-fleet-add').getByLabel('Провайдер',{exact:true}).count(),0);
  assert.equal(await first.getByRole('button',{name:'Перенести пользователей',exact:true}).isDisabled(),true);
  await first.getByRole('button',{name:'Перенести пользователей',exact:true}).evaluate(button=>button.click());
  assert.equal(plans.length,oldPlans,'An older Shop must not receive a preview action');
  const legacyPolicy=page.locator('.vpn-fleet-policy');
  await legacyPolicy.getByLabel('Распределять подключения и готовить резерв',{exact:true}).uncheck();
  await legacyPolicy.getByRole('button',{name:'Сохранить распределение',exact:true}).click();
  await contains(page,'#notice','Распределение выключено');
  assert.deepEqual(Object.keys(writes.filter(row=>row.action==='policy').at(-1).payload).sort(),['enabled','standby_count','version']);
  await first.getByRole('button',{name:'Изменить',exact:true}).click();
  assert.equal(await first.getByLabel('Провайдер',{exact:true}).count(),0);
  assert.equal(await first.getByLabel('Группа отказа',{exact:true}).count(),0);
  await layout(page);await page.screenshot({path:path.join(output,'vpn-fleet-'+width+'-older-shop.png'),fullPage:true});
  await first.getByRole('button',{name:'Сохранить параметры',exact:true}).click();
  await contains(page,'#notice','Параметры сервера сохранены');
  const legacyUpdate=writes.filter(row=>row.action==='update').at(-1).payload;
  assert.equal('provider' in legacyUpdate||'failure_domain' in legacyUpdate,false);
  await open({role:'admin'});
  assert.equal(await first.getByRole('button',{name:'План переноса',exact:true}).isDisabled(),true);
  state.capabilities=supported;state.policy.enabled=true;
  await open({role:'advertiser',is_owner:true});secret=await enrollment();
  // The application calls reset() during session cleanup; exercise the same public lifecycle.
  await page.evaluate(()=>{window.pushokVpnFleet.reset();me=null;token='';});
  assert.equal(await secret.evaluate(input=>input.value),'');await secret.dispose();assert.equal(await page.locator('.vpn-fleet-card').count(),0);
  assert.equal(consoleText.some(text=>text.includes(probeToken)||text.includes(planToken)),false);assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
  return {width,checks:['read-only migration preview','capacity blockers','source and option invalidation','preview expiry','same drain UUID and payload after lost ACK','opaque plan never rendered or persisted','admin read-only planning','older Shop feature fence with working legacy policy and metadata edits','optional endpoint edit consequence notice','developer capability versus role label','admin read-only','API versus traffic readiness','policy separate from activation','stale polling',
   'same enrollment UUID and payload after lost ACK and mixed template identity','observer CAS revoke and replacement-safe replay','token cleanup on close/edit/identity change/navigation/session cleanup','safe template export','Deploy owner-only exact-IP approval and progress','no horizontal overflow']};
 }finally{await context.close();}
}

(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],executablePath:process.env.BROWSER_EXECUTABLE||undefined});
 try{const scenarios=[];for(const width of [390,1100]){scenarios.push(await run(browser,width));scenarios.push(await require('./observer_hosts_browser.cjs').run(browser,width,{root,assetDir:'api/web',theme:'mini',output}));}
  console.log(JSON.stringify({status:'passed',browser:'chromium',scenarios,scope:'synthetic component host; no live API, DNS or tunnel traffic'}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error.stack||error.message);process.exitCode=1;});
