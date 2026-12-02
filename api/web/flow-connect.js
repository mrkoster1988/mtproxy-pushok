(() => {
  const match = /^#ticket=(psb1\.[A-Za-z0-9_-]{20,720}\.[a-f0-9]{64})$/.exec(location.hash);
  history.replaceState(null, '', '/flow/connect');
  const status = document.getElementById('status'), launch = document.getElementById('launch');
  const prepare = document.getElementById('prepare');
  if (!match) { status.textContent = 'Откройте эту страницу из карточки «Моя подписка».'; return; }
  let ticket = match[1];
  prepare.hidden = false;
  prepare.onclick = async () => {
    prepare.disabled = true;
    try {
      const response = await fetch('/shop/api/flow/bridge/exchange', {method:'POST', credentials:'omit',
        redirect:'error', referrerPolicy:'no-referrer', cache:'no-store', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({ticket})});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (data.status !== 'active' || typeof data.subscription_url !== 'string' ||
          !/^https:\/\/(?:pushok\.shop\/shop|shop\.pushok\.shop)\/flow\/wireguard\/[A-Za-z0-9_-]{43}$/.test(data.subscription_url)) throw Error();
      launch.href = 'intent://subscription?url=' + encodeURIComponent(data.subscription_url) +
        '#Intent;scheme=pushokflow;package=shop.pushok.flow;end';
      launch.hidden = false;
      status.textContent = 'Подписка готова к добавлению.';
    } catch { status.textContent = 'Вернитесь в «Моя подписка» и снова нажмите «Открыть в Pushok Flow».'; }
    finally { ticket = ''; prepare.hidden = true; }
  };
  window.addEventListener('pagehide', () => { ticket = ''; launch.removeAttribute('href'); launch.hidden = true; });
})();
