(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const area = $('scroll-area'), input = $('prompt'), list = $('messages');
  let messages = [], controller = null, busy = false, ready = false, follow = true, frame = 0, poll = null;
  const nodes = new Map();
  const headers = {'X-AI-Chat': '1', 'Content-Type': 'application/json'};
  const announce = text => { $('announcement').textContent = text; };
  const notice = text => { $('notice').textContent = text; };
  const el = (tag, text, cls) => { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (cls) node.className = cls; return node; };

  // Markdown is rendered exclusively through DOM nodes. Raw HTML is always text.
  function inline(parent, source) {
    const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[[^\]\n]+\]\([^\s)]+\))/g;
    let last = 0;
    for (const match of source.matchAll(pattern)) {
      parent.append(document.createTextNode(source.slice(last, match.index)));
      const value = match[0]; let node;
      if (value.startsWith('`')) node = el('code', value.slice(1, -1));
      else if (value.startsWith('**')) node = el('strong', value.slice(2, -2));
      else if (value.startsWith('*')) node = el('em', value.slice(1, -1));
      else {
        const parts = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(value);
        try {
          const url = new URL(parts[2]);
          if (!['https:', 'http:'].includes(url.protocol)) throw new Error();
          node = el('a', parts[1]); node.href = url.href; node.target = '_blank'; node.rel = 'noopener noreferrer';
        } catch { node = document.createTextNode(value); }
      }
      parent.append(node); last = match.index + value.length;
    }
    parent.append(document.createTextNode(source.slice(last)));
  }
  function markdown(source) {
    const root = document.createDocumentFragment(), lines = source.replace(/\r\n/g, '\n').split('\n');
    const cells = line => line.trim().replace(/^\||\|$/g, '').split('|').map(v => v.trim());
    for (let i = 0; i < lines.length;) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      if (/^\s*```/.test(line)) {
        const code = []; i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
        i++; const pre = el('pre'); pre.append(el('code', code.join('\n'))); root.append(pre); continue;
      }
      if (line.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1]) && cells(lines[i + 1]).every(v => /^:?-{3,}:?$/.test(v))) {
        const wrap = el('div', undefined, 'table-wrap'), table = el('table'), head = el('thead'), tr = el('tr');
        cells(line).forEach(value => {const cell = el('th'); inline(cell, value); tr.append(cell);}); head.append(tr); table.append(head); i += 2;
        const body = el('tbody');
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { const row = el('tr'); cells(lines[i++]).forEach(value => {const cell = el('td'); inline(cell, value); row.append(cell);}); body.append(row); }
        table.append(body); wrap.append(table); root.append(wrap); continue;
      }
      const heading = /^(#{1,6})\s+(.+)$/.exec(line);
      if (heading) {const node = el('h' + heading[1].length); inline(node, heading[2]); root.append(node); i++; continue;}
      const bullet = /^\s*([-*+] |\d+[.)] )(.+)$/.exec(line);
      if (bullet) {
        const ordered = /\d/.test(bullet[1]), node = el(ordered ? 'ol' : 'ul');
        while (i < lines.length) {const part = /^\s*([-*+] |\d+[.)] )(.+)$/.exec(lines[i]); if (!part || /\d/.test(part[1]) !== ordered) break; const li = el('li'); inline(li, part[2]); node.append(li); i++;}
        root.append(node); continue;
      }
      const paragraph = el('p'); inline(paragraph, line); root.append(paragraph); i++;
    }
    return root;
  }
  // Reconcile only the active message; retain existing block/text nodes during streaming.
  function reconcile(target, source) {
    const desired = [...source.childNodes];
    desired.forEach((next, index) => {
      const old = target.childNodes[index];
      if (!old) target.append(next);
      else if (old.nodeType !== next.nodeType || old.nodeName !== next.nodeName) old.replaceWith(next);
      else if (next.nodeType === Node.TEXT_NODE) { if (old.data !== next.data) old.data = next.data; }
      else { for (const attr of [...old.attributes]) if (!next.hasAttribute(attr.name)) old.removeAttribute(attr.name); for (const attr of next.attributes) old.setAttribute(attr.name, attr.value); reconcile(old, next); }
    });
    while (target.childNodes.length > desired.length) target.lastChild.remove();
  }
  function bottom() { area.scrollTop = messages.length ? area.scrollHeight : 0; $('to-bottom').hidden = true; }
  function updateControls() {
    $('send').disabled = !ready || busy || !input.value.trim(); input.disabled = !ready;
    $('send').hidden = busy; $('stop').hidden = !controller; $('new-chat').disabled = !ready || busy;
    document.querySelectorAll('[data-prompt]').forEach(button => { button.disabled = !ready || busy; });
    for (const node of nodes.values()) node.querySelectorAll('[data-retry]').forEach(button => { button.disabled = busy; });
  }
  function render(message) {
    let article = nodes.get(message.id);
    if (!article) {
      article = el('article', undefined, 'message ' + message.role); article.dataset.id = message.id;
      if (message.role === 'assistant') {const author = el('div', undefined, 'author'); author.append(el('span', '۲۴', 'mini-mark'), el('span', 'مشاور۲۴')); article.append(author);}
      article.append(el('div', undefined, 'content')); list.append(article); nodes.set(message.id, article);
    }
    const content = article.querySelector('.content');
    if (message.role === 'user') content.textContent = message.content;
    else {
      if (message.content) reconcile(content, markdown(message.content));
      else if (message.status === 'generating') { if (!content.querySelector('.typing')) {const dots = el('div', undefined, 'typing'); dots.setAttribute('aria-label', 'در انتظار پاسخ'); dots.append(el('i'), el('i'), el('i')); content.replaceChildren(dots);} }
      else content.textContent = 'پاسخی دریافت نشد.';
      let actions = article.querySelector('.actions');
      if (message.status !== 'generating' && !actions) {
        actions = el('div', undefined, 'actions');
        const copy = el('button', '⧉'); copy.title = 'کپی پاسخ'; copy.setAttribute('aria-label', 'کپی پاسخ');
        copy.addEventListener('click', async () => {try {await navigator.clipboard.writeText(message.content); announce('پاسخ کپی شد.'); copy.textContent = '✓'; setTimeout(() => {copy.textContent = '⧉';}, 1800);} catch {notice('کپی ممکن نشد؛ متن پاسخ را انتخاب و کپی کنید.');}});
        const retry = el('button', '↻'); retry.title = 'تلاش دوباره از این پیام (پیام‌های بعدی حذف می‌شوند)'; retry.setAttribute('aria-label', retry.title); retry.dataset.retry = '1'; retry.disabled = busy;
        retry.addEventListener('click', () => send('', message.id));
        actions.append(copy, retry, el('span', message.status === 'complete' ? 'پاسخ کامل' : 'پاسخ ناتمام', 'message-status')); article.append(actions);
      }
    }
    $('welcome').hidden = messages.length > 0;
  }
  function sync(state) {
    messages = state.messages;
    const ids = new Set(messages.map(m => m.id));
    for (const [id, node] of nodes) if (!ids.has(id)) { node.remove(); nodes.delete(id); }
    messages.forEach(render); $('welcome').hidden = messages.length > 0;
    if (follow) bottom();
  }
  async function api(path, options = {}) {
    const response = await fetch(location.pathname.replace(/\/$/, '') + '/' + path, {...options, headers, cache: 'no-store', credentials: 'same-origin'});
    if (!response.ok) {let text = 'ارتباط برقرار نشد؛ دوباره تلاش کنید.'; try {const data = await response.json(); if (typeof data.detail === 'string') text = data.detail;} catch {} throw new Error(text);}
    return response;
  }
  async function load() {
    clearTimeout(poll);
    try { const state = await (await api('session')).json(); sync(state); ready = true; busy = state.active;
      if (state.active) {notice('پاسخ در حال تولید است…'); poll = setTimeout(load, 1000);} else notice('');
    } catch (error) {notice(error.message); poll = setTimeout(load, 5000);}
    updateControls();
  }
  function resize() { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 160) + 'px'; updateControls(); }
  async function send(text, retry = '') {
    if (busy || !ready || (!text.trim() && !retry)) return;
    clearTimeout(poll); busy = true; controller = new AbortController(); const activeController = controller;
    follow = true; notice(''); announce('در حال دریافت پاسخ');
    const previous = messages.slice(); let started = false, done = false;
    if (retry) messages = messages.slice(0, messages.findIndex(m => m.id === retry));
    else messages.push({id: crypto.randomUUID(), role:'user', content:text});
    let answer = {id:crypto.randomUUID(), role:'assistant', content:'', status:'generating'}; messages.push(answer); sync({messages});
    input.value = ''; resize(); updateControls();
    try {
      const response = await api('messages', {method:'POST', body:JSON.stringify(retry ? {retry} : {message:text}), signal:activeController.signal});
      const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = '';
      const process = block => {
        const kind = /^event: (.+)$/m.exec(block)?.[1], raw = /^data: (.+)$/m.exec(block)?.[1]; if (!raw) return;
        const data = JSON.parse(raw);
        if (kind === 'start') {started = true; sync(data); answer = messages[messages.length - 1];}
        if (kind === 'delta') { answer.content += data.text;
          if (!frame) frame = requestAnimationFrame(() => {frame = 0; render(answer); if (follow) bottom();});
        }
        if (kind === 'mode' && data.mode === 'complete') notice('این پاسخ به‌صورت یک‌جا از سرویس دریافت شد.');
        if (kind === 'error') {answer.status = 'error'; notice(data.message);}
        if (kind === 'done') {done = true; answer.status = data.status;}
      };
      while (true) { const result = await reader.read(); buffer += decoder.decode(result.value || new Uint8Array(), {stream:!result.done}); let split; while ((split = buffer.indexOf('\n\n')) >= 0) {process(buffer.slice(0, split)); buffer = buffer.slice(split + 2);} if (result.done) break; }
      if (!done) throw new Error('ارتباط قطع شد؛ متن دریافت‌شده محفوظ است. دوباره تلاش کنید.');
    } catch (error) {
      answer.status = 'interrupted';
      if (error.name === 'AbortError') notice('تولید پاسخ متوقف شد.'); else notice(error.message);
      if (!started) {sync({messages:previous}); if (!retry) {input.value = text; resize();}}
    } finally {
      cancelAnimationFrame(frame); frame = 0; if (started) render(answer);
      controller = null; busy = false; updateControls(); if (follow) bottom(); announce('دریافت پاسخ پایان یافت.');
    }
  }
  $('composer').addEventListener('submit', event => {event.preventDefault(); send(input.value.trim());});
  input.addEventListener('input', resize);
  input.addEventListener('keydown', event => {if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {event.preventDefault(); send(input.value.trim());}});
  document.querySelectorAll('[data-prompt]').forEach(button => button.addEventListener('click', () => {input.value = button.dataset.prompt; resize(); input.focus();}));
  $('stop').addEventListener('click', () => controller?.abort());
  area.addEventListener('scroll', () => {follow = area.scrollHeight - area.scrollTop - area.clientHeight < 100; $('to-bottom').hidden = follow;}, {passive:true});
  $('to-bottom').addEventListener('click', () => {follow = true; bottom();});
  $('new-chat').addEventListener('click', () => { if (!messages.length) return; $('reset-dialog').showModal(); });
  $('cancel-reset').addEventListener('click', () => $('reset-dialog').close());
  $('confirm-reset').addEventListener('click', async () => {
    $('reset-dialog').close(); controller?.abort(); clearTimeout(poll);
    try {await api('session', {method:'DELETE'}); sync({messages:[]}); await load(); input.value = ''; resize(); input.focus();} catch (error) {notice(error.message);}
  });
  window.addEventListener('pagehide', () => {controller?.abort(); clearTimeout(poll); cancelAnimationFrame(frame);});
  if (window.visualViewport) {const viewport = () => {document.querySelector('.app').style.height = window.visualViewport.height + 'px'; if (follow) bottom();}; window.visualViewport.addEventListener('resize', viewport); viewport();}
  load();
})();
if (location.pathname.replace(/\/$/, '') === '/ai-chat/organization') {
  document.getElementById('organization-intake').hidden = false;
}
