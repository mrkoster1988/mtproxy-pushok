'use strict';
window.pushokVpnFleet = (() => {
  const states = {active:'Активный режим',draining:'Выводится из работы',maintenance:'Обслуживание',disabled:'Выключен'};
  const phases = {pending:'В очереди',queued:'В очереди',running:'Перенос выполняется',migrating:'Перенос выполняется',
    preparing:'Готовятся новые подключения',revoking:'Отключаются прежние подключения',waiting:'Ожидает подтверждения',waiting_clients:'Ожидает обновления клиентов',partial:'Часть подключений ожидает переноса',
    completed:'Перенос завершён',complete:'Перенос завершён',failed:'Нужен повтор',error:'Нужен повтор',cancelled:'Остановлен'};
  const messages = {
    wg_fleet_disabled:'Управление серверами пока выключено в Shop.',
    wg_fleet_management_disabled:'Управление серверами из Mini App пока выключено в Shop.',
    wg_fleet_upgrade_required:'Обновите Shop до 2.035 или новее, чтобы выполнить это действие.',
    wg_fleet_plan_changed:'Состояние парка изменилось. Рассчитайте перенос заново.',
    wg_fleet_plan_expired:'Расчёт устарел. Рассчитайте перенос заново.',
    wg_fleet_plan_invalid:'Shop не подтвердил расчёт. Рассчитайте перенос заново.',
    wg_fleet_plan_not_ready:'Устраните препятствия и рассчитайте перенос заново.',
    wg_fleet_invalid_input:'Проверьте параметры узла. Адрес панели указывается без пароля и токена в ссылке.',
    wg_fleet_changed:'Параметры уже изменились. Обновите список и повторите действие.',
    wg_fleet_version_conflict:'Параметры уже изменились. Обновите список и повторите действие.',
    wg_fleet_node_missing:'Узел больше не найден. Обновите список.',
    wg_fleet_operation_missing:'Операция переноса не найдена. Обновите список.',
    wg_fleet_node_unavailable:'Не удалось получить состояние сервера. Повторите проверку.',
    wg_fleet_not_ready:'Узел ещё не готов к выдаче подключений. Проверьте панель, DNS и настройки срока.',
    wg_fleet_no_capacity:'На подходящих узлах пока нет свободных мест.',
    wg_fleet_no_reserve:'Нет подходящего резервного узла. Добавьте и проверьте ещё один сервер.',
    wg_fleet_pending_operation:'Для узла уже выполняется изменение. Следите за его состоянием ниже.',
    wg_fleet_integration:'Shop не подтвердил доступ к управлению серверами. Проверьте подключение Mini App в настройках Shop.',
    wg_fleet_change_unconfirmed:'Shop не подтвердил результат. Обновите состояние; повтор того же запроса использует тот же номер операции.',
    wg_fleet_dns_unavailable:'Сервис DNS не подтвердил изменение. Узел ещё не готов к новым подключениям.',
    wg_fleet_dns_not_configured:'Автоматическое управление DNS пока не настроено в Shop.',
    wg_fleet_in_use:'На узле остаются подключения. Сначала выполните перенос пользователей.',
    wg_fleet_request_conflict:'Этот запрос уже использован с другими параметрами. Обновите список.',
    wg_fleet_validation_failed:'Проверка узла не завершена. Проверьте подключение к WGDashboard.',
    wg_fleet_traffic_unverified:'Работа туннеля пока не подтверждена. Проверьте реальное подключение.',
    wg_fleet_expiry_required:'Включите управление сроком пиров в настройках WGDashboard.',
    wg_fleet_remote_revoke_unconfirmed:'Прежний узел не подтвердил отключение ключей. Операция остаётся незавершённой.',
    wg_fleet_peer_preparation_failed:'Не удалось подготовить подключение на резервном узле. Проверьте его состояние.',
    wg_fleet_archived:'Этот узел архивирован. Для новой машины добавьте новый сервер.',
    wg_fleet_dns_not_ready:'DNS подключения ещё не подтверждён. Проверьте публичный IP и настройку DNS.',
    wg_fleet_policy_disabled:'Сначала включите распределение подключений в этом разделе.',
    wg_fleet_unknown_error:'Сервер не подтвердил действие. Проверьте его состояние и повторите запрос.',
    wg_fleet_role_required:'Изменять серверы может только разработчик.',
    wg_fleet_tls_required:'Для управления серверами требуется защищённое подключение Shop.',
    wg_fleet_observer_changed:'Наблюдатель уже изменился. Обновите состояние и откройте действие заново.',
    wg_fleet_observer_inactive:'Наблюдатель не подключён или его доступ отозван.',
    wg_fleet_observer_receipt_unavailable:'Этот доступ уже заменён или отозван. Обновите состояние перед новой выдачей.'
  };
  Object.assign(messages,window.pushokObserverHosts?.messages||{}, {
    deploy_offer_changed:'Заявка или решение уже изменились. Обновите список.',
    deploy_offer_missing:'Заявка больше не найдена. Обновите список.',
    deploy_offer_not_approved:'Владелец ещё не разрешил установку.',
    deploy_upgrade_required:'Для Pushok Deploy требуется обновить Shop.',
    deploy_admission_blocked:'Допуск не подтверждён. Проверьте DNS, API, трафик и версии настроек.'
  });
  Object.assign(errors,messages);
  const planCleanups=new Set();
  let activeHost=null,activeRoute='',pollTimer=null,observerHosts=null;
  function reset(){observerHosts?.clear();observerHosts=null;for(const clear of [...planCleanups])clear();clearTimeout(pollTimer);pollTimer=null;if(activeHost){activeHost.querySelectorAll('input[type=password]').forEach(node=>{node.value='';});activeHost.replaceChildren();}activeHost=null;}
  window.addEventListener('hashchange',()=>{if(activeHost&&location.hash!==activeRoute)reset();});
  const staff = () => me?.role === 'admin' || hasDeveloperAccess(me);
  const capabilityKeys=['drain_plan','standby_separation','topology'];
  const capabilityFlags=value=>Object.fromEntries(capabilityKeys.map(key=>[key,value?.[key]===true]));
  const numeric = value => typeof value === 'number' && Number.isFinite(value);
  const display = value => numeric(value) ? value.toLocaleString('ru-RU',{maximumFractionDigits:1}) : '—';
  const when = value => numeric(value) && value > 0 ? new Date(value*1000).toLocaleString('ru-RU',{
    timeZone:'Europe/Moscow',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})+' мск' : 'нет данных';
  const aliases={NoHealthyCapacity:'wg_fleet_no_capacity',RemoteRevokeUnconfirmed:'wg_fleet_remote_revoke_unconfirmed',PeerPreparationFailed:'wg_fleet_peer_preparation_failed',AssignmentChanged:'wg_fleet_changed'};
  const reason = code => messages[aliases[code]||code] || messages.wg_fleet_unknown_error;
  function field(label,input){const node=el('label',label);node.append(input);return node;}
  function input(value,type='text'){const node=el('input');node.type=type;node.value=value??'';return node;}
  function integer(value,min,max){const node=input(value,'number');Object.assign(node,{min:String(min),max:String(max),step:'1',required:true});return node;}
  function fact(label,value){const node=el('div');node.append(el('dt',label),el('dd',value));return node;}
  function link(label,href){const node=el('a',label,'ui-button');node.href=href;return node;}
  function action(label,callback){const node=el('button',label,'ui-button');node.type='button';node.onclick=callback;return node;}
  function feedback(){const node=el('p',undefined,'vpn-fleet-feedback');node.setAttribute('role','status');node.setAttribute('aria-live','polite');return node;}

  // Keep the id of an uncertain request until that same intent is confirmed.
  function mutation(){
    let intent=null;
    return async (kind,payload,accept) => {
      const fingerprint=JSON.stringify([kind,payload]);
      if(!intent||intent.fingerprint!==fingerprint)intent={fingerprint,request_id:crypto.randomUUID()};
      const result=await api('/vpn/fleet/'+kind,{method:'POST',body:{request_id:intent.request_id,payload}});
      if(accept&&!accept(result))throw new Error(messages.wg_fleet_change_unconfirmed);
      intent=null;
      return result;
    };
  }

  function connectionForm(row,done,cancel,alive,capabilities={}){
    const form=el('form',undefined,'vpn-fleet-form'),grid=el('div',undefined,'vpn-fleet-form-grid');
    const name=input(row?.name||''),place=input(row?.location||''),capacity=integer(row?.capacity??500,0,1000000);
    const provider=input(row?.topology?.provider||''),failureDomain=input(row?.topology?.failure_domain||'');
    provider.maxLength=failureDomain.maxLength=80;provider.placeholder='Название провайдера';failureDomain.placeholder='Например, дата-центр или общий хост';
    const endpoint=input(row?.endpoint_ip||'');endpoint.maxLength=45;endpoint.placeholder='Публичный IPv4 или IPv6';
    name.required=true;name.maxLength=80;place.maxLength=80;
    grid.append(field('Название сервера',name),field('Расположение',place),field('Лимит подключений (0 — без лимита)',capacity),field('IP подключения WireGuard',endpoint));
    if(capabilities.topology)grid.append(field('Провайдер',provider),field('Группа отказа',failureDomain));
    const settings=row?.settings,canEditSettings=!row||!!settings;
    const url=input(settings?.url||'','url'),tokenInput=input('','password'),configuration=input(settings?.configuration||'wg0'),timezone=input(settings?.panel_timezone||'Europe/Moscow');
    if(canEditSettings){
      url.required=true;url.maxLength=500;url.placeholder='https://wg1-panel.pushok.shop';
      tokenInput.required=!row;tokenInput.autocomplete='new-password';tokenInput.minLength=32;tokenInput.maxLength=2048;
      tokenInput.placeholder=row?'Оставьте пустым, чтобы сохранить ключ':'';
      configuration.required=timezone.required=true;configuration.maxLength=15;configuration.pattern='[a-zA-Z0-9_=+.\\-]+';timezone.maxLength=80;
      grid.append(field('Адрес панели WGDashboard',url),field(row?'Новый API-ключ панели':'API-ключ панели',tokenInput),
        field('Интерфейс WireGuard',configuration),field('Часовой пояс панели',timezone));
    }
    const note=el('p',row?'Сохранённый API-ключ не показывается. Пустые поля ключа и IP сохраняют прежние значения.':'Имя подключения wg1.pushok.shop, wg2.pushok.shop и далее назначается автоматически. Укажите IP туннеля отдельно от адреса панели. Новый узел добавляется выключенным.','vpn-fleet-note');
    const status=feedback(),bar=el('div',undefined,'vpn-fleet-actions'),submit=el('button',row?'Сохранить параметры':'Добавить сервер','ui-button');submit.type='submit';
    const dismiss=action('Отмена',()=>{tokenInput.value='';cancel();});bar.append(submit,dismiss);form.append(grid,note);
    if(capabilities.topology)form.append(el('p','Провайдер и группа отказа задаются вручную. Одинаковая группа означает общую причину возможного отказа. Эти сведения используются при выборе нового резерва.','vpn-fleet-note'));
    form.append(bar,status);
    if(row?.has_additional_endpoints===true)bar.before(el('p','После сохранения параметров сервера, включая провайдера и группу отказа, заново подключите наблюдателей дополнительных адресов.','vpn-fleet-note vpn-fleet-endpoint-version-note'));
    const send=mutation();let busy=false;
    form.onsubmit=async event=>{
      event.preventDefault();if(busy||!alive()||!form.reportValidity())return;
      const payload={name:name.value.trim(),location:place.value.trim(),capacity:Number(capacity.value)};
      if(endpoint.value.trim())payload.endpoint_ip=endpoint.value.trim();
      if(capabilities.topology)for(const [key,value] of [['provider',provider.value.trim()],['failure_domain',failureDomain.value.trim()]]){
        if(value!==(row?.topology?.[key]||''))payload[key]=value;
      }
      if(row){payload.id=row.id;payload.version=row.version;}else payload.protocol='wg';
      const connectionChanged=!row||url.value.trim()!==(settings?.url||'')||configuration.value.trim()!==(settings?.configuration||'wg0')||timezone.value.trim()!==(settings?.panel_timezone||'Europe/Moscow')||!!tokenInput.value.trim();
      if(canEditSettings&&connectionChanged){
        payload.settings={api:'wgdashboard',url:url.value.trim(),configuration:configuration.value.trim(),schedule_expiry:true,panel_timezone:timezone.value.trim()};
        if(tokenInput.value.trim())payload.settings.token=tokenInput.value.trim();
      }
      busy=true;submit.disabled=dismiss.disabled=true;status.classList.remove('vpn-fleet-error');status.textContent='Сохраняем параметры…';
      try{
        const result=await send(row?'update':'create',payload);
        if(!alive())return;
        tokenInput.value='';await done(result,row?'Параметры сервера сохранены.':'Сервер добавлен выключенным. Проверьте его перед включением.');
      }catch(error){if(alive()){status.textContent=error.message;status.classList.add('vpn-fleet-error');}}
      finally{busy=false;submit.disabled=dismiss.disabled=false;}
    };
    return form;
  }


  const readinessMessages = {
    archived:'Узел архивирован.',operation_pending:'Завершите перенос и отзыв прежних подключений.',
    expiry_unconfigured:'Настройте окончание доступа и часовой пояс панели.',profile_invalid:'Проверьте настройки подключения к WGDashboard.',
    api_unchecked:'Проверьте панель WGDashboard.',api_failed:'Панель WGDashboard не ответила на проверку.',
    dns_unconfigured:'Укажите IP подключения и настройте DNS.',dns_pending:'Дождитесь подтверждения DNS.',dns_failed:'Проверка DNS не прошла.',
    probe_unregistered:'Подключите независимый наблюдатель.',probe_never_reported:'Дождитесь первого отчёта наблюдателя.',
    probe_stale:'Свежий отчёт наблюдателя не получен.',probe_configuration_changed:'После изменения узла подключите наблюдатель заново.',
    probe_unhealthy:'Проверка трафика или нагрузки не прошла.',probe_revoked:'Доступ наблюдателя отозван.',
    policy_disabled:'Распределение подключений выключено.',node_inactive:'Выберите активный режим узла.',
    assignments_disabled:'Выдача новых подключений для этого узла выключена.',capacity_full:'Все места для подключений заняты.',
    load_full:'Достигнут предел нагрузки сервера или канала.',unknown:'Готовность пока не подтверждена.'
  };
  const observerStates = {unregistered:'Наблюдатель не подключён',never_reported:'Ожидается первый отчёт',
    configuration_changed:'Параметры узла изменились',stale:'Свежий отчёт не получен',healthy:'Свежая проверка успешна',
    unhealthy:'Проверка завершилась с ошибкой',revoked:'Доступ наблюдателя отозван'};
  const probeFailures = {namespace_unavailable:'Среда независимой проверки недоступна.',interface_mismatch:'Интерфейс проверки не совпадает с настройкой.',
    peer_mismatch:'Проверка использует другой ключ сервера.',route_mismatch:'Маршрут проверки не проходит через нужный туннель.',
    dns_failed:'Не прошла проверка DNS через туннель.',https_failed:'Не прошла проверка HTTPS через туннель.',
    handshake_missing:'Не подтверждён обмен ключами.',handshake_stale:'Обмен ключами устарел.',traffic_missing:'Не подтверждён ответный трафик.',
    metrics_failed:'Не получены данные о нагрузке сервера.',probe_failed:'Независимая проверка не завершена.'};
  function paintReadiness(host,row){
    const ready=row.readiness,valid=ready&&typeof ready.can_activate==='boolean'&&typeof ready.eligible_for_new==='boolean';
    host.dataset.ready=valid?String(ready.eligible_for_new):'unknown';
    host.replaceChildren(el('h4',!valid?'Готовность не получена':ready.eligible_for_new?'Готов к новым подключениям':
      ready.can_activate?'Проверки пройдены · выдача приостановлена':'Узел пока не готов','vpn-fleet-readiness-title'));
    if(!valid){host.append(el('p','Обновите состояние. Доступность панели сама по себе не подтверждает готовность узла.','vpn-fleet-note'));return;}
    const scope=ready.configuration_scope==='guest'?'Гостевой пул':ready.configuration_scope==='standard'?'Основной пул':'Пул не определён';
    host.append(el('p',scope,'vpn-fleet-note'));
    const activation=Array.isArray(ready.activation_blockers)?ready.activation_blockers:['unknown'];
    const allocation=(Array.isArray(ready.allocation_blockers)?ready.allocation_blockers:['unknown']).filter(code=>!activation.includes(code));
    for(const [title,codes] of [['Для включения',activation],['Для новых подключений',allocation]]){
      if(!codes.length)continue;const box=el('div'),list=el('ul');box.append(el('p',title,'vpn-fleet-check-title'));
      for(const code of codes)list.append(el('li',readinessMessages[code]||readinessMessages.unknown));box.append(list);host.append(box);
    }
  }
  function paintObserver(host,row){
    const current=row.observer;host.replaceChildren(el('h4','Наблюдатель'));
    host.append(el('p',observerStates[current?.status]||'Сведения о наблюдателе пока не получены','vpn-fleet-observer-status'));
    if(current?.failure_code)host.append(el('p',probeFailures[current.failure_code]||probeFailures.probe_failed,'vpn-fleet-error'));
    const facts=el('dl',undefined,'vpn-fleet-observer-facts');
    facts.append(fact('Проверка завершена',when(current?.checked_at)),fact('Отчёт получен',when(current?.received_at)),fact('Проверка действует до',when(current?.report_expires_at)));
    host.append(facts);
  }
  function publicSetup(value){
    if(!value||value.schema_version!==1||!value.config_template||typeof value.config_template!=='object')return null;
    const keys=['schema_version','server_id','server_version','generation','probe_id','namespace','interface','server_public_key','dns_server',
      'https_url','https_status','bandwidth_capacity_bps','report_url','token_file','state_file'];
    const config={};for(const key of keys)if(Object.hasOwn(value.config_template,key))config[key]=value.config_template[key];
    config.metrics_ssh={};for(const key of ['host','port','user','private_key_file','known_hosts_file','interface'])
      if(Object.hasOwn(value.config_template.metrics_ssh||{},key))config.metrics_ssh[key]=value.config_template.metrics_ssh[key];
    return {schema_version:1,report_url:value.report_url,assignment_url:value.assignment_url,config_template:config,
      required_inputs:Array.isArray(value.required_inputs)?value.required_inputs.filter(item=>typeof item==='string'):[],
      instructions:Array.isArray(value.instructions)?value.instructions.filter(item=>typeof item==='string'):[]};
  }
  function setupPanel(value,alive){
    const setup=publicSetup(value),box=el('details',undefined,'vpn-fleet-setup');box.append(el('summary','Шаблон настройки наблюдателя'));
    if(!setup){box.append(el('p','Шаблон не получен. Обновите состояние и повторите запрос.','vpn-fleet-note'));return box;}
    const instructions=el('ol');for(const item of setup.instructions)instructions.append(el('li',item));
    const template=JSON.stringify(setup.config_template,null,2),pre=el('pre',template),notice=feedback();
    const copy=action('Скопировать шаблон',async()=>{if(!alive())return;try{await navigator.clipboard.writeText(template);if(alive())notice.textContent='Шаблон скопирован без секретов.';}
      catch{if(alive())notice.textContent='Не удалось скопировать. Выделите текст шаблона.';}});
    box.append(el('p','Шаблон не запускает наблюдатель. Заполните отмеченные поля на независимом узле проверки. Готовность подтвердит свежий отчёт.','vpn-fleet-note'),instructions,pre,copy,notice);
    return box;
  }

const separations={any:'Любой другой сервер',different_provider:'Другой провайдер',different_failure_domain:'Другая группа отказа'};
  const planCounts=['primary_active','primary_pending','technical_devices','ready_standby','standby_preparing','busy_accounts','new_slots_needed','capacity_shortfall','standby_only_accounts','peers_to_revoke'];
  const planBlockers={policy_disabled:'Распределение подключений выключено.',source_archived:'Исходный узел архивирован.',
    operation_pending:'Уже выполняется операция для этого узла.',busy_accounts:'Дождитесь завершения изменений этих подписок.',
    capacity_shortfall:'На подходящих узлах не хватает мест.',existing_reserve_unavailable:'Ранее выбранный резерв сейчас не готов к переносу.'};
  const planWarnings={peer_preparation_required:'Потребуется подготовить подключения на принимающих узлах.',
    client_receipt_unknown:'Получение новых настроек телефонами пока не подтверждено.',
    remaining_reserve_unconfirmed:'После переноса нужно проверить наличие резерва.',
    standby_separation_unconfirmed:'Независимость существующего резерва по выбранному правилу не подтверждена.',
    standby_only_affected:'На исходном узле есть резервные подключения других аккаунтов. Для них потребуется новый резерв.',
    remote_revocation_required:'Завершение требует подтверждённого отключения прежних ключей.'};
  function paintResilience(host,row){
    host.replaceChildren(el('h4','Резерв и инфраструктура'));
    const topology=row.topology||{},labels=el('dl',undefined,'vpn-fleet-topology');
    labels.append(fact('Провайдер',topology.provider||'Не указан'),fact('Группа отказа',topology.failure_domain||'Не указана'));
    host.append(labels);
    const value=row.resilience;
    if(!value){host.append(el('p','Сведения о резерве пока не получены.','vpn-fleet-note'));return;}
    const stats=el('dl',undefined,'vpn-fleet-resilience-facts');
    for(const [key,label] of [['subscriptions','Подписки'],['standby_ready','Резерв подготовлен'],['standby_pending','Резерв готовится'],['standby_missing','Без резерва'],['standby_non_independent','Не соответствует разделению']])stats.append(fact(label,display(value[key])));
    host.append(stats,el('p','Подготовленный резерв имеет выданные настройки. Доступность из сети пользователя проверяется отдельно.','vpn-fleet-note'));
  }
  function migrationForm(current,canManage,done,alive,close){
    const form=el('form',undefined,'vpn-fleet-form vpn-fleet-plan-form'),hours=integer(24,1,720),lost=input('','checkbox');
    const notice=feedback(),results=el('section',undefined,'vpn-fleet-plan'),bar=el('div',undefined,'vpn-fleet-plan-actions');
    const refresh=action('Рассчитать перенос',()=>load()),submit=canManage?el('button','Начать перенос','ui-button'):null;
    if(submit){submit.type='submit';submit.disabled=true;}
    const lostLabel=field('Аварийный перенос без ожидания клиентов',lost);lostLabel.className='vpn-fleet-checkbox';
    form.append(el('h4','План переноса'),el('p','Предварительная оценка показывает затронутые подписки и доступные места. Места закрепляются при выполнении переноса.','vpn-fleet-note'),
      field('Время на переход, часов',hours),lostLabel,results,bar,notice);
    bar.append(refresh);if(submit)bar.append(submit);bar.append(action('Закрыть',close));
    let plan=null,planOptions=null,receivedAt=0,lifetime=0,generation=0,busy=false,pending=null,expiryTimer=null;
    const send=mutation(),active=()=>alive()&&form.isConnected;
    const valid=()=>plan&&plan.can_start===true&&!plan.blockers.length&&plan.source_server_id===current().id&&
      plan.source_version===current().version&&performance.now()-receivedAt<lifetime;
    function buttons(){
      hours.disabled=lost.disabled=!!pending||busy;
      refresh.disabled=!!pending||busy;
      if(submit){submit.disabled=busy||(!pending&&!valid());submit.textContent=pending?'Повторить подтверждение':'Начать перенос';}
    }
    function invalidate(message){
      clearTimeout(expiryTimer);expiryTimer=null;generation++;plan=null;planOptions=null;
      if(!pending&&active()){notice.textContent=message||'Обновите расчёт перед началом переноса.';results.dataset.state='stale';buttons();}
    }
    function clear(){clearTimeout(expiryTimer);expiryTimer=null;generation++;plan=null;planOptions=null;pending=null;planCleanups.delete(clear);}
    planCleanups.add(clear);
    function accept(value,payload){
      const v=value?.plan,integer=v=>Number.isSafeInteger(v)&&v>=0;
      if(!v||v.schema_version!==1||v.read_only!==true||v.capacity_reserved!==false||
        v.source_server_id!==payload.id||v.source_version!==payload.version||!integer(v.policy_version)||
        !integer(v.generated_at)||!integer(v.expires_at)||v.expires_at<=v.generated_at||v.expires_at-v.generated_at>120||
        v.mode!==(payload.lost?'lost':'planned')||!integer(v.deadline)||typeof v.can_start!=='boolean'||
        !v.counts||!planCounts.every(key=>integer(v.counts[key]))||!Array.isArray(v.targets)||!Array.isArray(v.blockers)||
        !Array.isArray(v.warnings)||typeof v.plan_token!=='string'||!/^[A-Za-z0-9_-]{32,4096}=*$/.test(v.plan_token)||v.plan_token.length>4096||
        v.blockers.some(item=>!item||!Object.hasOwn(planBlockers,item.code)||!integer(item.count))||
        v.warnings.some(code=>!Object.hasOwn(planWarnings,code))||v.can_start!==(v.blockers.length===0))return false;
      const seen=new Set();
      for(const target of v.targets){
        if(!target||typeof target.id!=='string'||target.id===payload.id||seen.has(target.id)||typeof target.name!=='string'||
          !['current_used','capacity','existing_reservations','new_reservations'].every(key=>integer(target[key]))||
          (target.capacity===0?target.free_after!==null:!integer(target.free_after)))return false;
        seen.add(target.id);
      }
      return true;
    }
    function paint(){
      results.replaceChildren(el('h4',plan.can_start?'Можно начать перенос':'Сначала устраните препятствия'));
      results.dataset.state=plan.can_start?'ready':'blocked';
      const counts=el('dl',undefined,'vpn-fleet-plan-counts');
      for(const [key,label] of [['primary_active','Основные подписки'],['primary_pending','Ожидают выдачи'],['technical_devices','Технические профили'],['ready_standby','Резерв подготовлен'],
        ['standby_preparing','Резерв готовится'],['busy_accounts','Есть другие изменения'],['new_slots_needed','Нужно новых мест'],['capacity_shortfall','Не хватает мест'],
        ['standby_only_accounts','Резерв других аккаунтов'],['peers_to_revoke','Прежние ключи к отзыву']])counts.append(fact(label,display(plan.counts[key])));
      results.append(counts);
      if(plan.blockers.length){const list=el('ul',undefined,'vpn-fleet-plan-blockers');for(const item of plan.blockers)list.append(el('li',planBlockers[item.code]+(item.count?' Количество: '+display(item.count)+'.':'')));results.append(list);}
      if(plan.targets.length){
        const targets=el('details',undefined,'vpn-fleet-plan-targets');targets.open=true;targets.append(el('summary','Возможное размещение · '+plan.targets.length));
        const list=el('div',undefined,'vpn-fleet-plan-target-list');
        for(const target of plan.targets){const item=el('article',undefined,'vpn-fleet-plan-target'),facts=el('dl',undefined,'vpn-fleet-plan-target-facts');
          item.append(el('h4',target.name||'Сервер'));facts.append(fact('Сейчас занято',display(target.current_used)+(target.capacity?' из '+display(target.capacity):' · лимит не задан')),fact('Уже зарезервировано',display(target.existing_reservations)),
            fact('Добавится',display(target.new_reservations)),fact('Свободно после',target.free_after===null?'Лимит не задан':display(target.free_after)));item.append(facts);list.append(item);}
        targets.append(list);results.append(targets);
      }
      if(plan.warnings.length){const details=el('details',undefined,'vpn-fleet-plan-warnings');details.append(el('summary','Что учесть при переносе'));const list=el('ul');
        for(const code of plan.warnings)list.append(el('li',planWarnings[code]));details.append(list);results.append(details);}
      results.append(el('p',(plan.mode==='lost'?'Аварийный перенос: без переходного периода.':'Переходный период до '+when(plan.deadline)+'.')+
        ' Расчёт действует до '+when(plan.expires_at)+'.','vpn-fleet-note'));
    }
    async function load(){
      if(!active()||busy||pending||!form.reportValidity())return;
      invalidate();const serial=generation,source=current(),payload={id:source.id,version:source.version,deadline_hours:Number(hours.value),lost:lost.checked};
      busy=true;buttons();notice.textContent='Рассчитываем перенос…';const started=performance.now();
      try{
        const result=await api('/vpn/fleet/drain_plan',{method:'POST',body:{payload}});
        if(!active()||serial!==generation)return;
        if(!accept(result,payload)||current().version!==payload.version)throw new Error(messages.wg_fleet_plan_changed);
        plan=result.plan;planOptions=payload;receivedAt=performance.now();lifetime=Math.max(0,(plan.expires_at-plan.generated_at)*1000-(receivedAt-started));
        paint();notice.textContent=canManage?(plan.can_start?'Проверьте расчёт и подтвердите запуск.':'Запуск недоступен. Устраните препятствия и обновите расчёт.'):'Доступен просмотр. Запустить перенос может разработчик.';
        expiryTimer=setTimeout(()=>{if(active())invalidate('Расчёт устарел. Рассчитайте перенос заново.');else clear();},lifetime);
      }catch(error){if(active()&&serial===generation){plan=null;planOptions=null;results.replaceChildren();notice.textContent=error.message;}}
      finally{busy=false;if(active())buttons();}
    }
    hours.oninput=lost.onchange=()=>{if(!pending)invalidate('Параметры изменились. Рассчитайте перенос заново.');};
    form.onsubmit=async event=>{
      event.preventDefault();if(!submit||!active()||busy)return;
      if(!pending){if(!valid()){invalidate('Расчёт устарел. Рассчитайте перенос заново.');return;}pending={...planOptions,plan_token:plan.plan_token};}
      busy=true;buttons();notice.textContent='Ставим перенос в очередь…';
      try{
        const result=await send('drain',pending,value=>typeof value?.operation?.id==='string'&&value.operation.source_server_id===pending.id);
        if(active()){clear();await done(result,phases[result.operation.state]||'Перенос принят. Следите за состоянием операции.');}
      }catch(error){
        if(active()){
          const code=Object.entries(messages).find(([,message])=>message===error.message)?.[0];
          if(['wg_fleet_plan_changed','wg_fleet_plan_expired','wg_fleet_plan_invalid','wg_fleet_plan_not_ready','wg_fleet_changed','wg_fleet_version_conflict','wg_fleet_invalid_input','wg_fleet_pending_operation','wg_fleet_policy_disabled','wg_fleet_role_required','wg_fleet_archived'].includes(code)){
            pending=null;invalidate(error.message);
          }else notice.textContent=error.message+' Повтор подтверждения отправит тот же запрос.';
        }
      }finally{busy=false;if(active())buttons();}
    };
    return {form,load,clear,invalidate,check:()=>{if(plan&&!pending&&!valid())invalidate('Состояние узла или срок расчёта изменились. Рассчитайте перенос заново.');}};
  }

  function nodeCard(initial,canManage,done,alive,capabilities={}){
    let row=initial,shownSecret=null,revokeGuard=null,probeActions=null,migrationView=null,pendingEnrollment=null;
    const tile=el('article',undefined,'vpn-fleet-card');tile.dataset.nodeId=row.id;
    const head=el('div',undefined,'vpn-fleet-card-heading'),identity=el('div'),name=el('h3'),domain=el('span',undefined,'vpn-fleet-domain'),state=el('span',undefined,'vpn-fleet-pill');
    identity.append(name,domain);head.append(identity,state);
    const health=el('p',undefined,'vpn-fleet-health'),detail=el('p',undefined,'vpn-fleet-health-detail');
    const facts=el('dl',undefined,'vpn-fleet-facts'),capacityBox=el('div',undefined,'vpn-fleet-capacity'),capacityLabel=el('span'),meter=el('meter');meter.min=0;meter.max=1;meter.setAttribute('aria-label','Заполнение сервера');capacityBox.append(capacityLabel,meter);
    const problem=el('p',undefined,'vpn-fleet-error'),editor=el('div',undefined,'vpn-fleet-editor'),status=feedback();
    const readinessBox=el('section',undefined,'vpn-fleet-readiness'),observerBox=el('section',undefined,'vpn-fleet-observer'),resilienceBox=el('section',undefined,'vpn-fleet-resilience');
    function replaceEditor(...children){migrationView?.clear();migrationView=null;editor.querySelectorAll('input[type=password]').forEach(node=>{node.value='';});shownSecret=null;revokeGuard=null;editor.replaceChildren(...children);}
    tile.append(head,readinessBox,health,detail,observerBox,facts,capacityBox,resilienceBox,problem);
    function paint(next){
      row=next;migrationView?.check();
      if(shownSecret&&(!row.observer?.registered||row.observer.status==='configuration_changed'||row.observer.status==='revoked'||row.observer.probe_id!==shownSecret.probe_id||row.observer.generation!==shownSecret.generation))replaceEditor();
      if(revokeGuard&&!revokeGuard.matches(revokeGuard.target)){revokeGuard.confirm.disabled=true;revokeGuard.notice.textContent='Наблюдатель уже изменился. Откройте отзыв заново.';}
      paintReadiness(readinessBox,row);paintObserver(observerBox,row);paintResilience(resilienceBox,row);delete tile.dataset.snapshotStale;
      if(probeActions)probeActions.refresh();
      name.textContent=row.name||'Сервер';domain.textContent=[row.location,row.domain||'Домен ещё не назначен'].filter(Boolean).join(' · ');
      state.textContent=row.archived?'Архив':states[row.state]||'Состояние уточняется';state.dataset.state=row.archived?'archived':row.state||'unknown';
      tile.dataset.archived=String(!!row.archived);
      if(row.archived)replaceEditor();
      health.dataset.health=row.health||'unknown';
      health.textContent=((({ok:'Панель отвечает',error:'Проверка панели не прошла',unknown:'Панель ещё не проверена'})[row.health])||'Состояние панели неизвестно')+' · '+when(row.api_checked_at);
      const dns=({pending:'DNS ожидает настройки',ready:'DNS настроен',error:'Ошибка DNS',unconfigured:'DNS не настроен'})[row.dns_state]||'DNS не проверен';
      const traffic=row.traffic_verified?'Трафик подтверждён':({unhealthy:'Проверка трафика не прошла',stale:'Проверка трафика устарела',configuration_changed:'Нужна новая проверка трафика'})[row.probe_status]||'Трафик не проверен';
      detail.textContent=traffic+' · '+when(row.checked_at)+' · '+dns;
      facts.replaceChildren(fact('Основные',display(row.primary_count)),fact('Резервные',display(row.standby_count)),
        fact('Занято',display(row.occupied)),fact('Нагрузка',numeric(row.load_score)?Math.round(row.load_score*100)+'%':'—'));
      capacityLabel.textContent=row.capacity===0?'Занято: '+display(row.occupied)+' · лимит не задан':'Места: '+display(row.occupied)+' из '+display(row.capacity);
      meter.hidden=!numeric(row.capacity)||row.capacity<=0||!numeric(row.occupied);
      if(!meter.hidden)meter.value=Math.min(1,Math.max(0,row.occupied/row.capacity));
      problem.hidden=!row.error_code;problem.textContent=row.error_code?reason(row.error_code):'';
    }
    function openPlan(){
      if(!capabilities.drain_plan){status.textContent=messages.wg_fleet_upgrade_required;return;}
      const view=migrationForm(()=>row,canManage,done,alive,()=>replaceEditor());replaceEditor(view.form);migrationView=view;view.load();
    }
    if(!canManage){const inspect=el('div',undefined,'vpn-fleet-inspect-actions'),preview=action('План переноса',openPlan);preview.disabled=!capabilities.drain_plan;inspect.append(preview);tile.append(inspect,status,editor);}
    if(canManage){
      const tools=el('div',undefined,'vpn-fleet-actions'),send=mutation();
      const check=action('Проверить панель',async()=>{
        if(!alive()||check.disabled)return;check.disabled=true;status.textContent='Проверяем WGDashboard…';status.classList.remove('vpn-fleet-error');
        try{const result=await send('check',{id:row.id});if(alive()){paint(result.node);status.textContent='Проверка панели завершена. Работа интернета оценивается отдельно.';}}
        catch(error){if(alive()){status.textContent=error.message;status.classList.add('vpn-fleet-error');}}
        finally{check.disabled=false;}
      });
      const edit=action('Изменить',()=>{replaceEditor(connectionForm({...row},done,()=>replaceEditor(),alive,capabilities));});
      const mode=action('Режим',()=>{
        const base={...row},form=el('form',undefined,'vpn-fleet-form'),select=el('select'),notice=feedback();
        for(const [key,label] of Object.entries(states)){const item=el('option',label);item.value=key;if(key==='active')item.disabled=base.readiness?.can_activate!==true;select.append(item);}select.value=base.state;
        const submit=el('button','Применить режим','ui-button');submit.type='submit';const sendState=mutation();
        form.append(field('Режим сервера',select),el('p','Активный узел получает новые подключения после проверки. Для переноса существующих выберите «Перенести пользователей».','vpn-fleet-note'),submit,notice);
        form.onsubmit=async event=>{event.preventDefault();if(submit.disabled||!alive())return;if(select.value==='active'&&row.readiness?.can_activate!==true){notice.textContent='Сначала устраните причины, указанные в готовности узла.';return;}submit.disabled=true;notice.textContent='Применяем режим…';
          try{const result=await sendState('state',{id:base.id,version:base.version,state:select.value});if(alive())await done(result,'Режим сервера обновлён.');}
          catch(error){if(alive())notice.textContent=error.message;}finally{submit.disabled=false;}};
        replaceEditor(form);
      });
      const drain=action('Перенести пользователей',()=>openPlan());
      drain.disabled=!capabilities.drain_plan;

      let sendEnroll=mutation();const sendRevoke=mutation(),sendSetup=mutation();
      let observerBusy=false;
      function currentObserver(target){return row.observer?.registered===true&&row.observer.status!=='revoked'&&row.version===target.version&&
        row.observer.probe_id===target.probe_id&&row.observer.generation===target.generation;}
      function refreshProbeActions(){
        const available=!!row.observer&&!row.archived;
        enroll.disabled=!available||observerBusy;setupButton.disabled=!available||observerBusy||row.observer?.registered!==true;
        revoke.disabled=setupButton.disabled;cancelRetry.hidden=!pendingEnrollment||observerBusy;
        enroll.textContent=pendingEnrollment?'Повторить получение доступа':row.observer?.registered?'Заменить доступ проверки':'Подключить проверку трафика';
      }
      async function performEnrollment(){
        if(!alive()||observerBusy||!pendingEnrollment)return;
        observerBusy=true;refreshProbeActions();status.textContent='Получаем доступ для наблюдателя…';status.classList.remove('vpn-fleet-error');
        let result;
        try{
          result=await sendEnroll('probe_enroll',pendingEnrollment,value=>{
            const entry=value?.enrollment,node=value?.node,template=publicSetup(value?.setup)?.config_template;
            return node?.id===pendingEnrollment.id&&entry?.server_id===node.id&&Number.isInteger(entry.server_version)&&entry.server_version===node.version&&
              typeof entry.probe_id==='string'&&Number.isInteger(entry.generation)&&entry.generation>0&&node.observer?.registered===true&&
              entry.probe_id===node.observer.probe_id&&entry.generation===node.observer.generation&&
              typeof entry.token==='string'&&/^[a-zA-Z0-9_-]{32,200}$/.test(entry.token)&&!!template&&
              ['server_id','server_version','probe_id','generation'].every(key=>template[key]===entry[key]);
          });
          if(!alive())return;
          const entry=result.enrollment,identity={server_id:entry.server_id,server_version:entry.server_version,probe_id:entry.probe_id,generation:entry.generation};
          pendingEnrollment=null;paint(result.node);replaceEditor();
          const box=el('div',undefined,'vpn-fleet-form'),secret=input(entry.token,'password');secret.readOnly=true;secret.autocomplete='off';
          delete entry.token;shownSecret={probe_id:identity.probe_id,generation:identity.generation};
          const message=feedback(),copy=action('Скопировать реквизиты проверки',async()=>{
            if(!alive()||!secret.value)return;
            try{await navigator.clipboard.writeText(JSON.stringify({...identity,token:secret.value},null,2));if(alive()&&secret.isConnected)message.textContent='Реквизиты скопированы.';}
            catch{if(alive()&&secret.isConnected){message.textContent='Не удалось скопировать. Выделите и скопируйте секрет вручную.';secret.focus();secret.select();}}
          });
          box.append(el('h3','Доступ для независимой проверки'),el('p','Сохраните реквизиты на узле проверки. После закрытия секрет не показывается в списке серверов.','vpn-fleet-note'),
            field('Секрет проверки',secret),copy,setupPanel(result.setup,alive),action('Закрыть реквизиты',()=>replaceEditor()),message);
          editor.replaceChildren(box);status.textContent='Доступ создан. Ожидается реальная проверка трафика.';
        }catch(error){if(alive()){status.textContent=error.message;status.classList.add('vpn-fleet-error');}}
        finally{if(result?.enrollment)delete result.enrollment.token;observerBusy=false;if(alive())refreshProbeActions();}
      }
      const enroll=action('Подключить проверку трафика',()=>{
        if(!alive()||enroll.disabled)return;
        if(pendingEnrollment){void performEnrollment();return;}
        const base={id:row.id,version:row.version};
        if(row.observer?.registered){
          const target={...base,probe_id:row.observer.probe_id,generation:row.observer.generation},form=el('div',undefined,'vpn-fleet-form'),notice=feedback();
          const confirm=action('Выдать новый доступ',()=>{if(!alive()||!currentObserver(target)){notice.textContent='Наблюдатель уже изменился. Обновите состояние.';return;}
            pendingEnrollment=base;void performEnrollment();});
          form.append(el('p','Предыдущий доступ перестанет принимать отчёты. Подключите наблюдатель с новыми реквизитами.','vpn-fleet-note'),confirm,action('Отмена',()=>replaceEditor()),notice);
          replaceEditor(form);
        }else{pendingEnrollment=base;void performEnrollment();}
      });
      const setupButton=action('Настройка наблюдателя',async()=>{
        if(!alive()||setupButton.disabled)return;observerBusy=true;refreshProbeActions();status.textContent='Получаем шаблон настройки…';
        try{const result=await sendSetup('probe_setup',{id:row.id,version:row.version},value=>!!publicSetup(value?.setup));
          if(alive()){replaceEditor(setupPanel(result.setup,alive),action('Закрыть настройку',()=>replaceEditor()));editor.querySelector('details').open=true;status.textContent='Шаблон получен. Доступ наблюдателя не изменён.';}}
        catch(error){if(alive())status.textContent=error.message;}
        finally{observerBusy=false;if(alive())refreshProbeActions();}
      });
      const revoke=action('Отозвать доступ проверки',()=>{
        if(!alive()||revoke.disabled)return;
        const target={id:row.id,version:row.version,probe_id:row.observer.probe_id,generation:row.observer.generation};
        const form=el('div',undefined,'vpn-fleet-form'),notice=feedback(),confirm=action('Подтвердить отзыв',async()=>{
          if(!alive()||confirm.disabled)return;
          if(!currentObserver(target)){notice.textContent='Наблюдатель уже изменился. Откройте отзыв заново.';confirm.disabled=true;return;}
          observerBusy=true;refreshProbeActions();confirm.disabled=true;notice.textContent='Отзываем доступ…';
          try{const result=await sendRevoke('probe_revoke',target,value=>value?.node?.id===target.id&&
              (value.node.observer?.registered===false||(value.node.observer?.registered===true&&
                (value.node.observer.probe_id!==target.probe_id||value.node.observer.generation!==target.generation))));
            if(alive()){paint(result.node);replaceEditor();status.textContent=result.node.observer.registered?
              'Предыдущий отзыв завершён. Сейчас подключён другой наблюдатель; его доступ сохранён.':
              'Доступ наблюдателя отозван. Для новых проверок подключите его заново.';}}
          catch(error){if(alive())notice.textContent=error.message;}
          finally{observerBusy=false;if(alive()){refreshProbeActions();confirm.disabled=!currentObserver(target);}}
        });
        form.append(el('p','Наблюдатель перестанет отправлять отчёты. Новые подключения требуют подтверждённой свежей проверки узла.','vpn-fleet-note'),confirm,action('Отмена',()=>replaceEditor()),notice);
        replaceEditor(form);revokeGuard={target,confirm,notice,matches:currentObserver};
      });
      const cancelRetry=action('Отменить повтор',()=>{pendingEnrollment=null;sendEnroll=mutation();status.textContent='Повтор отменён. Проверьте текущее состояние наблюдателя.';refreshProbeActions();});
      probeActions={refresh:refreshProbeActions};
      tools.append(check,edit,mode,drain,enroll,setupButton,revoke,cancelRetry);tile.append(tools,status,editor);
    }
    function markStale(){migrationView?.invalidate('Сведения о парке устарели. Обновите состояние и расчёт.');tile.dataset.snapshotStale='true';readinessBox.dataset.ready='unknown';const title=readinessBox.querySelector('h4');if(title)title.textContent='Статус требует обновления';}
    paint(initial);return {tile,paint,markStale,clear:replaceEditor};
  }

  function renderOperations(host,operations,nodes,canManage,done,alive){
    host.replaceChildren(el('h2','Переносы подключений'));
    if(!operations.length){host.append(el('p','Переносов пока нет.','vpn-fleet-note'));return;}
    for(const row of operations){
      const source=nodes.find(node=>node.id===row.source_server_id),item=el('article',undefined,'vpn-fleet-operation');item.dataset.operationId=row.id;
      const state=phases[row.state]||'Состояние уточняется',title=el('h3',(source?.name||'Сервер')+' · '+state);
      const meta=el('div',undefined,'vpn-fleet-operation-meta');meta.append(el('span','Перенесено: '+display(row.completed)+' из '+display(row.total)),el('span','Ошибок: '+display(row.failed)));
      const progress=el('progress');progress.setAttribute('aria-label','Перенос подключений');
      if(numeric(row.total)&&row.total>0&&numeric(row.completed)){progress.max=row.total;progress.value=Math.min(row.total,row.completed);}
      item.append(title,meta,progress);
      if(numeric(row.pending_revocations))item.append(el('p','На прежнем узле ждут отключения: '+display(row.pending_revocations),'vpn-fleet-note'));
      if(row.deadline&&!row.lost)item.append(el('p','Переходный период до '+when(row.deadline),'vpn-fleet-note'));
      if(row.error){const error=el('p',reason(row.error),'vpn-fleet-error');item.append(error);}
      if(canManage&&(['failed','error','partial'].includes(row.state)||(row.failed>0)||row.error)){
        const status=feedback(),send=mutation(),retry=action('Повторить перенос',async()=>{
          if(retry.disabled||!alive())return;retry.disabled=true;status.textContent='Отправляем повторный запрос…';
          try{const result=await send('retry',{id:row.id});if(alive())await done(result,phases[result.operation.state]||'Повтор принят в обработку.');}
          catch(error){if(alive())status.textContent=error.message;}finally{retry.disabled=false;}
        });item.append(retry,status);
      }
      host.append(item);
    }
  }

  function policyForm(record,canManage,done,alive,capabilities={}){
    const box=el('section',undefined,'vpn-fleet-policy');box.append(el('h2','Распределение подключений'));
    if(!canManage){box.append(el('p',record.enabled?'Включено · один резервный узел для каждого аккаунта'+(capabilities.standby_separation?' · '+(separations[record.standby_separation||'any']||'Правило не получено'):''):'Автоматическое распределение выключено','vpn-fleet-note'));return box;}
    const form=el('form',undefined,'vpn-fleet-form'),on=input('', 'checkbox');on.checked=record.enabled;
    const separation=el('select');separation.setAttribute('aria-label','Разделение основного и резервного узла');for(const [key,label] of Object.entries(separations)){const option=el('option',label);option.value=key;separation.append(option);}separation.value=record.standby_separation||'any';
    const label=field('Распределять подключения и готовить резерв',on);label.className='vpn-fleet-checkbox';
    const note=el('p','При включении одна подписка аккаунта действует на всех его устройствах; технические профили не требуют отдельных подписок. Резерв: один другой узел на аккаунт. При нехватке подходящих серверов состояние останется ожидающим.','vpn-fleet-note'),submit=el('button','Сохранить распределение','ui-button'),status=feedback();submit.type='submit';
    form.append(label);
    if(capabilities.standby_separation)form.append(field('Разделение основного и резервного узла',separation),el('p','Правило проверяется по введённым провайдерам и группам отказа. Из подходящих узлов выбирается минимальная нагрузка. Уже подготовленный рабочий резерв сохраняется.','vpn-fleet-note'));
    form.append(note,submit,status);box.append(form);const send=mutation();
    form.onsubmit=async event=>{event.preventDefault();if(submit.disabled||!alive())return;submit.disabled=true;status.textContent='Сохраняем…';
      const payload={version:record.version,enabled:on.checked,standby_count:1};if(capabilities.standby_separation)payload.standby_separation=separation.value;
      try{const result=await send('policy',payload);if(alive())await done(result,result.policy.enabled?'Распределение включено.':'Распределение выключено.');}
      catch(error){if(alive())status.textContent=error.message;}finally{submit.disabled=false;}};
    return box;
  }

  function deployJobsPanel(canManage,done,alive){
    const box=el('details',undefined,'vpn-deploy-panel'),heading=el('summary','Pushok Deploy · развёртывание VPS');
    const list=el('div'),notice=feedback();box.append(heading,el('p','Заявки приходят от доверенного управляющего сервера. Здесь нет SSH-ключей или произвольных команд. Подтверждение запускает подготовленный VPS при следующем опросе агента; после подтверждения удалённой отмены нет.','vpn-fleet-note'),list,notice);
    const stageLabels={
      running:'Контроллер выполняет установку',
      bootstrap_needs_review:'Нужна проверка установки',
      api_key_needs_review:'Нужна проверка API-ключа',
      dns_pending:'Ожидается DNS Cloudflare',
      dns_needs_review:'Нужна проверка DNS',
      public_dns_pending:'Ожидается публичный DNS',
      https_preflight_needs_review:'Нужна проверка портов HTTPS',
      https_needs_review:'Нужна проверка Caddy',
      tls_pending:'Ожидается SSL-сертификат',
      shop_api_needs_review:'Нужна проверка API из Shop',
      awaiting_independent_traffic_acceptance:'Установка и API подтверждены контроллером · нужна независимая проверка трафика',
      controller_needs_review:'Нужна диагностика управляющего сервера',
      admitted:'Узел допущен к выдаче подключений · текущая готовность в карточке сервера'
    };
    let previous=null,stale=false,busy=false;
    const uuid=value=>typeof value==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
    const valid=row=>row&&uuid(row.id)&&typeof row.ip==='string'&&/^[0-9.]{7,15}$/.test(row.ip)&&
      Number.isSafeInteger(row.version)&&row.version>0&&['pending','approved','rejected'].includes(row.decision)&&
      typeof row.name==='string'&&typeof row.image==='string'&&typeof row.caddy_image==='string'&&
      (row.stage===null||Object.hasOwn(stageLabels,row.stage));
    function update(rows){
      if(!Array.isArray(rows)){box.hidden=true;previous=null;list.replaceChildren();return;}
      box.hidden=false;
      const next=JSON.stringify(rows);if(previous===next&&!stale)return;previous=next;stale=false;list.replaceChildren();notice.textContent='';
      const prepared=rows.filter(valid);
      heading.textContent='Pushok Deploy · заявки ('+prepared.filter(row=>row.decision==='pending').length+')';
      if(prepared.some(row=>row.decision==='pending'))box.open=true;
      if(!prepared.length){list.append(el('p','Подготовленных заявок пока нет. Создайте предложение на доверенном управляющем сервере.','vpn-fleet-note'));return;}
      for(const row of prepared){
        const card=el('article',undefined,'vpn-fleet-operation vpn-deploy-job');card.dataset.deployJobId=row.id;
        const label=row.decision==='pending'?'Ожидает подтверждения владельца':row.decision==='rejected'?'Отклонено':stageLabels[row.stage]||'Подтверждено · ожидается агент';
        card.append(el('h3',row.name+' · '+row.ip),el('p',label,'vpn-fleet-note'),
          el('p',[row.location,'Ёмкость: '+display(row.capacity),'Обновлено: '+when(row.updated)].filter(Boolean).join(' · '),'vpn-fleet-note'));
        const images=el('details'),version=el('div',undefined,'vpn-deploy-images');images.append(el('summary','Закреплённые образы'),version);
        version.append(el('p','WGDashboard: '+row.image),el('p','Caddy: '+row.caddy_image),el('p','ID: '+row.id));
        card.append(images);
        if(canManage&&row.decision==='pending'){
          const confirmation=input('');confirmation.placeholder=row.ip;confirmation.autocomplete='off';confirmation.maxLength=15;
          const actions=el('div',undefined,'vpn-fleet-actions'),send=mutation(),status=feedback();
          const approve=action('Развернуть сервер',()=>decide('deploy_approve','Установка разрешена. Агент продолжит при следующем опросе.'));
          const reject=action('Отклонить заявку',()=>decide('deploy_reject','Заявка отклонена до начала установки.'));
          function buttons(){const disabled=stale||busy||!alive()||confirmation.value!==row.ip;approve.disabled=reject.disabled=disabled;}
          async function decide(kind,message){
            if(!alive()||stale||busy||confirmation.value!==row.ip)return;
            busy=true;buttons();status.textContent='Сохраняем решение…';
            try{
              const result=await send(kind,{id:row.id,version:row.version,confirm_ip:confirmation.value},
                value=>value?.job?.id===row.id&&value.job.decision===(kind==='deploy_approve'?'approved':'rejected'));
              if(alive())await done(result,message);
            }catch(error){if(alive())status.textContent=error.message+' Обновите состояние перед повтором.';}
            finally{busy=false;if(alive())buttons();}
          }
          confirmation.oninput=buttons;buttons();
          card.append(field('Подтвердите IP нового VPS',confirmation),actions,status);actions.append(approve,reject);
        }
        if(row.stage==='awaiting_independent_traffic_acceptance'){
          const proof=row.admission;
          const ready=proof?.ready===true&&Number.isSafeInteger(proof.server_version)&&proof.server_version>0&&
            Number.isSafeInteger(proof.routing_version)&&proof.routing_version>0&&Array.isArray(proof.blockers)&&proof.blockers.length===0;
          card.append(el('p',ready?'Свежая независимая проверка и API подтверждены Shop.':'Допуск ещё не подтверждён Shop. Проверьте DNS, API, независимого наблюдателя и распределение.','vpn-fleet-note'));
          if(canManage&&ready){
            const confirmation=input('');confirmation.placeholder=row.ip;confirmation.autocomplete='off';confirmation.maxLength=15;
            const send=mutation(),status=feedback();
            const admit=action('Допустить к выдаче',async()=>{
              if(!alive()||stale||busy||confirmation.value!==row.ip)return;
              busy=true;buttons();status.textContent='Проверяем и сохраняем допуск…';
              try{
                const result=await send('deploy_admit',{id:row.id,version:row.version,confirm_ip:row.ip,
                  server_version:proof.server_version,routing_version:proof.routing_version},
                  value=>value?.job?.id===row.id&&value.job.stage==='admitted');
                if(alive())await done(result,'Узел допущен к новым назначениям.');
              }catch(error){if(alive())status.textContent=error.message+' Обновите состояние.';}
              finally{busy=false;if(alive())buttons();}
            });
            function buttons(){admit.disabled=stale||busy||!alive()||confirmation.value!==row.ip;}
            confirmation.oninput=buttons;buttons();card.append(field('Подтвердите IP для допуска',confirmation),admit,status);
          }
        }
        list.append(card);
      }
    }
    function markStale(){stale=true;list.querySelectorAll('button').forEach(button=>{button.disabled=true;});notice.textContent='Состояние заявок устарело. Обновите список.';}
    return {box,update,markStale};
  }

  async function show(target){
    reset();
    target.replaceChildren();
    if(!staff()){target.append(el('p','Раздел доступен администратору и разработчику.','muted'));return;}
    const session=token,route=location.hash,host=el('section',undefined,'vpn-fleet');target.append(host);
    activeHost=host;activeRoute=route;
    const alive=()=>activeHost===host&&host.isConnected&&session===token&&route===location.hash&&staff();
    const head=el('header'),titlebar=el('div',undefined,'vpn-fleet-head'),refresh=action('Обновить',()=>show(target));
    titlebar.append(el('h2','Серверы WireGuard'),refresh);const nav=el('nav',undefined,'vpn-fleet-toolbar');nav.setAttribute('aria-label','Управление VPN');
    nav.append(link('Подписки','#/vpn'),link('Настройки VPN','#/management/vpn'));head.append(titlebar,nav);host.append(head);
    const content=el('div','Загрузка серверов…');host.append(content);
    try{
      const data=await api('/vpn/fleet');if(!alive())return;
      const capabilities=capabilityFlags(data.capabilities);
      const canManage=data.can_manage===true&&hasDeveloperAccess(me);content.replaceChildren();content.className='vpn-fleet';
      const summary=el('dl',undefined,'vpn-fleet-summary'),nodes=el('div',undefined,'vpn-fleet-nodes'),operations=el('section',undefined,'vpn-fleet-operations'),live=feedback();
      const done=async(result,message)=>{if(!alive())return;await show(target);if(session===token&&route===location.hash)notice(message,true);};
      content.append(summary);
      if(capabilityKeys.some(key=>!capabilities[key]))content.append(el('p','Часть настроек парка пока недоступна. Обновите Shop до 2.035 или новее.','vpn-fleet-note vpn-fleet-upgrade'));
      if(!canManage)content.append(el('p','Просмотр серверов. Изменять параметры и запускать перенос может разработчик.','vpn-fleet-note'));
      content.append(policyForm(data.policy,canManage,done,alive,capabilities));
      if(canManage){
        const add=el('details',undefined,'vpn-fleet-add');add.append(el('summary','Добавить сервер'));
        const slot=el('div');add.append(slot);slot.append(connectionForm(null,done,()=>{add.open=false;},alive,capabilities));content.append(add);
      }
      observerHosts=window.pushokObserverHosts?.mount({api:(action,body)=>api('/vpn/fleet/'+action,{method:'POST',body}),canManage,alive,pollUrl:'https://pushok.shop/shop/api/admin/wg-fleet/observer-hosts/poll',theme:'mini'});
      if(observerHosts)content.append(observerHosts.box);
      const deployJobs=deployJobsPanel(canManage,done,alive);content.append(deployJobs.box);
      content.append(nodes,operations,live);
      const cards=new Map();
      function updateSnapshot(next){
        observerHosts?.update(next.observer_hosts,next.capabilities?.observer_hosts);
        deployJobs.update(next.deploy_jobs);
        summary.replaceChildren(fact('Всего узлов',String(next.nodes.length)),fact('Панель отвечает',String(next.nodes.filter(node=>node.health==='ok').length)),fact('Готовы к выдаче',String(next.nodes.filter(node=>node.readiness?.eligible_for_new===true).length)));
        for(const row of next.nodes){
          if(cards.has(row.id))cards.get(row.id).paint(row);
          else{const card=nodeCard(row,canManage,done,alive,capabilities);cards.set(row.id,card);nodes.append(card.tile);}
        }
        for(const [id,card] of cards){if(!next.nodes.some(row=>row.id===id)){card.clear();card.tile.remove();cards.delete(id);}}
        nodes.querySelector('.vpn-fleet-empty')?.remove();
        if(!next.nodes.length)nodes.append(el('p','Серверов WireGuard пока нет.','vpn-fleet-note vpn-fleet-empty'));
        renderOperations(operations,next.operations,next.nodes,canManage,done,alive);
      }
      updateSnapshot(data);
      let polling=false;
      const poll=async()=>{
        if(!alive())return;
        if(document.hidden||polling){pollTimer=setTimeout(poll,12000);return;}
        polling=true;
        try{const next=await api('/vpn/fleet');if(alive()){if(next.can_manage!==data.can_manage||capabilityKeys.some(key=>capabilityFlags(next.capabilities)[key]!==capabilities[key])){await show(target);return;}updateSnapshot(next);live.textContent='';live.classList.remove('vpn-fleet-warning');}}
        catch(error){if(alive()){observerHosts?.markStale();deployJobs.markStale();for(const card of cards.values())card.markStale();live.textContent='Автообновление приостановлено: '+error.message;live.classList.add('vpn-fleet-warning');}}
        finally{polling=false;if(alive())pollTimer=setTimeout(poll,12000);}
      };
      pollTimer=setTimeout(poll,12000);
    }catch(error){if(alive()){content.replaceChildren(el('p',error.message,'vpn-fleet-error'));}}
  }
  return {show,reset};
})();
