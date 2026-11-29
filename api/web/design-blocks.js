'use strict';
// Shared, server-persisted appearance controls for MTProxy dashboard and VPN tab.
window.pushokDesignBlocks=(()=>{
  let saved=null,loading=null,formSession=null,formBound=false;
  const freshFor=20000;

  function read(){
    const session=token;
    if(!session)return Promise.reject(Error('Войдите в кабинет'));
    if(saved?.session===session&&Date.now()<saved.until)return Promise.resolve(saved.data);
    if(loading?.session===session)return loading.promise;
    const request=api('/design-blocks').then(data=>{
      if(session===token)saved={session,data,until:Date.now()+freshFor};
      return data;
    }).finally(()=>{if(loading?.promise===request)loading=null;});
    loading={session,promise:request};
    return request;
  }

  async function announcement(node){
    const session=token;node.hidden=true;node.replaceChildren();
    try{
      const options=await read();
      if(session!==token||!node.isConnected)return;
      if(!options.vpn_announcement_enabled||!options.vpn_announcement_text)return;
      node.append(el('strong','Объявление'),el('p',options.vpn_announcement_text));
      node.hidden=false;
    }catch(_error){if(session===token){node.hidden=true;node.replaceChildren();}}
  }

  async function form(){
    const element=$('design-blocks-form');
    if(!element||!token||!me||!(me.role==='admin'||hasDeveloperAccess(me)))return;
    if(formSession===token)return;
    const fields=$('design-blocks-fields'),team=$('design-team-count-enabled');
    const enabled=$('design-vpn-announcement-enabled'),body=$('design-vpn-announcement-text');
    const preview=$('design-vpn-announcement-preview'),status=$('design-blocks-status');
    function drawPreview(){
      const value=body.value.trim();
      preview.hidden=!value;
      preview.replaceChildren();
      if(value)preview.append(el('strong','Объявление'),el('p',value));
    }
    if(!formBound){
      body.addEventListener('input',drawPreview);
      enabled.addEventListener('change',drawPreview);
      element.addEventListener('submit',async event=>{
        event.preventDefault();
        if(fields.disabled)return;
        const currentSession=token;
        const payload={team_count_enabled:team.checked,vpn_announcement_enabled:enabled.checked,
          vpn_announcement_text:body.value.trim()};
        if(payload.vpn_announcement_enabled&&!payload.vpn_announcement_text){
          status.textContent='Введите текст объявления или выключите его показ.';
          body.focus();return;
        }
        fields.disabled=true;status.textContent='Сохраняем…';
        try{
          const result=await api('/admin/design-blocks',{method:'PUT',body:payload});
          if(currentSession!==token)return;
          saved={session:currentSession,data:result,until:Date.now()+freshFor};
          body.value=result.vpn_announcement_text;
          drawPreview();status.textContent='Настройки оформления сохранены.';
        }catch(error){if(currentSession===token)status.textContent=error.message||'Не удалось сохранить настройки.';}
        finally{if(currentSession===token)fields.disabled=false;}
      });
      formBound=true;
    }
    fields.disabled=true;status.textContent='Загружаем настройки…';
    const currentSession=token;
    try{
      const options=await api('/admin/design-blocks');
      if(currentSession!==token||!element.isConnected)return;
      saved={session:currentSession,data:options,until:Date.now()+freshFor};
      team.checked=options.team_count_enabled;
      enabled.checked=options.vpn_announcement_enabled;
      body.value=options.vpn_announcement_text||'';
      drawPreview();status.textContent='';
      formSession=currentSession;fields.disabled=false;
    }catch(error){if(currentSession===token)status.textContent='Не удалось загрузить настройки: '+(error.message||'повторите позже');}
  }

  return {read,announcement,form};
})();
