/* =========================================================
   دستیار هوشمند مهندس احمدی — ai-chat.js
   مدیریت گفت‌وگو، استریم پاسخ، کارت‌های ملک و نشست کاربر
   ========================================================= */

(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const root = document.documentElement;
  const area = $('scroll-area');
  const input = $('prompt');
  const list = $('messages');
  const composer = $('composer');
  const welcome = $('welcome');
  const sendButton = $('send');
  const stopButton = $('stop');
  const newChatButton = $('new-chat');
  const toBottomButton = $('to-bottom');
  const resetDialog = $('reset-dialog');
  const organizationIntake = $('organization-intake');
  const contactDialog = $('contact-dialog');
  const contactForm = $('contact-form');
  const contactError = $('contact-error');

  const headers = {
    'X-AI-Chat': '1',
    'Content-Type': 'application/json'
  };

  let messages = [];
  let controller = null;
  let busy = false;
  let ready = false;
  let contactRequired = true;
  let follow = true;
  let frame = 0;
  let poll = null;

  const nodes = new Map();

  const openContactDialog = () => {
    if (!contactDialog || contactDialog.open) return;
    if (typeof contactDialog.showModal === 'function') {
      contactDialog.showModal();
    } else {
      contactDialog.setAttribute('open', '');
    }
    window.setTimeout(() => $('contact-name')?.focus(), 0);
  };

  const closeContactDialog = () => {
    if (!contactDialog) return;
    if (typeof contactDialog.close === 'function') contactDialog.close();
    else contactDialog.removeAttribute('open');
  };

  const normalizeMobile = (value) => {
    const digits = String(value || '').replace(/[۰-۹٠-٩]/g, (digit) => {
      const code = digit.charCodeAt(0);
      return code >= 0x06f0 ? String(code - 0x06f0) : String(code - 0x0660);
    });
    const compact = digits.replace(/[\s-]/g, '');
    if (compact.startsWith('+98')) return `0${compact.slice(3)}`;
    if (compact.startsWith('0098')) return `0${compact.slice(4)}`;
    if (compact.startsWith('98')) return `0${compact.slice(2)}`;
    return compact;
  };

  const validMobile = (value) => /^09\d{9}$/.test(normalizeMobile(value));

  /* ---------------------------------------------------------
     ابزارهای عمومی
     --------------------------------------------------------- */

  const announce = (text) => {
    const announcement = $('announcement');

    if (announcement) {
      announcement.textContent = text;
    }
  };

  const notice = (text) => {
    const noticeElement = $('notice');

    if (noticeElement) {
      noticeElement.textContent = text;
    }
  };

  const el = (tag, text, className) => {
    const node = document.createElement(tag);

    if (text !== undefined) {
      node.textContent = text;
    }

    if (className) {
      node.className = className;
    }

    return node;
  };

  const createId = () => {
    if (
      window.crypto &&
      typeof window.crypto.randomUUID === 'function'
    ) {
      return window.crypto.randomUUID();
    }

    return [
      Date.now().toString(36),
      Math.random().toString(36).slice(2),
      Math.random().toString(36).slice(2)
    ].join('-');
  };

  /* ---------------------------------------------------------
     تم روشن و تیره
     --------------------------------------------------------- */

  const getSavedTheme = () => {
    try {
      return localStorage.getItem('advisor24-theme');
    } catch (error) {
      return null;
    }
  };

  const applyInitialTheme = () => {
    const savedTheme = getSavedTheme();

    const theme =
      savedTheme === 'dark' || savedTheme === 'light'
        ? savedTheme
        : window.matchMedia('(prefers-color-scheme: dark)').matches
          ? 'dark'
          : 'light';

    root.dataset.theme = theme;
    root.style.colorScheme = theme;

    const themeMeta = document.querySelector(
      'meta[name="theme-color"]'
    );

    if (themeMeta) {
      themeMeta.setAttribute(
        'content',
        theme === 'dark' ? '#0f1621' : '#ffffff'
      );
    }
  };

  applyInitialTheme();

  window.addEventListener('storage', (event) => {
    if (
      event.key === 'advisor24-theme' &&
      (event.newValue === 'dark' || event.newValue === 'light')
    ) {
      root.dataset.theme = event.newValue;
      root.style.colorScheme = event.newValue;

      const themeMeta = document.querySelector(
        'meta[name="theme-color"]'
      );

      if (themeMeta) {
        themeMeta.setAttribute(
          'content',
          event.newValue === 'dark' ? '#0f1621' : '#ffffff'
        );
      }
    }
  });

  /* ---------------------------------------------------------
     نمایش لینک فرم نیازسنجی سازمان
     --------------------------------------------------------- */

  if (
    organizationIntake &&
    ['/ai-chat', '/ai-chat/organization'].includes(
      location.pathname.replace(/\/$/, '')
    )
  ) {
    organizationIntake.hidden = false;
  }

  /* ---------------------------------------------------------
     رندر امن Markdown
     HTML خام همیشه به‌صورت متن نمایش داده می‌شود.
     --------------------------------------------------------- */

  function inline(parent, source) {
    const pattern =
      /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[[^\]\n]+\]\([^\s)]+\))/g;

    let lastIndex = 0;

    for (const match of source.matchAll(pattern)) {
      parent.append(
        document.createTextNode(
          source.slice(lastIndex, match.index)
        )
      );

      const value = match[0];
      let node;

      if (value.startsWith('`')) {
        node = el('code', value.slice(1, -1));
      } else if (value.startsWith('**')) {
        node = el('strong', value.slice(2, -2));
      } else if (value.startsWith('*')) {
        node = el('em', value.slice(1, -1));
      } else {
        const parts = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(value);

        try {
          if (!parts) {
            throw new Error('پیوند نامعتبر است.');
          }

          const url = new URL(parts[2], window.location.origin);

          if (!['https:', 'http:'].includes(url.protocol)) {
            throw new Error('پروتکل پیوند مجاز نیست.');
          }

          node = el('a', parts[1]);
          node.href = url.href;
          node.target = '_blank';
          node.rel = 'noopener noreferrer';
        } catch (error) {
          node = document.createTextNode(value);
        }
      }

      parent.append(node);
      lastIndex = match.index + value.length;
    }

    parent.append(
      document.createTextNode(source.slice(lastIndex))
    );
  }

  function markdown(source) {
    const fragment = document.createDocumentFragment();

    const lines = String(source || '')
      .replace(/\r\n?/g, '\n')
      .split('\n');

    const getCells = (line) => {
      return line
        .trim()
        .replace(/^\||\|$/g, '')
        .split('|')
        .map((value) => value.trim());
    };

    for (let index = 0; index < lines.length;) {
      const line = lines[index];

      if (!line.trim()) {
        index += 1;
        continue;
      }

      /* بلوک کد */

      if (/^\s*```/.test(line)) {
        const codeLines = [];
        index += 1;

        while (
          index < lines.length &&
          !/^\s*```/.test(lines[index])
        ) {
          codeLines.push(lines[index]);
          index += 1;
        }

        if (index < lines.length) {
          index += 1;
        }

        const pre = el('pre');
        pre.append(el('code', codeLines.join('\n')));
        fragment.append(pre);
        continue;
      }

      /* جدول Markdown */

      const hasTableDivider =
        line.includes('|') &&
        index + 1 < lines.length &&
        /^\s*\|?\s*:?-{3,}/.test(lines[index + 1]) &&
        getCells(lines[index + 1]).every((value) => {
          return /^:?-{3,}:?$/.test(value);
        });

      if (hasTableDivider) {
        const wrapper = el('div', undefined, 'table-wrap');
        const table = el('table');
        const head = el('thead');
        const headRow = el('tr');

        getCells(line).forEach((value) => {
          const cell = el('th');
          inline(cell, value);
          headRow.append(cell);
        });

        head.append(headRow);
        table.append(head);

        index += 2;

        const body = el('tbody');

        while (
          index < lines.length &&
          lines[index].includes('|') &&
          lines[index].trim()
        ) {
          const row = el('tr');

          getCells(lines[index]).forEach((value) => {
            const cell = el('td');
            inline(cell, value);
            row.append(cell);
          });

          body.append(row);
          index += 1;
        }

        table.append(body);
        wrapper.append(table);
        fragment.append(wrapper);
        continue;
      }

      /* عنوان */

      const heading = /^(#{1,6})\s+(.+)$/.exec(line);

      if (heading) {
        const node = el(`h${heading[1].length}`);
        inline(node, heading[2]);
        fragment.append(node);
        index += 1;
        continue;
      }

      /* نقل‌قول */

      const quote = /^\s*>\s?(.+)$/.exec(line);

      if (quote) {
        const blockquote = el('blockquote');

        while (index < lines.length) {
          const quoteLine = /^\s*>\s?(.+)$/.exec(lines[index]);

          if (!quoteLine) {
            break;
          }

          const paragraph = el('p');
          inline(paragraph, quoteLine[1]);
          blockquote.append(paragraph);
          index += 1;
        }

        fragment.append(blockquote);
        continue;
      }

      /* فهرست */

      const bullet = /^\s*([-*+] |\d+[.)] )(.+)$/.exec(line);

      if (bullet) {
        const ordered = /^\d/.test(bullet[1]);
        const listNode = el(ordered ? 'ol' : 'ul');

        while (index < lines.length) {
          const part =
            /^\s*([-*+] |\d+[.)] )(.+)$/.exec(lines[index]);

          if (
            !part ||
            /^\d/.test(part[1]) !== ordered
          ) {
            break;
          }

          const item = el('li');
          inline(item, part[2]);
          listNode.append(item);
          index += 1;
        }

        fragment.append(listNode);
        continue;
      }

      /* پاراگراف */

      const paragraph = el('p');
      inline(paragraph, line);
      fragment.append(paragraph);
      index += 1;
    }

    return fragment;
  }

  /* ---------------------------------------------------------
     به‌روزرسانی گره‌های پاسخ هنگام استریم
     --------------------------------------------------------- */

  function reconcile(target, source) {
    const desiredNodes = [...source.childNodes];

    desiredNodes.forEach((nextNode, index) => {
      const oldNode = target.childNodes[index];

      if (!oldNode) {
        target.append(nextNode);
        return;
      }

      if (
        oldNode.nodeType !== nextNode.nodeType ||
        oldNode.nodeName !== nextNode.nodeName
      ) {
        oldNode.replaceWith(nextNode);
        return;
      }

      if (nextNode.nodeType === Node.TEXT_NODE) {
        if (oldNode.data !== nextNode.data) {
          oldNode.data = nextNode.data;
        }

        return;
      }

      for (const attribute of [...oldNode.attributes]) {
        if (!nextNode.hasAttribute(attribute.name)) {
          oldNode.removeAttribute(attribute.name);
        }
      }

      for (const attribute of [...nextNode.attributes]) {
        oldNode.setAttribute(
          attribute.name,
          attribute.value
        );
      }

      reconcile(oldNode, nextNode);
    });

    while (target.childNodes.length > desiredNodes.length) {
      target.lastChild.remove();
    }
  }

  /* ---------------------------------------------------------
     کنترل اسکرول
     --------------------------------------------------------- */

  function bottom() {
    if (!area) {
      return;
    }

    area.scrollTop = messages.length
      ? area.scrollHeight
      : 0;

    if (toBottomButton) {
      toBottomButton.hidden = true;
    }
  }

  /* ---------------------------------------------------------
     کنترل دکمه‌ها
     --------------------------------------------------------- */

  function updateControls() {
    if (!input) {
      return;
    }

    if (sendButton) {
      sendButton.disabled =
        !ready ||
        contactRequired ||
        busy ||
        !input.value.trim();

      sendButton.hidden = busy;
    }

    input.disabled = !ready || contactRequired;

    if (stopButton) {
      stopButton.hidden = !controller;
    }

    if (newChatButton) {
      newChatButton.disabled = !ready || busy;
    }

    document
      .querySelectorAll('[data-prompt]')
      .forEach((button) => {
        button.disabled = !ready || busy;
      });

    for (const node of nodes.values()) {
      node
        .querySelectorAll('[data-retry]')
        .forEach((button) => {
          button.disabled = busy;
        });
    }
  }

  /* ---------------------------------------------------------
     عملیات پاسخ
     --------------------------------------------------------- */

  function createActions(article, message) {
    const actions = el('div', undefined, 'actions');

    const copyButton = el('button', '⧉');
    copyButton.type = 'button';
    copyButton.title = 'کپی پاسخ';
    copyButton.setAttribute('aria-label', 'کپی پاسخ');

    copyButton.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(
          message.content || ''
        );

        announce('پاسخ کپی شد.');
        copyButton.textContent = '✓';

        window.setTimeout(() => {
          copyButton.textContent = '⧉';
        }, 1800);
      } catch (error) {
        notice(
          'کپی خودکار ممکن نشد؛ متن پاسخ را انتخاب و کپی کنید.'
        );
      }
    });

    const retryButton = el('button', '↻');
    retryButton.type = 'button';
    retryButton.title =
      'تلاش دوباره از این پیام؛ پیام‌های بعدی حذف می‌شوند.';
    retryButton.setAttribute(
      'aria-label',
      retryButton.title
    );
    retryButton.dataset.retry = '1';
    retryButton.disabled = busy;

    retryButton.addEventListener('click', () => {
      send('', message.id);
    });

    const status = el(
      'span',
      '',
      'message-status'
    );

    actions.append(
      copyButton,
      retryButton,
      status
    );

    article.append(actions);

    return actions;
  }

  function updateActions(article, message) {
    let actions = article.querySelector('.actions');

    if (message.status === 'generating') {
      if (actions) {
        actions.remove();
      }

      return;
    }

    if (!actions) {
      actions = createActions(article, message);
    }

    const retryButton = actions.querySelector(
      '[data-retry]'
    );

    if (retryButton) {
      retryButton.disabled = busy;
    }

    const status = actions.querySelector(
      '.message-status'
    );

    if (!status) {
      return;
    }

    if (message.status === 'complete') {
      status.textContent = 'پاسخ کامل';
    } else if (message.status === 'error') {
      status.textContent = 'خطا در پاسخ';
    } else {
      status.textContent = 'پاسخ ناتمام';
    }
  }

  /* ---------------------------------------------------------
     کارت‌های ملک
     --------------------------------------------------------- */

  function getCardImages(card) {
    if (Array.isArray(card.images)) {
      return card.images.filter(Boolean).slice(0, 8);
    }

    if (card.image_url) {
      return [card.image_url];
    }

    return [];
  }

  function getCardText(card) {
    if (card.display_text) {
      return card.display_text;
    }

    const parts = [
      card.title,
      card.area,
      card.price
        ? `${Number(card.price).toLocaleString('fa-IR')} تومان`
        : ''
    ];

    return parts.filter(Boolean).join(' · ');
  }

  function renderPropertyCards(article, message) {
    const oldCards = article.querySelector(
      '.property-cards'
    );

    if (!Array.isArray(message.cards) || !message.cards.length) {
      if (oldCards) {
        oldCards.remove();
      }

      return;
    }

    if (oldCards) {
      oldCards.remove();
    }

    const cards = el(
      'div',
      undefined,
      'property-cards'
    );

    message.cards.slice(0, 3).forEach((card) => {
      const item = el(
        'article',
        undefined,
        'property-card'
      );

      getCardImages(card).forEach((url, index) => {
        const image = el('img');

        image.src = String(url);
        image.alt = index
          ? `تصویر ${index + 1} ملک`
          : card.title || 'تصویر آگهی ملک';

        image.loading = 'lazy';
        image.decoding = 'async';

        item.append(image);
      });

      const text = el(
        'p',
        getCardText(card),
        'property-card-text'
      );

      const likeButton = el(
        'button',
        card.liked ? 'پسندیده شد' : 'پسندیدم'
      );

      likeButton.type = 'button';
      likeButton.disabled = Boolean(card.liked);

      likeButton.addEventListener('click', async () => {
        if (!card.code) {
          notice('کد این آگهی در دسترس نیست.');
          return;
        }

        likeButton.disabled = true;

        try {
          const response = await fetch(
            `/ai-chat/organization/cards/${encodeURIComponent(card.code)}/like`,
            {
              method: 'POST',
              headers,
              credentials: 'same-origin'
            }
          );

          if (!response.ok) {
            throw new Error(
              'ثبت پسندیدن انجام نشد.'
            );
          }

          card.liked = true;
          likeButton.textContent = 'پسندیده شد';
          announce('ملک به موارد پسندیده‌شده اضافه شد.');
        } catch (error) {
          likeButton.disabled = false;
          notice(
            error.message || 'ثبت پسندیدن انجام نشد.'
          );
        }
      });

      item.append(text, likeButton);
      cards.append(item);
    });

    article.append(cards);
  }

  /* ---------------------------------------------------------
     رندر پیام
     --------------------------------------------------------- */

  function render(message) {
    let article = nodes.get(message.id);

    if (!article) {
      article = el(
        'article',
        undefined,
        `message ${message.role}`
      );

      article.dataset.id = message.id;

      if (message.role === 'assistant') {
        const author = el(
          'div',
          undefined,
          'author'
        );

        author.append(
          el('span', 'م', 'mini-mark'),
          el('span', 'دستیار مهندس احمدی')
        );

        article.append(author);
      }

      article.append(
        el('div', undefined, 'content')
      );

      list.append(article);
      nodes.set(message.id, article);
    }

    const content = article.querySelector('.content');

    if (message.role === 'user') {
      content.textContent = message.content || '';
    } else {
      if (message.content) {
        reconcile(
          content,
          markdown(message.content)
        );
      } else if (message.status === 'generating') {
        if (!content.querySelector('.typing')) {
          const dots = el(
            'div',
            undefined,
            'typing'
          );

          dots.setAttribute(
            'aria-label',
            'در انتظار پاسخ دستیار مهندس احمدی'
          );

          dots.append(el('i'), el('i'), el('i'));
          content.replaceChildren(dots);
        }
      } else {
        content.textContent = 'پاسخی دریافت نشد.';
      }

      updateActions(article, message);
    }

    renderPropertyCards(article, message);

    if (welcome) {
      welcome.hidden = messages.length > 0;
    }
  }

  /* ---------------------------------------------------------
     همگام‌سازی پیام‌ها
     --------------------------------------------------------- */

  function sync(state) {
    contactRequired = Boolean(state.contact_required);
    if (contactRequired) openContactDialog();
    else closeContactDialog();
    messages = Array.isArray(state.messages)
      ? state.messages
      : [];

    const activeIds = new Set(
      messages.map((message) => message.id)
    );

    for (const [id, node] of nodes) {
      if (!activeIds.has(id)) {
        node.remove();
        nodes.delete(id);
      }
    }

    messages.forEach(render);

    if (welcome) {
      welcome.hidden = messages.length > 0;
    }

    if (follow) {
      bottom();
    }
  }

  /* ---------------------------------------------------------
     ارتباط با API
     --------------------------------------------------------- */

  async function api(path, options = {}) {
    const basePath = location.pathname.replace(/\/$/, '');

    const response = await fetch(
      `${basePath}/${path}`,
      {
        ...options,
        headers: {
          ...headers,
          ...(options.headers || {})
        },
        cache: 'no-store',
        credentials: 'same-origin'
      }
    );

    if (!response.ok) {
      let message =
        'ارتباط برقرار نشد؛ دوباره تلاش کنید.';

      try {
        const data = await response.json();

        if (typeof data.detail === 'string') {
          message = data.detail;
        }
      } catch (error) {
        /* پاسخ سرور JSON نیست. */
      }

      throw new Error(message);
    }

    return response;
  }

  /* ---------------------------------------------------------
     دریافت نشست فعلی
     --------------------------------------------------------- */

  async function load() {
    window.clearTimeout(poll);

    try {
      const response = await api('session');
      const state = await response.json();

      sync(state);

      ready = true;
      busy = Boolean(state.active);

      if (state.active) {
        notice('پاسخ در حال تولید است…');

        poll = window.setTimeout(
          load,
          1000
        );
      } else {
        notice('');
      }
    } catch (error) {
      notice(error.message);

      poll = window.setTimeout(
        load,
        5000
      );
    }

    updateControls();
  }

  if (contactForm) {
    contactForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      contactError.textContent = '';
      const form = new FormData(contactForm);
      const name = String(form.get('name') || '').trim().replace(/\s+/g, ' ');
      const mobile = normalizeMobile(form.get('mobile'));
      if (name.length < 2) {
        contactError.textContent = 'نام را وارد کنید.';
        $('contact-name')?.focus();
        return;
      }
      if (!validMobile(mobile)) {
        contactError.textContent = 'شماره موبایل معتبر نیست؛ نمونه: 09121234567';
        $('contact-mobile')?.focus();
        return;
      }
      const submit = contactForm.querySelector('button[type="submit"]');
      if (submit) submit.disabled = true;
      try {
        await api('contact', {
          method: 'POST',
          body: JSON.stringify({
            name,
            mobile
          })
        });
        await load();
        closeContactDialog();
        if (!contactRequired) input.focus();
      } catch (error) {
        contactError.textContent = error.message;
      } finally {
        if (submit) submit.disabled = false;
      }
    });
  }

  /* ---------------------------------------------------------
     اندازهٔ کادر نوشتن
     --------------------------------------------------------- */

  function resizeInput() {
    if (!input) {
      return;
    }

    input.style.height = 'auto';
    input.style.height =
      `${Math.min(input.scrollHeight, 160)}px`;

    updateControls();
  }

  /* ---------------------------------------------------------
     پردازش رویدادهای SSE
     --------------------------------------------------------- */

  function parseEventBlock(block) {
    let eventName = '';
    const dataLines = [];

    block
      .replace(/\r\n?/g, '\n')
      .split('\n')
      .forEach((line) => {
        if (line.startsWith('event:')) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trimStart());
        }
      });

    if (!dataLines.length) {
      return null;
    }

    return {
      event: eventName,
      data: JSON.parse(dataLines.join('\n'))
    };
  }

  /* ---------------------------------------------------------
     ارسال پیام و دریافت استریم
     --------------------------------------------------------- */

  async function send(text, retry = '') {
    const normalizedText = String(text || '').trim();

    if (
      busy ||
      !ready ||
      (!normalizedText && !retry)
    ) {
      return;
    }

    window.clearTimeout(poll);

    busy = true;
    controller = new AbortController();

    const activeController = controller;

    follow = true;
    notice('');
    announce('در حال دریافت پاسخ دستیار مهندس احمدی.');

    const previousMessages = messages.slice();

    let started = false;
    let done = false;

    if (retry) {
      const retryIndex = messages.findIndex(
        (message) => message.id === retry
      );

      if (retryIndex < 0) {
        busy = false;
        controller = null;
        notice('پیام موردنظر برای تلاش دوباره پیدا نشد.');
        updateControls();
        return;
      }

      messages = messages.slice(0, retryIndex);
    } else {
      messages.push({
        id: createId(),
        role: 'user',
        content: normalizedText
      });
    }

    let answer = {
      id: createId(),
      role: 'assistant',
      content: '',
      status: 'generating'
    };

    messages.push(answer);
    sync({messages});

    input.value = '';
    resizeInput();
    updateControls();

    try {
      const response = await api('messages', {
        method: 'POST',
        body: JSON.stringify(
          retry
            ? {retry}
            : {message: normalizedText}
        ),
        signal: activeController.signal
      });

      if (!response.body) {
        throw new Error(
          'مرورگر امکان دریافت پاسخ زنده را ندارد.'
        );
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();

      let buffer = '';

      const processBlock = (block) => {
        if (!block.trim()) {
          return;
        }

        let parsed;

        try {
          parsed = parseEventBlock(block);
        } catch (error) {
          throw new Error(
            'بخشی از پاسخ سرور قابل خواندن نبود.'
          );
        }

        if (!parsed) {
          return;
        }

        const kind = parsed.event;
        const data = parsed.data;

        if (kind === 'start') {
          started = true;
          sync(data);

          answer = messages[messages.length - 1];
          return;
        }

        if (kind === 'delta') {
          answer.content += String(data.text || '');

          if (!frame) {
            frame = window.requestAnimationFrame(() => {
              frame = 0;
              render(answer);

              if (follow) {
                bottom();
              }
            });
          }

          return;
        }

        if (
          kind === 'mode' &&
          data.mode === 'complete'
        ) {
          notice(
            'این پاسخ به‌صورت یک‌جا از سرویس دریافت شد.'
          );

          return;
        }

        if (kind === 'error') {
          answer.status = 'error';
          notice(
            data.message || 'دریافت پاسخ با خطا روبه‌رو شد.'
          );

          return;
        }

        if (kind === 'done') {
          done = true;
          answer.status =
            data.status || 'complete';
        }
      };

      while (true) {
        const result = await reader.read();

        buffer += decoder.decode(
          result.value || new Uint8Array(),
          {stream: !result.done}
        );

        buffer = buffer.replace(/\r\n/g, '\n');

        let separatorIndex;

        while (
          (separatorIndex = buffer.indexOf('\n\n')) >= 0
        ) {
          const block = buffer.slice(
            0,
            separatorIndex
          );

          buffer = buffer.slice(
            separatorIndex + 2
          );

          processBlock(block);
        }

        if (result.done) {
          break;
        }
      }

      if (buffer.trim()) {
        processBlock(buffer);
      }

      if (!done) {
        throw new Error(
          'ارتباط قطع شد؛ متن دریافت‌شده محفوظ است. دوباره تلاش کنید.'
        );
      }
    } catch (error) {
      answer.status = 'interrupted';

      if (error.name === 'AbortError') {
        notice('تولید پاسخ متوقف شد.');
      } else {
        notice(
          error.message ||
          'دریافت پاسخ با خطا روبه‌رو شد.'
        );
      }

      if (!started) {
        sync({messages: previousMessages});

        if (!retry) {
          input.value = normalizedText;
          resizeInput();
        }
      }
      if (/نام و شماره|ابتدا نام|contact_required|ثبت کنید/.test(error.message || '')) {
        contactRequired = true;
        openContactDialog();
        updateControls();
        $('contact-mobile')?.focus();
      }
    } finally {
      window.cancelAnimationFrame(frame);
      frame = 0;

      if (started) {
        render(answer);
      }

      controller = null;
      busy = false;

      updateControls();

      if (follow) {
        bottom();
      }

      announce('دریافت پاسخ پایان یافت.');
    }
  }

  /* ---------------------------------------------------------
     رویدادهای فرم
     --------------------------------------------------------- */

  if (composer) {
    composer.addEventListener('submit', (event) => {
      event.preventDefault();
      send(input.value);
    });
  }

  if (input) {
    input.addEventListener('input', resizeInput);

    input.addEventListener('keydown', (event) => {
      if (
        event.key === 'Enter' &&
        !event.shiftKey &&
        !event.isComposing
      ) {
        event.preventDefault();
        send(input.value);
      }
    });
  }

  document
    .querySelectorAll('[data-prompt]')
    .forEach((button) => {
      button.addEventListener('click', () => {
        input.value = button.dataset.prompt || '';
        resizeInput();
        input.focus();
      });
    });

  if (stopButton) {
    stopButton.addEventListener('click', () => {
      if (controller) {
        controller.abort();
      }
    });
  }

  /* ---------------------------------------------------------
     رویدادهای اسکرول
     --------------------------------------------------------- */

  if (area) {
    area.addEventListener(
      'scroll',
      () => {
        follow =
          area.scrollHeight -
          area.scrollTop -
          area.clientHeight < 100;

        if (toBottomButton) {
          toBottomButton.hidden = follow;
        }
      },
      {passive: true}
    );
  }

  if (toBottomButton) {
    toBottomButton.addEventListener('click', () => {
      follow = true;
      bottom();
    });
  }

  /* ---------------------------------------------------------
     گفت‌وگوی جدید
     --------------------------------------------------------- */

  if (newChatButton && resetDialog) {
    newChatButton.addEventListener('click', () => {
      if (!messages.length) {
        input.focus();
        return;
      }

      resetDialog.showModal();
    });
  }

  const cancelReset = $('cancel-reset');
  const confirmReset = $('confirm-reset');

  if (cancelReset && resetDialog) {
    cancelReset.addEventListener('click', () => {
      resetDialog.close();
    });
  }

  if (resetDialog) {
    resetDialog.addEventListener('click', (event) => {
      if (event.target === resetDialog) {
        resetDialog.close();
      }
    });
  }

  if (confirmReset && resetDialog) {
    confirmReset.addEventListener('click', async () => {
      resetDialog.close();

      if (controller) {
        controller.abort();
      }

      window.clearTimeout(poll);

      try {
        await api('session', {
          method: 'DELETE'
        });

        sync({messages: []});
        input.value = '';
        resizeInput();

        await load();

        input.focus();
        announce('گفت‌وگوی جدید آغاز شد.');
      } catch (error) {
        notice(error.message);
      }
    });
  }

  /* ---------------------------------------------------------
     مدیریت خروج از صفحه
     --------------------------------------------------------- */

  window.addEventListener('pagehide', () => {
    if (controller) {
      controller.abort();
    }

    window.clearTimeout(poll);
    window.cancelAnimationFrame(frame);
  });

  /* ---------------------------------------------------------
     اصلاح ارتفاع صفحه هنگام باز شدن صفحه‌کلید موبایل
     --------------------------------------------------------- */

  if (window.visualViewport) {
    const updateViewportHeight = () => {
      const app = document.querySelector('.app');

      if (app) {
        app.style.height =
          `${window.visualViewport.height}px`;
      }

      if (follow) {
        bottom();
      }
    };

    window.visualViewport.addEventListener(
      'resize',
      updateViewportHeight
    );

    window.visualViewport.addEventListener(
      'scroll',
      updateViewportHeight
    );

    updateViewportHeight();
  }

  /* ---------------------------------------------------------
     شروع برنامه
     --------------------------------------------------------- */

  resizeInput();
  load();
})();
