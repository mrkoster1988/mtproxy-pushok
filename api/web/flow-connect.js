(() => {
  const match = /^#ticket=(psb1\.[A-Za-z0-9_-]{20,720}\.[a-f0-9]{64})$/.exec(location.hash);
  history.replaceState(null, '', '/flow/connect');
  if (!match) return;
  const launch = document.getElementById('launch');
  // Android parses the final #Intent section, preserving the original App Link fragment.
  launch.href = 'intent://pushok.shop/flow/connect#ticket=' + match[1] +
    '#Intent;scheme=https;package=shop.pushok.flow;end';
  launch.hidden = false;
  document.getElementById('status').textContent = 'Откройте установленное приложение, чтобы добавить подписку.';
  window.addEventListener('pagehide', event => {
    if (!event.persisted) launch.removeAttribute('href');
  });
})();
