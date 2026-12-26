/* =========================================================
   دستیار هوشمند مهندس احمدی — ai-chat.js
   مدیریت گفت‌وگو، استریم پاسخ، کارت‌های ملک و نشست کاربر
   ========================================================= */

(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const root = document.documentElement;
  // service_context maps only these two routes to the central workspace.
  const central = /^\/ai-chat(?:\/organization)?\/?$/.test(location.pathname);
  const area = $('scroll-area');
  const list = $('messages');
  const stopButton = $('stop');
  const newChatButton = $('new-chat');
  const toBottomButton = $('to-bottom');
  const resetDialog = $('reset-dialog');
  const contactDialog = $('contact-dialog');
  const contactForm = $('contact-form');
  const contactError = $('contact-error');
  const visitDialog = $('visit-dialog');
  const imageLightbox = $('property-lightbox');
  const lightboxTrack = $('property-lightbox-track');
  const lightboxStage = $('property-lightbox-stage');
  const lightboxThumbs = $('property-lightbox-thumbs');
  $('property-lightbox-close')?.addEventListener('click', () => imageLightbox.classList.contains('show-full') ? showFull(false) : imageLightbox.close());
  document.addEventListener('click', () => { document.querySelectorAll('.card-action-menu').forEach((menu) => { menu.hidden = true; }); });
  $('property-lightbox-prev')?.addEventListener('click', () => shiftLightbox(-1));
  $('property-lightbox-next')?.addEventListener('click', () => shiftLightbox(1));
  imageLightbox?.addEventListener('click', (event) => { if (event.target === imageLightbox) imageLightbox.close(); });
  const galleryKeydown = (event) => {
    if (!cinema.hidden && event.key.startsWith('Arrow')) return seekFilm(event.key === 'ArrowLeft' ? 4 : -4);
    if (event.key === 'ArrowLeft') shiftLightbox(1);
    if (event.key === 'ArrowRight') shiftLightbox(-1);
  };
  imageLightbox?.addEventListener('keydown', (event) => {
    if (event.target.type !== 'range') galleryKeydown(event);
  });
  imageLightbox?.addEventListener('close', () => {
    cancelLightboxSlide();
    ++lightboxDetailsToken;
    setTour(false);
    lightboxTrack.replaceChildren();
    lightboxThumbs.replaceChildren();
    lightboxImages = [];
    lightboxCard = null;
    document.body.style.overflow = '';
    delete root.dataset.galleryOpen;
    if (history.state?.chatGallery) history.back();
    if (lightboxOpener && typeof lightboxOpener.focus === 'function') lightboxOpener.focus({preventScroll:true});
    lightboxOpener = null;
  });
  $('gallery-expand').addEventListener('click', () => showFull(true));
  lightboxStage?.addEventListener('click', (event) => {
    if (event.target.closest('button')) return;
    if (lightboxJustDragged || !lightboxImages.length) return;
    showFull(!imageLightbox.classList.contains('show-full'));
  });
  bindGalleryDrag(lightboxStage);
  lightboxThumbs?.addEventListener('click', (event) => {
    const thumb = event.target.closest('[data-photo]');
    if (thumb) {
      const targetIndex = Number(thumb.dataset.photo);
      if (targetIndex !== lightboxIndex) {
        slideLightboxTo(targetIndex, Math.sign(targetIndex - lightboxIndex) || 1);
      }
    }
  });
  $('property-lightbox-dots')?.addEventListener('click', onGalleryDotClick);
  $('gallery-share')?.addEventListener('click', () => {
    if (!lightboxCard || !lightboxCard.code) { notice('کد این آگهی در دسترس نیست.'); return; }
    shareProperty(lightboxCard, $('gallery-share'));
  });
  $('gallery-visit')?.addEventListener('click', () => {
    if (!lightboxCard || !lightboxCard.code) {
      notice('کد این آگهی در دسترس نیست.');
      return;
    }
    openVisitDialog(lightboxCard);
  });
  $('visit-dialog-cancel')?.addEventListener('click', () => closeVisitDialog());
  $('visit-dialog-confirm')?.addEventListener('click', () => confirmVisitDialog());
  visitDialog?.addEventListener('click', (event) => {
    if (event.target === visitDialog) closeVisitDialog();
  });
  $('gallery-like')?.addEventListener('click', () => {
    if (!lightboxCard || !lightboxCard.code) {
      notice('کد این آگهی در دسترس نیست.');
      return;
    }
    const btn = $('gallery-like');
    btn.textContent = '❤️ در حال ثبت…';
    toggleCardLike(lightboxCard, btn);
  });
  $('gallery-details-retry')?.addEventListener('click', () => {
    if (!lightboxCard || !lightboxCard.code) return;
    const btn = $('gallery-details-retry');
    if (!btn || btn.disabled) return;
    const label = btn.querySelector('.pd-retry-label');
    const originalLabel = label ? label.textContent : '';
    btn.disabled = true;
    btn.classList.add('is-loading');
    btn.setAttribute('aria-busy', 'true');
    if (label) label.textContent = 'در حال تلاش…';
    setGalleryDetailsLoading(true);
    loadLightboxDetails(String(lightboxCard.code), lightboxDetailsToken, {force: true})
      .finally(() => {
        btn.disabled = false;
        btn.classList.remove('is-loading');
        btn.removeAttribute('aria-busy');
        if (label && originalLabel) label.textContent = originalLabel;
      });
  });

  const headers = {
    'X-AI-Chat': '1',
    'Content-Type': 'application/json'
  };

  let messages = [];
  const sharedAdMessages = new Map();
  let sharedOnlyMode = false;
  let storyAccessAllowed = false;
  // F06: دسترسی استوری سه‌حالته است — نامشخص/بدون دسترسی/دارای دسترسی.
  // در حالت «نامشخص» هیچ CTA و هیچ برچسبی نوشته نمی‌شود.
  let storyAccessState = 'unknown';
  let storyDesign = 'default';
  let storyCheck = 0;
  let promptedPhone = '';
  const STORY_DENIED_STATUSES = ['unregistered', 'not_allowed', 'disabled', 'needs_bale_connect', 'verification_required'];
  async function refreshStoryAccess(rerender, prompt = false) {
    const request = ++storyCheck;
    let data = {};
    if (!contactRequired) {
      try {
        data = await (await api('story/access/me')).json();
      } catch (error) {
        data = {status: 'error'};
      }
    }
    if (request !== storyCheck) return false;
    const status = String(data.status || '');
    const nextState = status === 'allowed'
      ? 'allowed'
      : (STORY_DENIED_STATUSES.includes(status) ? 'denied' : 'unknown');
    // unknown هرگز پنل را «تازه» علامت نمی‌زند تا پاسخ واقعی دوباره پرسیده شود.
    if (nextState !== 'unknown') panelFresh.set('profile', Date.now());
    const allowed = nextState === 'allowed';
    const changed = storyAccessAllowed !== allowed;
    storyAccessAllowed = allowed;
    storyAccessState = nextState;
    storyDesign = allowed && data.story_design === 'fati' ? 'fati' : 'default';
    if (changed && rerender) messages.forEach(render);
    const retry = $('profile-story');
    if (retry) {
      // CTA فقط برای حساب‌هایی که در جریان تخصصی OTP هستند.
      retry.hidden = !(status === 'verification_required' || status === 'needs_bale_connect');
      retry.textContent = 'فعال‌سازی استوری و لینک هوشمند';
      retry.dataset.storyAccess = nextState;
    }
    const statusEl = $('profile-status');
    if (statusEl) {
      if (nextState === 'unknown') {
        statusEl.textContent = '';
      } else if (status === 'needs_bale_connect') {
        statusEl.textContent = 'برای دریافت کد، اتصال بله را از طریق مدیر تکمیل کنید.';
      } else if (status === 'verification_required') {
        statusEl.textContent = 'برای فعال‌سازی استوری و لینک هوشمند، کد تأیید بله را وارد کنید.';
      } else {
        statusEl.textContent = allowed ? 'استوری و لینک هوشمند فعال است.' : '';
      }
    }
    if (prompt && status === 'verification_required' && promptedPhone !== data.phone) {
      promptedPhone = data.phone;
      return openStoryAuthDialog(data.phone);
    }
    return allowed;
  }

  $('profile-story').addEventListener('click', () => {
    promptedPhone = '';
    void refreshStoryAccess(true, true);
  });
  $('profile-logout').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api('logout', {method: 'POST'});
      localStorage.removeItem(CONTACT_STORAGE_KEY);
      localStorage.removeItem(HISTORY_KEY);
      Object.keys(localStorage).filter(key => key.startsWith('advisor24-visit-note-'))
        .forEach(key => localStorage.removeItem(key));
      location.replace(location.pathname.startsWith('/ai-chat/organization') ? '/ai-chat/organization' : '/ai-chat');
    } catch (error) {
      $('profile-status').textContent = 'خروج کامل نشد. دوباره تلاش کنید.';
      button.disabled = false;
    }
  });
  const campaignMessages = new Map();
  let campaignOnlyMode = false;
  let sharedSimilarCards = [];
  let sharedSimilarIndex = 0;
  let sharedSimilarCode = '';
  let pendingSimilarCode = '';
  let similarLoading = false;
  let scrollFreezeTop = null;
  let controller = null;
  let busy = false;
  let actionOnlyInput = false;
  const DEFAULT_PLACEHOLDER = 'درباره خانه بعدی‌تان بپرسید…';
  const ACTION_ONLY_PLACEHOLDER = 'برای ادامه، یکی از گزینه‌ها را انتخاب کن…';
  let ready = false;
  let contactRequired = true;
  let scriptedFlowEnabled = false;
  let visitSelections = [];
  let visitDialogCard = null;
  let lightboxImages = [];
  let lightboxIndex = 0;
  let lightboxJustDragged = false;
  let lightboxCard = null;
  let lightboxOpener = null;
  const REGION_UI_META = {
    'مناطق ممتاز': {icon: '✦', description: 'محله‌های شاخص و لوکس‌تر؛ مثل ولیعصر و رشدیه'},
    'مناطق اعیان‌نشین': {icon: '♛', description: 'محله‌های مسکونی سطح بالا؛ مثل پرواز و زعفرانیه'},
    'مناطق مرغوب': {icon: '◆', description: 'محله‌های پرطرفدار و خوش‌موقعیت؛ مثل خاوران و استانداری'},
    'مناطق متوسط': {icon: '⌂', description: 'محله‌های متنوع برای بودجه‌های میانی؛ مثل مرزداران و نصر'},
    'مناطق اقتصادی': {icon: '◈', description: 'محله‌هایی برای بررسی گزینه‌های کم‌هزینه‌تر؛ مثل حجتی و عباسی'}
  };
  const REGION_CONFIRM_TEXT = 'تأیید مناطق';
  const REGION_CONFIRM_VIEW_TEXT = 'تأیید محله‌ها و ادامه';
  const REGION_ANYWHERE_SEND_TEXT = 'فرقی نمی‌کنه، خودت پیشنهاد بده';
  let regionCategories = null;
  let regionSelected = [];
  let regionAnywhere = false;
  let regionOpen = null;
  let regionStep = null;
  let regionConfirming = false;
  let regionSyncToken = 0;
  let regionSyncPromise = Promise.resolve(true);
  const BUDGET_RANGE_CONFIRM_TEXT = 'تأیید متراژ و بودجه';
  const SEARCH_TRIGGER_TEXTS = ['جست‌وجوی فایل‌ها', 'مشاهده ۳ آگهی بعدی', 'مشاهده ۳ فایل بعدی'];
  const NEXT_PAGE_LABEL = 'مشاهده ۳ آگهی بعدی';
  const NEXT_PAGE_LABELS = ['مشاهده ۳ آگهی بعدی', 'مشاهده ۳ فایل بعدی'];
  const NEXT_PROPERTY_LABEL = 'مشاهده فایل بعدی ←';
  const VISIT_CHECK_LABEL = 'بررسی فایل‌ها برای بازدید';
  const WELCOME_ALL_TEXT = 'به ملک تبریز خوش اومدی 👋\nخونه مناسب، از همین‌جا شروع می‌شه ✨\n\nمن دستیار هوشمند مهندس احمدی در ملک تبریز هستم.\nبرای اینکه بهتر بتونم کنارت باشم و راهنماییت کنم، چند تا سؤال کوتاه ازت می‌پرسم.\n\nخب، بریم ببینیم دنبال چه کاری هستی؟ 🌱';
  const LEGACY_WELCOME_PARTS = [
    'من دستیار هوشمند مهندس احمدی در ملک تبریز هستم.',
    'برای اینکه بهتر بتونم کنارت باشم و راهنماییت کنم، چند تا سؤال کوتاه ازت می‌پرسم.',
    'خب، بریم ببینیم دنبال چه کاری هستی؟ 🌱'
  ];
  let searchAlignedId = null;
  let activeSearchText = '';
  let activeSearchState = '';
  let sendInFlightKey = '';
  const resultsSeenCards = new Map();
  const revealedResultCodes = new Set();
  const animatedResultCodes = new Set();
  let suppressNextBottom = false;
  let pendingNextCardScroll = false;
  let pendingBatchToken = '';
  // The label whose choice button was just clicked. render()/updateControls()
  // use it to give ONLY that button the loading shimmer while the other
  // buttons of the same step stay completely still.
  let pendingChoiceLabel = '';

  function isSearchTrigger(text) {
    return SEARCH_TRIGGER_TEXTS.includes(String(text || '').replace(/^✓\s*/, ''));
  }

  function isNextPageLabel(text) {
    const clean = String(text || '').replace(/^✓\s*/, '');
    return NEXT_PAGE_LABELS.includes(clean) || clean === NEXT_PROPERTY_LABEL
      || (clean.startsWith('مشاهده') && clean.includes('پیشنهاد'));
  }

  function cleanChoiceLabel(text) {
    return String(text || '').replace(/^\s*✓\s*/, '').trim();
  }
  function choicesPending(article) {
    return article && article.classList.contains('is-choices-pending');
  }
  function markChoicesPending(article) {
    if (!article) return;
    article.classList.add('is-choices-pending');
  }
  function clearChoicesPending(article) {
    if (!article) return;
    article.classList.remove('is-choices-pending');
  }
  // Only the single in-chat loading indicator may animate while a reply is
  // generated. Choices keep a static selected state (and stay disabled via
  // busy) so no loading shimmer or spinner ever lands on an option or card.
  function applyPendingChoiceState(scope) {
    const root = scope || document;
    const clicked = pendingChoiceLabel ? cleanChoiceLabel(pendingChoiceLabel) : '';
    root.querySelectorAll('.flow-choice').forEach((btn) => {
      const label = cleanChoiceLabel(btn.querySelector('.flow-choice-label')?.textContent || '');
      const isClicked = Boolean(clicked) && label === clicked;
      btn.classList.remove('is-pending-click', 'is-loading');
      btn.classList.toggle('is-selected', isClicked || btn.classList.contains('is-selected'));
      if (isClicked) btn.setAttribute('aria-pressed', 'true');
    });
  }

  // Guarantee at most one loading indicator inside the chat column.
  function pruneLoadingIndicators() {
    if (!area) return;
    const indicators = [...area.querySelectorAll('.typing, .search-loading, .next-page-loading')];
    for (let i = 0; i < indicators.length - 1; i += 1) indicators[i].remove();
  }

  // The 6→4→2 pyramid is gone. Old conversations may still carry its
  // buttons; hide them so only «مشاهده فایل بعدی ←» remains.
  function isLegacyPyramidLabel(label) {
    const clean = String(label || '').replace(/^✓\s*/, '').trim();
    return clean === 'مشاهده پیشنهاد نهایی'
      || clean === 'مشاهده پیشنهاد بعدی'
      || /^مشاهده\s+[۰-۹0-9]+\s+پیشنهاد/.test(clean);
  }

  function isWelcomeMessage(message) {
    return Boolean(message && message.role === 'assistant' && (message.id === 'flow-welcome' || String(message.content || '').startsWith('به ملک تبریز خوش اومدی')));
  }

  function isCodeLookupPrompt(message) {
    if (!message || message.role !== 'assistant') return false;
    const buttons = Array.isArray(message.buttons) ? message.buttons : [];
    if (buttons.map((x) => String(x).replace(/^✓\s*/, '')).includes('مشاهده آگهی')) return true;
    return /کد آگهی موردنظرت رو وارد کن/.test(String(message.content || ''));
  }

  function normalizeLookupCode(value) {
    return String(value || '')
      .replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x06f0))
      .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660))
      .replace(/[^0-9]/g, '');
  }

  function appendCodeLookupForm(choices, saleField = "") {
    if (!choices) return;
    choices.querySelectorAll('.code-lookup-box').forEach((n) => n.remove());
    const box = el('div', undefined, 'code-lookup-box');
    const input = document.createElement('input');
    input.type = 'text';
    input.inputMode = saleField ? 'text' : 'numeric';
    input.maxLength = saleField ? 400 : 32;
    input.autocomplete = 'off';
    input.dir = 'rtl';
    input.className = 'code-lookup-input';
    const isAddress = saleField === 'address';
    const placeholder = isAddress ? 'آدرس ملک را وارد کن؛ مثلاً محله، خیابان، کوچه'
      : (saleField || 'کد آگهی موردنظرت رو وارد کن');
    input.placeholder = placeholder;
    input.setAttribute('aria-label', isAddress ? 'آدرس ملک' : (saleField || 'کد آگهی موردنظر'));
    const btn = el('button', saleField ? 'ثبت' : 'جست‌وجو', 'code-lookup-submit');
    btn.type = 'button';
    const err = el('p', '', 'code-lookup-error');
    err.setAttribute('role', 'alert');
    const submit = async () => {
      if (busy || btn.disabled) return;
      const code = saleField ? input.value.trim() : normalizeLookupCode(input.value);
      if (saleField ? !code : !/^[0-9]{3,32}$/.test(code)) {
        err.textContent = saleField ? 'لطفاً مقدار را وارد کن.' : 'کد آگهی را درست وارد کن؛ کد باید فقط عدد باشد.';
        input.focus();
        return;
      }
      err.textContent = '';
      btn.disabled = true;
      input.disabled = true;
      btn.textContent = saleField ? 'در حال ثبت…' : 'در حال جست‌وجو…';
      btn.setAttribute('aria-busy', 'true');
      try {
        await send(code);
      } catch (e) {
        err.textContent = (e && e.message) || 'ارسال انجام نشد؛ دوباره تلاش کن.';
      } finally {
        btn.disabled = false;
        input.disabled = false;
        btn.textContent = saleField ? 'ثبت' : 'جست‌وجو';
        btn.removeAttribute('aria-busy');
      }
    };
    btn.addEventListener('click', (event) => {
      event.stopPropagation();
      void submit();
    });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        void submit();
      }
    });
    box.append(input, btn, err);
    choices.append(box);
  }

  function createWelcomeBubble() {
    if (central) {
      const frame = el('div', undefined, 'welcome-bubble portrait');
      const img = el('img');
      img.src = '/static/media/ahmadi/ahmadi.webp';
      img.alt = 'مهندس احمدی، ملک تبریز';
      const copy = el('div', undefined, 'greeting');
      copy.append(el('strong', 'خوش آمدی'), 'من دستیار هوشمند مهندس احمدی هستم.', el('br'),
        'اینجام تا کمک کنم یکی از سخت‌ترین انتخاب‌هات', el('br'),
        'راحت بشه و مناسب‌ترین گزینه رو با هم انتخاب کنیم.');
      frame.append(img, copy);
      return frame;
    }
    const wrap = el('div', undefined, 'welcome-bubble');
    const top = el('div', undefined, 'welcome-top');
    const headings = el('div');
    const eyebrow = el('div', undefined, 'welcome-eyebrow');
    eyebrow.append(document.createTextNode('به ملک تبریز خوش اومدی '), el('span', '👋', 'wave'));
    const title = el('div', undefined, 'welcome-title');
    title.append(document.createTextNode('خونه مناسب، از همین‌جا شروع می‌شه '), el('span', '✨', 'spark'));
    headings.append(eyebrow, title);
    const art = el('div', undefined, 'welcome-art');
    art.setAttribute('aria-hidden', 'true');
    art.innerHTML = '<svg viewBox="0 0 64 64"><path d="m9 29 23-19 23 19" fill="none" stroke="#a4e6d3" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><path d="M15 28v27h34V28" fill="#275a65" stroke="#a4e6d3" stroke-width="2"/><rect x="22" y="33" width="8" height="9" rx="1" fill="#9be6cb"/><rect x="35" y="33" width="8" height="9" rx="1" fill="#9be6cb"/><path d="M29 55V46h7v9" fill="#133949" stroke="#a4e6d3" stroke-width="1.5"/></svg>';
    top.append(headings, art);
    const intro = el('p', undefined, 'welcome-intro');
    intro.append(document.createTextNode('من '), el('strong', 'دستیار هوشمند مهندس احمدی در ملک تبریز'), document.createTextNode(' هستم.'));
    intro.append(el('br'));
    intro.append(document.createTextNode('برای اینکه بهتر بتونم '), el('em', 'کنارت باشم'), document.createTextNode(' و راهنماییت کنم، چند تا سؤال کوتاه ازت می‌پرسم.'));
    const divider = el('div', undefined, 'welcome-divider');
    const ask = el('p', undefined, 'welcome-ask');
    ask.append(document.createTextNode('خب، بریم ببینیم دنبال چه کاری هستی؟ '), el('span', '🌱', 'wave'));
    const note = el('p', 'یکی از گزینه‌های زیر رو انتخاب کن', 'welcome-note-line');
    wrap.append(top, intro, divider, ask, note);
    return wrap;
  }

  function choiceIcon(label) {
    const open = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
    if (label.includes('خرید و فروش') || label.includes('همزمان')) {
      return open + '<path d="M4 8h13"/><path d="M14 4.5 17.5 8 14 11.5"/><path d="M20 16H7"/><path d="M10 12.5 6.5 16l3.5 3.5"/></svg>';
    }
    if (label.includes('فروش')) {
      return open + '<path d="M4 4h7l9 9-7 7-9-9z"/><circle cx="8.2" cy="8.2" r="1.5"/></svg>';
    }
    if (label.includes('اجاره بدم')) {
      return open + '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 9.5V20h13V9.5"/><path d="M9 20v-4.5h6V20"/></svg>';
    }
    if (label.includes('اجاره')) {
      return open + '<circle cx="8" cy="15.5" r="4.3"/><path d="M11.2 12.3 20 3.5"/><path d="M16 7.5l3 3"/></svg>';
    }
    if (label.includes('خرید')) {
      return open + '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 9.5V20h13V9.5"/><path d="M9.5 20v-5h5v5"/></svg>';
    }
    return open + '<circle cx="12" cy="12" r="3.1"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3"/></svg>';
  }

  function createHero() {
    const hero = document.createElement('div');
    hero.className = 'chat-hero';
    hero.setAttribute('aria-hidden', 'true');
    hero.innerHTML =
      '<svg class="hero-svg" viewBox="0 0 360 150" preserveAspectRatio="xMidYMax slice" focusable="false">' +
      '<defs><linearGradient id="heroSky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#132238"/><stop offset="1" stop-color="#0b1422"/></linearGradient></defs>' +
      '<rect width="360" height="150" fill="url(#heroSky)"/>' +
      '<circle class="hero-moon" cx="316" cy="30" r="12" fill="#f7ead0"/>' +
      '<g class="cloud c1" fill="#dbeafe" opacity="0.14"><ellipse cx="70" cy="34" rx="34" ry="9"/><ellipse cx="92" cy="28" rx="22" ry="8"/></g>' +
      '<g class="cloud c2" fill="#dbeafe" opacity="0.10"><ellipse cx="235" cy="52" rx="42" ry="10"/><ellipse cx="258" cy="45" rx="24" ry="8"/></g>' +
      '<g fill="#101d30" stroke="#24405f">' +
      '<rect x="18" y="66" width="42" height="84"/><rect x="68" y="44" width="50" height="106"/><rect x="126" y="78" width="38" height="72"/><rect x="196" y="38" width="56" height="112"/><rect x="260" y="70" width="42" height="80"/><rect x="308" y="54" width="36" height="96"/></g>' +
      '<g fill="#ffd98a">' +
      '<rect class="win" x="28" y="80" width="7" height="9"/><rect class="win" x="44" y="96" width="7" height="9" style="animation-delay:.7s"/><rect class="win" x="80" y="60" width="8" height="10"/><rect class="win" x="98" y="82" width="8" height="10" style="animation-delay:1.2s"/><rect class="win" x="80" y="108" width="8" height="10" style="animation-delay:1.8s"/><rect class="win" x="136" y="94" width="7" height="9" style="animation-delay:.4s"/><rect class="win" x="210" y="56" width="8" height="10"/><rect class="win" x="230" y="80" width="8" height="10" style="animation-delay:.9s"/><rect class="win" x="210" y="112" width="8" height="10" style="animation-delay:1.5s"/><rect class="win" x="272" y="88" width="7" height="9" style="animation-delay:2s"/><rect class="win" x="320" y="72" width="7" height="9" style="animation-delay:.2s"/><rect class="win" x="320" y="104" width="7" height="9" style="animation-delay:1.1s"/></g>' +
      '<g fill="#9fd8ff"><rect class="win" x="98" y="60" width="8" height="10" style="animation-delay:2.3s"/><rect class="win" x="230" y="56" width="8" height="10" style="animation-delay:.5s"/><rect class="win" x="272" y="112" width="7" height="9" style="animation-delay:1.7s"/></g>' +
      '<rect x="0" y="146" width="360" height="4" fill="#1d324e"/></svg>';
    return hero;
  }

  function createTyping() {
    const box = el('div', undefined, 'typing');
    box.setAttribute('aria-label', 'دستیار در حال پاسخ‌گویی');
    box.append(el('i'), el('i'), el('i'));
    box.append(el('span', 'دستیار در حال پاسخ‌گویی...', 'typing-label'));
    return box;
  }

  function createSkeletonCards() {
    const wrap = el('div', undefined, 'skeleton-wrap');
    for (let index = 0; index < 3; index += 1) {
      const card = el('div', undefined, 'skeleton skeleton-card');
      const lines = el('div', undefined, 'sk-lines');
      lines.append(
        el('div', undefined, 'skeleton-line sk-line a'),
        el('div', undefined, 'skeleton-line sk-line b'),
        el('div', undefined, 'skeleton-line sk-line c'),
        el('div', undefined, 'skeleton-line sk-line d')
      );
      card.append(el('div', undefined, 'sk-photo skeleton-img'), lines);
      wrap.append(card);
    }
    return wrap;
  }

  function createSearchLoading() {
    const box = el('div', undefined, 'search-loading');
    box.setAttribute('role', 'status');
    box.setAttribute('aria-label', 'در حال جست‌وجو');
    box.append(el('p', 'دارم آپارتمان‌های مناسب انتخابت رو پیدا می‌کنم…', 'search-loading-text'));
    const placeholder = el('div', undefined, 'search-card-placeholder');
    placeholder.setAttribute('aria-hidden', 'true');
    placeholder.append(el('div', undefined, 'sk-photo skeleton-img'), el('div', undefined, 'skeleton-line sk-line a'), el('div', undefined, 'skeleton-line sk-line b'));
    box.append(placeholder);
    return box;
  }

  function createNextPageLoading() {
    const box = el('div', undefined, 'next-page-loading');
    box.setAttribute('role', 'status');
    box.append(el('p', 'در حال دریافت فایل بعدی…', 'next-loading-title'));
    return box;
  }

  function isSearchPending(message) {
    const index = messages.findIndex((item) => item.id === message.id);
    if (index <= 0) return false;
    for (let i = index - 1; i >= 0; i -= 1) {
      if (messages[i].role === 'user') return String(messages[i].content || '').replace(/^✓\s*/, '') === 'جست‌وجوی فایل‌ها';
    }
    return false;
  }
  const BUDGET_KIND_META = {
    price: {
      ceiling: 300, unit: 'میلیارد تومان', icon: '₮', title: 'بودجه خرید', pill: 'گام ۱ میلیارد',
      minKey: 'priceMin', maxKey: 'priceMax', minLabel: 'از قیمت', maxLabel: 'تا قیمت',
      minAria: 'حداقل قیمت به میلیارد تومان', maxAria: 'حداکثر قیمت به میلیارد تومان',
      rangeAria: 'تنظیم بازه قیمت با دو نشانگر', minThumbAria: 'نشانگر حداقل قیمت', maxThumbAria: 'نشانگر حداکثر قیمت',
      endLow: '۰ میلیارد', endHigh: '۳۰۰ میلیارد', note: 'محدوده مجاز: ۰ تا ۳۰۰ میلیارد تومان، با دقت ۱ میلیارد.'
    },
    area: {
      ceiling: 600, unit: 'مترمربع', icon: '⌂', title: 'متراژ ملک', pill: 'گام ۱ متر',
      minKey: 'areaMin', maxKey: 'areaMax', minLabel: 'از متراژ', maxLabel: 'تا متراژ',
      minAria: 'حداقل متراژ به مترمربع', maxAria: 'حداکثر متراژ به مترمربع',
      rangeAria: 'تنظیم بازه متراژ با دو نشانگر', minThumbAria: 'نشانگر حداقل متراژ', maxThumbAria: 'نشانگر حداکثر متراژ',
      endLow: '۰ متر', endHigh: '۶۰۰ متر', note: 'محدوده مجاز: ۰ تا ۶۰۰ مترمربع، با دقت ۱ متر.'
    }
  };
  let budgetRangeState = null;
  let budgetValues = {priceMin: 10, priceMax: 50, areaMin: 90, areaMax: 160};
let budgetOnlyMax = {price: false}; let budgetAnyArea = false;
  let budgetConfirming = false;
  let budgetDirty = false;
  let budgetSyncToken = 0;
  let budgetSyncPromise = Promise.resolve(true);
  const faNum = (n) => Number(n).toLocaleString('fa-IR');
  // Central display-layer digit Persianization: backend/JS state stays
  // numeric; only rendered text passes through here.
  const faDigits = (v) => String(v ?? '').replace(/[0-9]/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[Number(d)]);
  let follow = true;
  // Retain rendered panels and their scroll positions within this session.
  const panelFresh = new Map();
  const panelPending = new Map();
  const panelScroll = new Map();
  let renderedContact = null;
  function showPanel(key, renderPanel) {
    if (panelPending.has(key)) return panelPending.get(key);
    if (Date.now() - (panelFresh.get(key) || 0) < 60000) return;
    const pending = renderPanel().finally(() => panelPending.delete(key));
    panelPending.set(key, pending);
    return pending;
  }
  let frame = 0;
  let poll = null;

  const nodes = new Map();

  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const header = document.querySelector('.header');
  const dock = document.querySelector('.composer-area');
  area.prepend(header);
  let editingContact = false;
  $('profile-edit').onclick = () => {
    afterStoryContact = null;
    const saved = readStoredContact();
    openContactDialog(true);
    $('contact-name').value = saved.name || '';
    $('contact-mobile').value = saved.mobile || '';
  };
  $('edit-cancel').onclick = () => closeContactDialog();
  const openContactDialog = (editing = false) => {
    if (!contactDialog || contactDialog.open) return;
    const heading = $('contact-dialog-title');
    const lead = document.querySelector('.contact-dialog-lead');
    const submit = contactForm?.querySelector('button[type="submit"]');
    if (heading) heading.textContent = 'برای ادامه، خودتان را معرفی کنید';
    if (lead) lead.textContent = 'برای ثبت پسندیدن یا درخواست بازدید، نام و شمارهٔ موبایل‌تان را وارد کنید.';
    if (submit) submit.textContent = 'ثبت اطلاعات';
    editingContact = editing === true;
    $('edit-cancel').hidden = !editingContact;
    contactError.textContent = '';
    if (editingContact) {
      heading.textContent = 'ویرایش اطلاعات';
      lead.textContent = 'نام و شماره تماس برای هماهنگی بازدید';
      submit.textContent = 'ذخیره تغییرات';
    }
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

  let toastEl = null;
  let toastTimer = 0;
  const hideToast = () => {
    if (toastTimer) { window.clearTimeout(toastTimer); toastTimer = 0; }
    if (toastEl) toastEl.classList.remove('is-visible');
  };
  const showToast = (text) => {
    if (!toastEl) {
      toastEl = el('div', undefined, 'chat-toast');
      toastEl.setAttribute('role', 'status');
      toastEl.setAttribute('aria-live', 'polite');
      document.body.appendChild(toastEl);
    }
    toastEl.textContent = text;
    toastEl.classList.add('is-visible');
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      if (toastEl) toastEl.classList.remove('is-visible');
      toastTimer = 0;
    }, 3200);
  };

  const notice = (text) => {
    announce(text);
    const value = String(text || '').trim();
    if (!value) { hideToast(); return; }
    if (toastEl && toastEl.classList.contains('is-visible') && toastEl.textContent === value) return;
    showToast(value);
  };

  const mainMenuRow = document.querySelector('.main-menu-row');
  const pageLoader = $('page-loader');
  let loaderHidden = false;
  let deepLinkPending = false;
  const syncMainMenuVisibility = () => {
    const hasUserStep = messages.some((m) => m.role === 'user');
    const row = mainMenuRow;
    const btn = $('main-menu');
    if (row) row.style.display = hasUserStep ? '' : 'none';
    if (btn) btn.hidden = !hasUserStep;
    const appEl = document.querySelector('.app');
    if (appEl) appEl.classList.toggle('has-user-step', hasUserStep);
  };
  const hidePageLoader = () => {
    if (loaderHidden || !pageLoader || deepLinkPending) return;
    loaderHidden = true;
    pageLoader.classList.add('is-done');
    window.setTimeout(() => { if (pageLoader.isConnected) pageLoader.remove(); }, 450);
  };
  const finishDeepLink = () => {
    deepLinkPending = false;
    hidePageLoader();
  };
  const resetPageLoader = () => {
    if (loaderHidden || !pageLoader) return;
    pageLoader.classList.remove('is-error');
    const label = pageLoader.querySelector('p');
    if (label) label.textContent = 'در حال آماده‌سازی گفت‌وگو…';
    const retry = pageLoader.querySelector('.page-loader-retry');
    if (retry) retry.remove();
  };
  const showPageLoaderError = (message) => {
    if (loaderHidden || !pageLoader) return;
    pageLoader.classList.add('is-error');
    const label = pageLoader.querySelector('p');
    if (label) label.textContent = message || 'ارتباط برقرار نشد؛ دوباره تلاش کنید.';
    if (!pageLoader.querySelector('.page-loader-retry')) {
      const retry = el('button', 'تلاش دوباره', 'page-loader-retry');
      retry.type = 'button';
      retry.addEventListener('click', () => {
        resetPageLoader();
        void load();
      });
      pageLoader.appendChild(retry);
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

  const createMessageId = () => {
    const bytes = new Uint8Array(12);
    if (window.crypto && typeof window.crypto.getRandomValues === 'function') {
      window.crypto.getRandomValues(bytes);
    } else {
      bytes.forEach((_, index) => { bytes[index] = Math.floor(Math.random() * 256); });
    }
    return Array.from(bytes, (value) => value.toString(16).padStart(2, '0')).join('');
  };

  /* ---------------------------------------------------------
     تم روشن و تیره
     --------------------------------------------------------- */

  const THEME_STORAGE_KEY = 'advisor24-ai-chat-theme-v1';
  const THEME_META_COLORS = { light: '#fcfcfb', dark: '#131314' };
  const themeToggleButton = $('theme-toggle');

  const getSavedTheme = () => {
    try {
      const saved = localStorage.getItem(THEME_STORAGE_KEY);
      return saved === 'dark' || saved === 'light' ? saved : null;
    } catch (error) {
      return null;
    }
  };

  const currentTheme = () => (root.dataset.theme === 'dark' ? 'dark' : 'light');

  function applyTheme(theme, { persist = false } = {}) {
    const next = theme === 'dark' ? 'dark' : 'light';
    root.dataset.theme = next;
    root.style.colorScheme = next;

    const themeMeta = document.querySelector('meta[name="theme-color"]');
    if (themeMeta) {
      themeMeta.setAttribute('content', THEME_META_COLORS[next]);
    }

    if (themeToggleButton) {
      const dark = next === 'dark';
      themeToggleButton.title = 'تم تاریک';
      themeToggleButton.setAttribute('aria-label', 'تم تاریک');
      themeToggleButton.setAttribute('aria-checked', String(dark));
      themeToggleButton.setAttribute('aria-pressed', String(dark));
    }

    if (persist) {
      try {
        localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch (error) { /* ignore */ }
    }

    return next;
  }

  applyTheme(getSavedTheme() || 'dark');

  themeToggleButton?.addEventListener('click', () => {
    root.classList.add('theme-anim');
    window.setTimeout(() => root.classList.remove('theme-anim'), 280);
    applyTheme(currentTheme() === 'dark' ? 'light' : 'dark', { persist: true });
  });

  window.addEventListener('storage', (event) => {
    if (event.key === THEME_STORAGE_KEY
      && (event.newValue === 'dark' || event.newValue === 'light')) {
      applyTheme(event.newValue);
    }
  });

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

  // فاصلهٔ مجاز از انتها برای «دنبال‌کردن» خودکار؛ وقتی مشتری عمداً بالاتر
  // می‌رود تا پیام‌های قبلی را بخواند، follow=false می‌شود و هیچ اسکرول
  // خودکاری او را به پایین پرت نخواهد کرد.
  const FOLLOW_BOTTOM_THRESHOLD = 24;
  const atChatBottom = () =>
    Boolean(area) &&
    area.scrollHeight - area.scrollTop - area.clientHeight < FOLLOW_BOTTOM_THRESHOLD;

  // U04: پیل «پیام جدید» فقط وقتی محتوای دیده‌نشده پایین‌تر هست.
  // در صفحهٔ شروع (بدون پیام کاربر) هرگز نمایش داده نمی‌شود.
  function toBottomVisible() {
    if (!area || !toBottomButton) return false;
    if (area.classList.contains('at-start')) return false;
    if (!messages.some((m) => m.role === 'user')) return false;
    return !follow && !atChatBottom();
  }

  function syncToBottomButton() {
    if (!toBottomButton) return;
    toBottomButton.hidden = !toBottomVisible();
  }

  let bottomSettleTimers = [];
  function cancelBottomSettle() {
    bottomSettleTimers.forEach((timer) => window.clearTimeout(timer));
    bottomSettleTimers = [];
  }

  // هنگام نمایش «فایل بعدی» نما باید روی عکس همان کارت بماند؛ تایمرهای تثبیت
  // اسکرول به انتها نباید آن را دوباره به پایین چت بکشانند.
  let cardScrollGuardUntil = 0;
  let cardAlignTimers = [];

  function cancelCardAlign() {
    cardAlignTimers.forEach((timer) => window.clearTimeout(timer));
    cardAlignTimers = [];
  }

  function bottomScrollSuppressed() {
    return suppressNextBottom || Date.now() < cardScrollGuardUntil;
  }

  function clearCardScrollSuppression() {
    suppressNextBottom = false;
    cardScrollGuardUntil = 0;
    cancelCardAlign();
  }

  // بالاترین کارت ملک در تازه‌ترین پیام دستیار، جایی که عکس اصلی فایل قرار دارد.
  function latestPropertyCard() {
    if (!list) return null;
    const assistantNodes = Array.from(list.querySelectorAll('.message.assistant'));
    const latest = assistantNodes[assistantNodes.length - 1];
    return latest ? latest.querySelector('.property-card') : null;
  }

  function alignCardIntoView(target, behavior = 'auto') {
    if (!area || !target || !target.isConnected) return false;
    const areaRect = area.getBoundingClientRect();
    const rect = target.getBoundingClientRect();
    const maxScroll = Math.max(0, area.scrollHeight - area.clientHeight);
    const top = Math.min(
      Math.max(0, area.scrollTop + rect.top - areaRect.top - 12),
      maxScroll
    );
    if (behavior === 'smooth' && !reduced.matches && typeof area.scrollTo === 'function') {
      area.scrollTo({top, behavior: 'smooth'});
    } else {
      area.scrollTop = top;
    }
    if (toBottomButton) toBottomButton.hidden = true;
    return true;
  }

  // کد کارت را به‌جای گرهٔ DOM نگه می‌داریم چون renderGroupAnchors بلافاصله
  // کانتینر کارت‌ها را بازسازی می‌کند و گرهٔ قبلی از سند جدا می‌شود.
  function alignAppendedCard(code) {
    const clean = String(code || '').trim();
    if (!area || !clean) return;
    suppressNextBottom = true;
    cardScrollGuardUntil = Date.now() + 1500;
    cancelBottomSettle();
    cancelCardAlign();
    const findTarget = () => list
      ? Array.from(list.querySelectorAll('.property-card[data-card-code]'))
          .find((node) => node.dataset.cardCode === clean)
      : null;
    window.requestAnimationFrame(() => {
      if (!follow) return;
      const target = findTarget();
      if (target) alignCardIntoView(target, 'smooth');
      [90, 260, 520].forEach((delay) => {
        cardAlignTimers.push(window.setTimeout(() => {
          if (!follow || Date.now() >= cardScrollGuardUntil) return;
          const live = findTarget();
          if (live) alignCardIntoView(live, 'auto');
        }, delay));
      });
    });
  }

  // تنها وقتی مشتری انتهای گفت‌وگو را دنبال می‌کند به تازه‌ترین محتوا می‌رویم؛
  // اگر تازه‌ترین پیام کارت ملکی دارد، بالای کارت (عکس فایل) نمایش داده می‌شود
  // تا اسکرول به انتها عکس را پنهان نکند. با follow===false اسکرولی رخ نمی‌دهد.
  function scrollToLatestBottom(behavior = 'auto') {
    if (!area || !follow || bottomScrollSuppressed()) return;
    const card = latestPropertyCard();
    if (card && alignCardIntoView(card, behavior)) return;
    const maxScroll = Math.max(0, area.scrollHeight - area.clientHeight);
    if (behavior === 'smooth' && typeof area.scrollTo === 'function') {
      area.scrollTo({top: maxScroll, behavior: 'smooth'});
    } else {
      area.scrollTop = maxScroll;
    }
    if (toBottomButton) toBottomButton.hidden = true;
  }

  // Layout settles in several frames (markdown, images, fitListingFacts,
  // region/budget redraws). Re-apply the bottom scroll until it settles —
  // فقط در حالی که follow=true و تراز کارت فعال نیست؛ با اسکرول دستی به بالا فوراً لغو می‌شود.
  function scheduleSettledBottom() {
    cancelBottomSettle();
    if (!follow || !area || bottomScrollSuppressed()) return;
    window.requestAnimationFrame(() => {
      if (!follow || bottomScrollSuppressed()) return;
      scrollToLatestBottom();
      [90, 260, 520].forEach((delay) => {
        bottomSettleTimers.push(window.setTimeout(() => {
          if (follow && !bottomScrollSuppressed()) scrollToLatestBottom();
        }, delay));
      });
    });
  }

  function bottom() {
    if (!area) return;
    follow = true;
    scrollFreezeTop = null;
    if (messages.some(m => m.role === 'user') || !area.querySelector('.portrait')) {
      scrollToLatestBottom();
    } else {
      area.scrollTop = 0;
    }
    if (toBottomButton) toBottomButton.hidden = true;
  }

  function alignLatestQuestion() {
    if (!area) return;
    if (!follow) {
      cancelBottomSettle();
      syncToBottomButton();
      return;
    }
    scrollToLatestBottom();
    scheduleSettledBottom();
    syncToBottomButton();
  }

  /* ---------------------------------------------------------
     کنترل دکمه‌ها
     --------------------------------------------------------- */

  function updateControls() {
    const start = central && !messages.some(m => m.role === 'user') && !!area.querySelector('.portrait');
    const wasStart = area.classList.contains('at-start');
    area.classList.toggle('at-start', start);
    if (dock) {
      const parent = area.parentElement;
      if (dock.parentElement !== parent) parent.insertBefore(dock, document.querySelector('.tabbar'));
    }
    if (start && !wasStart) area.scrollTop = 0;

    if (stopButton) stopButton.hidden = !busy;

    if (newChatButton) {
      newChatButton.disabled = !ready || busy;
    }
    const floatBtn = document.getElementById('new-chat');
    if (floatBtn) floatBtn.disabled = !ready || busy;

    document
      .querySelectorAll('[data-prompt]')
      .forEach((button) => {
        button.disabled = !ready || busy;
      });

    document.querySelectorAll('.flow-choice').forEach((button) => {
      button.disabled = !ready || contactRequired || busy;
    });
    if (busy) applyPendingChoiceState(document);

    document.querySelectorAll('.region-selector button, .region-selector input, .budget-range-selector button, .budget-range-selector input').forEach((control) => {
      control.disabled = !ready || contactRequired || busy || regionConfirming || budgetConfirming;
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
    if (message._campaign) {
      actions?.remove();
      return;
    }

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
      retryButton.hidden = scriptedFlowEnabled;
      retryButton.disabled = busy || scriptedFlowEnabled;
    }

    const status = actions.querySelector(
      '.message-status'
    );

    if (!status) {
      return;
    }

    if (message.status === 'complete') {
      // U10: برچسب فنی «پاسخ کامل» از UI عمومی حذف شد؛ فقط وضعیت‌های
      // غیرعادی (خطا/ناتمام) متن دارند.
      status.textContent = '';
      status.hidden = true;
    } else if (message.status === 'error') {
      status.hidden = false;
      status.textContent = 'خطا در پاسخ';
    } else {
      status.hidden = false;
      status.textContent = 'پاسخ ناتمام';
    }
  }

  /* ---------------------------------------------------------
     کارت‌های ملک
     --------------------------------------------------------- */

  // All remote photos go through our own server: the provider CDN is not
  // reachable for every visitor (it needs a VPN), our server is.
  const MEDIA_PROXY_PATH = '/ai-chat/media?src=';
  // Card covers ask the proxy for a small copy; the gallery asks for the
  // full photo. Small bytes paint the list much sooner.
  const CARD_IMAGE_WIDTH = 800;
  const THUMB_IMAGE_WIDTH = 320;
  const GALLERY_IMAGE_WIDTH = 1200;

  function mediaUrl(url, width) {
    const value = String(url == null ? '' : url).trim();
    if (!value) return '';
    const size = width ? `&w=${width}` : '';
    if (value.startsWith(MEDIA_PROXY_PATH)) return value;
    if (value.startsWith('data:') || value.startsWith('blob:') || value.startsWith('/static/')) return value;
    if (!/^https?:\/\//i.test(value)) return value;
    return MEDIA_PROXY_PATH + encodeURIComponent(value) + size;
  }

  // A failed photo retry must bypass both the browser cache and the server
  // cache: same URL would hand back the same cached failure forever.
  function retryMediaUrl(url) {
    const value = String(url || '');
    if (!value.startsWith(MEDIA_PROXY_PATH)) return value;
    const sep = value.includes('?') ? '&' : '?';
    return value + sep + 'retry=' + Date.now();
  }

  // A failed photo gets a few silent retries (with a short backoff) before
  // the UI admits defeat and offers the manual retry button.
  const IMAGE_AUTO_RETRY_DELAYS = [450, 1100, 2000];

  const RETRY_ICON = '<svg class="retry-icon" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"></polyline><polyline points="1 20 1 14 7 14"></polyline><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"></path></svg>';

  function makeRetryButton(labelText) {
    const btn = el('button', undefined, 'pd-retry-btn');
    btn.type = 'button';
    btn.innerHTML = RETRY_ICON + '<span class="pd-retry-btn-label"></span>';
    btn.querySelector('.pd-retry-btn-label').textContent = labelText || 'تلاش دوباره';
    return btn;
  }

  function getCardImages(card, width) {
    if (Array.isArray(card.images)) {
      return card.images.filter(Boolean).slice(0, 8).map((url) => mediaUrl(url, width));
    }

    if (card.image_url) {
      return [mediaUrl(card.image_url, width)];
    }

    return [];
  }

  function getCardThumbnails(card, width) {
    // Cards render the provider thumbnail (Phase 11); the gallery/dialog
    // keeps using the main images from getCardImages().
    if (Array.isArray(card.thumbnails)) {
      return card.thumbnails.filter(Boolean).slice(0, 8).map((url) => mediaUrl(url, width));
    }
    return [];
  }

  function getCardText(card) {
    if (card.display_text) {
      return card.display_text;
    }

    const parts = [
      String(card.title || '').replace(/(^|\s)مسکونی(\s|$)/g, ' ').replace(/\s+/g, ' ').trim(),
      card.area,
      card.price
        ? `${Number(card.price).toLocaleString('fa-IR')} تومان`
        : ''
    ];

    return parts.filter(Boolean).join(' · ');
  }

  function cardPriceText(card) {
    if (!card) return '';
    if (card.price_text) {
      const label = String(card.price_text);
      const compact = label.match(/^([\d.]+)\s+(میلیارد|میلیون) تومان$/);
      if (compact && Number.isSafeInteger(card.price) &&
          Math.round(Number(compact[1]) * (compact[2] === 'میلیارد' ? 1e9 : 1e6)) !== card.price) {
        return faNum(card.price) + ' تومان';
      }
      return faDigits(label);
    }
    const price = Number(card.price);
    return Number.isFinite(price) && price > 0 ? `${price.toLocaleString('fa-IR')} تومان` : '';
  }

  function cardLocation(card) {
    if (!card) return '';
    return String(card.area_name || card.area || '').trim();
  }

  function detailByName(card, name) {
    if (!card || !Array.isArray(card.details)) return null;
    const found = card.details.find((item) => item && item.name === name && item.value !== '' && item.value !== null && item.value !== undefined);
    if (!found) return null;
    const value = typeof found.value === 'number' ? faNum(found.value) : faDigits(found.value);
    return `${found.label || name} ${value}${found.unit ? ` ${found.unit}` : ''}`;
  }

  function cardSpecs(card) {
    if (!card) return [];
    const specs = [];
    const spaceText = faDigits(String(card.space_text || '').trim());
    if (spaceText) specs.push(spaceText);
    else if (card.space !== undefined && card.space !== null && card.space !== '') specs.push(`${faNum(card.space)} متر`);

    // Category-dynamic specs: never impose apartment fields on land/shop.
    const category = String(card.category_id || '');
    const isLand = category === 'land_residential'
      || (!category && (detailByName(card, 'build_percent') || detailByName(card, 'x_unit')));
    const isShop = category === 'shop'
      || (!category && (detailByName(card, 'front_length') || detailByName(card, 'shop_height')));
    if (isLand) {
      ['x_unit', 'direction', 'build_percent', 'passage_area', 'sanad'].forEach((name) => {
        const text = detailByName(card, name);
        if (text) specs.push(text);
      });
      if (card.doc_type) specs.push(String(card.doc_type));
      return specs;
    }
    if (isShop) {
      ['front_length', 'shop_height', 'floor_area', 'passage_area'].forEach((name) => {
        const text = detailByName(card, name);
        if (text) specs.push(text);
      });
      return specs;
    }

    if (card.rooms !== undefined && card.rooms !== null && card.rooms !== '') specs.push(`${faNum(card.rooms)} اتاق`);
    const floorText = faDigits(String(card.floor_text || '').trim());
    if (floorText) specs.push(floorText);
    else if (card.floor !== undefined && card.floor !== null && card.floor !== '') specs.push(`طبقه ${faNum(card.floor)}`);
    if (card.units_per_floor) specs.push(`${faNum(card.units_per_floor)} واحد در طبقه`);
    if (card.year !== undefined && card.year !== null && card.year !== '') specs.push(`سال ساخت ${faNum(card.year)}`);
    if (card.build_type) specs.push(String(card.build_type));
    if (card.doc_type) specs.push(String(card.doc_type));
    return specs;
  }

  function cardDetailChips(card) {
    // Dialog: full dynamic provider attributes when the engine supplied them.
    if (card && Array.isArray(card.details) && card.details.length) {
      const chips = [];
      card.details.forEach((item) => {
        if (!item || item.value === '' || item.value === null || item.value === undefined) return;
        const value = typeof item.value === 'number' ? faNum(item.value) : faDigits(item.value);
        chips.push(`${item.label || item.name}: ${value}${item.unit ? ` ${item.unit}` : ''}`);
      });
      if (chips.length) return chips.slice(0, 12);
    }
    return cardSpecs(card);
  }

  function isCardSelected(card) {
    return Boolean(card && card.code && visitSelections.some((selection) => String(selection.code) === String(card.code)));
  }

  function updateGalleryVisitButton() {
    const btn = $('gallery-visit');
    if (!btn || !lightboxCard) return;
    const requested = isCardSelected(lightboxCard);
    btn.replaceChildren(icon('visit'), requested ? 'درخواست بازدید ✓' : 'بازدید می‌خوام');
    btn.classList.toggle('is-selected', requested);
    btn.setAttribute('aria-pressed', String(requested));
  }

  function updateGalleryLikeButton() {
    const btn = $('gallery-like');
    if (!btn || !lightboxCard || btn.hasAttribute('aria-busy')) return;
    const liked = Boolean(lightboxCard.liked);
    btn.replaceChildren(icon('heart'), liked ? 'پسندیده شد' : 'پسندیدم');
    btn.disabled = false;
    btn.classList.toggle('is-selected', liked);
    btn.setAttribute('aria-pressed', String(liked));
  }

  function lightboxReducedMotion() {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  }

  // Track-based gallery engine.
  // Root cause of the old snap-back/jump: `.photo-stage img` carried an
  // always-on `transition: transform .25s`, so positioning the incoming
  // layer (with `.is-sliding` removed) still animated it away from center
  // for 250ms before the real slide started — two opposite animations,
  // plus a blank flash while the incoming CDN image decoded. The track
  // model has exactly one transform; transition exists only while a
  // programmatic slide is animating, and all slides are mounted up front.
  const GALLERY_ANIMATION_MS = 300;

  function galleryTracks() {
    return [lightboxTrack];
  }

  function paintGalleryTracks(dx = 0, animate = false) {
    const transform = `translate3d(calc(${-lightboxIndex * 100}% + ${dx}px), 0, 0)`;
    galleryTracks().forEach((track) => {
      track.style.transition = animate && !lightboxReducedMotion()
        ? `transform ${GALLERY_ANIMATION_MS}ms cubic-bezier(.22,.61,.36,1)` : '';
      track.style.transform = transform;
    });
  }

  function cancelLightboxSlide() {
    paintGalleryTracks(0, false);
  }

  function clampLightboxIndex(index) {
    const total = lightboxImages.length;
    if (!total) return 0;
    return Math.max(0, Math.min(Number(index) || 0, total - 1));
  }

  function setLightboxIndex(index, animate = true) {
    lightboxIndex = clampLightboxIndex(index);
    paintGalleryTracks(0, animate);
    updateLightboxChrome();
    preloadLightboxNeighbors();
  }

  function buildGallerySlides(track) {
    if (!track) return;
    track.replaceChildren();
    const alt = lightboxCard && lightboxCard.title ? String(lightboxCard.title) : 'تصویر ملک';
    lightboxImages.forEach((url, idx) => {
      const slide = el('div', undefined, 'pd-slide is-loading');
      slide.dataset.photo = idx;
      const img = el('img', undefined, 'pd-slide-img');
      if (Math.abs(idx - lightboxIndex) <= 1) img.src = String(url);
      img.alt = idx === lightboxIndex ? alt : '';
      img.loading = 'eager';
      img.decoding = 'async';
      img.draggable = false;
      img.dataset.photo = idx;
      const shimmer = el('div', undefined, 'pd-slide-shimmer');
      shimmer.setAttribute('aria-hidden', 'true');
      const errorBox = el('div', undefined, 'pd-slide-error');
      errorBox.hidden = true;
      const retryBtn = makeRetryButton('تلاش دوباره');
      let autoRetries = 0;
      let manualRetries = 0;
      let retryTimer = 0;
      const clearRetryTimer = () => {
        if (retryTimer) {
          window.clearTimeout(retryTimer);
          retryTimer = 0;
        }
      };
      const showSlideError = () => {
        clearRetryTimer();
        slide.classList.remove('is-loading');
        slide.classList.add('is-error');
        errorBox.hidden = false;
      };
      const retrySlide = () => {
        clearRetryTimer();
        slide.classList.remove('is-error');
        slide.classList.add('is-loading');
        errorBox.hidden = true;
        if (autoRetries < IMAGE_AUTO_RETRY_DELAYS.length) {
          const delay = IMAGE_AUTO_RETRY_DELAYS[autoRetries];
          autoRetries += 1;
          retryTimer = window.setTimeout(() => {
            retryTimer = 0;
            if (!slide.isConnected) return;
            img.src = retryMediaUrl(url);
          }, delay);
          return;
        }
        showSlideError();
      };
      retryBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        if (manualRetries >= 2) return;
        manualRetries += 1;
        autoRetries = 0;
        clearRetryTimer();
        slide.classList.remove('is-error');
        slide.classList.add('is-loading');
        errorBox.hidden = true;
        img.removeAttribute('src');
        // Fresh attempt: cache-busting retry param, server refetches.
        requestAnimationFrame(() => { img.src = retryMediaUrl(url); });
      });
      errorBox.append(el('span', 'این تصویر بارگذاری نشد.'), retryBtn);
      img.addEventListener('load', () => {
        clearRetryTimer();
        slide.classList.remove('is-loading', 'is-error');
        slide.classList.add('is-loaded');
        errorBox.hidden = true;
      });
      img.addEventListener('error', () => {
        if (!img.getAttribute('src')) return;
        retrySlide();
      });
      if (img.complete && img.naturalWidth) {
        slide.classList.remove('is-loading');
        slide.classList.add('is-loaded');
      }
      slide.append(img, shimmer, errorBox);
      track.append(slide);
    });
  }

    const grip = $('sheet-grip');
  const infoScroll = $('gallery-info-scroll');
  const SHEET_STATES = ['closed', 'half', 'full'];
  let sheetState = 'half';
  let sheetDrag = null;

  function sheetHeight(state) {
    const box = imageLightbox;
    if (!box || !state) return 0;
    if (state === 'full') return Math.round(box.clientHeight * 0.92);
    if (state === 'closed') return 58;
    return Math.round(Math.min(box.clientHeight * 0.44, 400));
  }

  function paintSheet(heightPx, animate = false) {
    const info = imageLightbox.querySelector('.pd-info');
    if (!info) return;
    info.style.transition = animate && !lightboxReducedMotion() ? 'height .32s cubic-bezier(.22,1,.36,1)' : 'none';
    info.style.height = heightPx ? `${Math.round(heightPx)}px` : '';
  }

  function setSheetState(state, animate = true) {
    const next = SHEET_STATES.includes(state) ? state : 'half';
    sheetState = next;
    imageLightbox.classList.toggle('show-full', next === 'full');
    imageLightbox.classList.toggle('sheet-closed', next === 'closed');
    imageLightbox.classList.toggle('sheet-half', next === 'half');
    imageLightbox.dataset.sheetState = next;
    grip?.setAttribute?.('aria-expanded', String(next !== 'closed'));
    grip?.setAttribute?.('aria-label', next === 'full' ? 'جمع کردن مشخصات' : next === 'closed' ? 'باز کردن مشخصات' : 'بستن مشخصات');
    if (grip) grip.textContent = next === 'closed' ? 'مشاهده مشخصات' : '';
  }

  function nearestSheetState(heightPx) {
    return SHEET_STATES.map((state) => [state, Math.abs(sheetHeight(state) - heightPx)])
      .sort((a, b) => a[1] - b[1])[0][0];
  }

  let galleryScroll = 0;
  function showFull(enabled) {
    if (enabled) galleryScroll = imageLightbox.scrollTop;
    setSheetState(enabled ? 'full' : 'half');
    imageLightbox.scrollTop = enabled ? 0 : galleryScroll;
    if (enabled) $('property-lightbox-close').focus({preventScroll:true});
  }

  function openFullscreenViewer() {
    if (!lightboxImages.length && !lightboxCard) return;
    const order = ['closed', 'half', 'full'];
    const index = order.indexOf(sheetState);
    setSheetState(order[Math.min(order.length - 1, index + 1)]);
  }

  if (grip) grip.onclick = () => { if (!(sheetDrag && sheetDrag.moved)) openFullscreenViewer(); };
  if (grip) grip.onpointerdown = (e) => { sheetDrag = {id: e.pointerId, startY: e.clientY, startH: sheetHeight(sheetState), moved: false}; grip.setPointerCapture?.(e.pointerId); };
  if (grip) grip.onpointermove = (e) => { if (!sheetDrag || e.pointerId !== sheetDrag.id) return; const dy = sheetDrag.startY - e.clientY; if (Math.abs(dy) > 4) sheetDrag.moved = true; if (sheetDrag.moved) paintSheet(sheetDrag.startH + dy, false); };
  const endSheetDrag = (e) => { if (!sheetDrag || e.pointerId !== sheetDrag.id) return; const dy = sheetDrag.startY - e.clientY; const moved = sheetDrag.moved; sheetDrag = null; if (!moved || Math.abs(dy) < 6) setSheetState(sheetState, false); else setSheetState(nearestSheetState(sheetHeight(sheetState) + dy)); };
  if (grip) grip.onpointerup = endSheetDrag;
  if (grip) grip.onpointercancel = endSheetDrag;
  if (grip) grip.onkeydown = (e) => { if (e.key === 'ArrowDown') { e.preventDefault(); setSheetState(sheetState === 'full' ? 'half' : 'closed'); } if (e.key === 'ArrowUp') { e.preventDefault(); setSheetState(sheetState === 'closed' ? 'half' : 'full'); } if (e.key === 'Home') { e.preventDefault(); setSheetState('closed'); } if (e.key === 'End') { e.preventDefault(); setSheetState('full'); } };


  const dragStart = (e) => { if (infoScroll) infoScroll.dataset.dragY = e.clientY; };
  const dragMove = (e) => { if (!infoScroll) return; const y = Number(infoScroll.dataset.dragY); if (!y || infoScroll.scrollTop > 0) return; if (e.clientY - y > 50) { setSheetState(sheetState === 'full' ? 'half' : 'closed'); infoScroll.dataset.dragY = ''; } };
  const dragEnd = () => { if (infoScroll) infoScroll.dataset.dragY = ''; };
  infoScroll?.addEventListener?.('pointerdown', dragStart);
  infoScroll?.addEventListener?.('pointermove', dragMove);
  infoScroll?.addEventListener?.('pointerup', dragEnd);
  infoScroll?.addEventListener?.('pointercancel', dragEnd);

  // Reuse the active gallery track so cinema never fetches a second set of photos.
  const tour = $('tour');
  const cinema = $('cinema');
  const clock = $('film-time');
  const play = $('film-play');
  let frameRequest = 0;
  let previousTime = 0;
  function pauseTour() {
    cancelAnimationFrame(frameRequest);
    frameRequest = 0;
    play.textContent = '▷';
    play.setAttribute('aria-label', 'ادامه');
  }

  function drawFrame(time) {
    clock.value = time;
    const index = clampLightboxIndex(Math.floor(time / 4));
    if (index !== lightboxIndex) setLightboxIndex(index, false);
    const progress = time / 4 - index;
    const slides = lightboxTrack.children;
    for (let i = 0; i < slides.length; i++) {
      const active = i === index;
      slides[i].style.opacity = active ? 1 : 0;
      slides[i].style.zIndex = active ? 1 : 0;
      if (active) slides[i].querySelector('img').style.transform =
        reduced.matches ? '' : 'scale(' + (1 + .04 * progress) + ')';
      $('film-tracks').children[i].style.setProperty('--progress', Math.min(1, Math.max(0, time / 4 - i)));
    }
    const caption = $('film-caption');
    const data = [cardLocation(lightboxCard), faDigits(lightboxCard.title),
      ...cardSpecs(lightboxCard), cardPriceText(lightboxCard)].filter(Boolean);
    const slot = Math.floor(time / 2) % Math.max(1, data.length);
    if (caption.dataset.slot !== String(slot)) {
      caption.dataset.slot = slot;
      caption.replaceChildren(el('strong', data[slot]), el('span', data[(slot + 1) % data.length] || ''));
    }
  }

  function tick(now) {
    const time = Math.min(Number(clock.max), Number(clock.value) + (now - previousTime) / 1000);
    previousTime = now;
    drawFrame(time);
    if (time >= Number(clock.max)) pauseTour();
    else frameRequest = requestAnimationFrame(tick);
  }

  function togglePlay() {
    if (frameRequest) return pauseTour();
    if (reduced.matches) return drawFrame(Math.min(+clock.max, +clock.value + 4));
    if (+clock.value >= +clock.max) drawFrame(0);
    play.textContent = 'Ⅱ';
    play.setAttribute('aria-label', 'مکث');
    previousTime = performance.now();
    frameRequest = requestAnimationFrame(tick);
  }

  function setTour(active) {
    pauseTour();
    cinema.hidden = !active;
    imageLightbox.classList.toggle('playing', active);
    tour.textContent = active ? 'بازگشت به گالری' : 'نمایش سینمایی';
    if (!active) {
      for (const slide of lightboxTrack.children) {
        slide.style.opacity = slide.style.zIndex = slide.querySelector('img').style.transform = '';
      }
      return;
    }
    $('film-tracks').replaceChildren(...lightboxImages.map(() => el('i')));
    delete $('film-caption').dataset.slot;
    clock.max = lightboxImages.length * 4;
    drawFrame(lightboxIndex * 4);
    play.hidden = reduced.matches;
    if (!reduced.matches) togglePlay();
  }
  play.onclick = togglePlay;
  tour.onclick = () => setTour(cinema.hidden);
  clock.oninput = () => { pauseTour(); drawFrame(+clock.value); };
  cinema.onclick = e => { if (!e.target.closest('#transport')) togglePlay(); };
  function seekFilm(delta) {
    pauseTour();
    drawFrame(Math.max(0, Math.min(+clock.max, +clock.value + delta)));
  }
  cinema.onwheel = e => seekFilm(e.deltaY / 150);
  let touchX;
  cinema.ontouchstart = e => { touchX = e.touches[0].clientX; };
  cinema.ontouchmove = e => {
    if (e.target.closest('#transport')) return;
    seekFilm((touchX - e.touches[0].clientX) / 45);
    touchX = e.touches[0].clientX;
  };
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { pauseTour(); film.pause(); }
  });
  if (history.state?.chatGallery) history.replaceState(null, '');
  window.addEventListener('popstate', () => {
    if (imageLightbox.open) imageLightbox.close();
    else if (history.state?.chatGallery) history.replaceState(null, '');
  });
  imageLightbox.addEventListener('cancel', e => {
    if (!cinema.hidden) { e.preventDefault(); setTour(false); }
    else if (imageLightbox.classList.contains('show-full')) { e.preventDefault(); showFull(false); }
  });

  function onGalleryDotClick(event) {
    const dot = event.target.closest('[data-photo]');
    if (!dot) return;
    const target = Number(dot.dataset.photo);
    if (target !== lightboxIndex) slideLightboxTo(target, Math.sign(target - lightboxIndex) || 1);
  }

  function bindGalleryDrag(stage) {
    if (!stage) return;
    let drag = null;
    const paint = () => {
      if (!drag) return;
      const total = lightboxImages.length;
      const dir = drag.dx < 0 ? 1 : -1;
      const atBound = (dir > 0 && lightboxIndex >= total - 1) || (dir < 0 && lightboxIndex <= 0);
      paintGalleryTracks(atBound ? drag.dx * 0.3 : drag.dx, false);
    };
    const end = (event, commit) => {
      if (!drag || event.pointerId !== drag.id) return;
      const finished = drag;
      drag = null;
      if (Math.abs(finished.dx) > 8) {
        lightboxJustDragged = true;
        window.setTimeout(() => { lightboxJustDragged = false; }, 80);
      }
      const total = lightboxImages.length;
      const threshold = Math.max(45, finished.width * 0.18);
      const dir = finished.dx < 0 ? 1 : -1;
      if (commit && total > 1 && Math.abs(finished.dx) > threshold) {
        setLightboxIndex(lightboxIndex + dir, true);
      } else {
        paintGalleryTracks(0, true);
      }
    };
    stage.addEventListener('pointerdown', (event) => {
      if (event.target.closest('button') || lightboxImages.length < 2 || event.button > 0) return;
      drag = {id: event.pointerId, startX: event.clientX, startY: event.clientY, dx: 0, width: stage.clientWidth || 1};
      if (event.pointerType === 'mouse') stage.setPointerCapture?.(event.pointerId);
    });
    stage.addEventListener('pointermove', (event) => {
      if (!drag || event.pointerId !== drag.id) return;
      const dx = event.clientX - drag.startX;
      if (!drag.horizontal) {
        const dy = event.clientY - drag.startY;
        if (Math.max(Math.abs(dx), Math.abs(dy)) < 7) return;
        if (Math.abs(dy) >= Math.abs(dx)) { drag = null; return; }
        drag.horizontal = true;
        stage.setPointerCapture?.(event.pointerId);
      }
      drag.dx = dx;
      paint();
    });
    stage.addEventListener('pointerup', (event) => end(event, true));
    stage.addEventListener('pointercancel', (event) => end(event, false));
  }

  function preloadLightboxNeighbors() {
    const total = lightboxImages.length;
    if (total < 2) return;
    [lightboxIndex - 1, lightboxIndex, lightboxIndex + 1].forEach((idx) => {
      if (idx < 0 || idx >= total) return;
      const img = lightboxTrack.children[idx]?.querySelector('img');
      if (img && !img.hasAttribute('src')) img.src = lightboxImages[idx];
    });
    // Warm the next two slides' bytes into the HTTP cache while the user
    // looks at the current one: on VPN/high-latency links the swipe then
    // paints instantly instead of waiting for a fresh round-trip.
    if ('serviceWorker' in navigator) { /* HTTP cache-Control already immutable */ }
    [lightboxIndex + 2, lightboxIndex - 2].forEach((idx) => {
      if (idx < 0 || idx >= total) return;
      const pre = new Image();
      pre.decoding = 'async';
      pre.src = lightboxImages[idx];
    });
  }

  const GALLERY_DOT_LIMIT = 12;

  function dotWindow(total, index) {
    if (total <= GALLERY_DOT_LIMIT) return Array.from({length: total}, (_, i) => i);
    const size = 9;
    const start = Math.max(0, Math.min(index - Math.floor(size / 2), total - size));
    return Array.from({length: size}, (_, i) => start + i);
  }

  function buildLightboxDots(container) {
    if (!container) return;
    container.replaceChildren();
    const total = lightboxImages.length;
    if (total < 2) return;
    dotWindow(total, lightboxIndex).forEach((idx) => {
      const dot = el('button', undefined, 'pd-dot');
      dot.type = 'button';
      dot.dataset.photo = idx;
      dot.setAttribute('aria-label', `عکس ${faNum(idx + 1)}`);
      dot.setAttribute('role', 'tab');
      container.append(dot);
    });
    updateLightboxDots(container);
  }

  function updateLightboxDots(container) {
    if (!container) return;
    const total = lightboxImages.length;
    const needsRebuild = total > GALLERY_DOT_LIMIT
      && ![...container.children].some((dot) => Number(dot.dataset.photo) === lightboxIndex);
    if (needsRebuild) {
      buildLightboxDots(container);
      return;
    }
    container.querySelectorAll('[data-photo]').forEach((dot) => {
      const idx = Number(dot.dataset.photo);
      const active = idx === lightboxIndex;
      dot.classList.toggle('is-active', active);
      dot.setAttribute('aria-selected', String(active));
    });
  }

  function updateLightboxChrome() {
    const total = lightboxImages.length;
    $('frame-index').textContent = total ? faNum(lightboxIndex + 1) + ' / ' + faNum(total) : 'بدون تصویر';
    tour.hidden = total < 2;
    grip.disabled = total === 0;
    imageLightbox.classList.toggle('single', total < 2);
    if (lightboxStage) lightboxStage.classList.toggle('is-empty', !total);
    const prev = $('property-lightbox-prev');
    const next = $('property-lightbox-next');
    if (prev) prev.disabled = total < 2 || lightboxIndex <= 0;
    if (next) next.disabled = total < 2 || lightboxIndex >= total - 1;
    updateLightboxDots($('property-lightbox-dots'));
    updateLightboxThumbs();
    updateGalleryCounter();
  }

  // G05: شمارندهٔ «۱/۵» کنار نقطه‌ها، برای صفحه‌خوان هم اعلام می‌شود.
  function updateGalleryCounter() {
    const total = lightboxImages.length;
    const dots = $('property-lightbox-dots');
    if (!dots || !dots.parentElement) return;
    let counter = $('gallery-counter');
    if (!counter) {
      counter = el('span', undefined, 'gallery-counter');
      counter.id = 'gallery-counter';
      counter.setAttribute('aria-live', 'polite');
      dots.parentElement.insertBefore(counter, dots.nextSibling);
    }
    counter.hidden = total < 2;
    counter.textContent = total
      ? faDigits(String(lightboxIndex + 1)) + '/' + faDigits(String(total))
      : '';
  }

  function buildLightboxThumbs() {
    const thumbs = $('property-lightbox-thumbs');
    if (!thumbs) return;
    thumbs.replaceChildren();
    const cardThumbs = getCardThumbnails(lightboxCard, THUMB_IMAGE_WIDTH);
    lightboxImages.forEach((url, index) => {
      const btn = el('button', undefined, 'thumb-btn');
      btn.type = 'button';
      btn.dataset.photo = index;
      btn.setAttribute('aria-label', `عکس ${faNum(index + 1)}`);
      const thumb = el('img');
      if (cardThumbs[index] && cardThumbs[index] !== url) thumb.src = String(cardThumbs[index]);
      else if (Math.abs(index - lightboxIndex) <= 1) thumb.src = String(url);
      else btn.append(el('span', faNum(index + 1)));
      thumb.alt = '';
      thumb.loading = index === 0 ? 'eager' : 'lazy';
      thumb.decoding = 'async';
      thumb.addEventListener('error', () => btn.classList.add('is-empty'));
      btn.append(thumb);
      thumbs.append(btn);
    });
    updateLightboxThumbs();
  }

  function updateLightboxThumbs() {
    const thumbs = $('property-lightbox-thumbs');
    if (!thumbs) return;
    thumbs.querySelectorAll('[data-photo]').forEach((btn) => {
      const photo = Number(btn.dataset.photo);
      const active = photo === lightboxIndex;
      const img = btn.querySelector('img');
      if (img && !img.hasAttribute('src') && Math.abs(photo - lightboxIndex) <= 1) {
        btn.querySelector('span')?.remove();
        img.src = lightboxImages[photo];
      }
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-current', active ? 'true' : 'false');
      if (active) btn.scrollIntoView?.({block: 'nearest', inline: 'nearest'});
    });
  }

  function renderLightboxPhoto() {
    lightboxIndex = clampLightboxIndex(lightboxIndex);
    buildGallerySlides(lightboxTrack);
    buildLightboxDots($('property-lightbox-dots'));
    paintGalleryTracks(0, false);
    updateLightboxChrome();
    preloadLightboxNeighbors();
  }

  function slideLightboxTo(targetIndex, direction) {
    const total = lightboxImages.length;
    if (total < 2) {
      setLightboxIndex(targetIndex, false);
      return;
    }
    const clamped = clampLightboxIndex(targetIndex);
    if (clamped === lightboxIndex) {
      updateLightboxChrome();
      return;
    }
    // Retargeting mid-transition is safe with the track model: the browser
    // transitions from the currently rendered position, never from 0.
    setLightboxIndex(clamped, true);
  }

  function shiftLightbox(delta) {
    if (!lightboxImages.length) return;
    slideLightboxTo(lightboxIndex + delta, Math.sign(delta) || 1);
  }

  function displayPropertyTitle(card) {
    let title = card && card.title ? String(card.title).trim() : 'آگهی ملکی';
    // Trade type stays internal metadata; never present it inside the title.
    title = title.replace(/(^|\s)(فروش|اجاره|مسکونی)(\s|$)/g, ' ').replace(/\s+/g, ' ').trim();
    const area = cardLocation(card);
    if (area && title !== 'آگهی ملکی' && !title.includes(`در ${area}`)) {
      title = title.endsWith(area)
        ? `${title.slice(0, -area.length).trim()} در ${area}`.trim()
        : `${title} در ${area}`;
    }
    return faDigits(title) || 'آگهی ملکی';
  }

  // Defensive mirror of the backend amenity map (core/property_engine/
  // normalizer.py) for cards stored before central Persianization. Only
  // known tokens / pure ASCII token chains are split and translated;
  // free seller text is never rewritten.
  const FA_AMENITY_LABELS = {
    // Exact user dictionary first; camelCase keys are lowercased by
    // amenityKey() before lookup, so use the lowercase token here.
    elevator: 'آسانسور', parking: 'پارکینگ', extraparking: 'پارکینگ اضافی',
    warehouse: 'انباری', masterroom: 'مستردار', balconi: 'حیاط دار',
    installation: 'نصبیات', dublex: 'دوبلکس', reconstruct: 'بازسازی شده',
    view: 'چشم انداز(ویو)', security: 'نگهبانی', lobby: 'لابی',
    hall: 'تالار و پذیرایی', gym: 'سالن ورزشی', kindergarten: 'مهد کودک',
    cctv: 'دوربین مداربسته', pool: 'استخر', sauna: 'سونا', jacuzzi: 'جکوزی',
    // Alias fallback below; same output labels as the backend map.
    balcony: 'حیاط دار', terrace: 'حیاط دار', storage: 'انباری',
    garden: 'حیاط دار', yard: 'حیاط دار', swimming_pool: 'استخر',
    fitness: 'سالن ورزشی', master_bedroom: 'مستردار',
    fireplace: 'شومینه', central_heating: 'گرمایش مرکزی', floor_heating: 'گرمایش از کف',
    air_condition: 'تهویه مطبوع', air_conditioning: 'تهویه مطبوع', split: 'اسپلیت',
    cooler: 'کولر', dishwasher: 'ماشین ظرفشویی', washing_machine: 'ماشین لباسشویی',
    internet: 'اینترنت', guard: 'نگهبانی', reception: 'لابی',
    visitor_parking: 'پارکینگ مهمان', covered_parking: 'پارکینگ مسقف',
    open_parking: 'پارکینگ روباز', roof_garden: 'روف گاردن',
    furnished: 'مبله', kitchen: 'آشپزخانه', closet: 'کمد دیواری',
    walk_in_closet: 'کلوزت',
    guest_room: 'اتاق مهمان',
    maid_room: 'اتاق سرایداری', fire_alarm: 'اعلام حریق', generator: 'ژنراتور برق',
    backup_power: 'برق اضطراری', solar: 'پنل خورشیدی', smart_home: 'خانه هوشمند',
    video_doorphone: 'درب‌صحبت تصویری', central_vacuum: 'جاروی مرکزی',
    laundry: 'لاندری', pantry: 'پنتری', barbecue: 'باربیکیو', fire_pit: 'آتشدان',
    green_space: 'فضای سبز', playground: 'زمین بازی کودکان',
    pet_friendly: 'مناسب نگهداری حیوان خانگی',
    wheelchair_accessible: 'دسترس‌پذیر برای ویلچر',
  };

  const amenityKey = (text) => text.toLowerCase().replace(/ي/g, 'ی').replace(/ك/g, 'ک')
    .replace(/[\s\u200c_-]+/g, ' ').trim();
  const AMENITY_ALIASES = new Map(Object.entries(FA_AMENITY_LABELS)
    .flatMap(([name, label]) => [[amenityKey(name), label], [amenityKey(label), label]]));
  const AMENITY_PHRASES = [...AMENITY_ALIASES.keys()].sort((a, b) => b.length - a.length);

  function expandAmenityText(raw) {
    const text = String(raw || '').trim().replace(/^[✓✔]\s*/, '');
    if (!text) return [];
    return text.split(/[:،؛,;|\n]+/).map((part) => part.trim()).filter(Boolean).flatMap((part) => {
      let remaining = amenityKey(part);
      const labels = [];
      while (remaining) {
        const phrase = AMENITY_PHRASES.find((key) => remaining === key || remaining.startsWith(key + ' '));
        if (!phrase) return /^[a-zA-Z_]+$/.test(part) ? [] : [part];
        labels.push(AMENITY_ALIASES.get(phrase));
        remaining = remaining.slice(phrase.length).trim().replace(/^و\s+/, '');
      }
      return labels;
    });
  }

  // One physical field under provider aliases (rooms/room_whole,
  // «تعداد خواب»/«تعداد اتاق») must render once. Distinct fields are
  // never merged: only these explicit aliases canonicalize.
  const FACT_CANONICAL_NAMES = {rooms: 'rooms', room_whole: 'rooms', bedroom_count: 'rooms', bedrooms: 'rooms', room_count: 'rooms', construct_type: 'build_type', unit: 'units_per_floor', sanad: 'doc_type', side: 'direction'};
  const FACT_CANONICAL_LABELS = {'تعداد اتاق': 'rooms', 'تعداد خواب': 'rooms', 'نوع سازه': 'build_type', 'نوع سند': 'doc_type', 'تعداد واحد در طبقه': 'units_per_floor', 'موقعیت': 'direction', 'جهت': 'direction'};

  function factCanonicalKey(name, label) {
    return FACT_CANONICAL_NAMES[String(name || '')]
      || FACT_CANONICAL_LABELS[String(label || '').trim()]
      || String(name || '');
  }

  function detailFactItems(card) {
    if (!card || !Array.isArray(card.details)) return [];
    const seen = new Set();
    const seenCanonical = new Set();
    const out = [];
    card.details.forEach((item) => {
      if (!item || item.value === '' || item.value === null || item.value === undefined) return;
      const name = String(item.name || '');
      if (name && seen.has(name)) return;
      if (name) seen.add(name);
      const rawLabel = String(item.label || name);
      const canonical = factCanonicalKey(name, rawLabel);
      if (seenCanonical.has(canonical)) return;
      seenCanonical.add(canonical);
      const faLabel = FA_AMENITY_LABELS[rawLabel.toLowerCase()]
        || (rawLabel === name ? FA_AMENITY_LABELS[name.toLowerCase()] : null);
      let value = typeof item.value === 'number' ? faNum(item.value) : faDigits(item.value);
      const faValue = FA_AMENITY_LABELS[value.trim().toLowerCase()];
      if (faValue) value = faValue;
      out.push({
        name,
        label: faLabel || rawLabel,
        value,
        unit: item.unit ? String(item.unit) : '',
      });
    });
    return out;
  }

  function buildGalleryFacts(card) {
    const facts = detailFactItems(card);
    const known = new Set(facts.map((fact) => factCanonicalKey(fact.name, fact.label)));
    const knownNames = new Set(facts.map((fact) => fact.name));
    const addScalar = (name, label, value) => {
      const canonical = factCanonicalKey(name, label);
      if (known.has(canonical) || knownNames.has(name) || value === undefined || value === null || value === '') return;
      known.add(canonical);
      knownNames.add(name);
      facts.push({name, label, value: typeof value === 'number' ? faNum(value) : faDigits(value), unit: ''});
    };
    // Legacy cards without a details[] DTO still expose their scalar fields.
    addScalar('rooms', 'تعداد اتاق', card && card.rooms);
    addScalar('floor', 'طبقه', (card && card.floor_text) || (card && card.floor));
    addScalar('total_floors', 'کل طبقات', card && card.total_floors);
    addScalar('units_per_floor', 'تعداد واحد در طبقه', card && card.units_per_floor);
    addScalar('year', 'سال ساخت', card && card.year);
    addScalar('direction', 'موقعیت', card && card.direction);
    addScalar('build_type', 'نوع سازه', card && card.build_type);
    addScalar('doc_type', 'نوع سند', card && card.doc_type);
    const hasSpace = facts.some((fact) => fact.name === 'space');
    const spaceText = String((card && card.space_text) || '').trim();
    if (!hasSpace && spaceText) facts.unshift({name: 'space', label: 'متراژ', value: faDigits(spaceText), unit: ''});
    const perMeter = Number(card && card.price_per_meter);
    if (Number.isFinite(perMeter) && perMeter > 0
        && !facts.some((fact) => fact.label.includes('هر متر'))) {
      facts.push({name: 'price_per_meter', label: 'قیمت هر متر', value: faNum(Math.round(perMeter)), unit: 'تومان'});
    }
    // C09: سن بنا یک فکت مستقل و مشتق از سال ساخت است.
    const yearFact = facts.find((fact) => factCanonicalKey(fact.name, fact.label) === 'year');
    if (yearFact && !facts.some((fact) => fact.label === 'سن بنا')) {
      const yearNumber = parseDisplayNumber(yearFact.value);
      const nowYear = currentPersianYear();
      if (yearNumber && nowYear && yearNumber >= 1300 && yearNumber <= nowYear + 1) {
        const age = nowYear - yearNumber;
        if (age > 0 && age < 100) {
          const at = facts.indexOf(yearFact);
          facts.splice(at + 1, 0, {name: 'building_age', label: 'سن بنا', value: `${faNum(age)} سال`, unit: ''});
        }
      }
    }
    return facts;
  }

  const NEGATIVE_AMENITY_RE = /(ندارد|نمی.?باشد|فاقد|بدون|✗|×|❌)/i;

  // C08: ترتیب نمایش امکانات — آسانسور، پارکینگ، انباری، سپس بقیه.
  // فقط ترتیب است؛ هیچ داده‌ای تغییر نمی‌کند و «+N امکان دیگر» حفظ می‌شود.
  const AMENITY_PRIORITY = ['آسانسور', 'پارکینگ', 'انباری'];
  function orderAmenities(items) {
    const list = Array.isArray(items) ? items.slice() : [];
    const ranked = [];
    AMENITY_PRIORITY.forEach((label) => {
      const index = list.findIndex((item) => String(item).trim() === label);
      if (index >= 0) ranked.push(list.splice(index, 1)[0]);
    });
    return [...ranked, ...list];
  }

  function buildGalleryAmenities(card, includeLegacy = true) {
    const seen = new Set();
    const out = [];
    const push = (raw) => {
      expandAmenityText(raw).forEach((text) => {
        if (!text || NEGATIVE_AMENITY_RE.test(text)) return;
        const key = amenityKey(text);
        if (seen.has(key)) return;
        seen.add(key);
        out.push(text);
      });
    };
    if (card && Array.isArray(card.amenity_items)) card.amenity_items.forEach(item => {
      if (typeof item === 'string') push(item);
    });
    if (card?.extraParking === true || card?.extraParking === 1) push('پارکینگ اضافی');
    if (includeLegacy && card && card.advantages) push(card.advantages);
    return orderAmenities(out);
  }

  const CARD_AMENITY_LIMIT = 4;
  const expandedAmenities = new Set();

  function cardAmenities(card) {
    const code = card && card.code ? String(card.code) : '';
    return {
      items: buildGalleryAmenities(card, true),
      expanded: Boolean(code && expandedAmenities.has(code)),
    };
  }

  // Lazy per-property details: fetched only when the dialog opens, cached
  // client-side per code (concurrent opens share one promise), race-guarded
  // by a token so a stale response never overwrites the current dialog.
  const propertyDetailsCache = new Map();
  let lightboxDetailsToken = 0;

  async function fetchPropertyDetails(code, {force = false, campaign = false} = {}) {
    if (!code) throw new Error('کد ملک موجود نیست.');
    if (force) propertyDetailsCache.delete(code);
    const cached = propertyDetailsCache.get(code);
    if (cached) return cached;
    const promise = (async () => {
      // Bounded wait: without a timeout a slow/hung details endpoint
      // leaves the dialog skeletons shimmering forever over content that
      // already painted. On timeout the caller lands on the genuine
      // failure path (loading cleared, error + Retry shown).
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 30000);
      try {
        const isShared = sharedAdMessages.has(String(code));
        const path = campaign || (isShared && contactRequired)
          ? `shared/${encodeURIComponent(code)}`
          : `organization/cards/${encodeURIComponent(code)}/details`;
        const response = await api(path, {signal: controller.signal});
        if (!response.ok && isShared && path.startsWith('organization/')) {
          const sharedResponse = await api(`shared/${encodeURIComponent(code)}`, {signal: controller.signal});
          if (!sharedResponse.ok) throw new Error('جزئیات کامل ملک دریافت نشد.');
          const sharedData = await sharedResponse.json();
          if (!sharedData || !sharedData.code) throw new Error('جزئیات کامل ملک دریافت نشد.');
          return sharedData;
        }
        if (!response.ok) throw new Error('جزئیات کامل ملک دریافت نشد.');
        const data = await response.json();
        if (!data || !data.code) throw new Error('جزئیات کامل ملک دریافت نشد.');
        return data;
      } finally {
        window.clearTimeout(timer);
      }
    })();
    propertyDetailsCache.set(code, promise);
    promise.catch(() => {
      if (propertyDetailsCache.get(code) === promise) propertyDetailsCache.delete(code);
    });
    return promise;
  }

  // Header: main title + total price (when display is allowed) + close only.
  function fillGalleryHeader(card) {
    const titleEl = $('gallery-title');
    const priceEl = $('gallery-price');
    const priceBlockEl = $('gallery-price-block');
    if (titleEl) {
      titleEl.textContent = displayPropertyTitle(card);
      titleEl.hidden = !titleEl.textContent;
    }
    const codeEl = $('gallery-code');
    if (codeEl) {
      // G11: کد داخلی آگهی در نمای عمومی پر نمی‌شود؛ عنصر برای سازگاری
      // ساختاری در DOM می‌ماند اما همیشه پنهان و خالی است.
      codeEl.replaceChildren();
      codeEl.hidden = true;
      delete codeEl.dataset.code;
    }
    const priceText = cardPriceText(card);
    if (priceEl) priceEl.textContent = priceText;
    const perMeterEl = $('gallery-price-meta');
    if (perMeterEl) {
      const perMeter = Number(card && card.price_per_meter);
      perMeterEl.textContent = Number.isFinite(perMeter) && perMeter > 0
        ? `${faNum(Math.round(perMeter))} تومان هر متر` : '';
      perMeterEl.hidden = !perMeterEl.textContent;
    }
    const summary = $('gallery-summary');
    summary.replaceChildren();
    const area = card.space_text || (card.space ? card.space + ' متر' : '');
    if (['land_residential', 'shop'].includes(card.category_id)) {
      factRow(summary, 'listing-meta', cardSpecs(card).map(value => [null, value]));
    } else {
      const directionFact = detailFactItems(card).find((fact) => factCanonicalKey(fact.name, fact.label) === 'direction');
      factRow(summary, 'listing-primary', [
        ['box', area],
        ['bed', card.rooms != null && card.rooms !== '' && card.rooms + ' خواب'],
        ['floors', listingFloor(card)],
        ['compass', card.direction || (directionFact && directionFact.value) || '']
      ]);
    }
    summary.hidden = !summary.childElementCount;
    if (priceBlockEl) priceBlockEl.hidden = !priceText;
    if (imageLightbox && imageLightbox.open) {
      window.requestAnimationFrame(() => fitListingFacts(imageLightbox));
    }
  }

  function parseDisplayNumber(value) {
    const latin = String(value ?? '')
      .replace(/[۰-۹]/g, (d) => '۰۱۲۳۴۵۶۷۸۹'.indexOf(d))
      .replace(/[٠-٩]/g, (d) => '٠١٢٣٤٥٦٧٨٩'.indexOf(d));
    const cleaned = String(latin).replace(/[^0-9.]/g, '');
    if (!cleaned) return null;
    const n = Number(cleaned);
    return Number.isFinite(n) ? n : null;
  }

  function currentPersianYear() {
    try {
      const formatted = new Intl.DateTimeFormat('en-u-ca-persian-nu-latn', {year: 'numeric'}).format(new Date());
      return parseDisplayNumber(formatted);
    } catch {
      return null;
    }
  }

  // C09/G09: «سال ساخت» و «سن بنا» هرگز جای هم را نمی‌گیرند؛
  // سال ساخت همیشه سال است و سن بنا همیشه تعداد سال.
  function buildYearSegment(fact) {
    if (!fact) return '';
    const raw = String(fact.value).trim();
    const n = parseDisplayNumber(raw);
    if (n === null) return /سال/.test(raw) ? raw : `سال ساخت ${raw}`;
    // مقدار کوچک‌تر از ۱۰۰ یعنی «سن»، نه سال ساخت.
    if (n === 0) return 'نوساز';
    if (n > 0 && n < 100) return `سن بنا ${faNum(n)} سال`;
    const jalaliNow = currentPersianYear();
    if (jalaliNow && n >= 1300 && n <= jalaliNow + 1) {
      const age = jalaliNow - n;
      if (age === 0) return `سال ساخت ${faNum(n)} · نوساز`;
      return age > 0 && age < 100
        ? `سال ساخت ${faNum(n)} · سن بنا ${faNum(age)} سال`
        : `سال ساخت ${faNum(n)}`;
    }
    if (n >= 1900 && n <= 2100) {
      const age = new Date().getFullYear() - n;
      if (age === 0) return `سال ساخت ${faNum(n)} · نوساز`;
      return age > 0 && age < 100
        ? `سال ساخت ${faNum(n)} · سن بنا ${faNum(age)} سال`
        : `سال ساخت ${faNum(n)}`;
    }
    return `سال ساخت ${raw}`;
  }

  function introFact(facts, names, labelHints) {
    return facts.find((fact) => {
      if (names.includes(factCanonicalKey(fact.name, fact.label)) || names.includes(fact.name)) return true;
      return Boolean(labelHints && labelHints.some((hint) => String(fact.label || '').includes(hint)));
    }) || null;
  }

  // STRICT introduction allowlists. Only these canonical fields may enter
  // the intro text, in exactly this order. The builder never iterates
  // details[]/inputs as a whole: code, prices, exchange status,
  // amenities (elevator/parking/...), descriptions and every other DTO
  // field are excluded by construction. Raw DTO data stays untouched;
  // only this display is limited. Each field is consumed at most once,
  // so synonym aliases can never duplicate a segment.
  const INTRO_ALLOWLISTS = {
    apartment: ['title', 'rooms', 'build_type', 'direction', 'floor', 'units_per_floor', 'year', 'doc_type'],
    house: ['title', 'land_area', 'rooms', 'build_type', 'direction', 'floor', 'units_per_floor', 'year', 'doc_type'],
    land: ['title', 'direction', 'x_unit', 'build_percent', 'passage_area', 'doc_type', 'year'],
    shop: ['title', 'front_length', 'shop_height', 'floor_area', 'passage_area', 'direction', 'doc_type', 'year'],
  };
  const INTRO_FIELD_ALIASES = {
    rooms: ['rooms'],
    build_type: ['build_type', 'construct_type'],
    direction: ['direction', 'side'],
    floor: ['floor'],
    units_per_floor: ['units_per_floor', 'unit'],
    year: ['year'],
    doc_type: ['doc_type', 'sanad'],
    land_area: ['land_area'],
    x_unit: ['x_unit'],
    build_percent: ['build_percent'],
    passage_area: ['passage_area'],
    front_length: ['front_length'],
    shop_height: ['shop_height'],
    floor_area: ['floor_area'],
  };
  const INTRO_LABELLED_FIELDS = new Set(
    ['land_area', 'x_unit', 'build_percent', 'passage_area', 'front_length', 'shop_height', 'floor_area']);

  function introAllowlistKey(card, facts) {
    const category = String((card && card.category_id) || '');
    if (category.startsWith('land')) return 'land';
    if (category === 'shop') return 'shop';
    if (category === 'house_courtyard' || category === 'villa_residential') return 'house';
    if (category) return 'apartment';
    const hasFact = (...names) => facts.some((fact) =>
      names.includes(factCanonicalKey(fact.name, fact.label)) || names.includes(fact.name));
    if (hasFact('build_percent') || hasFact('x_unit')) return 'land';
    if (hasFact('front_length') || hasFact('shop_height')) return 'shop';
    return 'apartment';
  }

  // Continuous intro text from an explicit per-category allowlist only,
  // joined with " / ". Missing fields are omitted; nothing is invented.
  function buildGalleryIntro(card, facts) {
    try {
      return buildGalleryIntroStrict(card, facts);
    } catch {
      // The intro is additive: a formatting surprise must never break
      // the dialog or masquerade as a details-fetch failure.
      return [];
    }
  }

  function buildGalleryIntroStrict(card, facts) {
    const parts = [];
    const push = (text) => {
      const clean = text ? String(text).trim().replace(/\s+/g, ' ') : '';
      if (clean && !parts.includes(clean)) parts.push(clean);
    };
    const valueOf = (fact) => `${fact.value}${fact.unit ? ` ${fact.unit}` : ''}`;
    const findField = (field) => introFact(facts, INTRO_FIELD_ALIASES[field] || [field], {
      build_type: ['نوع سازه', 'نوع ساخت'],
      direction: ['موقعیت', 'جهت'],
      doc_type: ['سند'],
    }[field]);

    // 'title' segment: property type + space + area (trade prefix kept).
    let titleSegment = faDigits(String((card && card.title) || '').trim().replace(/(^|\s)مسکونی(\s|$)/g, ' ').replace(/\s+/g, ' '));
    if (!titleSegment) titleSegment = displayPropertyTitle(card);
    const spaceKnown = card && card.space !== undefined && card.space !== null && card.space !== ''
      ? faNum(card.space) : null;
    if (spaceKnown && !titleSegment.includes(String(spaceKnown))) {
      titleSegment = `${titleSegment} ${spaceKnown} متری`;
    }
    const area = cardLocation(card);
    if (area && !titleSegment.includes(String(area))) {
      titleSegment = `${titleSegment} ${faDigits(area)}`;
    }

    const formatField = (field) => {
      if (INTRO_LABELLED_FIELDS.has(field)) {
        const fact = findField(field);
        return fact ? `${fact.label} ${valueOf(fact)}` : '';
      }
      switch (field) {
        case 'rooms': {
          const fact = findField('rooms');
          if (!fact || /خواب/.test(titleSegment)) return '';
          const value = String(fact.value).trim();
          return /خواب/.test(value) ? value : `${value} خواب`;
        }
        case 'build_type': {
          const fact = findField('build_type');
          return fact ? String(fact.value).trim() : '';
        }
        case 'direction': {
          const fact = findField('direction');
          if (!fact) return '';
          const value = String(fact.value).trim();
          return titleSegment.includes(value) ? '' : value;
        }
        case 'floor': {
          const floor = findField('floor');
          if (!floor) return '';
          const total = introFact(facts, ['total_floors', 'floor_whole']);
          // Legacy instant cards carry floor_text ("طبقه ۴") as the scalar
          // value; never repeat the word when prefixing it here.
          const floorValue = String(floor.value).trim().replace(/^طبقه\s*/, '');
          return total ? `طبقه ${floorValue} از ${total.value}` : `طبقه ${floorValue}`;
        }
        case 'units_per_floor': {
          const fact = findField('units_per_floor');
          if (!fact) return '';
          const value = String(fact.value).trim();
          return /واحد/.test(value) ? value : `${value} واحدی`;
        }
        case 'year':
          return buildYearSegment(findField('year'));
        case 'doc_type': {
          const fact = findField('doc_type');
          if (!fact) return '';
          const value = String(fact.value).trim();
          return value.startsWith('سند') ? value : `سند ${value}`;
        }
        default:
          return '';
      }
    };

    const allowlist = INTRO_ALLOWLISTS[introAllowlistKey(card, facts)] || INTRO_ALLOWLISTS.apartment;
    allowlist.forEach((field) => push(field === 'title' ? titleSegment : formatField(field)));
    return parts;
  }

  // متنِ ساده برای مقایسه: رقم فارسی/عربی به لاتین، بدون نیم‌فاصله و نشانه.
  function plainText(text) {
    return String(text ?? '')
      .replace(/[۰-۹]/g, (digit) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(digit)))
      .replace(/[٠-٩]/g, (digit) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(digit)))
      .replace(/[\u200c\u200e\u200f]/g, '')
      .replace(/[^\p{L}\p{N}]+/gu, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .toLowerCase();
  }

  // فیلدهایی که بالای همین بخش نمایش داده می‌شوند یا در عنوان هستند.
  const SUMMARY_FACT_KEYS = new Set([
    'space', 'rooms', 'floor', 'total_floors', 'floor_whole', 'price_per_meter', 'title'
  ]);

  const GALLERY_FACT_LABELS = {
    year: 'سال ساخت',
    units_per_floor: 'تعداد واحد در طبقه',
    build_type: 'نوع ساخت',
    doc_type: 'نوع سند'
  };
  const GALLERY_FACTS_ORDER = ['year', 'units_per_floor', 'build_type', 'doc_type'];

  function galleryFactValue(fact) {
    const canonical = factCanonicalKey(fact.name, fact.label);
    const raw = `${fact.value}${fact.unit ? ' ' + fact.unit : ''}`.trim();
    if (canonical === 'year') {
      // ردیفِ «سال ساخت» فقط عدد سال را بدون جداکننده هزارگان و با ارقام فارسی
      // نشان می‌دهد (مثلاً «۱۳۹۶» نه «۱٬۳۹۶» و نه 1396).
      const toPersianYear = (value) => faDigits(
        String(value || '')
          .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
          .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
          .replace(/[٬,\s]/g, '')
      );
      const n = parseDisplayNumber(fact.value);
      if (n !== null && n >= 1300) return toPersianYear(String(Math.trunc(n)));
      if (n !== null && n === 0) return 'نوساز';
      const segment = buildYearSegment(fact);
      const yearMatch = segment.match(/سال ساخت ([\d۰-۹٠-٩٬,]+)/);
      if (yearMatch) return toPersianYear(yearMatch[1]);
      if (segment === 'نوساز') return segment;
      return segment || raw;
    }
    if (canonical === 'units_per_floor') {
      if (/واحد/.test(raw)) return raw.replace(/\s*در طبقه\s*/, ' ').replace(/\s+/g, ' ').trim();
      return `${raw} واحد`;
    }
    return raw;
  }

  // مشخصات به شکل ردیف‌های برچسب/مقدار؛ فقط همین چهار عنوان نمایش داده می‌شوند.
  function galleryFactRows(card, facts) {
    const rows = [];
    GALLERY_FACTS_ORDER.forEach((canonical) => {
      const fact = (facts || []).find((item) => factCanonicalKey(item.name, item.label) === canonical);
      if (!fact) return;
      const value = galleryFactValue(fact);
      if (!value || !plainText(value)) return;
      rows.push([GALLERY_FACT_LABELS[canonical], value]);
    });
    return rows;
  }

  // پاراگراف‌های تکراری، عنوان و مقدارهای مشخصات از توضیحات حذف می‌شوند.
  function uniqueDescription(paragraphs, card, facts) {
    const titleEl = $('gallery-title');
    const titleKey = plainText(titleEl ? titleEl.textContent : '');
    const known = new Set([titleKey]);
    (facts || []).forEach((fact) => known.add(plainText(galleryFactValue(fact))));
    known.add(plainText(cardPriceText(card)));
    const seen = new Set();
    return (paragraphs || []).filter((part) => {
      const key = plainText(part);
      if (!key || seen.has(key) || known.has(key)) return false;
      seen.add(key);
      if (key.length <= 60 && titleKey.includes(key)) return false;
      // جمله‌ای که تقریباً همان عنوان است، تکرار حساب می‌شود.
      const titleWords = titleKey.split(' ').filter((word) => word.length > 2);
      if (titleWords.length && key.length <= 90) {
        const extra = key.split(' ').filter((word) => word.length > 2 && !titleWords.includes(word));
        if (extra.length <= 1) return false;
      }
      return true;
    });
  }

  function fillGallerySections(card) {
    const facts = buildGalleryFacts(card);
    fillGalleryHeader(card);
    const introEl = $('gallery-intro');
    const factsSection = $('gallery-facts-section');
    if (introEl && factsSection) {
      introEl.replaceChildren();
      const rows = galleryFactRows(card, facts);
      rows.forEach(([label, value]) => {
        const row = el('div', undefined, 'pd-fact');
        row.append(el('span', label, 'pd-fact-label'), el('b', value, 'pd-fact-value'));
        introEl.append(row);
      });
      introEl.classList.toggle('pd-facts', Boolean(rows.length));
      factsSection.hidden = !rows.length;
    }
    const descEl = $('gallery-description');
    if (descEl) {
      descEl.replaceChildren();
      let paragraphs = [];
      if (card && Array.isArray(card.descriptions) && card.descriptions.length) {
        paragraphs = card.descriptions.map((part) => String(part).trim()).filter(Boolean);
      } else {
        const raw = card ? (card.description || card.display_text || getCardText(card) || '') : '';
        paragraphs = String(raw).split(/\n+/).map((part) => part.trim()).filter(Boolean);
      }
      // عنوان، مشخصات و جمله‌های تکراری داخل توضیحات دوباره نمایش داده نمی‌شوند.
      const filtered = uniqueDescription(paragraphs, card, facts);
      paragraphs = filtered.length ? filtered : paragraphs;
      paragraphs.forEach((part) => descEl.append(el('p', part)));
      // توضیح واقعی خالی است: بخش را مخفی کن، پیام جایگزین نفرست.
      const descSection = $('gallery-description-section');
      if (descSection) descSection.hidden = !descEl.children.length;
    }
    const amenitiesEl = $('gallery-amenities');
    const amenitiesSection = $('gallery-amenities-section');
    if (amenitiesEl && amenitiesSection) {
      amenitiesEl.replaceChildren();
      const amenities = buildGalleryAmenities(card);
      amenities.forEach((item) => amenitiesEl.append(el('span', item, 'pd-amenity')));
      amenitiesSection.hidden = !amenities.length;
    }
    return facts;
  }

  function setGalleryDetailsLoading(loading) {
    // جزئیات همیشه همراه لیست می‌آید؛ اسکلت لودینگ هیچ‌وقت نشان داده نمی‌شود.
    ['gallery-description-skeleton', 'gallery-facts-skeleton', 'gallery-amenities-skeleton']
      .forEach((id) => {
        const skeleton = $(id);
        if (skeleton) skeleton.hidden = true;
      });
    const errorEl = $('gallery-details-error');
    if (errorEl) errorEl.hidden = true;
  }

  async function loadLightboxDetails(code, token, {force = false} = {}) {
    let details;
    try {
      details = await fetchPropertyDetails(code, {force});
    } catch (error) {
      // Genuine fetch failure only (endpoint/network/invalid payload):
      // this is the single path allowed to surface the details error.
      if (token !== lightboxDetailsToken || !lightboxCard
          || String(lightboxCard.code) !== String(code)) return;
      propertyDetailsCache.delete(code);
      // Details are already on screen from the list payload; a background
      // refresh miss must never show an error banner here.
      setGalleryDetailsLoading(false);
      return;
    }
    if (token !== lightboxDetailsToken || !lightboxCard || String(lightboxCard.code) !== String(code)) return;
    // Fetch succeeded: end the loading state immediately, before any
    // merging/rendering, so nothing downstream can leave skeletons on.
    setGalleryDetailsLoading(false);
    // The details payload always carries every DTO key, with null/""/[]
    // for fields the provider omitted. Never let those empty values wipe
    // a present instant-card value (title/space/floor_text/...): merging
    // blindly made already-visible specs disappear after a good fetch.
    const merged = {...lightboxCard};
    Object.entries(details).forEach(([key, value]) => {
      if (value === undefined) return;
      if ((value === null || value === '') && merged[key] !== undefined) return;
      if (Array.isArray(value) && !value.length && Array.isArray(merged[key]) && merged[key].length) return;
      merged[key] = value;
    });
    merged.liked = Boolean(lightboxCard.liked);
    lightboxCard = merged;
    const successErrorEl = $('gallery-details-error');
    if (successErrorEl) successErrorEl.hidden = true;
    try {
      // Rendering happens after a successful fetch: a render failure in
      // an optional section must never be reported as "details not
      // received" while the property data is already on screen.
      fillGallerySections(merged);
      const originals = (Array.isArray(details.images) && details.images.length)
        ? details.images.filter(Boolean).map((url) => mediaUrl(url, GALLERY_IMAGE_WIDTH))
        : lightboxImages;
      if (originals.length && originals.join('|') !== lightboxImages.join('|')) {
        setTour(false);
        lightboxImages = originals;
        lightboxIndex = clampLightboxIndex(lightboxIndex);
        buildGallerySlides(lightboxTrack);
        buildLightboxDots($('property-lightbox-dots'));
        paintGalleryTracks(0, false);
        buildLightboxThumbs();
        updateLightboxChrome();
        preloadLightboxNeighbors();
      }
      updateGalleryVisitButton();
      updateGalleryLikeButton();
    } catch (renderError) {
      console.warn('gallery render failed after successful details fetch', renderError);
    }
  }

  function showLightbox(images, index, card, opener) {
    cancelLightboxSlide();
    const token = ++lightboxDetailsToken;
    lightboxImages = (images || []).filter(Boolean);
    lightboxCard = card || null;
    // هر آگهی که گالری‌اش باز شود، در هیستوری می‌ماند.
    recordHistory(lightboxCard);
    lightboxOpener = opener || null;
    lightboxIndex = lightboxImages.length
      ? Math.max(0, Math.min(Number(index) || 0, lightboxImages.length - 1))
      : 0;
    const errorEl = $('gallery-details-error');
    if (errorEl) errorEl.hidden = true;
    // Instant fill from the lightweight card, then lazy full details.
    // A render hiccup here must never block the dialog from opening;
    // the details fetch below re-fills every section on success.
    try {
      fillGallerySections(lightboxCard);
    } catch (renderError) {
      console.warn('gallery instant fill failed', renderError);
    }
    // The list already carries every detail, so the dialog never waits:
    // no skeleton and no "details loading" state.
    setGalleryDetailsLoading(false);
    const scrollEl = $('gallery-info-scroll');
    if (scrollEl) scrollEl.scrollTop = 0;
    updateGalleryVisitButton();
    updateGalleryLikeButton();
    buildLightboxThumbs();
    renderLightboxPhoto();
    $('gallery-expand').hidden = !lightboxImages.length;
    setSheetState('half', false);
    if (!imageLightbox.open) {
      imageLightbox.showModal();
      // G12: role/aria-modal صریح + focus trap + قفل اسکرول پس‌زمینه.
      imageLightbox.setAttribute('role', 'dialog');
      imageLightbox.setAttribute('aria-modal', 'true');
      if (imageLightbox.dataset.focusTrap !== '1') trapFocus(imageLightbox);
      document.body.style.overflow = 'hidden';
      root.dataset.galleryOpen = '1';
      window.requestAnimationFrame(() => fitListingFacts(imageLightbox));
      history.pushState({chatGallery:true}, '');
            const origin = opener && opener.closest ? opener.closest('.property-card') : null;
      const media = origin ? origin.querySelector('.property-card-media') : null;
      if (media && !reduced.matches) {
        const from = media.getBoundingClientRect();
        const to = imageLightbox.getBoundingClientRect();
        imageLightbox.animate([{
          transformOrigin:'top left', transform:'translate(' + (from.x-to.x) + 'px,' + (from.y-to.y) + 'px) scale(' + from.width/to.width + ',' + from.height/to.height + ')'},
          {transformOrigin:'top left', transform:'none'}
        ], {duration:320, easing:'cubic-bezier(.22,1,.36,1)'});
      }
    }
    if (lightboxCard && lightboxCard.code) loadLightboxDetails(String(lightboxCard.code), token);
  }

  function paintLikeButton(button, card) {
    button.replaceChildren(icon('heart'), card.liked ? 'پسندیده شد' : 'پسندیدم');
    button.classList.toggle('is-liked', Boolean(card.liked));
    button.setAttribute('aria-pressed', String(Boolean(card.liked)));
  }

  function syncCardLikeUI(card) {
    document.querySelectorAll('.property-card').forEach((node) => {
      if (node.dataset.cardCode !== String(card.code)) return;
      const btn = node.querySelector('.like-card-btn');
      if (btn) paintLikeButton(btn, card);
      const feedback = node.querySelector('.like-feedback');
      if (feedback) {
        feedback.hidden = !card.liked;
        if (card.liked) {
          feedback.classList.remove('just-liked');
          void feedback.offsetWidth;
          feedback.classList.add('just-liked');
        }
      }
    });
  }

  async function toggleCardLike(card, button) {
    if (!card || !card.code || (button && button.disabled)) return;
    if (contactRequired) { openContactDialog(); return; }
    const desired = !card.liked;
    if (button) {
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
    }
    try {
      const response = await api(`organization/cards/${encodeURIComponent(card.code)}/like`, {
        method: 'POST', body: JSON.stringify({liked: desired})
      });
      if (!response.ok) throw new Error('ثبت پسندیدن انجام نشد.');
      const data = await response.json();
      panelFresh.delete('visits');
      card.liked = Boolean(data.liked);
      messages.forEach(message => message.cards?.forEach(entry => {
        if (String(entry.code) === String(card.code)) entry.liked = card.liked;
      }));
      syncCardLikeUI(card);
      if (button && button.classList.contains('like-card-btn')) {
        paintLikeButton(button, card);
        button.classList.add('pop');
        window.setTimeout(() => button.classList.remove('pop'), 400);
      }
      if (lightboxCard === card) updateGalleryLikeButton();
      const campaignCodeForLike = campaignCodeFromLocation();
      if (campaignCodeForLike && card.liked) {
        try { await api(`c/${encodeURIComponent(campaignCodeForLike)}/event`, {method: 'POST', body: JSON.stringify({event_type: 'like', property_code: card.code})}); } catch (e) { /* ignore */ }
      }
      announce(card.liked ? 'به موارد پسندیده‌شده اضافه شد.' : 'پسندیدن لغو شد.');
    } catch (error) {
      notice('پسندیدن ثبت نشد؛ دوباره تلاش کن.');
    } finally {
      if (button) {
        button.disabled = false;
        button.removeAttribute('aria-busy');
        if (button.id === 'gallery-like') updateGalleryLikeButton();
      }
    }
  }

  async function changeVisitSelection(card, selected) {
    const response = await api(`organization/visit-selections/selection/${encodeURIComponent(card.code)}`, {
      method: 'POST', body: JSON.stringify({selected})
    });
    const payload = await response.json();
    visitSelections = Array.isArray(payload.selections) ? payload.selections : [];
    document.querySelectorAll('.property-card').forEach(item => {
      if (item.dataset.cardCode !== String(card.code)) return;
      const button = item.querySelector('.visit-card-btn');
      if (!button) return;
      button.classList.toggle('is-selected', isCardSelected(card));
      button.setAttribute('aria-pressed', String(isCardSelected(card)));
    });
    updateGalleryVisitButton();
    return visitSelections;
  }

  // درخواست بازدید یک فایل: خلاصه، تأیید و ثبت. لیست بازدید حذف شده است.
  function visitDialogRows(card) {
    const rows = [];
    const where = cardLocation(card);
    const title = [displayPropertyTitle(card), where ? faDigits(where) : ''].filter(Boolean).join(' · ');
    // G11: کد داخلی آگهی در نمای عمومی (از جمله این خلاصه) نمایش داده نمی‌شود؛
    // شناسایی با عنوان و محله انجام می‌شود.
    if (title) rows.push(['فایل', title]);
    const price = cardPriceText(card);
    if (price) rows.push(['قیمت', price]);
    return rows;
  }

  // اطلاعاتی که کاربر در ابتدا وارد کرده، پیش‌فرض همین فیلدها است.
  function visitNoteKey(card) {
    return `advisor24-visit-note-${String((card && card.code) || '')}`;
  }

  function readVisitNote(card) {
    try {
      return localStorage.getItem(visitNoteKey(card)) || '';
    } catch (_) {
      return '';
    }
  }

  function writeVisitNote(card, value) {
    try {
      const key = visitNoteKey(card);
      if (value) localStorage.setItem(key, value);
      else localStorage.removeItem(key);
    } catch (_) { /* ذخیره‌سازی مرورگر در دسترس نیست */ }
  }

  function fillVisitDialogFields(card) {
    const nameInput = $('visit-name');
    const mobileInput = $('visit-mobile');
    const noteInput = $('visit-note');
    const errorEl = $('visit-dialog-error');
    const stored = readStoredContact();
    if (nameInput) nameInput.value = (($('contact-name')?.value || '').trim() || stored.name || '');
    if (mobileInput) mobileInput.value = normalizeMobile($('contact-mobile')?.value || stored.mobile || '');
    if (noteInput) noteInput.value = readVisitNote(card);
    if (errorEl) errorEl.textContent = '';
  }

  function visitDialogError(message) {
    const errorEl = $('visit-dialog-error');
    if (errorEl) errorEl.textContent = message;
  }

  function openVisitDialog(card) {
    if (!card || !card.code) {
      notice('کد این آگهی در دسترس نیست.');
      return;
    }
    if (contactRequired) {
      openContactDialog();
      notice('برای درخواست بازدید، اول نام و شمارهٔ موبایل‌تان را ثبت کنید.');
      return;
    }
    const summary = $('visit-dialog-summary');
    if (summary) {
      summary.replaceChildren();
      visitDialogRows(card).forEach(([label, value]) => {
        const row = el('div', undefined, 'visit-dialog-row');
        row.append(el('span', label, 'visit-dialog-label'), el('b', value, 'visit-dialog-value'));
        summary.append(row);
      });
    }
    visitDialogCard = card;
    fillVisitDialogFields(card);
    if (visitDialog && typeof visitDialog.showModal === 'function') {
      if (!visitDialog.open) visitDialog.showModal();
      window.setTimeout(() => $('visit-dialog-confirm')?.focus({preventScroll: true}), 0);
      return;
    }
    if (window.confirm('درخواست بازدید این فایل ثبت شود؟')) confirmVisitRequest();
  }

  function closeVisitDialog() {
    visitDialogCard = null;
    if (visitDialog && visitDialog.open && typeof visitDialog.close === 'function') visitDialog.close();
  }

  async function confirmVisitDialog() {
    const button = $('visit-dialog-confirm');
    if (!visitDialogCard || (button && button.disabled)) return;
    const name = ($('visit-name')?.value || '').trim().replace(/\s+/g, ' ');
    const mobile = normalizeMobile($('visit-mobile')?.value || '');
    const note = ($('visit-note')?.value || '').trim();
    visitDialogError('');
    // فقط وقتی چیزی تایپ شده اعتبارسنجی می‌شود؛ کاربر قدیمی بدون ویرایش رد نمی‌شود.
    if (mobile && !validMobile(mobile)) {
      visitDialogError('شماره موبایل معتبر نیست؛ نمونه: 09121234567');
      $('visit-mobile')?.focus();
      return;
    }
    if (name && name.length < 2) {
      visitDialogError('نام را وارد کنید.');
      $('visit-name')?.focus();
      return;
    }
    if (button) {
      button.disabled = true;
      button.textContent = 'در حال ثبت…';
    }
    try {
      // اگر کاربر نام یا شماره را ویرایش کرد، اطلاعات تماس هم به‌روز می‌شود.
      const currentName = ($('contact-name')?.value || '').trim().replace(/\s+/g, ' ');
      const currentMobile = normalizeMobile($('contact-mobile')?.value || '');
      if (name && validMobile(mobile) && (name !== currentName || mobile !== currentMobile)) {
        await api('contact', {method: 'POST', body: JSON.stringify({name, mobile})});
        if ($('contact-name')) $('contact-name').value = name;
        if ($('contact-mobile')) $('contact-mobile').value = mobile;
        storeContact(name, mobile);
        void refreshStoryAccess(true);
      }
      const done = await confirmVisitRequest(note);
      if (done) {
        writeVisitNote(visitDialogCard, '');
        closeVisitDialog();
      }
    } catch (error) {
      visitDialogError(error.message || 'ثبت اطلاعات انجام نشد.');
    } finally {
      if (button) {
        button.disabled = false;
        button.textContent = 'تأیید و ثبت درخواست';
      }
    }
  }

  async function confirmVisitRequest(note = '') {
    const card = visitDialogCard;
    if (!card || !card.code) return false;
    let confirmationStarted = false;
    try {
      // فقط همین فایل در درخواست باشد؛ انتخاب‌های قبلی پاک می‌شوند.
      const current = await (await api('organization/visit-selections')).json();
      const others = (Array.isArray(current.selections) ? current.selections : [])
        .filter((item) => String(item.code) !== String(card.code));
      for (const item of others) {
        await api(`organization/visit-selections/selection/${encodeURIComponent(item.code)}`, {
          method: 'POST', body: JSON.stringify({selected: false})
        });
      }
      await changeVisitSelection(card, true);
      // رضایت‌های لازم همراه همین تأیید یک‌باره ثبت می‌شوند؛ تیک جداگانه نداریم.
      for (const purpose of ['advisor_share', 'phone_contact', 'viewing']) {
        await api('organization/consent', {
          method:'POST',
          body:JSON.stringify({purpose, version:'melketabriz-visit-v1', grant:true})
        });
      }
      confirmationStarted = true;
      const response = await api('organization/visit-selections/confirm', {
        method:'POST', body:JSON.stringify(note ? {note} : {})
      });
      const payload = await response.json();
      showConfirmedVisit(payload.id);
      const campaignCodeForVisit = campaignCodeFromLocation();
      if (campaignCodeForVisit) {
        try { await api(`c/${encodeURIComponent(campaignCodeForVisit)}/event`, {method: 'POST', body: JSON.stringify({event_type: 'visit_request', property_code: card.code})}); } catch (e) { /* ignore */ }
      }
      return true;
    } catch (error) {
      if (confirmationStarted) {
        // The confirm endpoint is idempotent. Retry it once so a committed
        // request is recovered by its real response, never by an older visit
        // from another conversation (request-status is customer-wide).
        try {
          const retry = await api('organization/visit-selections/confirm', {
            method:'POST', body:JSON.stringify(note ? {note} : {})
          });
          const payload = await retry.json();
          if (payload && payload.id) {
            showConfirmedVisit(payload.id);
            return true;
          }
        } catch (_) { /* تأیید واقعی انجام نشد */ }
        notice('وضعیت درخواست هنوز قابل بررسی نیست؛ پس از اتصال دوباره تلاش کنید. درخواست تکراری ثبت نخواهد شد.');
        return false;
      }
      notice(error.message || 'ثبت درخواست بازدید انجام نشد.');
      return false;
    }
  }

  function showConfirmedVisit(visitId) {
    panelFresh.delete('visits');
    visitSelections = [];
    const messageId = `visit-confirm-${visitId}`;
    if (!messages.some((item) => item.id === messageId)) {
      messages.push({id:messageId, role:'assistant', content:'عالی شد! 🤍🌷\n\nدرخواست بازدید فایلی که انتخاب کردی ثبت شد.\n\nهمکاران ملک تبریز درخواستت رو بررسی می‌کنن و برای هماهنگی مراحل بعدی باهات در ارتباط خواهند بود. 🤝', status:'complete'});
    }
    sync({messages, visit_selections:[], flow_enabled:true, contact_required:false});
    notice('درخواست بازدید ثبت شد؛ تحویل گزارش به Reporter جداگانه پیگیری می‌شود.');
  }

  function showVisitHint() {
    notice('روی «بازدید می‌خوام» هر آگهی بزن تا درخواست بازدید ثبت شود.');
    const firstCard = document.querySelector('.property-cards .property-card');
    if (firstCard) {
      firstCard.scrollIntoView({behavior: reduced.matches ? 'auto' : 'smooth', block: 'center'});
      firstCard.focus({preventScroll: true});
    }
  }

  function makeBatchButton(label, isPrimary) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'flow-choice batch-action-btn'
      + (isPrimary ? ' is-wide is-next-page batch-primary' : ' batch-secondary');
    const icon = document.createElement('span');
    icon.className = 'flow-choice-icon';
    icon.setAttribute('aria-hidden', 'true');
    icon.innerHTML = choiceIcon(label);
    const text = document.createElement('span');
    text.className = 'flow-choice-label';
    text.textContent = label;
    const check = document.createElement('span');
    check.className = 'flow-choice-check';
    check.textContent = '✓';
    check.setAttribute('aria-hidden', 'true');
    button.append(icon, text, check);
    button.disabled = busy;
    button.addEventListener('click', () => {
      if (label === VISIT_CHECK_LABEL) {
        showVisitHint();
        return;
      }
      pendingChoiceLabel = cleanChoiceLabel(label);
      button.classList.add('is-selected');
      button.setAttribute('aria-pressed', 'true');
      button.disabled = true;
      send(label);
    });
    return button;
  }

  function buildBatchActions(buttons) {
    const wrap = el('div', undefined, 'batch-actions');
    const labels = (buttons || []).map((item) => String(item).replace(/^✓\s*/, '')).filter(Boolean);
    const primary = labels.find((label) => isNextPageLabel(label) || label === VISIT_CHECK_LABEL) || '';
    const rest = labels.filter((label) => label !== primary);
    if (primary) {
      wrap.append(el('p', 'اگه خونه‌ای به دلت نشست، روی «پسندیدم» بزن ❤️', 'batch-actions-hint'));
      wrap.append(makeBatchButton(primary, true));
    }
    if (rest.length) {
      const row = el('div', undefined, 'batch-secondary-row');
      rest.forEach((label) => row.append(makeBatchButton(label, false)));
      wrap.append(row);
    }
    return wrap;
  }

  // Static outline paths only. All listing data is inserted as text.
  const outlines = {
    share: 'M12 3v13m0-13L8 7m4-4 4 4M5 12v9h14v-9',
    door: 'M3 21V3h18v18M6 21V6h12v15M14 14h1M2 21h20',
    compass: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M16 8l-3 5-5 3 3-5z',
    floors: 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
    bed: 'M2 20v-7q0-2 2-2h16q2 0 2 2v7M2 17h20M4 11V5h16v6M7 11V8h4v3m2 0V8h4v3',
    lift: 'M3 8h18v14H3zM12 8v14M7 6V1m-2 2 2-2 2 2m8-2v5m-2-2 2 2 2-2',
    car: 'M2 18v-6l3-2 2-6h10l2 6 3 2v6zM5 10h14M5 14h2m10 0h2M4 18v3h3v-3m10 0v3h3v-3',
    box: 'M2 7l10-5 10 5v10l-10 5-10-5zM2 7l10 5 10-5M12 12v10M7 5l10 5',
    heart: 'M12 21 3 12C-2 5 7 0 12 6c5-6 14-1 9 6z',
    visit: 'M3 5h18v16H3zM7 3v4m10-4v4M3 10h18m-9 3v5m-2.5-2.5h5',
    doc: 'M4 2h11l5 5v15H4zM15 2v6h5M8 12h8m-8 4h8',
    photo: 'M4 8h3l2-2.5h6L17 8h3v11H4zM12 10.4a3.1 3.1 0 1 0 0 6.2 3.1 3.1 0 0 0 0-6.2z',
    next: 'M22 12H2m7-7-7 7 7 7',
    pin: 'M12 21s7-6.2 7-11a7 7 0 1 0-14 0c0 4.8 7 11 7 11zM12 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z',
    ruler: 'M3 16 16 3l5 5L8 21zM7 12l2 2m2-6 2 2m2-6 2 2',
    wallet: 'M3 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v2h-4a3 3 0 0 0 0 6h4v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM15 12h6',
    clock: 'M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18zM12 7v5l3 2',
    pencil: 'M4 20h4L20 8l-4-4L4 16zM14 6l4 4',
    trash: 'M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 11v6m4-6v6',
    shareNodes: 'M15 5a3 3 0 1 0 0 .01M6 12a3 3 0 1 0 0 .01M15 19a3 3 0 1 0 0 .01M8.6 10.6l5.2-3.2M8.6 13.4l5.2 3.2',
    sparkles: 'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9zM5 15l.8 1.8L7.6 18l-1.8.8L5 21l-.8-2.2L2.4 18l1.8-.8z',
    building: 'M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M16 9h2a2 2 0 0 1 2 2v10M2 21h20M8 7h2m-2 4h2m-2 4h2m4-8h.01m0 4h.01m0 4h.01',
    home: 'M3 10.5 12 3l9 7.5M5 9.5V21h14V9.5M9.5 21v-6h5v6',
    store: 'M3 9l1.5-5h15L21 9M4 9v11h16V9M3 9h18M9 20v-5h6v5',
    villa: 'M3 21h18M5 21V10l7-5 7 5v11M9 21v-4h6v4M9 12h6',
    chevron: 'M6 9l6 6 6-6',
    flame: 'M12 21.6c3.2 0 5.8-2.4 5.8-5.4 0-2.6-1.6-4-2.6-5.6-.7 1.1-1.3 1.7-2 2-.1-2.5-1.4-5.4-4-7.4.3 2.2-.5 3.7-1.7 5.2-1 1.3-1.5 2.6-1.5 4.2 0 3.4 2.8 7 6 7z',
    star: 'M12 3.6l2.6 5.4 5.9.8-4.3 4.1 1.1 5.9L12 17l-5.3 2.8 1.1-5.9-4.3-4.1 5.9-.8z',
    trophy: 'M8 4h8v4.4a4 4 0 0 1-8 0zM8 5.6H5.3A2.7 2.7 0 0 0 8 10.1M16 5.6h2.7A2.7 2.7 0 0 1 16 10.1M12 12.4V16m-2.6 4h5.2M9.6 16h4.8l.5 2.6H9.1z',
    crown: 'M4 18 5.3 7.4l4.2 4.2L12 5.2l2.5 6.4 4.2-4.2L20 18zM5.4 20.8h13.2',
    gem: 'M7.6 4h8.8L21 9.6 12 20.4 3 9.6zM3 9.6h18M12 20.4 9.2 9.6 11.2 4m1.6 0 2 5.6-2 10.8',
    layers: 'M12 3.2 3.2 7.6 12 12l8.8-4.4zM3.2 12.4 12 16.8l8.8-4.4M3.2 16.8 12 21.2l8.8-4.4',
    list: 'M8.6 6.4h11.8M8.6 12h11.8M8.6 17.6h11.8M4 6.4h.01M4 12h.01M4 17.6h.01'
  };

  function icon(key) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', outlines[key]);
    svg.append(path);
    return svg;
  }

  // مشخصات کارت اگر در خانه جا نشود یا بشکند، خودکار کوچک می‌شود؛
  // اندازه ثابت نیست، تا در هر عرضی یک خط بماند.
  function fitListingFacts(root) {
    const cells = Array.from((root || document).querySelectorAll(
      '.property-card .listing-primary > span, .property-card .listing-meta > span, #property-lightbox #gallery-summary .listing-primary > span'));
    // هر ردیف جدا اندازه‌گیری می‌شود تا اندازه‌ها بین کارت و دیالوگ قاطی نشوند.
    const rows = new Map();
    cells.forEach((cell) => {
      const parent = cell.parentElement;
      if (!rows.has(parent)) rows.set(parent, []);
      rows.get(parent).push(cell);
    });
    rows.forEach((group) => {
      // خانه‌های پرمتن کمی پهن‌تر می‌شوند تا فونت لازم نباشد خیلی کوچک شود.
      const lengths = group.map((cell) => cell.textContent.trim().length);
      const longest = Math.max(1, ...lengths);
      group.forEach((cell, index) => {
        cell.style.flexGrow = String(Math.max(1, Math.min(2, lengths[index] / longest + .35)));
      });
      group.forEach((cell) => {
        cell.style.fontSize = '';
        const base = parseFloat(getComputedStyle(cell).fontSize);
        if (!base || !cell.clientWidth) return;
        let size = base;
        let guard = 0;
        while (cell.scrollWidth > cell.clientWidth + 1 && size > 9 && guard < 60) {
          size -= 0.4;
          cell.style.fontSize = size.toFixed(2) + 'px';
          guard += 1;
        }
      });
    });
  }

  let fitFactsTimer = 0;
  window.addEventListener('resize', () => {
    clearTimeout(fitFactsTimer);
    fitFactsTimer = window.setTimeout(() => {
      fitListingFacts(document);
      document.querySelectorAll('.campaign-card').forEach(fitCampaignFacts);
    }, 180);
  });
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => fitListingFacts(document)).catch(() => {});
  }

  function factRow(parent, kind, entries) {
    const row = el('div', undefined, kind);
    entries.forEach(([key, value]) => {
      if (!value || /^(?:null|undefined|[a-zA-Z_]+)$/i.test(String(value).trim())) return;
      const cell = el('span', faDigits(value));
      if (key) cell.prepend(icon(key));
      row.append(cell);
    });
    if (row.childElementCount) parent.append(row);
  }

  function listingFloor(card) {
    const raw = card.floor_text || (card.floor != null && card.floor !== '' ? 'طبقه ' + card.floor : '');
    const floor = String(raw).trim();
    return floor && card.total_floors && !floor.includes('از') ? floor + ' از ' + card.total_floors : floor;
  }

  function listingOverlay(card, media, body) {
    const stack = el('div', undefined, 'listing-stack');
    let title = faDigits(card.title || 'آگهی ملکی').replace(/مسکونی/g, '').replace(/\s{2,}/g, ' ').trim();
    if (card.space && !title.includes('متر') && !title.includes(faDigits(card.space))) {
      title += ' ' + faDigits(card.space) + ' متری';
    }
    const location = faDigits(cardLocation(card));
    media.append(el('div', location && !title.includes(location) ? title + ' ' + location : title, 'property-card-title'));
    const price = cardPriceText(card);
    if (price) {
      const line = el('div', undefined, 'property-card-price');
      const unit = price.match(/ (تومان|ریال)$/)?.[0] || '';
      line.append(el('bdi', price.slice(0, price.length - unit.length)), el('small', unit));
      stack.append(line);
    }
    if (['land_residential', 'shop'].includes(card.category_id)) {
      factRow(stack, 'listing-meta', cardSpecs(card).map(value => [null, value]));
    } else {
      const units = card.units_per_floor;
      const direction = card.direction || detailFactItems(card).find(f => f.name === 'direction')?.value;
      factRow(stack, 'listing-primary', [
        ['door', units && (Number(units) === 1 ? '۱ واحد در طبقه' : units + ' واحد در طبقه')],
        ['compass', direction],
        ['floors', listingFloor(card)],
        ['bed', card.rooms != null && card.rooms !== '' && card.rooms + ' خواب']
      ]);
      factRow(stack, 'listing-meta', [
        [null, card.year && 'ساخت ' + card.year], [null, card.build_type],
        [null, card.doc_type && String(card.doc_type).replace(/^(?!سند)/, 'سند ')]
      ]);
    }
    media.append(stack);
    const {items: confirmed, expanded} = cardAmenities(card);
    if (confirmed.length) {
      const row = el('div', undefined, 'listing-services');
      const visible = expanded ? confirmed : confirmed.slice(0, CARD_AMENITY_LIMIT);
      row.append(...visible.map((label) => el('span', label)));
      if (!expanded && confirmed.length > CARD_AMENITY_LIMIT) {
        const more = el('button', `+ ${faNum(confirmed.length - CARD_AMENITY_LIMIT)} امکان دیگر`, 'listing-services-more');
        more.type = 'button';
        more.setAttribute('aria-expanded', 'false');
        more.addEventListener('click', (event) => {
          event.stopPropagation();
          if (card.code) expandedAmenities.add(String(card.code));
          row.replaceChildren(...cardAmenities(card).items.map((label) => el('span', label)));
          window.requestAnimationFrame(() => fitListingFacts(document));
        });
        row.append(more);
      }
      body.prepend(row);
    }
  }

  const detailedCampaignCards = new WeakSet();
  async function completeCampaignCard(card, item, media, body) {
    if (detailedCampaignCards.has(card)) return;
    const status = el('span', 'در حال دریافت مشخصات…', 'campaign-facts-status');
    body.prepend(status);
    try {
      const details = await fetchPropertyDetails(card.code, {campaign: true});
      if (!item.isConnected || String(details.code) !== String(card.code)) return;
      for (const [key, value] of Object.entries(details)) {
        if (value != null && value !== '' && (!Array.isArray(value) || value.length)
            && !['images', 'thumbnails', 'liked', 'code'].includes(key)) card[key] = value;
      }
      detailedCampaignCards.add(card);
      status.remove();
      media.querySelectorAll('.property-card-title, .listing-stack').forEach(node => node.remove());
      body.querySelector('.listing-services')?.remove();
      listingOverlay(card, media, body);
      requestAnimationFrame(() => fitListingFacts(item));
    } catch {
      const retry = makeRetryButton('دریافت دوباره مشخصات');
      retry.onclick = () => {
        retry.remove();
        void completeCampaignCard(card, item, media, body);
      };
      status.replaceWith(retry);
    }
  }

  function sharedAdUrl(code) {
    const clean = String(code || '').trim();
    if (!/^[0-9]{1,32}$/.test(clean)) return '';
    const base = location.pathname.replace(/\/(?:organization|s\/[^/]+|a\/[^/]+)\/?$/, '');
    return location.origin + base + '/a/' + encodeURIComponent(clean);
  }

  async function shareProperty(card, sourceButton) {
    const url = sharedAdUrl(card && card.code);
    if (!url) { notice('کد این آگهی در دسترس نیست.'); return; }
    const title = String((card && (card.title || displayPropertyTitle(card))) || 'آگهی ملکی').trim();
    const area = card ? cardLocation(card) : '';
    const price = card ? cardPriceText(card) : '';
    const parts = [title];
    if (area) parts.push(area);
    if (price) parts.push(price);
    const text = parts.filter(Boolean).join(' · ') + ' — ملک تبریز';
    const labelEl = sourceButton && sourceButton.querySelector('.share-btn-label');
    const original = labelEl ? labelEl.textContent : '';
    const done = (msg) => { if (labelEl) { labelEl.textContent = msg; window.setTimeout(() => { labelEl.textContent = original; }, 1800); } announce(msg); };
    if (navigator.share) {
      try { await navigator.share({title, text, url}); return; }
      catch (e) { if (e && e.name === 'AbortError') return; }
    }
    try {
      await navigator.clipboard.writeText(url);
      done('لینک آگهی کپی شد');
    } catch (e) {
      const ta = document.createElement('textarea');
      ta.value = url; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.append(ta); ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (_) {}
      ta.remove();
      if (ok) done('لینک آگهی کپی شد');
      else if (typeof window.prompt === 'function') window.prompt('لینک آگهی', url);
    }
  }

  async function ensureStoryAuth() {
    promptedPhone = '';
    return refreshStoryAccess(true, true);
  }

  function openStoryAuthDialog(prefilledPhone) {
    return new Promise((resolve) => {
      const dialog = $('story-auth-dialog');
      const codeRow = $('story-otp-row');
      const codeInput = $('story-code');
      const status = $('story-auth-status');
      const verifyBtn = $('story-verify-otp');
      const closeBtn = $('story-auth-close');
      if (!dialog) { resolve(false); return; }
      const phone = String(prefilledPhone || '').trim();
      const phoneDisplay = $('story-phone-display');
      if (phoneDisplay) phoneDisplay.textContent = phone;
      if (codeInput) codeInput.value = '';
      if (codeRow) codeRow.hidden = true;
      if (status) status.textContent = '';
      const resend = $('story-resend');
      let closed = false;
      const finish = (ok) => {
        closed = true;
        dialog.oncancel = null;
        verifyBtn.onclick = closeBtn.onclick = resend.onclick = null;
        dialog.close();
        resolve(ok);
      };
      dialog.oncancel = closeBtn.onclick = () => finish(false);
      const requestOtp = async () => {
        status.textContent = 'در حال ارسال کد به بله…';
        resend.disabled = true;
        try {
          const response = await api('story/otp/request', {method: 'POST', body: JSON.stringify({phone})});
          const data = await response.json();
          if (closed) return;
          if (data.status === 'needs_bale_connect') {
            status.textContent = 'اتصال بله را از طریق مدیر تکمیل کنید.';
            return;
          }
          codeRow.hidden = false;
          codeInput.focus();
          status.textContent = data.status === 'pending' ? 'کد قبلی را وارد کنید یا یک دقیقه دیگر تلاش کنید.' : 'کد به بله ارسال شد.';
        } catch (error) {
          if (!closed) status.textContent = error.message;
        } finally {
          if (!closed) resend.disabled = false;
        }
      };
      resend.onclick = requestOtp;
      verifyBtn.disabled = false;
      verifyBtn.onclick = async () => {
        const code = normalizeLookupCode(codeInput.value);
        if (code.length !== 4) { status.textContent = 'کد چهار رقمی را وارد کنید.'; return; }
        verifyBtn.disabled = true;
        try {
          await api('story/otp/verify', {method: 'POST', body: JSON.stringify({phone, code})});
          if (await refreshStoryAccess(true)) {
            if (!closed) finish(true);
          } else if (!closed) status.textContent = 'دسترسی تأیید نشد.';
        } catch (error) {
          if (!closed) status.textContent = error.message;
        } finally {
          if (!closed) verifyBtn.disabled = false;
        }
      };
      try { dialog.showModal(); } catch (e) { dialog.setAttribute('open', ''); }
      void requestOtp();
    });
  }

  // Story artwork is independent of the site's theme and viewport.
  const storyYield = () => new Promise(resolve => setTimeout(resolve, 16));

  async function storyImage(url) {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    let timer;
    try {
      img.src = url;
      await Promise.race([img.decode(), new Promise((_, reject) => {
        timer = setTimeout(() => { img.removeAttribute('src'); reject(new Error('مهلت دریافت عکس تمام شد.')); }, 14000);
      })]);
      return img;
    } finally { clearTimeout(timer); }
  }

  async function improveStoryPhoto(ctx, width, height) {
    const frame = ctx.getImageData(0, 0, width, height);
    const pixels = frame.data;
    let sum = 0, samples = 0;
    const original = pixels.slice();
    const light = i => .2126*original[i] + .7152*original[i+1] + .0722*original[i+2];
    for (let i = 0; i < pixels.length; i += 388) { sum += light(i); samples++; }
    // A bounded midtone lift, with a gentle shoulder for bright windows.
    const gain = Math.max(-18, Math.min(42, (137 - sum/samples)*.56));
    const stride = 4*width;
    for (let y = 1; y < height-1; y++) {
      if (y % 240 === 0) await storyYield();
      for (let i = y*stride+4, end = (y+1)*stride-4; i < end; i+=4) {
        const lum = light(i), t = lum/255;
        const edge = lum - (light(i-4)+light(i+4)+light(i-stride)+light(i+stride))/4;
        const sharp = Math.abs(edge) < 3 ? 0 : Math.max(-6, Math.min(6, edge*.38));
        const delta = gain*4*t*(1-t) + sharp;
        pixels[i] += delta; pixels[i+1] += delta; pixels[i+2] += delta;
      }
    }
    ctx.putImageData(frame, 0, 0);
  }

  function storyOptions(sources) {
    const dialog = el('dialog',undefined,'story-build story-options');
    dialog.setAttribute('aria-label','تنظیمات استوری');
    const form = el('form');
    form.method = 'dialog';
    form.append(el('strong','تنظیمات استوری'));
    const gallery = el('fieldset', undefined, 'story-photos');
    gallery.append(el('legend','انتخاب عکس استوری'));
    sources.forEach((url,index)=>{
      const tile = el('label');
      const radio = el('input');
      radio.type = 'radio';
      radio.name = 'photo';
      radio.value = String(index);
      radio.checked = index === 0;
      const image = el('img');
      image.alt = 'عکس ' + faDigits(index+1);
      image.loading = 'lazy';
      image.src = url.startsWith(MEDIA_PROXY_PATH)
        ? url.replace(/&w=[^&]*/g,'') + '&w=' + THUMB_IMAGE_WIDTH : url;
      tile.append(radio,image);
      gallery.append(tile);
    });
    form.append(gallery);
    function option(text) {
      const row = el('label');
      const input = el('input');
      input.type = 'checkbox';
      input.checked = true;
      row.append(input, text);
      form.append(row);
      return input;
    }
    const remove = option('حذف واترمارک');
    const enhance = option('افزایش کیفیت و تنظیم نور');
    form.append(el('p','اگر حذف تمیز ممکن نباشد، واترمارک حفظ می‌شود.'));
    const start = el('button','ساخت استوری');
    start.value = 'start';
    const cancel = el('button','انصراف');
    cancel.value = 'cancel';
    form.append(start, cancel);
    dialog.append(form);
    document.body.append(dialog);
    return new Promise(resolve => {
      dialog.onclose = () => {
        dialog.remove();
        resolve(dialog.returnValue === 'start' && {source:sources[form.elements.namedItem('photo').value], remove:remove.checked, enhance:enhance.checked});
      };
      dialog.showModal();
    });
  }

  async function preparedPhoto(url, options) {
    const src = new URL(url, location.href).searchParams.get('src');
    const params = new URLSearchParams({src, remove:options.remove, enhance:options.enhance});
    const controller = new AbortController();
    const timer = setTimeout(()=>controller.abort(), 40000);
    try {
      const response = await fetch('/ai-chat/story/photo?' + params, {
        method:'POST', headers, signal:controller.signal, cache:'no-store'
      });
      if (response.status === 204) return;
      if (response.status !== 200 || !response.headers.get('content-type')?.startsWith('image/png')) {
        throw new Error('story processing unavailable');
      }
      const blob = await response.blob();
      const data = await new Promise((resolve,reject)=>{
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
      });
      const image = await storyImage(data);
      options.removed = response.headers.get('X-Story-Removed') === '1';
      return image;
    } finally { clearTimeout(timer); }
  }

  async function storyArtwork(full, progress, options) {
    const url = options.source;
    let photo;
    if ((options.remove || options.enhance) && url.startsWith(MEDIA_PROXY_PATH)) {
      await progress(options.remove ? 'در حال بررسی واترمارک و پردازش عکس…' : 'در حال تنظیم نور و وضوح تصویر…');
      try {
        photo = await preparedPhoto(url, options);
      } catch {
        options.processingFailed = true;
        await progress('پردازش سرور کامل نشد. در حال آماده‌سازی نسخهٔ جایگزین…');
      }
    }
    const prepared = Boolean(photo);
    if (!photo) {
      await progress('در حال دریافت عکس انتخاب‌شده…');
      photo = await storyImage(url.startsWith(MEDIA_PROXY_PATH) ? url.replace(/&w=[^&]*/g, '') + '&w=story' : url);
    }
    await progress('در حال آماده‌سازی عکس…');
    const canvas = document.createElement('canvas');
    canvas.width = 1080; canvas.height = 1920;
    const ctx = canvas.getContext('2d', {willReadFrequently:true});
    ctx.imageSmoothingQuality = 'high';
    const scale = Math.max(1080/photo.naturalWidth,1920/photo.naturalHeight);
    const w = photo.naturalWidth*scale, h = photo.naturalHeight*scale;
    ctx.drawImage(photo,(1080-w)/2,(1920-h)/2,w,h);
    if (options.enhance && !prepared) await improveStoryPhoto(ctx,1080,1920);
    const finish = async () => {
      await progress('در حال آماده‌سازی تصویر برای دانلود…');
      const blob = await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
      if (!blob) throw new Error('خروجی تصویر آماده نشد.');
      return new Promise((resolve,reject)=>{
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
      });
    };
    ctx.textAlign='center'; ctx.textBaseline='middle'; ctx.direction='rtl';
    const white='#fff', gold='#eed9aa';
    function label(value,x,y,size,weight,maxWidth) {
      ctx.font=weight+' '+size+'px Vazirmatn, sans-serif';
      ctx.fillStyle=white;
      ctx.fillText(value,x,y,maxWidth);
    }
    // سه ویژگی اصلی آگهی (همان سه مورد طرح اصلی) برای هر دو طرح استوری.
    function storyFeatures(full) {
      const specs = cardSpecs(full);
      const house = full.category_id === 'house_courtyard';
      const villa = /ویلایی/.test(full.title || '');
      const primary = house ? [specs[0], Number(full.total_floors)>0 && full.total_floors+' طبقه',
        [villa && 'ویلایی',full.direction,/تریپلکس/.test(full.title || '') && 'تریپلکس'].filter(Boolean).join(' ')] : [];
      return [...new Set([...primary,...specs,full.direction,full.build_type,full.doc_type,
        ...buildGalleryAmenities(full)].filter(Boolean).map(s=>faDigits(String(s).trim())))].slice(0,3);
    }
    function drawStoryFeatures(features,y,pill) {
      if (!features.length) return;
      ctx.font='500 41px Vazirmatn';
      const sizes=features.map(s=>Math.min(390,ctx.measureText(s).width));
      const gap=58;
      const totalWidth=sizes.reduce((a,b)=>a+b,0)+gap*(features.length-1);
      let right=540+totalWidth/2;
      ctx.save(); ctx.translate(540,0);
      ctx.scale(Math.min(1,465/Math.max(1,right-540)),1);ctx.translate(-540,0);
      if (pill) {
        const padX=42, padY=22, half=totalWidth/2+padX;
        ctx.fillStyle='rgba(28, 12, 46, 0.55)';
        ctx.beginPath();
        if (typeof ctx.roundRect==='function') ctx.roundRect(540-half,y-41-padY,half*2,82+padY*2,38);
        else ctx.rect(540-half,y-41-padY,half*2,82+padY*2);
        ctx.fill();
      }
      features.forEach((s,i)=>{
        label(s,right-sizes[i]/2,y,41,500,sizes[i]);
        right-=sizes[i]+gap;
        if(i<features.length-1){ctx.fillStyle=gold;ctx.fillRect(right+gap/2,y-20,3,40);}
      });
      ctx.restore();
    }
    // طرح اختصاصی «fati» (شمارهٔ مجاز مشخص): عکس کامل‌صفحه با فریم شفاف
    // بنفش، لوگوی MELKETABRIZ و آیدی اینستاگرام؛ سه ویژگی اصلی آگهی نیز
    // در نوار شفاف میانه (زیر لوگو) با بستر نیمه‌شفاف برای خوانایی نوشته می‌شود.
    if (options.design === 'fati') {
      await progress('در حال چیدمان طرح استوری…');
      const [frame] = await Promise.all([
        storyImage('/static/media/ahmadi/story-frame-fati.png'),
        document.fonts.load('500 40px Vazirmatn','متر')
      ]);
      ctx.drawImage(frame,0,0,1080,1920);
      drawStoryFeatures(storyFeatures(full), 640, true);
      return finish();
    }
    await progress('در حال چیدمان عنوان، قیمت و امکانات…');
    const [frame] = await Promise.all([
      storyImage('/static/media/ahmadi/story-frame.png'),
      document.fonts.load('900 80px Vazirmatn','فروش'), document.fonts.load('500 40px Vazirmatn','متر')
    ]);
    const shade = ctx.createLinearGradient(0,0,0,1920);
    for (const [stop,opacity] of [[0,1],[.09,.92],[.2,.7],[.35,0],[.54,0],[.68,.64],[.79,.93],[1,1]]) {
      shade.addColorStop(stop,'rgba(3,24,51,'+opacity+')');
    }
    ctx.fillStyle=shade; ctx.fillRect(0,0,1080,1920);
    // Keep both supplied marks at their native resolution and leave room for the listing.
    ctx.drawImage(frame,0,282,1080,288,0,0,1080,288);
    ctx.drawImage(frame,0,1270,1080,650,0,1180,1080,650);
    const area = cardLocation(full);
    const house = full.category_id === 'house_courtyard';
    const kinds = {house_courtyard:'خانه',apartment:'آپارتمان',land_residential:'زمین مسکونی',shop:'مغازه'};
    const kind = Object.hasOwn(kinds,full.category_id) ? kinds[full.category_id] : '';
    const trade = String(full.title || '').match(/^(فروش|رهن و اجاره|اجاره|رهن)\s/)?.[1];
    let title = kind && trade && area ? trade+' '+kind : String(full.title || 'آگهی ملکی').trim();
    if (area && !title.includes(area) && title.length < 28) title += ' در ' + area;
    title = faDigits(title);
    ctx.font='900 78px Vazirmatn';
    if (ctx.measureText(title).width > 1050) {
      const words = title.split(/\s+/);
      let split = 1;
      while (split < words.length-1 && words.slice(0,split).join(' ').length < title.length/2-2) split++;
      label(words.slice(0,split).join(' '),540,285,58,900,930);
      label(words.slice(split).join(' '),540,354,58,900,930);
    } else label(title,540,313,78,900,940);
    drawStoryFeatures(storyFeatures(full), 438, false);
    const price=cardPriceText(full) || 'قیمت اعلام نشده';
    const unit=price.match(/\s+(تومان|ریال)$/)?.[1];
    if(unit){
      const amount=price.slice(0,-unit.length).trim();
      ctx.font='900 74px Vazirmatn';
      const width=Math.min(715,ctx.measureText(amount).width);
      ctx.font='500 38px Vazirmatn';
      const unitWidth=Math.min(160,ctx.measureText(unit).width);
      const gap=18;
      label(amount,540+(unitWidth+gap)/2,1322,74,900,width);
      label(unit,540-(width+gap)/2,1328,38,500,unitWidth);
    } else label(price,540,1322,66,900,920);
    return finish();
  }

  let buildingStory = false;
  async function createStory(card, cardEl) {
    if (buildingStory) return;
    buildingStory = true;
    const loading = el('dialog',undefined,'story-build');
    const status = el('p');
    status.setAttribute('role','status');
    loading.append(el('strong','ساخت استوری'),status);
    loading.addEventListener('cancel',e=>e.preventDefault());
    try {
      if (!(await ensureStoryAuth())) return;
      document.body.append(loading);
      status.textContent = 'در حال دریافت عکس‌های آگهی…';
      loading.showModal();
      const details = await fetchPropertyDetails(card.code).catch(() => null);
      const full = {...card};
      for (const [key, value] of Object.entries(details || {})) {
        if (value != null && value !== '' && (!Array.isArray(value) || value.length)) full[key] = value;
      }
      const urls = [...(Array.isArray(full.images) ? full.images : []),
        ...(Array.isArray(card.images) ? card.images : [])];
      const sources = [...new Set(urls.filter(Boolean).map(url=>mediaUrl(url)))];
      if (!sources.length) {
        const fallback = full.image_url || card.image_url || cardEl?.querySelector('img')?.src;
        if (!fallback) throw new Error('عکس آگهی موجود نیست');
        sources.push(mediaUrl(fallback));
      }
      loading.close();
      const options = await storyOptions(sources);
      if (!options) return;
      options.design = storyDesign;
      loading.showModal();
      const dataUrl = await storyArtwork(full,async text=>{
        status.textContent=text;
        await storyYield();
      },options);
      loading.close();
      showStoryPreview(card, dataUrl, options);
      void api('story/events',{method:'POST',body:JSON.stringify({property_code:String(card.code),action:'story_create',result:'success'})}).catch(()=>{});
    } catch (error) {
      notice('ساخت استوری انجام نشد. اتصال و عکس آگهی را بررسی و دوباره تلاش کنید.');
      void api('story/events',{method:'POST',body:JSON.stringify({property_code:String(card.code),action:'story_create',result:'failure'})}).catch(()=>{});
    } finally {
      loading.remove();
      buildingStory = false;
    }
  }

  // تبدیل data:image/png;base64,... به File برای ذخیره/اشتراک‌گذاری بومی
  function storyDataUrlToFile(dataUrl, filename) {
    const raw = String(dataUrl || '');
    const comma = raw.indexOf(',');
    const meta = comma >= 0 ? raw.slice(0, comma) : '';
    const base64 = comma >= 0 ? raw.slice(comma + 1) : raw;
    const mime = (meta.match(/^data:([^;]+)/) || [])[1] || 'image/png';
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new File([bytes], filename, {type: mime});
  }

  function isIOSDevice() {
    const ua = navigator.userAgent || '';
    const platform = navigator.platform || '';
    return /iPad|iPhone|iPod/.test(ua)
      || (platform === 'MacIntel' && navigator.maxTouchPoints > 1); // iPadOS در حالت دسکتاپ
  }

  // ذخیرهٔ تصویر استوری: در iOS، <a download> با data: URL معمولاً چیزی در «عکس‌ها» ذخیره
  // نمی‌کند؛ از شیت بومی اشتراک‌گذاری (ذخیره تصویر) و در نبود آن از باز کردن تصویر برای
  // نگه‌داشتن انگشت استفاده می‌شود. در سایر دستگاه‌ها همان دانلود معمولی با Blob URL است.
  async function saveStoryImage(dataUrl, filename, link) {
    const file = storyDataUrlToFile(dataUrl, filename);
    if (isIOSDevice() && typeof navigator.share === 'function') {
      let shareable = false;
      try {
        shareable = typeof navigator.canShare === 'function' && navigator.canShare({files: [file]});
      } catch (_) { shareable = false; }
      if (shareable) {
        try {
          await navigator.share({files: [file], title: filename});
          return;
        } catch (e) {
          if (e && e.name === 'AbortError') return; // کاربر اشتراک‌گذاری را لغو کرد
          // NotAllowedError / DataError / NotSupportedError → سراغ مسیر جایگزین می‌رویم
        }
      }
    }
    if (isIOSDevice()) {
      // در وب‌ویوهای داخل‌اپ (تلگرام/اینستاگرام) window.open اغلب مسدود است؛ ابتدا تلاش
      // می‌کنیم تصویر را در یک تب جدید باز کنیم تا لمس طولانی «ذخیره در عکس‌ها» کار کند.
      const blobUrl = URL.createObjectURL(file);
      let win = null;
      try { win = window.open(blobUrl, '_blank'); } catch (_) { win = null; }
      if (win) {
        notice('روی تصویر بازشده انگشت را نگه دارید و «ذخیره در عکس‌ها» را انتخاب کنید.');
        window.setTimeout(() => URL.revokeObjectURL(blobUrl), 60000);
        return;
      }
      URL.revokeObjectURL(blobUrl);
      notice('روی تصویر پیش‌نمایش بالا انگشت را نگه دارید و «ذخیره در عکس‌ها» را انتخاب کنید.');
      return;
    }
    const blobUrl = URL.createObjectURL(file);
    const a = link || document.createElement('a');
    a.href = blobUrl;
    a.download = filename;
    a.rel = 'noopener';
    if (!link) document.body.appendChild(a);
    a.click();
    if (!link) a.remove();
    window.setTimeout(() => URL.revokeObjectURL(blobUrl), 60000);
  }

  function showStoryPreview(card, dataUrl, options) {
    const overlay = el('div', undefined, 'story-preview-overlay');
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-labelledby', 'story-preview-title');
    const box = el('div', undefined, 'story-preview-card');
    const title = el('h2', 'استوری آماده شد', 'story-preview-title');
    title.id = 'story-preview-title';
    const subtitle = el('p', 'تصویر استوری را ذخیره کنید یا برای همین فایل لینک هوشمند بسازید.', 'story-preview-subtitle');
    if (options.remove && !options.removed) subtitle.textContent = 'حذف مطمئن واترمارک ممکن نشد. نسخهٔ بدون حذف را می‌بینید.';
    if (options.processingFailed) {
      subtitle.textContent = 'پردازش سرور کامل نشد. ' +
        (options.remove ? 'حذف واترمارک انجام نشد. ' : '') +
        (options.enhance ? 'نور تصویر در مرورگر تنظیم شد. ' : '') + 'دوباره تلاش کنید.';
    }
    box.append(title, subtitle);
    const img = document.createElement('img');
    img.src = dataUrl;
    img.alt = 'پیش‌نمایش تصویر استوری';
    img.className = 'story-preview-image';
    // در iOS می‌توان تصویر را لمس طولانی کرد و «ذخیره در عکس‌ها» را انتخاب کرد.
    img.setAttribute('draggable', 'false');
    box.appendChild(img);
    if (isIOSDevice()) {
      // در iOS، لینک دانلود مستقیم معمولاً در «عکس‌ها» ذخیره نمی‌شود؛ راهنمای کوتاه نشان می‌دهیم.
      const iosHint = el('p', 'در iPhone برای ذخیره: روی تصویر بالا انگشت را نگه دارید و «ذخیره در عکس‌ها» را بزنید، یا دکمهٔ «دریافت تصویر» را بزنید و در منوی اشتراک‌گذاری «ذخیره تصویر» را انتخاب کنید.', 'story-preview-ios-hint');
      box.appendChild(iosHint);
    }

    const descriptionLabel = el('label', 'توضیحات (اختیاری)', 'story-description-label');
    descriptionLabel.htmlFor = 'story-description';
    const descriptionInput = document.createElement('textarea');
    descriptionInput.id = 'story-description';
    descriptionInput.className = 'story-description-input';
    descriptionInput.placeholder = 'توضیحاتی که هنگام باز شدن لینک نمایش داده می‌شود؛ اگر خالی بماند چیزی نشان داده نخواهد شد.';
    descriptionInput.maxLength = 600;
    descriptionInput.rows = 3;
    box.append(descriptionLabel, descriptionInput);

    const mainView = el('div', undefined, 'story-preview-view');
    const downloadFile = 'story-' + String(card && card.code || 'card') + '.png';
    const download = document.createElement('a');
    download.href = dataUrl;
    download.download = downloadFile;
    download.className = 'story-preview-btn is-ghost story-preview-download';
    download.textContent = 'دریافت تصویر';
    download.onclick = (event) => {
      event.preventDefault();
      void saveStoryImage(dataUrl, downloadFile, download);
    };
    const actions = el('div', undefined, 'story-preview-actions');
    const normalBtn = el('button', 'ساخت لینک معمولی', 'story-preview-btn is-primary');
    normalBtn.type = 'button';
    const singleBtn = el('button', 'ساخت لینک فقط همین فایل', 'story-preview-btn is-secondary');
    singleBtn.type = 'button';
    const similarBtn = el('button', 'ساخت لینک همراه فایل‌های مشابه', 'story-preview-btn is-secondary');
    similarBtn.type = 'button';
    actions.append(normalBtn, singleBtn, similarBtn);
    const result = el('div', undefined, 'story-preview-result');
    result.setAttribute('role', 'status');
    mainView.append(download, actions, result);
    box.appendChild(mainView);

    const similarView = el('div', undefined, 'story-preview-view story-preview-similar');
    similarView.hidden = true;
    const similarTitle = el('h3', 'انتخاب فایل‌های مشابه', 'story-preview-section-title');
    const similarHint = el('p', 'کد آگهی را وارد کنید؛ حداکثر ۲۰ فایل. ترتیب نمایش همان ترتیب این فهرست است.', 'story-preview-subtitle');
    const addRow = el('div', undefined, 'story-similar-add');
    const input = document.createElement('input');
    input.className = 'story-similar-input';
    input.placeholder = 'کد آگهی';
    input.inputMode = 'numeric';
    input.setAttribute('aria-label', 'کد آگهی مشابه');
    const addBtn = el('button', 'افزودن', 'story-preview-btn is-primary story-similar-add-btn');
    addBtn.type = 'button';
    addRow.append(input, addBtn);
    const counter = el('div', undefined, 'story-similar-counter');
    const similarList = el('div', undefined, 'story-similar-list');
    const status = el('p', undefined, 'story-preview-status');
    status.setAttribute('role', 'alert');
    const similarResult = el('div', undefined, 'story-preview-result');
    similarResult.setAttribute('role', 'status');
    const similarActions = el('div', undefined, 'story-preview-actions');
    const createBtn = el('button', 'ساخت لینک', 'story-preview-btn is-primary');
    createBtn.type = 'button';
    const back = el('button', 'بازگشت', 'story-preview-btn is-ghost');
    back.type = 'button';
    similarActions.append(createBtn, back);
    similarView.append(similarTitle, similarHint, addRow, counter, similarList, status, similarResult, similarActions);
    box.appendChild(similarView);

    const close = el('button', 'بستن', 'story-preview-btn is-ghost story-preview-close');
    close.type = 'button';
    box.appendChild(close);
    overlay.appendChild(box);

    const onKey = (event) => { if (event.key === 'Escape') closeOverlay(); };
    const closeOverlay = () => {
      document.removeEventListener('keydown', onKey);
      overlay.remove();
    };
    close.onclick = closeOverlay;
    overlay.addEventListener('click', (event) => { if (event.target === overlay) closeOverlay(); });
    document.addEventListener('keydown', onKey);
    document.body.appendChild(overlay);
    close.focus({preventScroll: true});

    function renderLinkResult(container, url) {
      container.replaceChildren();
      container.classList.add('is-success');
      const label = el('span', 'لینک هوشمند ساخته شد', 'story-link-done-label');
      const row = el('div', undefined, 'story-link-output-row');
      const linkInput = document.createElement('input');
      linkInput.className = 'story-link-output';
      linkInput.value = url;
      linkInput.readOnly = true;
      linkInput.dir = 'ltr';
      linkInput.setAttribute('aria-label', 'لینک هوشمند');
      const copy = el('button', 'کپی لینک', 'story-preview-btn is-primary story-link-copy');
      copy.type = 'button';
      copy.onclick = async () => {
        try {
          await navigator.clipboard.writeText(url);
        } catch (e) {
          linkInput.select();
          try { document.execCommand('copy'); } catch (_) { /* ignore */ }
        }
        copy.textContent = 'کپی شد ✓';
        notice('لینک کپی شد.');
        window.setTimeout(() => { if (copy.isConnected) copy.textContent = 'کپی لینک'; }, 1800);
      };
      row.append(linkInput, copy);
      container.append(label, row);
    }

    async function createLink(linkType, similarCodes, container) {
      try {
        const response = await api('story-links', {
          method: 'POST', credentials: 'same-origin',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            primary_code: String(card && card.code || ''),
            link_type: linkType,
            similar_codes: similarCodes || [],
            description: descriptionInput.value.trim()
          })
        });
        const data = await response.json();
        if (!response.ok) { container.textContent = (data && data.detail) || 'خطا در ساخت لینک'; return false; }
        renderLinkResult(container, location.origin + data.url);
        return true;
      } catch (e) { container.textContent = 'خطا در ارتباط'; return false; }
    }

    normalBtn.onclick = async () => {
      if (normalBtn.disabled) return;
      normalBtn.disabled = true;
      normalBtn.textContent = 'در حال ساخت لینک…';
      result.classList.remove('is-success');
      result.textContent = '';
      try { await createLink('normal', [], result); }
      finally { normalBtn.disabled = false; normalBtn.textContent = 'ساخت لینک معمولی'; }
    };

    singleBtn.onclick = async () => {
      if (singleBtn.disabled) return;
      singleBtn.disabled = true;
      singleBtn.textContent = 'در حال ساخت لینک…';
      result.classList.remove('is-success');
      result.textContent = '';
      try { await createLink('single', [], result); }
      finally { singleBtn.disabled = false; singleBtn.textContent = 'ساخت لینک فقط همین فایل'; }
    };

    similarBtn.onclick = () => {
      mainView.hidden = true;
      similarView.hidden = false;
      img.hidden = true;
      status.textContent = '';
      input.focus();
    };
    back.onclick = () => {
      similarView.hidden = true;
      mainView.hidden = false;
      img.hidden = false;
    };

    const selected = []; // {code, card}
    function updateCounter() {
      counter.textContent = faNum(selected.length) + ' فایل از ۲۰ فایل';
    }
    function renderList() {
      similarList.replaceChildren();
      selected.forEach((item, idx) => {
        const row = el('div', undefined, 'story-similar-row');
        const image = item.card && (item.card.image || (Array.isArray(item.card.images) && item.card.images[0]));
        if (image) {
          const thumb = document.createElement('img');
          thumb.src = image;
          thumb.alt = '';
          thumb.className = 'story-similar-thumb';
          row.appendChild(thumb);
        }
        const info = el('div', undefined, 'story-similar-info');
        const name = el('b', (item.card && (item.card.title || displayPropertyTitle(item.card))) || ('کد ' + item.code));
        const meta = el('span', [item.code, cardPriceText(item.card), item.card && item.card.space].filter(Boolean).join(' · '));
        info.append(name, meta);
        row.appendChild(info);
        const controls = el('div', undefined, 'story-similar-actions');
        const up = el('button', '↑', 'story-similar-btn');
        up.type = 'button';
        up.disabled = idx === 0;
        up.title = 'انتقال به بالا';
        up.setAttribute('aria-label', 'انتقال به بالا');
        up.onclick = () => { if (idx > 0) { const t = selected[idx - 1]; selected[idx - 1] = selected[idx]; selected[idx] = t; renderList(); } };
        const down = el('button', '↓', 'story-similar-btn');
        down.type = 'button';
        down.disabled = idx === selected.length - 1;
        down.title = 'انتقال به پایین';
        down.setAttribute('aria-label', 'انتقال به پایین');
        down.onclick = () => { if (idx < selected.length - 1) { const t = selected[idx + 1]; selected[idx + 1] = selected[idx]; selected[idx] = t; renderList(); } };
        const remove = el('button', 'حذف', 'story-similar-btn is-danger is-remove');
        remove.type = 'button';
        remove.setAttribute('aria-label', 'حذف ' + item.code);
        remove.onclick = () => { selected.splice(idx, 1); renderList(); };
        controls.append(up, down, remove);
        row.appendChild(controls);
        similarList.appendChild(row);
      });
      updateCounter();
    }
    renderList();
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); addBtn.click(); }
    });
    addBtn.onclick = async () => {
      if (addBtn.disabled) return;
      if (selected.length >= 20) { status.textContent = 'حداکثر ۲۰ فایل مشابه مجاز است.'; return; }
      const code = normalizeLookupCode(input.value);
      if (!/^[0-9]{1,32}$/.test(code)) { status.textContent = 'کد آگهی نامعتبر است.'; return; }
      if (code === String(card && card.code)) { status.textContent = 'کد اصلی پذیرفته نمی‌شود.'; return; }
      if (selected.some(x => x.code === code)) { status.textContent = 'این کد قبلاً اضافه شده است.'; return; }
      status.textContent = '';
      addBtn.disabled = true;
      addBtn.textContent = 'در حال بررسی…';
      try {
        const response = await api('shared/' + encodeURIComponent(code));
        if (!response.ok) { status.textContent = 'آگهی نامعتبر یا منقضی است.'; return; }
        const payload = await response.json();
        if (!payload || payload.publication_state === 'unpublished') { status.textContent = 'آگهی نامعتبر یا منقضی است.'; return; }
        selected.push({code, card: payload});
        input.value = '';
        renderList();
        input.focus();
      } catch (e) {
        status.textContent = 'خطا در ارتباط؛ دوباره تلاش کنید.';
      } finally {
        addBtn.disabled = false;
        addBtn.textContent = 'افزودن';
      }
    };
    createBtn.onclick = async () => {
      if (createBtn.disabled) return;
      if (!selected.length) { status.textContent = 'حداقل یک فایل مشابه لازم است.'; return; }
      status.textContent = '';
      similarResult.classList.remove('is-success');
      similarResult.textContent = '';
      createBtn.disabled = true;
      createBtn.textContent = 'در حال ساخت لینک…';
      try { await createLink('similar', selected.map(x => x.code), similarResult); }
      finally { createBtn.disabled = false; createBtn.textContent = 'ساخت لینک'; }
    };
  }

  function sharedCodeFromLocation() {
    const fromPath = location.pathname.match(/\/a\/([0-9]{1,32})\/?$/);
    if (fromPath) return fromPath[1];
    try {
      const q = new URLSearchParams(location.search).get('ad');
      return q && /^[0-9]{1,32}$/.test(q) ? q : '';
    } catch (e) { return ''; }
  }

  function storyLinkFromLocation() {
    const fromPath = location.pathname.match(/\/s\/([A-Za-z0-9_-]{10,64})\/?$/);
    // 32-char lowercase hex is an owned public link (/ai-chat/s/<public_key>),
    // not a story smart link.
    if (fromPath && !/^[a-f0-9]{32}$/.test(fromPath[1])) return fromPath[1];
    try {
      const q = new URLSearchParams(location.search).get('story');
      return q && /^[A-Za-z0-9_-]{10,64}$/.test(q) ? q : '';
    } catch (e) { return ''; }
  }

  function campaignCodeFromLocation() {
    try {
      const q = new URLSearchParams(location.search).get('c') || new URLSearchParams(location.search).get('campaign');
      return q && /^[A-Za-z0-9_-]{6,40}$/.test(q) ? q : '';
    } catch (e) { return ''; }
  }

  async function adoptSharedCard(cardOrMessage) {
    const card = cardOrMessage && cardOrMessage.cards && cardOrMessage.cards[0] ? cardOrMessage.cards[0] : cardOrMessage;
    if (contactRequired || !card || !card.code) return;
    try {
      await api(`cards/${encodeURIComponent(card.code)}/adoption`, {method: 'POST'});
    } catch (e) { /* like/visit remain available in the normal chat flow */ }
  }

  async function ensureContactForSimilar(code) {
    if (!contactRequired) return true;
    const saved = readStoredContact();
    if (saved.name && saved.mobile) {
      try {
        await api('contact', {method: 'POST', body: JSON.stringify(saved)});
        storeContact(saved.name, saved.mobile);
        await load();
        if (!contactRequired) return true;
      } catch (e) { /* fall through to the dialog */ }
    }
    pendingSimilarCode = String(code || '');
    openContactDialog();
    return false;
  }

  function appendSimilarCard(code) {
    const card = sharedSimilarCards[sharedSimilarIndex];
    if (!card) return false;
    sharedSimilarIndex += 1;
    const msg = {id: 'shared-similar-' + code + '-' + card.code, role: 'assistant', content: '', cards: [card], _isSimilar: true, _similarCode: code};
    messages.push(msg);
    render(msg);
    const node = nodes.get(msg.id);
    const target = node && node.querySelector('.property-card');
    if (target) {
      target.focus?.({preventScroll: true});
      target.scrollIntoView({block: 'center', behavior: reduced.matches ? 'instant' : 'smooth'});
    }
    return true;
  }

  async function loadSimilarCards(code) {
    if (similarLoading) return;
    similarLoading = true;
    try {
      if (!(await ensureContactForSimilar(code))) return;
      const response = await api('shared-similar/' + encodeURIComponent(code));
      const data = await response.json();
      const cards = Array.isArray(data.cards) ? data.cards : [];
      sharedSimilarCards = cards;
      sharedSimilarIndex = 0;
      sharedSimilarCode = String(code);
      if (!cards.length) { notice('فایل مشابه دیگری پیدا نشد.'); return; }
      appendSimilarCard(code);
    } catch (error) {
      if (/contact_required|نام و شماره/.test(error.message || '')) {
        pendingSimilarCode = String(code || '');
        openContactDialog();
      } else {
        notice(error.message || 'فایل‌های مشابه در دسترس نیستند.');
      }
    } finally {
      similarLoading = false;
    }
  }

  function appendNextSimilar(code) {
    if (similarLoading) return;
    if (sharedSimilarCards.length && sharedSimilarIndex < sharedSimilarCards.length) {
      appendSimilarCard(code);
    } else if (sharedSimilarCards.length) {
      notice('همه فایل‌های مشابه را دیدی.');
    } else {
      void loadSimilarCards(code);
    }
  }

  async function openSharedAd(code) {
    const clean = String(code || '').trim();
    if (!/^[0-9]{1,32}$/.test(clean)) { finishDeepLink(); return; }
    try {
      const response = await api(`shared/${encodeURIComponent(clean)}`);
      const card = await response.json();
      if (!card || !card.code) throw new Error('این آگهی یافت نشد.');
      const message = {id: 'shared-ad-' + clean, role: 'assistant', content: '', cards: [card], _sharedAd: true, _similarCode: clean};
      sharedAdMessages.set(clean, message);
      sharedOnlyMode = true;
      sharedSimilarCode = clean;
      clearCardScrollSuppression();
      messages = [message];
      list.replaceChildren();
      nodes.clear();
      const node = el('article', undefined, 'message assistant shared-ad-message');
      node.dataset.id = message.id;
      const author = el('div', undefined, 'author');
      author.append(el('span', 'م', 'mini-mark'), el('span', 'دستیار مهندس احمدی'));
      node.append(author, el('div', undefined, 'content'));
      list.append(node);
      nodes.set(message.id, node);
      render(message);
      finishDeepLink();
      void adoptSharedCard(card);
      window.requestAnimationFrame(() => {
        const item = node.querySelector('.property-card');
        if (item) item.scrollIntoView({block: 'center', behavior: reduced.matches ? 'instant' : 'smooth'});
      });
    } catch (error) {
      notice(error.message || 'این آگهی در دسترس نیست.');
      finishDeepLink();
    }
  }

  async function openCampaign(id) {
    const clean = String(id || '').trim();
    if (!/^[A-Za-z0-9_-]{6,40}$/.test(clean)) { finishDeepLink(); return; }
    try {
      notice('در حال دریافت فایل‌های کمپین…');
      const response = await api(`c/${encodeURIComponent(clean)}/data`);
      notice('');
      const data = await response.json();
      let message;
      if (!data || !data.ok) {
        let text = 'در حال حاضر امکان نمایش فایل‌ها نیست؛ لطفاً بعداً دوباره تلاش کنید.';
        if (data && data.state === 'disabled') text = 'این کمپین در حال حاضر غیرفعال است.';
        else if (data && data.state === 'not_found') text = 'لینک کمپین معتبر نیست.';
        else if (data && data.state === 'unavailable') text = 'در حال حاضر امکان نمایش فایل‌ها نیست؛ لطفاً بعداً دوباره تلاش کنید.';
        message = {id: 'campaign-' + clean, role: 'assistant', content: text, _campaign: true, _campaignId: clean};
      } else {
        const title = data.title || 'فایل‌های پیشنهادی';
        const categoryLabel = data.category_label || '';
        const rows = Array.isArray(data.rows) ? data.rows : [];
        const count = faDigits(rows.length);
        if (!rows.length) {
          let text = 'فایلی برای نمایش آماده نیست.';
          if (data.cache_state === 'preparing') text = 'دریافت فایل‌های این کمپین در حال انجام است؛ چند دقیقه دیگر دوباره سر بزنید.';
          message = {id: 'campaign-' + clean, role: 'assistant', content: title + '\n' + text, _campaign: true, _campaignId: clean};
        } else {
          message = {
            id: 'campaign-' + clean, role: 'assistant',
            content: title + '\nفایل ' + faDigits(1) + ' از ' + count,
            cards: [rows[0]], _campaign: true, _campaignId: clean, _campaignTitle: title,
            _campaignCategory: categoryLabel,
            _campaignRows: rows, _campaignIndex: 0
          };
          void api(`c/${encodeURIComponent(clean)}/event`, {method: 'POST', body: JSON.stringify({event_type: 'view'})}).catch(() => {});
        }
      }
      campaignMessages.set(clean, message);
      campaignOnlyMode = true;
      follow = false;
      clearCardScrollSuppression();
      sync({messages: [message], contact_required: contactRequired, flow_enabled: scriptedFlowEnabled});
      area.scrollTop = 0;
      finishDeepLink();
    } catch (error) {
      notice(error.message || 'فایل‌های کمپین در دسترس نیست.');
      finishDeepLink();
    }
  }

  function storyActionButton(label, variant, onClick) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'story-action-btn' + (variant === 'primary' ? ' is-primary' : ' is-secondary');
    button.textContent = label;
    button.addEventListener('click', onClick);
    return button;
  }

  function storyAssistantNode(message) {
    const node = el('article', undefined, 'message assistant');
    node.dataset.id = message.id;
    const author = el('div', undefined, 'author');
    author.append(el('span', 'م', 'mini-mark'), el('span', 'دستیار مهندس احمدی'));
    node.append(author, el('div', undefined, 'content'));
    list.append(node);
    nodes.set(message.id, node);
    return node;
  }

  let afterStoryContact = null;
  let startingPurchase = false;
  function storyContact(action) {
    if (!contactRequired) return action();
    afterStoryContact = action;
    openContactDialog();
    const lead = contactDialog.querySelector('.contact-dialog-lead');
    if (lead) lead.textContent = 'برای ادامه، نام و شماره موبایلت را وارد کن.';
  }
  contactDialog?.addEventListener('cancel', () => { afterStoryContact = null; });

  function startStoryPurchase() {
    return storyContact(async () => {
      if (startingPurchase) return;
      startingPurchase = true;
      try {
        announce('در حال شروع جست‌وجوی خرید…');
        hideToast();
        if (scriptedFlowEnabled) await api('main-menu', {method:'POST', body:'{}'});
        sharedOnlyMode = false;
        window.history.replaceState(null, '', location.pathname.startsWith('/ai-chat/organization') ? '/ai-chat/organization' : '/ai-chat');
        await send('می‌خوام خرید انجام بدم');
      } catch (error) {
        notice(error.message || 'شروع خرید انجام نشد. دوباره تلاش کن.');
      } finally { startingPurchase = false; }
    });
  }

  function updateStoryNavigation() {
    const cards = messages.filter(m => (m._storyLink || m._storySimilar) && !m._storySingle && m.cards?.length);
    cards.forEach((m, index) => {
      const btn = nodes.get(m.id)?.querySelector('[data-story-next]');
      if (!btn) return;
      const next = cards[index+1];
      const similar = !next && m._storyLinkType === 'similar';
      btn.textContent = next ? 'فایل بعدی' : similar ? 'مشاهده فایل‌های مشابه' : 'شروع جست‌وجوی خرید';
      btn.onclick = () => {
        if (next) nodes.get(next.id)?.scrollIntoView({block:'start', behavior: reduced.matches ? 'instant' : 'smooth'});
        else if (similar) list.querySelector('[data-story-similar]')?.click();
        else void startStoryPurchase();
      };
    });
  }

  function storySimilarButton(label, clean, data) {
    const button = storyActionButton(label, 'primary', () => storyContact(async () => {
      if (button.disabled) return;
      button.disabled = true;
      button.textContent = 'در حال دریافت…';
      const first = list.querySelector('[data-story-next]');
      if (first) first.disabled = true;
      let codes = data.similar_codes || [];
      try {
        const response = await api('story-links/' + encodeURIComponent(clean));
        const latest = await response.json();
        if (Array.isArray(latest.similar_codes)) codes = latest.similar_codes;
      } catch (_) { /* use the initial link snapshot */ }
      const cards = await Promise.all([...new Set(codes)].map(async code => {
        try {
          const response = await api('shared/' + encodeURIComponent(code));
          const card = await response.json();
          if (card?.code && card.publication_state !== 'unpublished') return card;
        } catch (_) { /* a single missing listing must not hide the rest */ }
      }));
      if (!button.isConnected || storyLinkFromLocation() !== clean) return;
      let firstNode;
      for (const card of cards.filter(Boolean)) {
        const m = {id:'story-similar-'+clean+'-'+card.code, role:'assistant', content:'', cards:[card], _storySimilar:true};
        messages.push(m);
        const n = storyAssistantNode(m);
        render(m);
        void adoptSharedCard(card);
        if (!firstNode) firstNode = n;
      }
      if (first) first.disabled = false;
      button.disabled = Boolean(firstNode);
      button.textContent = firstNode ? 'فایل‌های مشابه نمایش داده شد' : 'فایل مشابهی دریافت نشد؛ تلاش دوباره';
      updateStoryNavigation();
      firstNode?.scrollIntoView({block:'start', behavior: reduced.matches ? 'instant' : 'smooth'});
    }));
    button.dataset.storySimilar = 'true';
    return button;
  }

  function showStoryLinkError(id, text) {
    messages = [];
    list.replaceChildren();
    nodes.clear();
    const message = {id: 'story-error-' + id, role: 'assistant', content: text || 'این لینک در دسترس نیست.', _storyLinkError: true};
    messages = [message];
    const node = storyAssistantNode(message);
    render(message);
    const content = node.querySelector('.content');
    const actions = el('div', undefined, 'story-actions');
    actions.append(storyActionButton('شروع گفت‌وگو', 'primary', startStoryPurchase));
    content.appendChild(actions);
    message._actions = actions;
    follow = true;
    if (area) area.scrollTop = 0;
    finishDeepLink();
  }

  async function openStoryLink(id) {
    const clean = String(id || '').trim();
    if (!/^[A-Za-z0-9_-]{10,64}$/.test(clean)) { finishDeepLink(); return; }
    try {
      const response = await api('story-links/' + encodeURIComponent(clean));
      const data = await response.json();
      if (!data) throw new Error('لینک معتبر نیست.');
      if (data.expired && !data.card) {
        const similarCodes = Array.isArray(data.similar_codes) ? data.similar_codes : [];
        const expiredMessage = {id: 'story-expired-' + clean, role: 'assistant', content: 'این ملک در حال حاضر در دسترس نیست، اما می‌تونم برای پیدا کردن خونه‌ای مشابه کمکت کنم.', _storyLink: true};
        messages = [expiredMessage];
        list.replaceChildren();
        nodes.clear();
        const node = storyAssistantNode(expiredMessage);
        render(expiredMessage);
        const content = node.querySelector('.content');
        const actions = el('div', undefined, 'story-actions');
        if (similarCodes.length) {
          actions.appendChild(storySimilarButton('مشاهده فایل‌های مشابه', clean, data));
        }
        actions.appendChild(storyActionButton('شروع جست‌وجوی ملک', similarCodes.length ? 'secondary' : 'primary', startStoryPurchase));
        content.appendChild(actions);
        expiredMessage._actions = actions;
        follow = true;
        if (area) area.scrollTop = 0;
        finishDeepLink();
        return;
      }
      const isSingle = data.link_type === 'single';
      document.body.classList.toggle('story-single-mode', isSingle);
      const message = {
        id: 'story-link-' + clean, role: 'assistant',
        content: String(data.description || ''),
        cards: [data.card], _storyLink: true, _storyLinkType: data.link_type,
        _storySingle: isSingle
      };
      messages = [message];
      list.replaceChildren();
      nodes.clear();
      const node = el('article', undefined, 'message assistant shared-ad-message');
      node.dataset.id = message.id;
      const author = el('div', undefined, 'author');
      author.append(el('span', 'م', 'mini-mark'), el('span', 'دستیار مهندس احمدی'));
      node.append(author, el('div', undefined, 'content'));
      list.append(node);
      nodes.set(message.id, node);
      render(message);
      void adoptSharedCard(data.card);
      if (!isSingle) {
        // Single-file links stop here: only the chosen listing and its card buttons.
        const followId = 'story-follow-' + clean;
      const followText = data.link_type === 'similar'
        ? 'چند تا خونه مشابه این مورد هم برات در نظر گرفتیم که شاید بیشتر به سلیقه‌ات بخوره. دوست داری اون‌ها رو هم ببینی؟'
        : 'این خونه به چیزی که دنبالش هستی نزدیکه؟';
      const followMessage = {id: followId, role: 'assistant', content: followText, _storyLink: true};
      messages.push(followMessage);
      const node2 = el('article', undefined, 'message assistant');
      node2.dataset.id = followMessage.id;
      const author2 = el('div', undefined, 'author');
      author2.append(el('span', 'م', 'mini-mark'), el('span', 'دستیار مهندس احمدی'));
      node2.append(author2, el('div', undefined, 'content'));
      list.append(node2);
      nodes.set(followMessage.id, node2);
      render(followMessage);
      const content = node2.querySelector('.content');
      const actions = el('div', undefined, 'story-actions');
      if (data.link_type === 'similar') {
        actions.append(
          storySimilarButton('بله، فایل‌های مشابه رو ببینم', clean, data),
          storyActionButton('می‌خوام جست‌وجوی خودم رو انجام بدم', 'secondary', startStoryPurchase)
        );
      } else {
        actions.append(
          storyActionButton('می‌خوام بازدید کنم', 'primary', () => storyContact(async () => {
            await adoptSharedCard(data.card);
            openVisitDialog(data.card);
          })),
          storyActionButton('دوست دارم خونه‌های دیگه‌ای هم ببینم', 'secondary', startStoryPurchase),
          storyActionButton('دنبال یه خونه متفاوت هستم', 'secondary', startStoryPurchase)
        );
      }
      content.appendChild(actions);
      followMessage._actions = actions;
      }
      follow = true;
      finishDeepLink();
      window.requestAnimationFrame(() => {
        const item = node.querySelector('.property-card');
        if (item) item.scrollIntoView({block: 'start', behavior: reduced.matches ? 'instant' : 'smooth'});
      });
    } catch (error) {
      showStoryLinkError(clean, error.message || 'این لینک در دسترس نیست.');
    }
  }

  function renderPropertyCards(article, message) {
    const oldCards = article.querySelector('.property-cards');
    const oldLoading = article.querySelector('.next-page-loading');
    const oldEnd = article.querySelector('.results-end-note');
    const oldActions = article.querySelector('.batch-actions');

    if (!Array.isArray(message.cards) || !message.cards.length) {
      if (oldCards) oldCards.remove();
      if (oldLoading) oldLoading.remove();
      if (oldEnd) oldEnd.remove();
      if (oldActions) oldActions.remove();
      return;
    }

    if (oldCards) oldCards.remove();
    if (oldLoading) oldLoading.remove();
    if (oldEnd) oldEnd.remove();
    if (oldActions) oldActions.remove();

    const cards = el('div', undefined, 'property-cards');
    const noteByFirstCode = new Map();
    (message._segments || []).forEach((segment, index) => {
      if (index === 0 || !segment.note || !segment.codes || !segment.codes.length) return;
      noteByFirstCode.set(String(segment.codes[0]), segment.note);
    });
    const seen = new Set();
    let newIndex = 0;
    let renderedIndex = 0;

    message.cards.forEach((card) => {
      const key = String(card.code || '');
      if (key) {
        if (seen.has(key)) return;
        seen.add(key);
      }
      const item = el('article', undefined, 'property-card');
      item.tabIndex = -1;
      item.setAttribute('aria-label', `نمایش تصاویر و جزئیات ${card.title || 'آگهی ملکی'}`);
      if (key) item.dataset.cardCode = key;
      if (!key || !animatedResultCodes.has(key)) {
        item.classList.add('is-new');
        item.style.animationDelay = `${newIndex * 90}ms`;
        newIndex += 1;
        if (key) animatedResultCodes.add(key);
      }

      const images = getCardImages(card);
      const isFirstCard = renderedIndex === 0;
      renderedIndex += 1;
      const media = el('div', undefined, 'property-card-media');
      media.tabIndex = 0;
      media.setAttribute('role', 'button');
      media.setAttribute('aria-label', item.getAttribute('aria-label'));
      if (images.length) media.classList.add('is-media-loading');
      if (images.length) {
        const image = el('img');
        image.alt = card.title || 'تصویر آگهی ملک';
        image.decoding = 'async';
        image.sizes = '(max-width: 768px) 100vw, (max-width: 1200px) 50vw, 33vw';
        if (isFirstCard) {
          image.loading = 'eager';
          image.fetchPriority = 'high';
          image.setAttribute('fetchpriority', 'high');
        } else {
          image.loading = 'lazy';
        }
        // The full photo, shrunk by our server: the provider thumbnail is
        // small and looks soft on the card. It is only the fallback.
        const thumbUrl = String(getCardThumbnails(card, CARD_IMAGE_WIDTH)[0] || '');
        const mainUrl = String(getCardImages(card, CARD_IMAGE_WIDTH)[0] || '');
        const coverUrl = mainUrl || thumbUrl;
        const fallbackUrl = thumbUrl && mainUrl && mainUrl !== thumbUrl ? thumbUrl : '';
        let coverAutoRetries = 0;
        let coverManualRetries = 0;
        let coverUsingFallback = false;
        let coverRetryTimer = 0;
        const clearCoverRetry = () => {
          if (coverRetryTimer) {
            window.clearTimeout(coverRetryTimer);
            coverRetryTimer = 0;
          }
        };
        const showCoverError = () => {
          clearCoverRetry();
          media.classList.add('is-empty');
          media.classList.remove('is-media-loading');
          image.hidden = true;
          if (!media.querySelector('.no-image-label')) {
            const wrap = el('span', undefined, 'no-image-box');
            const retryBtn = makeRetryButton('تلاش دوباره');
            retryBtn.addEventListener('click', (event) => {
              event.stopPropagation();
              if (coverManualRetries >= 2) return;
              coverManualRetries += 1;
              coverAutoRetries = 0;
              coverUsingFallback = false;
              media.classList.remove('is-empty');
              media.classList.add('is-media-loading');
              wrap.remove();
              image.hidden = false;
              image.src = retryMediaUrl(coverUrl);
            });
            wrap.append(el('span', 'تصویر بارگذاری نشد', 'no-image-label'), retryBtn);
            media.append(wrap);
          }
        };
        const retryCover = () => {
          clearCoverRetry();
          if (coverAutoRetries < IMAGE_AUTO_RETRY_DELAYS.length) {
            const delay = IMAGE_AUTO_RETRY_DELAYS[coverAutoRetries];
            coverAutoRetries += 1;
            coverRetryTimer = window.setTimeout(() => {
              coverRetryTimer = 0;
              if (!image.isConnected) return;
              media.classList.add('is-media-loading');
              media.classList.remove('is-empty');
              image.hidden = false;
              image.src = retryMediaUrl(coverUsingFallback ? fallbackUrl : coverUrl);
            }, delay);
            return;
          }
          if (fallbackUrl && !coverUsingFallback) {
            coverUsingFallback = true;
            coverAutoRetries = 0;
            image.src = retryMediaUrl(fallbackUrl);
            return;
          }
          showCoverError();
        };
        image.addEventListener('load', () => {
          clearCoverRetry();
          image.classList.add('is-loaded');
          media.classList.remove('is-media-loading');
        });
        image.addEventListener('error', () => {
          if (!image.getAttribute('src')) return;
          retryCover();
        });
        image.src = coverUrl;
        if (image.complete && image.naturalWidth) {
          image.classList.add('is-loaded');
          media.classList.remove('is-media-loading');
        }
        const badge = el('span', undefined, 'photo-count');
        const badgeIcon = el('span', undefined, 'photo-count-icon');
        badgeIcon.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 8h3l2-2.5h6L17 8h3v11H4z"/><circle cx="12" cy="13" r="3.2"/></svg>';
        badge.append(badgeIcon, el('span', `${faNum(images.length)} عکس`));
        media.append(image, badge);
      } else {
        media.classList.add('is-empty');
        media.append(el('span', 'بدون تصویر', 'no-image-label'));
      }

      const body = el('div', undefined, 'property-card-body');
      if (message._campaign && !card.amenity_items?.length && card.amenities?.length) {
        card.amenity_items = card.amenities;
      }
      listingOverlay(card, media, body);
      if (message._campaign) void completeCampaignCard(card, item, media, body);
      const feedbackEl = el('p', 'عالی! ❤️ این انتخاب رو برای پیشنهادهای بعدی در نظر می‌گیرم.', 'like-feedback');
      feedbackEl.hidden = !card.liked;


      const actions = el('div', undefined, 'property-card-actions');
      const likeBtn = el('button', undefined, 'like-card-btn card-cta-tertiary');
      likeBtn.type = 'button';
      paintLikeButton(likeBtn, card);
      likeBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        toggleCardLike(card, likeBtn);
      });
      const visitBtn = el('button', undefined, 'visit-card-btn card-cta-primary');
      visitBtn.type = 'button';
      const paintVisit = () => {
        const requested = isCardSelected(card);
        visitBtn.replaceChildren(icon('visit'), requested ? 'درخواست بازدید ✓' : 'بازدید می‌خوام');
        visitBtn.classList.toggle('is-selected', requested);
        visitBtn.setAttribute('aria-pressed', String(requested));
      };
      paintVisit();
      visitBtn.addEventListener('click', (event) => {
        event.stopPropagation();
        openVisitDialog(card);
      });
      const hasPhotos = images.length > 0;
      const details = el('button', hasPhotos ? 'تصاویر و جزئیات' : 'جزئیات آگهی', 'listing-open');
      if (hasPhotos) details.prepend(icon('photo'));
      details.type = 'button';
      if (storyAccessAllowed) {
        const menuBtn = el('button', undefined, 'share-card-btn share-card-icon-btn card-menu-btn');
        menuBtn.type = 'button';
        menuBtn.setAttribute('aria-label', 'منوی آگهی');
        menuBtn.title = 'منو';
        menuBtn.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>';
        const cardMenu = el('div', undefined, 'card-action-menu');
        cardMenu.hidden = true;
        const shareItem = el('button', 'اشتراک‌گذاری', 'card-action-menu-item');
        const storyItem = el('button', 'ساخت استوری', 'card-action-menu-item');
        cardMenu.append(storyItem, shareItem);
        menuBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          const willOpen = cardMenu.hidden;
          document.querySelectorAll('.card-action-menu').forEach((m) => { m.hidden = true; });
          cardMenu.hidden = !willOpen;
        });
        storyItem.addEventListener('click', async (event) => {
          event.stopPropagation();
          cardMenu.hidden = true;
          storyItem.disabled = true;
          try { await createStory(card, item); }
          finally { storyItem.disabled = false; }
        });
        shareItem.addEventListener('click', (event) => {
          event.stopPropagation();
          cardMenu.hidden = true;
          shareProperty(card, shareItem);
        });
        media.append(menuBtn, cardMenu);
      } else {
        const shareBtn = el('button', undefined, 'share-card-btn share-card-icon-btn');
        shareBtn.type = 'button';
        shareBtn.setAttribute('aria-label', 'اشتراک‌گذاری');
        shareBtn.title = 'اشتراک‌گذاری';
        shareBtn.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8"/><polyline points="16 6 12 2 8 6"/><line x1="12" y1="2" x2="12" y2="15"/></svg>';
        shareBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          shareProperty(card, shareBtn);
        });
        media.append(shareBtn);
      }
      actions.append(details);
      const hasNextProperty = !message._exhausted && Array.isArray(message._buttons)
        && message._buttons.some((label) => String(label).replace(/^✓\s*/, '') === NEXT_PROPERTY_LABEL)
        && renderedIndex === message.cards.length;
      const nextBtn = el('button', 'فایل بعدی', hasNextProperty ? 'next-property-btn card-cta-secondary' : 'listing-jump');
      nextBtn.type = 'button';
      nextBtn.append(icon('next'));
      if (hasNextProperty) {
        nextBtn.disabled = busy;
        nextBtn.onclick = () => {
          if (busy || nextBtn.disabled) return;
          nextBtn.disabled = true;
          // The reply adds one more card to the run; scroll to that card,
          // not to the top of the page.
          pendingNextCardScroll = true;
          send(NEXT_PROPERTY_LABEL);
        };
      } else {
        nextBtn.onclick = () => {
          const siblings = [...cards.querySelectorAll('.property-card')];
          const next = siblings[siblings.indexOf(item) + 1];
          next?.focus({preventScroll: true});
          next?.scrollIntoView({block: 'center', behavior: reduced.matches ? 'instant' : 'smooth'});
        };
      }
      if (message._isSimilar) {
        nextBtn.className = 'next-property-btn similar-next-btn';
        nextBtn.replaceChildren('فایل بعدی');
        nextBtn.onclick = () => appendNextSimilar(message._similarCode || sharedSimilarCode);
      }
      actions.append(nextBtn);
      const secondRow = el('div', undefined, 'property-card-actions property-card-actions-second');
      secondRow.append(likeBtn, visitBtn);
      body.append(actions, secondRow, feedbackEl);
      item.append(media, body);
      const openGallery = (event) => showLightbox(getCardImages(card, GALLERY_IMAGE_WIDTH), 0, card, event.currentTarget);
      details.onclick = (event) => {
        if (hasPhotos) openGallery(event);
        else showLightbox([], 0, card, event.currentTarget);
      };
      if (hasPhotos) {
        media.onclick = openGallery;
        media.onkeydown = event => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            openGallery(event);
          }
        };
      } else {
        media.removeAttribute('role');
        media.removeAttribute('tabindex');
        media.setAttribute('aria-hidden', 'true');
      }
      const segmentNote = key ? noteByFirstCode.get(key) : '';
      if (segmentNote) {
        const noteEl = el('div', undefined, 'batch-note');
        noteEl.append(markdown(segmentNote));
        cards.append(noteEl);
      }
      cards.append(item);
    });

    const end = cards.querySelector('.property-card:last-child .listing-jump');
    if (end && (message._storyLink || message._storySimilar) && !message._storySingle) {
      end.className = 'next-property-btn';
      end.dataset.storyNext = 'true';
    } else if (end && message._campaign) {
      const campaignRows = Array.isArray(message._campaignRows) ? message._campaignRows : [];
      const campaignIndex = Number(message._campaignIndex || 0);
      const hasNextCampaignFile = campaignRows.length > campaignIndex + 1;
      end.className = 'next-property-btn';
      end.disabled = false;
      if (!hasNextCampaignFile) end.remove();
      {
        const start = el('button', 'شروع گفت‌وگوی جدید', 'campaign-start');
        start.type = 'button';
        start.append(icon('next'));
        cards.append(start);
        start.onclick = () => storyContact(async () => {
          if (start.disabled) return;
          start.disabled = true;
          try {
            await api('session', {method: 'DELETE'});
            location.replace('/ai-chat');
          } catch (error) {
            start.disabled = false;
            notice(error.message);
          }
        });
      }
      end.onclick = () => storyContact(() => {
        message._campaignIndex = campaignIndex + 1;
        // Campaign files accumulate like regular search results: keep every
        // previous card and append the next file at the end.
        message.cards = campaignRows.slice(0, campaignIndex + 2);
        message.content = (message._campaignTitle || 'فایل‌های پیشنهادی') + '\nفایل '
          + faDigits(campaignIndex + 2) + ' از ' + faDigits(campaignRows.length);
        render(message);
        const cardNodes = nodes.get(message.id)?.querySelectorAll('.property-card');
        const newestCard = cardNodes && cardNodes.length ? cardNodes[cardNodes.length - 1] : null;
        newestCard?.scrollIntoView({block: 'center', behavior: reduced.matches ? 'instant' : 'smooth'});
      });
    } else if (end && message._sharedAd) {
      end.disabled = false;
      end.className = 'next-property-btn similar-files-btn';
      end.replaceChildren('مشاهده فایل‌های مشابه');
      end.onclick = (event) => { event.stopPropagation(); void loadSimilarCards(message._similarCode || String(message.id).replace('shared-ad-', '')); };
      end.title = 'دیدن فایل‌های مشابه این آگهی';
    } else if (end && !message._isSimilar) {
      end.disabled = true;
      end.title = 'فایل دیگری در این مجموعه نیست';
      end.replaceChildren('پایان فایل‌ها');
    }
    article.append(cards);
    if (message._storyLink || message._storySimilar) updateStoryNavigation();
    window.requestAnimationFrame(() => fitListingFacts(cards));

    if (message._pageLoading) article.append(createNextPageLoading());
    if (message._exhausted) {
      article.append(el('p', message._endText || 'فعلاً همه فایل‌های متناسب با شرایطت رو دیدی.', 'results-end-note'));
    }
    if (!message._pageLoading && Array.isArray(message._buttons) && message._buttons.length) {
      const remaining = message._buttons.filter(label => String(label).replace(/^✓\s*/, '') !== NEXT_PROPERTY_LABEL);
      if (remaining.length) article.append(buildBatchActions(remaining));
    }

    const justCode = String(message._justAppendedCode || '');
    if (justCode && !revealedResultCodes.has(justCode)) {
      revealedResultCodes.add(justCode);
      const target = Array.from(cards.querySelectorAll('[data-card-code]'))
        .find((node) => node.dataset.cardCode === justCode);
      if (target && follow) {
        alignAppendedCard(justCode);
      }
    }
  }

  /* ---------------------------------------------------------
     انتخاب مناطق (Accordion پنج‌دسته‌ای داخل پیام منطقه)
     --------------------------------------------------------- */

  function applyRegionPayload(payload) {
    if (!payload || !Array.isArray(payload.categories) || !payload.categories.length) return;
    regionCategories = payload.categories;
    if (Array.isArray(payload.selected)) {
      regionSelected = payload.selected.filter((name) => regionCategories.some((cat) => cat.regions.includes(name)));
    }
    regionAnywhere = Boolean(payload.anywhere);
    regionStep = payload.step || null;
    if (Number.isInteger(payload.draft_seq)) {
      regionSyncToken = Math.max(regionSyncToken, payload.draft_seq);
    }
    if (!regionOpen) {
      const withSelection = regionCategories.find((cat) => cat.regions.some((name) => regionSelected.includes(name)));
      regionOpen = (withSelection || regionCategories[0]).name;
    }
  }

  async function refreshRegionState() {
    try {
      const response = await api('session');
      const data = await response.json();
      if (!data.region_selector) return;
      applyRegionPayload(data.region_selector);
      const box = document.querySelector('.region-selector:not(.is-static)');
      if (box) {
        for (const [id, node] of nodes) {
          if (node.contains(box)) {
            const message = messages.find((item) => item.id === id);
            if (message) renderRegionSelectorInto(box, message);
            break;
          }
        }
      }
    } catch (error) { /* local draft stays intact */ }
  }

  function syncRegionDraft() {
    const token = ++regionSyncToken;
    const snapshot = {regions: [...regionSelected], anywhere: regionAnywhere, seq: token};
    regionSyncPromise = (async () => {
      try {
        const response = await api('region-selection', {
          method: 'POST',
          body: JSON.stringify(snapshot)
        });
        const data = await response.json();
        if (token === regionSyncToken && Array.isArray(data.selected)) {
          regionSelected = data.selected;
          regionAnywhere = Boolean(data.anywhere);
        }
        return true;
      } catch (error) {
        return false;
      }
    })();
    return regionSyncPromise;
  }

  function regionCategoryNames() {
    return regionCategories
      ? regionCategories.map((cat) => cat.name)
      : Object.keys(REGION_UI_META);
  }

  function isRegionMessage(message) {
    if (!message || message.role !== 'assistant' || !Array.isArray(message.buttons) || !message.buttons.length) return false;
    const names = regionCategoryNames();
    return names.length >= 5 && names.every((name) => message.buttons.includes(name));
  }

  // Seller property-type question: the 12 categories render as a 2-column grid.
  function isSellTypeMessage(message) {
    if (!message || message.role !== 'assistant' || !Array.isArray(message.buttons)) return false;
    const prompt = String(message.content || '');
    return prompt.startsWith('چه ملکی رو برای فروش در نظر داری') && message.buttons.length >= 10;
  }

  function isLastAssistantMessage(message) {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === 'assistant') return messages[i].id === message.id;
    }
    return false;
  }

  // R05: جست‌وجوی محلی با نرمال‌سازی فارسی (ی/ي، ک/ك، نیم‌فاصله، اعراب، ارقام).
  function normalizeSearchText(value) {
    return String(value || '')
      .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
      .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
      .replace(/[ىي]/g, 'ی')
      .replace(/[كک]/g, 'ک')
      .replace(/[أإآا]/g, 'ا')
      .replace(/[ۀهة]/g, 'ه')
      .replace(/[\u064B-\u0652\u0670\u200c\u200f\u200e]/g, '')
      .replace(/\s+/g, ' ')
      .trim()
      .toLowerCase();
  }
  let regionQuery = '';

  function renderRegionStaticInto(box, message) {
    box.classList.add('is-static');
    box.replaceChildren();
    const head = el('div', undefined, 'region-selector-title-row');
    head.append(el('span', '📍 انتخاب مناطق', 'region-static-title'));
    box.append(head);
    const chosen = (message.buttons || []).filter((label) => label.startsWith('✓ ')).map((label) => label.slice(2));
    if (chosen.length) {
      // R06: خلاصهٔ تأییدشده نام‌ها + تعداد + «ویرایش» را نگه می‌دارد.
      head.append(el('span', `${faNum(chosen.length)} محله`, 'region-static-count'));
      const edit = el('button', 'ویرایش', 'region-btn-ghost region-static-edit');
      edit.type = 'button';
      edit.setAttribute('aria-label', 'ویرایش محله‌های انتخاب‌شده');
      edit.addEventListener('click', () => {
        regionSelected = chosen.slice();
        regionAnywhere = false;
        regionOpen = null;
        regionQuery = '';
        renderRegionSelectorInto(box, message);
      });
      head.append(edit);
      const chips = el('div', undefined, 'region-selection-chips');
      chosen.forEach((name) => chips.append(el('span', name, 'region-static-chip')));
      box.append(chips);
    } else {
      box.append(el('p', 'انتخاب مناطق در این مرحله انجام شد.', 'region-selection-empty'));
    }
  }

  function renderRegionSelectorInto(box, message) {
    if (!regionCategories || !regionCategories.length) return;
    box.classList.remove('is-static');
    box.setAttribute('aria-label', 'انتخاب مناطق');
    box.replaceChildren();
    const controlsDisabled = busy || contactRequired || regionConfirming;

    const title = el('h3', '📍 کدوم محله‌ها رو دوست داری؟', 'region-selector-title');
    const sub = el('p', 'دسته‌ها رو باز کن و محله‌ها رو تیک بزن. هر تعداد خواستی انتخاب کن.', 'region-selector-sub');
    const hint = el('p', undefined, 'region-hint');
    hint.innerHTML = '✓ با زدن روی هر محله <strong>پیام جدید ارسال نمی‌شود</strong>؛ همه انتخاب‌ها در همین کارت می‌مانند تا در آخر تأییدشان کنی.';
    box.append(title, sub, hint);

    const categoriesBox = el('div', undefined, 'region-categories');
    regionCategories.forEach((cat) => {
      const meta = REGION_UI_META[cat.name] || {icon: '◆', description: ''};
      const open = regionOpen === cat.name;
      const count = cat.regions.filter((name) => regionSelected.includes(name)).length;
      const categoryBox = el('div', undefined, `region-category${open ? ' is-active' : ''}`);

      const trigger = el('button', undefined, 'region-category-trigger');
      trigger.type = 'button';
      trigger.setAttribute('aria-expanded', open ? 'true' : 'false');
      trigger.disabled = controlsDisabled;
      const icon = el('span', meta.icon, 'region-cat-icon');
      icon.setAttribute('aria-hidden', 'true');
      const main = el('span', undefined, 'region-cat-main');
      const nameRow = el('span', undefined, 'region-cat-name');
      nameRow.append(document.createTextNode(cat.name));
      const total = el('span', `${faNum(cat.regions.length)} محله`, 'region-cat-total');
      nameRow.append(total);
      if (count) nameRow.append(el('span', `${faNum(count)} انتخاب`, 'region-cat-count'));
      const desc = el('span', meta.description, 'region-cat-desc');
      main.append(nameRow, desc);
      const chevron = el('span', '⌄', 'region-chevron');
      chevron.setAttribute('aria-hidden', 'true');
      trigger.append(icon, main, chevron);
      trigger.addEventListener('click', () => {
        regionOpen = regionOpen === cat.name ? null : cat.name;
        renderRegionSelectorInto(box, message);
      });
      categoryBox.append(trigger);

      if (open) {
        const listBox = el('div', undefined, 'region-list');
        cat.regions.forEach((name) => {
          const selected = regionSelected.includes(name);
          const button = el('button', undefined, `region-btn${selected ? ' is-selected' : ''}`);
          button.type = 'button';
          button.setAttribute('aria-pressed', selected ? 'true' : 'false');
          button.disabled = controlsDisabled;
          button.append(el('span', selected ? '✓' : '+', 'region-check'), document.createTextNode(name));
          button.addEventListener('click', () => {
            regionAnywhere = false;
            if (selected) regionSelected = regionSelected.filter((item) => item !== name);
            else regionSelected = [...regionSelected, name];
            renderRegionSelectorInto(box, message);
            syncRegionDraft();
          });
          listBox.append(button);
        });
        categoryBox.append(listBox);
      }
      categoriesBox.append(categoryBox);
    });
    box.append(categoriesBox);

    const selection = el('div', undefined, 'region-selection');
    const selectionTop = el('div', undefined, 'region-selection-top');
    selectionTop.append(el('span', 'محله‌های انتخاب‌شده'));
    selectionTop.append(el('span', regionAnywhere ? 'بدون محدودیت' : `${faNum(regionSelected.length)} محله`, 'region-selection-count'));
    const chips = el('div', undefined, 'region-selection-chips');
    if (regionAnywhere) {
      chips.append(el('span', 'جست‌وجو بدون محدودیت محله', 'region-selection-empty'));
    } else if (regionSelected.length) {
      regionSelected.forEach((name) => {
        const chip = el('button', undefined, 'region-selected-chip');
        chip.type = 'button';
        chip.setAttribute('aria-label', `حذف ${name}`);
        chip.disabled = controlsDisabled;
        chip.append(document.createTextNode(name), el('span', '×'));
        chip.addEventListener('click', () => {
          regionSelected = regionSelected.filter((item) => item !== name);
          renderRegionSelectorInto(box, message);
          syncRegionDraft();
        });
        chips.append(chip);
      });
    } else {
      chips.append(el('span', 'هنوز محله‌ای انتخاب نکردی.', 'region-selection-empty'));
    }
    selection.append(selectionTop, chips);
    box.append(selection);

    const anywhereLabel = el('label', undefined, 'region-anywhere');
    const anywhereInput = el('input');
    anywhereInput.type = 'checkbox';
    anywhereInput.checked = regionAnywhere;
    anywhereInput.disabled = controlsDisabled;
    anywhereInput.addEventListener('change', () => {
      regionAnywhere = anywhereInput.checked;
      if (regionAnywhere) regionSelected = [];
      renderRegionSelectorInto(box, message);
      syncRegionDraft();
    });
    anywhereLabel.append(anywhereInput, el('span', 'فرقی نمی‌کنه؛ خودت از همه محله‌ها پیشنهاد بده'));
    box.append(anywhereLabel);

    const actions = el('div', undefined, 'region-selector-actions');
    const confirmButton = el('button', REGION_CONFIRM_VIEW_TEXT, 'region-btn-primary');
    confirmButton.type = 'button';
    confirmButton.disabled = controlsDisabled;
    confirmButton.addEventListener('click', async () => {
      if (regionConfirming) return;
      const feedbackEl = box.querySelector('.region-feedback');
      if (!regionAnywhere && !regionSelected.length) {
        if (feedbackEl) feedbackEl.textContent = 'حداقل یک محله انتخاب کن یا گزینه «فرقی نمی‌کنه» رو بزن.';
        return;
      }
      if (feedbackEl) feedbackEl.textContent = '';
      regionConfirming = true;
      renderRegionSelectorInto(box, message);
      const synced = await syncRegionDraft();
      if (!synced) {
        regionConfirming = false;
        renderRegionSelectorInto(box, message);
        notice('انتخاب مناطق ثبت نشد؛ اتصال را بررسی کن و دوباره تلاش کن.');
        return;
      }
      if (!regionAnywhere && !regionSelected.length) {
        regionConfirming = false;
        renderRegionSelectorInto(box, message);
        return;
      }
      const label = regionAnywhere ? REGION_ANYWHERE_SEND_TEXT : REGION_CONFIRM_TEXT;
      await send(label);
      regionConfirming = false;
      regionSelected = [];
      regionAnywhere = false;
      regionOpen = null;
    });
    const clearButton = el('button', 'پاک کردن', 'region-btn-ghost');
    clearButton.type = 'button';
    clearButton.disabled = controlsDisabled;
    clearButton.addEventListener('click', () => {
      regionSelected = [];
      regionAnywhere = false;
      renderRegionSelectorInto(box, message);
      syncRegionDraft();
    });
    actions.append(confirmButton, clearButton);
    if ((message.buttons || []).includes('بازگشت')) {
      const backButton = el('button', 'بازگشت', 'region-btn-ghost');
      backButton.type = 'button';
      backButton.disabled = controlsDisabled;
      backButton.addEventListener('click', () => send('بازگشت'));
      actions.append(backButton);
    }
    box.append(actions);
    box.append(el('div', '', 'region-feedback'));
    box.querySelector('.region-feedback').setAttribute('role', 'status');
    box.querySelector('.region-feedback').setAttribute('aria-live', 'polite');
  }

  /* ---------------------------------------------------------
     انتخاب محدوده بودجه و متراژ (دو اسلایدر دوطرفه داخل پیام بودجه)
     --------------------------------------------------------- */

  const budgetClamp = (n, ceiling) => Math.max(0, Math.min(ceiling, Math.round(n)));
  const budgetParse = (s) => {
    const clean = String(s ?? '').replace(/[۰-۹]/g, (c) => String(c.charCodeAt(0) - 1776))
      .replace(/[٠-٩]/g, (c) => String(c.charCodeAt(0) - 1632)).replace(/[\s,٬،]/g, '');
    return /^\d+$/.test(clean) ? Number(clean) : null;
  };

  function applyBudgetPayload(payload) {
    if (!payload || typeof payload !== 'object') return;
    budgetRangeState = payload;
    if (Number.isInteger(payload.draft_seq)) {
      budgetSyncToken = Math.max(budgetSyncToken, payload.draft_seq);
    }
    if (payload.step === 'budget' && budgetDirty) return;
    const seed = (value, fallback, ceiling) => (Number.isInteger(value) ? budgetClamp(value, ceiling) : fallback);
    budgetValues = {
      priceMin: seed(payload.price_min_billion, budgetValues.priceMin, 300),
      priceMax: seed(payload.price_max_billion, budgetValues.priceMax, 300),
      areaMin: seed(payload.area_min, budgetValues.areaMin, 600),
      areaMax: seed(payload.area_max, budgetValues.areaMax, 600)
    };
    if (budgetValues.priceMin > budgetValues.priceMax) budgetValues.priceMax = budgetValues.priceMin;
    if (budgetValues.areaMin > budgetValues.areaMax) budgetValues.areaMax = budgetValues.areaMin;
  }

  async function refreshBudgetState() {
    try {
      const response = await api('session');
      const data = await response.json();
      if (!data.budget_range) return;
      applyBudgetPayload(data.budget_range);
      const box = document.querySelector('.budget-range-selector:not(.is-static)');
      if (box) {
        for (const [id, node] of nodes) {
          if (node.contains(box)) {
            const message = messages.find((item) => item.id === id);
            if (message) { drawBudgetRange(box); }
            return;
          }
        }
      }
      const last = [...messages].reverse().find((item) => item.role === 'assistant');
      if (last && nodes.has(last.id)) render(last);
    } catch (error) { /* local values stay intact */ }
  }

  function syncBudgetDraft() {
    const token = ++budgetSyncToken;
    const snapshot = {
      price_min_billion: budgetValues.priceMin,
      price_max_billion: budgetValues.priceMax,
      area_min: budgetValues.areaMin,
      area_max: budgetValues.areaMax,
      seq: token
    };
    budgetSyncPromise = (async () => {
      try {
        const response = await api('budget-range', {
          method: 'POST',
          body: JSON.stringify(snapshot)
        });
        const data = await response.json();
        if (token === budgetSyncToken) {
          applyBudgetPayload({...data, draft_seq: token});
        }
        return true;
      } catch (error) {
        return false;
      }
    })();
    return budgetSyncPromise;
  }

  function isBudgetMessage(message) {
    return Boolean(message && message.role === 'assistant' && Array.isArray(message.buttons)
      && message.buttons.includes('هنوز مشخص نیست')
      && budgetRangeState && budgetRangeState.step === 'budget');
  }

  function budgetDraw(box, skipFocusedText = false) {
    Object.entries(BUDGET_KIND_META).forEach(([kind, meta]) => {
      const min = budgetValues[meta.minKey];
      const max = budgetValues[meta.maxKey];
      const minInput = box.querySelector(`#br-${kind}-min`);
      const maxInput = box.querySelector(`#br-${kind}-max`);
      const fill = box.querySelector(`#br-${kind}-fill`);
      if (minInput) minInput.value = min;
      if (maxInput) maxInput.value = max;
      if (fill) {
        fill.style.right = `${min / meta.ceiling * 100}%`;
        fill.style.width = `${(max - min) / meta.ceiling * 100}%`;
      }
      ['min', 'max'].forEach((side) => {
        const textInput = box.querySelector(`#br-${kind}-${side}-text`);
        if (textInput && (!skipFocusedText || document.activeElement !== textInput)) {
          textInput.value = faNum(side === 'min' ? min : max);
        }
      });
      if (minInput) minInput.style.zIndex = min === max ? '5' : '4';
      if (maxInput) maxInput.style.zIndex = min === max ? '4' : '5';
      const summary = box.querySelector(`#br-${kind}-summary`);
      if (summary) summary.textContent = `${faNum(min)} تا ${faNum(max)} ${meta.unit}`;
    });
  }

  function budgetUpdateRange(box, kind, side, value) {
    const meta = BUDGET_KIND_META[kind];
    const n = budgetClamp(value, meta.ceiling);
    if (side === 'min') budgetValues[meta.minKey] = Math.min(n, budgetValues[meta.maxKey]);
    else budgetValues[meta.maxKey] = Math.max(n, budgetValues[meta.minKey]);
    budgetDirty = true;
    budgetDraw(box);
  }

  function budgetCommitText(box, kind, side, finalize = false) {
    const meta = BUDGET_KIND_META[kind];
    const input = box.querySelector(`#br-${kind}-${side}-text`);
    if (!input) return;
    const parsed = budgetParse(input.value);
    if (parsed === null) {
      if (finalize) budgetDraw(box);
      return;
    }
    const value = budgetClamp(parsed, meta.ceiling);
    if (side === 'min') {
      if (finalize && value > budgetValues[meta.maxKey]) budgetValues[meta.maxKey] = value;
      if (value <= budgetValues[meta.maxKey] || finalize) budgetValues[meta.minKey] = value;
    } else {
      if (finalize && value < budgetValues[meta.minKey]) budgetValues[meta.minKey] = value;
      if (value >= budgetValues[meta.minKey] || finalize) budgetValues[meta.maxKey] = value;
    }
    budgetDirty = true;
    budgetDraw(box, !finalize);
    if (finalize) syncBudgetDraft();
  }

  function renderBudgetStaticInto(box) {
    box.classList.add('is-static');
    box.replaceChildren();
    box.append(el('h3', '💰 محدوده بودجه و متراژ', 'br-static-title'));
    const line = el('p', undefined, 'br-static-summary');
    line.textContent = `بودجه: ${faNum(budgetValues.priceMin)} تا ${faNum(budgetValues.priceMax)} میلیارد تومان · متراژ: ${faNum(budgetValues.areaMin)} تا ${faNum(budgetValues.areaMax)} مترمربع`;
    box.append(line);
  }

  function renderBudgetSelectorInto(box, message) {
    box.classList.remove('is-static');
    box.setAttribute('aria-label', 'انتخاب محدوده بودجه و متراژ');
    box.replaceChildren();
    const controlsDisabled = busy || contactRequired || budgetConfirming;

    box.append(el('h3', 'چه محدوده‌ای مدنظرت هست؟', 'br-heading'));
    box.append(el('p', 'بازهٔ پیشنهادی پایین را می‌توانی با نوار یا عدد تغییر بدهی.', 'br-sub'));
    box.append(el('p', 'بازهٔ پیشنهادی — نه انتخاب قطعی تو', 'br-proposed-note'));

    const grid = el('div', undefined, 'br-grid');
    Object.entries(BUDGET_KIND_META).forEach(([kind, meta]) => {
      const card = el('section', undefined, 'br-card');
      card.setAttribute('aria-label', kind === 'price' ? 'بازه بودجه' : 'بازه متراژ');
      const head = el('div', undefined, 'br-cardhead');
      const label = el('div', undefined, 'br-label');
      label.append(el('span', meta.icon, 'br-ico'), document.createTextNode(meta.title));
      label.querySelector('.br-ico').setAttribute('aria-hidden', 'true');
      head.append(label, el('span', meta.pill, 'br-pill'));
      card.append(head);

      const fields = el('div', undefined, 'br-fields');
      ['min', 'max'].forEach((side) => {
        const isMin = side === 'min';
        const wrap = el('label', undefined, `br-numberbox ${isMin ? 'br-minimum' : 'br-maximum'}`);
        const fieldLabel = el('span', undefined, 'br-field-label');
        const marker = el('span', undefined, 'br-marker');
        marker.setAttribute('aria-hidden', 'true');
        fieldLabel.append(marker, document.createTextNode(isMin ? meta.minLabel : meta.maxLabel));
        const input = el('input');
        input.id = `br-${kind}-${side}-text`;
        input.type = 'text';
        input.setAttribute('inputmode', 'numeric');
        input.setAttribute('autocomplete', 'off');
        input.setAttribute('enterkeyhint', 'done');
        input.setAttribute('aria-label', isMin ? meta.minAria : meta.maxAria);
        input.disabled = controlsDisabled;
        input.addEventListener('focus', () => input.select());
        input.addEventListener('input', () => budgetCommitText(box, kind, side, false));
        input.addEventListener('blur', () => budgetCommitText(box, kind, side, true));
        input.addEventListener('keydown', (event) => {
          if (event.key === 'Enter') input.blur();
          if (event.key === 'Escape') { budgetDraw(box); input.blur(); }
        });
        const unit = el('span', meta.unit, 'br-unit');
        wrap.append(fieldLabel, input, unit);
        fields.append(wrap);
      });
      card.append(fields);

      const hint = el('div', undefined, 'br-edit-hint');
      hint.textContent = 'بازه پیشنهادی — با نوار یا عدد تغییرش بده';
      card.append(hint);
      if (kind === 'price') {
        const onlyMaxLabel = el('label', undefined, 'br-option');
        const onlyMaxInput = el('input'); onlyMaxInput.type = 'checkbox'; onlyMaxInput.checked = Boolean(budgetOnlyMax.price);
        onlyMaxInput.addEventListener('change', () => { budgetOnlyMax.price = onlyMaxInput.checked; if (onlyMaxInput.checked) budgetValues.priceMin = 0; budgetDirty = true; budgetDraw(box); syncBudgetDraft(); const cb = box.querySelector('.br-option input'); if (cb) cb.checked = onlyMaxInput.checked; });
        onlyMaxLabel.append(onlyMaxInput, el('span', 'فقط سقف بودجه مهم است'));
        card.append(onlyMaxLabel);
      }
      if (kind === 'area') {
        const anyLabel = el('label', undefined, 'br-option');
        const anyInput = el('input'); anyInput.type = 'checkbox'; anyInput.checked = Boolean(budgetAnyArea);
        anyInput.addEventListener('change', () => { budgetAnyArea = anyInput.checked; if (anyInput.checked) { budgetValues.areaMin = 0; budgetValues.areaMax = BUDGET_KIND_META.area.ceiling; } budgetDirty = true; budgetDraw(box); syncBudgetDraft(); });
        anyLabel.append(anyInput, el('span', 'متراژ فرقی نمی‌کند'));
        card.append(anyLabel);
      }
      const typeGuide = el('p', undefined, 'br-type-guide');
      typeGuide.textContent = kind === 'price'
        ? 'برای عدد دقیق، روی عدد بزن و تایپ کن.'
        : 'برای عدد دقیق، روی عدد بزن و تایپ کن.';
      card.append(typeGuide);

      const rangeWrap = el('div', undefined, 'br-range-wrap');
      const track = el('div', undefined, 'br-range-track');
      track.id = `br-${kind}-track`;
      track.setAttribute('aria-label', meta.rangeAria);
      track.append(el('div', undefined, 'br-track-line'));
      const fill = el('div', undefined, 'br-track-fill');
      fill.id = `br-${kind}-fill`;
      track.append(fill);
      ['min', 'max'].forEach((side) => {
        const range = el('input');
        range.id = `br-${kind}-${side}`;
        range.type = 'range';
        range.min = '0';
        range.max = String(meta.ceiling);
        range.step = '1';
        range.setAttribute('aria-label', side === 'min' ? meta.minThumbAria : meta.maxThumbAria);
        range.disabled = controlsDisabled;
        range.addEventListener('input', () => budgetUpdateRange(box, kind, side, Number(range.value)));
        range.addEventListener('change', () => syncBudgetDraft());
        range.addEventListener('pointerdown', () => {
          const minEl = box.querySelector(`#br-${kind}-min`);
          const maxEl = box.querySelector(`#br-${kind}-max`);
          if (minEl) minEl.style.zIndex = side === 'min' ? '6' : '4';
          if (maxEl) maxEl.style.zIndex = side === 'max' ? '6' : '4';
        });
        track.append(range);
      });
      track.addEventListener('pointerdown', (event) => {
        if (event.target.tagName === 'INPUT') return;
        const rect = track.getBoundingClientRect();
        if (!rect.width) return;
        const n = budgetClamp((rect.right - event.clientX) / rect.width * meta.ceiling, meta.ceiling);
        const current = budgetValues;
        const side = Math.abs(n - current[meta.minKey]) <= Math.abs(n - current[meta.maxKey]) ? 'min' : 'max';
        budgetUpdateRange(box, kind, side, n);
        syncBudgetDraft();
      });
      const ends = el('div', undefined, 'br-ends');
      ends.append(el('span', meta.endLow), el('span', meta.endHigh));
      rangeWrap.append(track, ends);
      card.append(rangeWrap);
      card.append(el('div', meta.note, 'br-range-note'));
      grid.append(card);
    });
    box.append(grid);

    const summary = el('div', undefined, 'br-summary');
    summary.setAttribute('aria-live', 'polite');
    const summaryTitle = el('div', '✓ خلاصه انتخاب شما', 'br-summary-title');
    const details = el('div', undefined, 'br-summary-details');
    const priceLine = el('span');
    priceLine.append(document.createTextNode('بودجه: '), el('strong'));
    priceLine.querySelector('strong').id = 'br-price-summary';
    const areaLine = el('span');
    areaLine.append(document.createTextNode('متراژ: '), el('strong'));
    areaLine.querySelector('strong').id = 'br-area-summary';
    details.append(priceLine, areaLine);
    summary.append(summaryTitle, details);
    box.append(summary);

    const footer = el('div', undefined, 'br-footer');
    footer.append(el('div', 'صفر یک مقدار معتبر برای حداقل بازه است؛ هیچ محدودیتی به‌صورت خودکار حذف نمی‌شود.', 'br-note'));
    footer.append(el('div', 'بعد از تأیید، وارد مرحله انتخاب منطقه می‌شیم.', 'br-note br-next-note'));
    const actions = el('div', undefined, 'br-actions');
    if ((message.buttons || []).includes('بازگشت')) {
      const back = el('button', 'بازگشت', 'br-btn-ghost');
      back.type = 'button';
      back.disabled = controlsDisabled;
      back.addEventListener('click', () => send('بازگشت'));
      actions.append(back);
    }
    const confirm = el('button', 'تأیید متراژ و بودجه', 'br-submit');
    confirm.type = 'button';
    confirm.disabled = controlsDisabled;
    confirm.addEventListener('click', async () => {
      if (budgetConfirming) return;
      budgetConfirming = true;
      box.querySelectorAll('button, input').forEach((control) => { control.disabled = true; });
      const feedback = box.querySelector('.br-feedback');
      if (feedback) feedback.textContent = '';
      const synced = await syncBudgetDraft();
      if (!synced) {
        budgetConfirming = false;
        box.querySelectorAll('button, input').forEach((control) => { control.disabled = busy || contactRequired; });
        if (feedback) feedback.textContent = 'محدوده ثبت نشد؛ اتصال را بررسی کن و دوباره تلاش کن.';
        notice('محدوده بودجه ثبت نشد؛ اتصال را بررسی کن و دوباره تلاش کن.');
        return;
      }
      await send(BUDGET_RANGE_CONFIRM_TEXT);
      budgetConfirming = false;
      budgetDirty = false;
    });
    actions.append(confirm);
    footer.append(actions);
    box.append(footer);
    const feedbackEl = el('div', '', 'br-feedback');
    feedbackEl.setAttribute('role', 'status');
    feedbackEl.setAttribute('aria-live', 'polite');
    box.append(feedbackEl);

    budgetDraw(box);
  }

  function welcomeLeaderAndHidden() {
    const hidden = new Set();
    let leader = null;
    for (let i = 0; i + 2 < messages.length; i += 1) {
      if (
        messages[i].role === 'assistant' &&
        String(messages[i].content || '').trim() === LEGACY_WELCOME_PARTS[0] &&
        messages[i + 1].role === 'assistant' &&
        String(messages[i + 1].content || '').trim() === LEGACY_WELCOME_PARTS[1] &&
        messages[i + 2].role === 'assistant' &&
        String(messages[i + 2].content || '').trim() === LEGACY_WELCOME_PARTS[2]
      ) {
        leader = messages[i].id;
        hidden.add(messages[i + 1].id);
        hidden.add(messages[i + 2].id);
        break;
      }
    }
    return {hidden, leader};
  }

  function emptyReply(message) {
    return message.role === 'assistant' && message.status !== 'generating'
      && !String(message.content || '').trim() && !message.cards?.length && !message.buttons?.length;
  }

  function searchFailure(label, reason) {
    const box = el('div', undefined, 'search-failed');
    box.setAttribute('role', 'alert');
    box.append(el('p', reason + ' فیلترهای جست‌وجو حفظ شده‌اند.'));
    const button = el('button', 'تلاش مجدد', 'pd-retry-btn search-retry');
    button.type = 'button';
    button.onclick = () => {
      if (busy || sendInFlightKey || !ready) return;
      if (isNextPageLabel(label)) pendingNextCardScroll = true;
      box.remove();
      void send(label);
    };
    box.append(button);
    return box;
  }

  function resultsGroup() {
    const hidden = new Set();
    const merged = new Map();
    let anchor = null;
    const mergePage = (anchorMessage, pageMessage) => {
      const entry = merged.get(anchorMessage.id) || {
        cards: [...(anchorMessage.cards || [])],
        buttons: anchorMessage.buttons || [],
        exhausted: false,
        endText: '',
        pageLoading: false,
        justAppendedCode: '',
        prevCount: 0,
        segments: [{note: '', codes: (anchorMessage.cards || []).map((card) => String(card.code || '')).filter(Boolean)}]
      };
      const existing = new Set(entry.cards.map((card) => String(card.code || '')).filter(Boolean));
      let hasNew = false;
      const newCodes = [];
      (pageMessage.cards || []).forEach((card) => {
        const key = String(card.code || '');
        if (key && existing.has(key)) return;
        if (key) existing.add(key);
        hasNew = true;
        if (key) newCodes.push(key);
        entry.cards.push(card);
      });
      if (newCodes.length) entry.segments.push({note: String(pageMessage.content || ''), codes: newCodes});
      if (Array.isArray(pageMessage.buttons) && pageMessage.buttons.length) entry.buttons = pageMessage.buttons;
      entry.pageLoading = pageMessage.status === 'generating';
      if (pageMessage.status === 'complete' && !(pageMessage.cards || []).length && pageMessage.content) {
        entry.exhausted = true;
        entry.endText = String(pageMessage.content);
      } else if (pageMessage.status === 'complete' && (pageMessage.cards || []).length && !hasNew) {
        entry.exhausted = true;
        entry.endText = 'فعلاً همه فایل‌های متناسب با شرایطت رو دیدی.';
      }
      merged.set(anchorMessage.id, entry);
    };
    for (let i = 0; i < messages.length; i += 1) {
      const message = messages[i];
      if (message.role === 'user') {
        const text = String(message.content || '').replace(/^✓\s*/, '');
        if (anchor && isNextPageLabel(text)) {
          hidden.add(message.id);
          const page = messages[i + 1];
          if (page && page.role === 'assistant' && !emptyReply(page)) {
            hidden.add(page.id);
            mergePage(anchor, page);
            i += 1;
          }
          continue;
        }
        anchor = null;
        continue;
      }
      if (message.role !== 'assistant') continue;
      // First cards-bearing assistant message anchors the run; later
      // sequential single-card messages merge into it via the user
      // «مشاهده فایل بعدی» labels, so the anchor never moves.
      if (Array.isArray(message.cards) && message.cards.length && !anchor) anchor = message;
    }
    for (const [anchorId, entry] of merged) {
      const seenSet = resultsSeenCards.get(anchorId);
      entry.prevCount = seenSet ? seenSet.size : 0;
      entry.justAppendedCode = '';
      if (seenSet && seenSet.size) {
        const firstNew = entry.cards.find((card) => {
          const key = String(card.code || '');
          return key && !seenSet.has(key);
        });
        if (firstNew) entry.justAppendedCode = String(firstNew.code);
      }
    }
    return {hidden, merged};
  }

  function renderGroupAnchors() {
    // After a sequential «مشاهده فایل بعدی» reply, the previous card's
    // next button must be re-enabled/disabled according to the merged
    // run: re-render every cards-bearing assistant message in merge order.
    resultsGroup().merged.forEach((entry, anchorId) => {
      const anchor = messages.find((item) => item.id === anchorId);
      if (anchor) render(anchor);
    });
    // Anchor left disabled while busy; also refresh plain single-card
    // messages so their stale disabled buttons update once busy clears.
    for (const message of messages) {
      if (message.role === 'assistant' && Array.isArray(message.cards) && message.cards.length) {
        render(message);
      }
    }
  }

  /* ---------------------------------------------------------
     رندر پیام
     --------------------------------------------------------- */

  function render(message) {
    const group = resultsGroup();
    const welcomeGroupInfo = welcomeLeaderAndHidden();
    if (group.hidden.has(message.id) || welcomeGroupInfo.hidden.has(message.id)) {
      const hiddenNode = nodes.get(message.id);
      if (hiddenNode) {
        hiddenNode.remove();
        nodes.delete(message.id);
      }
      return;
    }
    const mergedEntry = group.merged.get(message.id) || null;
    const welcomeLeader = (central ? message.id === 'flow-welcome' && message.role === 'assistant'
      : isWelcomeMessage(message)) || welcomeGroupInfo.leader === message.id;
    let article = nodes.get(message.id);

    if (!article) {
      article = el(
        'article',
        undefined,
        `message ${message.role}`
      );

      article.dataset.id = message.id;

      if (message.role === 'assistant' && !welcomeLeader && messages.find((item) => item.role === 'assistant')?.id === message.id) {
        article.append(createHero());
      }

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
      if (welcomeLeader) {
        content.querySelector('.search-loading')?.remove();
        content.querySelector('.typing')?.remove();
        if (!content.querySelector('.welcome-bubble')) {
          content.replaceChildren(createWelcomeBubble());
        }
      } else if (message._campaignTitle) {
        const header = el('header', undefined, 'campaign-heading');
        header.append(el('span', message._campaignCategory || 'منتخب ملک تبریز'), el('h2', message._campaignTitle),
          el('small', 'فایل ' + faDigits(message._campaignIndex + 1) + ' از ' + faDigits(message._campaignRows.length)));
        content.replaceChildren(header);
      } else if (message.content) {
        content.querySelector('.search-loading')?.remove();
        content.querySelector('.typing')?.remove();
        reconcile(
          content,
          markdown(message.content)
        );
      } else if (message.status === 'generating') {
        if (!content.querySelector('.typing') && !content.querySelector('.search-loading')) {
          content.replaceChildren(isSearchPending(message) ? createSearchLoading() : createTyping());
        }
      } else if ((Array.isArray(message.buttons) && message.buttons.length) || (Array.isArray(message.cards) && message.cards.length) || mergedEntry) {
        content.querySelector('.search-loading')?.remove();
        content.querySelector('.typing')?.remove();
        if (!mergedEntry) content.textContent = '';
      } else {
        const index = messages.findIndex(item => item.id === message.id);
        const previous = messages[index - 1];
        const label = previous?.role === 'user' ? cleanChoiceLabel(previous.content) : '';
        if (isSearchTrigger(label) || isNextPageLabel(label)) {
          if (index === messages.length - 1) {
            content.replaceChildren(searchFailure(label, 'دریافت فایل‌ها کامل نشد.'));
          } else {
            content.textContent = 'جست‌وجوی قبلی کامل نشد.';
          }
        } else {
          content.textContent = 'پاسخی دریافت نشد.';
        }
      }

      if (message.role === 'assistant' && !String(message.content || '').trim()
          && Array.isArray(message.buttons) && message.buttons.length
          && !(Array.isArray(message.cards) && message.cards.length)) {
        const staleActions = article.querySelector('.actions');
        if (staleActions) staleActions.remove();
      } else {
        updateActions(article, message);
      }
    }

    article.classList.toggle('is-responding', message.role === 'assistant' && message.status === 'generating');

    const rawButtons = mergedEntry ? mergedEntry.buttons : message.buttons;
    const effectiveButtons = Array.isArray(rawButtons)
      ? rawButtons.filter((label) => !isLegacyPyramidLabel(label))
      : rawButtons;
    if (mergedEntry) {
      renderPropertyCards(article, {
        ...message,
        cards: mergedEntry.cards,
        _buttons: effectiveButtons,
        _pageLoading: mergedEntry.pageLoading,
        _exhausted: mergedEntry.exhausted,
        _endText: mergedEntry.endText,
        _justAppendedCode: mergedEntry.justAppendedCode,
        _segments: mergedEntry.segments
      });
    } else if (Array.isArray(message.cards) && message.cards.length) {
      renderPropertyCards(article, {...message, _buttons: effectiveButtons});
    } else {
      renderPropertyCards(article, message);
    }

    let choices = article.querySelector('.flow-choices');
    let regionBox = article.querySelector('.region-selector');
    let budgetBox = article.querySelector('.budget-range-selector');
    if (message.role === 'assistant' && isRegionMessage(message)) {
      if (choices) choices.remove();
      if (budgetBox) budgetBox.remove();
      if (!regionBox) {
        regionBox = el('section', undefined, 'region-selector');
        regionBox.setAttribute('aria-label', 'انتخاب مناطق');
        article.append(regionBox);
      }
      if (isLastAssistantMessage(message)) {
        renderRegionSelectorInto(regionBox, message);
      } else {
        renderRegionStaticInto(regionBox, message);
      }
    } else if (message.role === 'assistant' && isBudgetMessage(message)) {
      if (choices) choices.remove();
      if (regionBox) regionBox.remove();
      if (!budgetBox) {
        budgetBox = el('section', undefined, 'budget-range-selector');
        budgetBox.setAttribute('aria-label', 'انتخاب محدوده بودجه و متراژ');
        article.append(budgetBox);
      }
      if (isLastAssistantMessage(message)) {
        renderBudgetSelectorInto(budgetBox, message);
      } else {
        renderBudgetStaticInto(budgetBox);
      }
    } else if (message.role === 'assistant' && (mergedEntry || (Array.isArray(message.cards) && message.cards.length))) {
      if (choices) choices.remove();
      clearChoicesPending(article);
      if (pendingChoiceLabel && messages.some((m) => m.role === 'user' && cleanChoiceLabel(m.content) === pendingChoiceLabel)) {
        // keep label until answer finishes; new step has no choice box yet
      }
      if (regionBox) regionBox.remove();
      if (budgetBox) budgetBox.remove();
    } else if (message.role === 'assistant' && Array.isArray(effectiveButtons) && effectiveButtons.length) {
      if (regionBox) regionBox.remove();
      if (budgetBox) budgetBox.remove();
      if (!choices) {
        choices = el('div', undefined, 'flow-choices');
        article.append(choices);
      }
      choices.classList.toggle('is-two-col', isSellTypeMessage(message));
      choices.replaceChildren();
      const messageIndex = messages.findIndex((item) => item.id === message.id);
      const picked = new Set(
        messages.slice(messageIndex + 1)
          .filter((item) => item.role === 'user' && !isNextPageLabel(item.content))
          .map((item) => String(item.content || '').replace(/^✓\s*/, ''))
      );
      const lookupActive = isCodeLookupPrompt(message) && isLastAssistantMessage(message);
      const displayButtons = lookupActive
        ? effectiveButtons.filter((label) => String(label).replace(/^✓\s*/, '') !== 'مشاهده آگهی')
        : effectiveButtons;
      displayButtons.forEach((label, index) => {
        const cleanLabel = String(label).replace(/^✓\s*/, '');
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'flow-choice' + ((effectiveButtons.length === 1 || cleanLabel.includes('همزمان') || isNextPageLabel(cleanLabel)) ? ' is-wide' : '') + (isNextPageLabel(cleanLabel) ? ' is-next-page' : '');
        const icon = document.createElement('span');
        icon.className = 'flow-choice-icon';
        icon.setAttribute('aria-hidden', 'true');
        icon.innerHTML = choiceIcon(cleanLabel);
        const text = document.createElement('span');
        text.className = 'flow-choice-label';
        text.textContent = cleanLabel;
        const check = document.createElement('span');
        check.className = 'flow-choice-check';
        check.textContent = '✓';
        check.setAttribute('aria-hidden', 'true');
        button.append(icon, text, check);
        if (String(label).startsWith('✓ ') || picked.has(cleanLabel)) {
          button.classList.add('is-selected');
          button.setAttribute('aria-pressed', 'true');
        }
        button.disabled = busy;
        button.addEventListener('click', () => {
          if (busy || sendInFlightKey) return;
          pendingChoiceLabel = cleanLabel;
          activeSearchText = cleanLabel;
          if (isSearchTrigger(cleanLabel)) activeSearchState = 'searching';
          button.classList.add('is-selected');
          button.setAttribute('aria-pressed', 'true');
          button.disabled = true;
          send(label);
        });
        choices.append(button);
      });
      if (lookupActive) appendCodeLookupForm(choices);
      else if (isLastAssistantMessage(message)) {
        const prompt = String(message.content || '');
        if (prompt.includes('حدود قیمت مدنظرت')) appendCodeLookupForm(choices, 'فقط به میلیارد؛ مثلاً ۵ میلیارد');
        if (prompt.includes('مشخصات ملک رو در یک متن بنویس') || prompt.includes('متراژ و مشخصات مهم ملک')) appendCodeLookupForm(choices, 'مثلاً ۱۲۰ متر، دو خواب، ساخت ۱۳۹۸، پارکینگ');
        if (prompt.includes('آدرس ملک رو خودت بنویس')) appendCodeLookupForm(choices, 'address');
      }
      if (choicesPending(article)) {
        choices.querySelectorAll('.flow-choice').forEach((btn) => {
          btn.style.animation = 'none';
        });
        applyPendingChoiceState(article);
      }
    } else {
      if (choices) choices.remove();
      if (regionBox && !(message.role === 'assistant' && isRegionMessage(message))) regionBox.remove();
      if (budgetBox && !(message.role === 'assistant' && isBudgetMessage(message))) budgetBox.remove();
    }

    // Smart-link follow-up actions live inside .content, but a re-render
    // (e.g. story access refresh) reconciles .content from markdown and
    // would drop them. Re-attach the same node so buttons never vanish.
    if (message._actions) {
      const contentEl = article.querySelector('.content');
      if (contentEl && message._actions.parentElement !== contentEl) {
        contentEl.querySelectorAll('.story-actions').forEach((node) => {
          if (node !== message._actions) node.remove();
        });
        contentEl.appendChild(message._actions);
      }
    }
    pruneLoadingIndicators();
  }

  /* ---------------------------------------------------------
     همگام‌سازی پیام‌ها
     --------------------------------------------------------- */

  function sync(state) {
    if (Object.prototype.hasOwnProperty.call(state, 'flow_enabled')) {
      scriptedFlowEnabled = Boolean(state.flow_enabled);
    }
    if (Object.prototype.hasOwnProperty.call(state, 'input_mode')) {
      actionOnlyInput = state.input_mode === 'action_only';
    }
    contactRequired = Boolean(state.contact_required);
    // A manual contact submit calls load() directly after registering;
    // autoRegisterContact() below already started for the fresh session,
    // so the dialog must not reopen mid-flight. But the converse also
    // broke «گفت‌وگوی جدید»: the contact was auto-registered against the
    // OLD session, the server then reported contact_required=true for the
    // fresh one, and autoContactState stayed 'done' forever, so the
    // re-registration never fired and every choice button stayed disabled
    // (updateControls: disabled = !ready || contactRequired || busy).
    // Keep trying while the server still requires the contact, and clear
    // a stale 'done' so the saved name/mobile register on the new session.
    if (autoContactState === 'done' && contactRequired) autoContactState = 'idle';
    if (contactRequired && !(scriptedFlowEnabled && state.intro_pending)) {
      // Shared-ad link: the visitor sees the one card and its details
      // first. The contact dialog must not cover them; it still appears
      // for normal chat use (choice buttons stay disabled until then).
      if (!sharedCodeFromLocation() && !campaignCodeFromLocation() && !storyLinkFromLocation()) {
        const savedContact = readStoredContact();
        if (savedContact.name && savedContact.mobile) autoRegisterContact();
        else openContactDialog();
      } else {
        closeContactDialog();
      }
    } else {
      closeContactDialog();
    }
    messages = Array.isArray(state.messages)
      ? state.messages
      : [];
    const sharedCode = sharedCodeFromLocation();
    if (sharedCode) {
      const kept = sharedAdMessages.get(sharedCode);
      if (kept) messages = sharedOnlyMode
        ? messages.filter((m) => String(m.id).startsWith('shared-similar-') || m.id === kept.id)
        : [...messages.filter((m) => m.id !== kept.id), kept];
      if (sharedOnlyMode && kept && !messages.some((m) => m.id === kept.id)) messages = [kept];
    }
    const campaignCode = campaignCodeFromLocation();
    if (campaignCode) {
      const kept = campaignMessages.get(campaignCode);
      if (kept) messages = campaignOnlyMode
        ? messages.filter((m) => m.id === kept.id)
        : [...messages.filter((m) => m.id !== kept.id), kept];
      if (campaignOnlyMode && kept && !messages.some((m) => m.id === kept.id)) messages = [kept];
    }
    const activeIds = new Set(
      messages.map((message) => message.id)
    );

    for (const [id, node] of nodes) {
      if (!activeIds.has(id)) {
        node.remove();
        nodes.delete(id);
      }
    }

    visitSelections = Array.isArray(state.visit_selections) ? state.visit_selections : visitSelections;
    if (state.region_selector) applyRegionPayload(state.region_selector);
    if (state.budget_range) applyBudgetPayload(state.budget_range);
    const groupAtSync = resultsGroup();
    messages.forEach(render);
    messages.forEach((item) => {
      if (item.role === 'assistant' && Array.isArray(item.cards) && item.cards.length) {
        const entry = groupAtSync.merged.get(item.id);
        const list = entry ? entry.cards : item.cards;
        resultsSeenCards.set(item.id, new Set(list.map((card) => String(card.code || '')).filter(Boolean)));
      }
    });
    syncMainMenuVisibility();
    hidePageLoader();

    pruneLoadingIndicators();
    if (follow) {
      alignLatestQuestion();
    } else {
      syncToBottomButton();
    }
  }

  /* ---------------------------------------------------------
     ارتباط با API
     --------------------------------------------------------- */

  /* ---------------------------------------------------------
     مدل خطا، سیاست retry و وضعیت قطعی سرویس (audit N02/N04/F01)
     --------------------------------------------------------- */

  // 0 = شبکه/دست‌نرسیدن، 502/503/504 = سرویس در حال به‌روزرسانی
  const OUTAGE_STATUSES = [0, 502, 503, 504];
  // فقط این POSTها idempotent هستند و می‌توانند خودکار تکرار شوند.
  const AUTO_RETRY_POST_PATHS = ['contact', 'main-menu', 'region-selection', 'budget-range'];
  const OUTAGE_TEXT = 'سرویس چند لحظه در حال به‌روزرسانی است؛ اطلاعاتت حفظ شده.';

  class AIChatApiError extends Error {
    constructor(message, {status = 0, code = '', requestId = '', retryable = false, retryAfter = null} = {}) {
      super(String(message || 'ارتباط برقرار نشد؛ دوباره تلاش کنید.'));
      this.name = 'AIChatApiError';
      this.status = Number(status) || 0;
      this.code = String(code || '');
      this.requestId = String(requestId || '');
      this.retryable = Boolean(retryable);
      this.retryAfter = retryAfter === null || retryAfter === undefined ? null : Number(retryAfter);
    }
  }

  function isOutage(error) {
    if (!error || error.name === 'AbortError') return false;
    const status = Number(error.status || 0);
    return OUTAGE_STATUSES.includes(status)
      || error.code === 'network'
      || error.code === 'maintenance';
  }

  // AbortError هرگز retry نمی‌شود؛ 4xx هرگز، جز 429.
  function isRetryable(error) {
    if (!error || error.name === 'AbortError') return false;
    const status = Number(error.status || 0);
    if (status === 429) return true;
    if (status >= 400 && status < 500) return false;
    return Boolean(error.retryable) || OUTAGE_STATUSES.includes(status);
  }

  function retryAfterMs(error) {
    const seconds = Number(error && error.retryAfter);
    return Number.isFinite(seconds) && seconds > 0 ? seconds * 1000 : 0;
  }

  // withRetry(task) — همان task با همان بدنه دوباره اجرا می‌شود؛
  // هیچ کلید idempotency بازتولید نمی‌شود چون task خودش بستهٔ آماده دارد.
  function withRetry(task, {attempts = 2, delays = [400, 1200], signal = null} = {}) {
    const wait = (ms) => new Promise((resolve, reject) => {
      const abortError = () => {
        const abort = new Error('aborted');
        abort.name = 'AbortError';
        return abort;
      };
      if (signal && signal.aborted) { reject(abortError()); return; }
      let onAbort = null;
      const timer = window.setTimeout(() => {
        if (signal && onAbort) signal.removeEventListener('abort', onAbort);
        resolve();
      }, ms);
      onAbort = () => {
        window.clearTimeout(timer);
        reject(abortError());
      };
      if (signal) signal.addEventListener('abort', onAbort, {once: true});
    });
    let used = 0;
    const run = () => Promise.resolve().then(task).catch((error) => {
      if (used >= attempts || !isRetryable(error) || (signal && signal.aborted)) throw error;
      const delay = Number(delays[Math.min(used, delays.length - 1)]) || 0;
      used += 1;
      return wait(delay).then(run);
    });
    return run();
  }

  function classifyError(error) {
    if (!error || error.name === 'AbortError') return 'cancelled';
    if (isOutage(error)) return 'outage';
    const status = Number(error.status || 0);
    if (status === 409) return 'conflict';
    if (status === 429) return 'rate_limited';
    if (status >= 500) return 'server';
    if (status >= 400) return 'client';
    return 'network';
  }

  function announceRequestError(error) {
    try {
      document.dispatchEvent(new CustomEvent('aichat:request-error', {
        detail: {code: error.code, status: error.status, requestId: error.requestId}
      }));
    } catch (eventError) { /* CustomEvent در دسترس نیست */ }
  }

  let outageRetryAction = null;

  // بنر غیرمسدودکنندهٔ «سرویس در حال به‌روزرسانی» در ستون چت.
  function outageBanner(show, options = {}) {
    const existing = document.getElementById('outage-banner');
    if (!show) {
      outageRetryAction = null;
      if (existing) existing.remove();
      if (root.dataset.outage === '1') {
        root.dataset.outage = '0';
        document.dispatchEvent(new CustomEvent('aichat:outage', {detail: {state: 'resolved', retryAfter: null}}));
      }
      return;
    }
    const retryAfter = Number(options.retryAfter) > 0 ? Number(options.retryAfter) : null;
    if (typeof options.retry === 'function') outageRetryAction = options.retry;
    let banner = existing;
    if (!banner) {
      banner = el('div', undefined, 'outage-banner');
      banner.id = 'outage-banner';
      banner.setAttribute('role', 'status');
      banner.setAttribute('aria-live', 'polite');
      banner.append(el('span', OUTAGE_TEXT, 'outage-text'));
      const button = el('button', 'تلاش دوباره', 'retry-inline outage-retry');
      button.type = 'button';
      button.addEventListener('click', () => {
        const action = outageRetryAction;
        if (typeof action === 'function') action();
      });
      banner.append(button);
    }
    banner.dataset.state = 'updating';
    banner.dataset.retryAfter = retryAfter ? String(retryAfter) : '';
    const host = document.querySelector('.app') || document.body;
    const dock = document.querySelector('.composer-area');
    if (banner.parentElement !== host) {
      host.insertBefore(banner, dock && dock.parentElement === host ? dock : null);
    }
    root.dataset.outage = '1';
    document.dispatchEvent(new CustomEvent('aichat:outage', {detail: {state: 'updating', retryAfter}}));
  }

  // وضعیت مشترک پنل‌ها: loading | error | empty | ready
  function panelState(box, {state = 'loading', title = '', body = '', retry = null, code = ''} = {}) {
    if (!box) return null;
    box.dataset.state = state;
    box.replaceChildren();
    if (state === 'loading') {
      const wrap = el('div', undefined, 'panel-skeleton');
      wrap.setAttribute('role', 'status');
      wrap.setAttribute('aria-busy', 'true');
      wrap.append(el('span', title || 'در حال دریافت اطلاعات…', 'panel-skeleton-label'));
      for (let index = 0; index < 2; index += 1) {
        const row = el('div', undefined, 'panel-skeleton-row');
        row.setAttribute('aria-hidden', 'true');
        row.append(el('i', '', 'panel-skeleton-line'), el('i', '', 'panel-skeleton-line short'));
        wrap.append(row);
      }
      box.append(wrap);
      return box;
    }
    if (state === 'error') {
      const card = el('div', undefined, 'panel-error');
      card.setAttribute('role', 'alert');
      card.dataset.code = String(code || '');
      card.append(el('b', title || 'دریافت اطلاعات ممکن نشد'));
      if (body) card.append(el('span', body, 'panel-error-body'));
      if (typeof retry === 'function') {
        const button = el('button', 'تلاش دوباره', 'retry-inline panel-retry');
        button.type = 'button';
        button.addEventListener('click', () => retry());
        card.append(button);
      }
      box.append(card);
      return box;
    }
    if (state === 'empty') {
      const card = el('div', undefined, 'panel-empty');
      card.append(el('b', title || 'موردی برای نمایش نیست'));
      if (body) card.append(el('span', body, 'panel-empty-body'));
      box.append(card);
      return box;
    }
    return box;
  }

  function requestIdFooter(requestId) {
    const id = String(requestId || '').trim();
    if (!id) return null;
    const footer = el('small', 'شناسه پیگیری: ' + id, 'request-id-footer');
    footer.dataset.requestId = id;
    return footer;
  }

  // شمارهٔ موبایل در نمای عمومی ماسک می‌شود (P04)؛ مقدار کامل فقط در ویرایش.
  function maskPhone(value) {
    const digits = String(value || '')
      .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
      .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
      .replace(/[^0-9]/g, '');
    if (!digits) return '';
    if (digits.length <= 6) return faDigits(digits.slice(0, 1) + '***' + digits.slice(-1));
    return faDigits(digits.slice(0, 4) + '***' + digits.slice(-4));
  }

  async function apiFailure(response) {
    let message = 'ارتباط برقرار نشد؛ دوباره تلاش کنید.';
    let code = '';
    let bodyRequestId = '';
    try {
      const data = await response.json();
      if (typeof data.detail === 'string' && data.detail.trim()) message = data.detail;
      if (data.error && typeof data.error === 'object') {
        if (typeof data.error.code === 'string') code = data.error.code;
        if (typeof data.error.request_id === 'string') bodyRequestId = data.error.request_id;
        const bodyMessage = typeof data.error.message === 'string' ? data.error.message.trim() : '';
        if (bodyMessage && !(typeof data.detail === 'string' && data.detail.trim())) message = bodyMessage;
      }
    } catch (error) {
      /* پاسخ سرور JSON نیست. */
    }
    const status = Number(response.status) || 0;
    if (!code && (status === 502 || status === 503 || status === 504)) code = 'maintenance';
    const headerRequestId = response.headers.get('X-Request-ID') || '';
    const retryAfterHeader = Number(response.headers.get('Retry-After'));
    const retryAfter = Number.isFinite(retryAfterHeader) && retryAfterHeader > 0 ? retryAfterHeader : null;
    const retryable = OUTAGE_STATUSES.includes(status) || status === 429;
    return new AIChatApiError(message, {
      status,
      code: code || `http_${status}`,
      requestId: headerRequestId || bodyRequestId,
      retryable,
      retryAfter
    });
  }

  async function api(path, options = {}) {
    const pathname = location.pathname.replace(/\/$/, '');
    const storyShort = pathname.match(/\/s\/([A-Za-z0-9_-]{10,64})$/);
    const basePath = storyShort && !/^[a-f0-9]{32}$/.test(storyShort[1])
      ? pathname.replace(/\/s\/[A-Za-z0-9_-]{10,64}$/, '')
      : pathname.replace(/\/a\/[^/]+$/, '');
    const method = String(options.method || 'GET').toUpperCase();
    const url = `${basePath}/${path}`;
    const signal = options.signal || null;

    const attempt = async () => {
      let response;
      try {
        response = await fetch(
          url,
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
      } catch (error) {
        if (error && error.name === 'AbortError') throw error;
        const network = new AIChatApiError(
          'ارتباط برقرار نشد؛ اتصال را بررسی کنید و دوباره تلاش کنید.',
          {status: 0, code: 'network', retryable: true}
        );
        announceRequestError(network);
        throw network;
      }

      if (!response.ok) {
        const failure = await apiFailure(response);
        announceRequestError(failure);
        throw failure;
      }

      return response;
    };

    if (options.retry === false) return attempt();
    // GETها خودکار ۲ بار (۴۰۰/۱۲۰۰ms) و POSTهای idempotent با ۶۰۰/۱۵۰۰ms.
    if (method === 'GET') return withRetry(attempt, {attempts: 2, delays: [400, 1200], signal});
    if (method === 'POST' && AUTO_RETRY_POST_PATHS.includes(path)) {
      return withRetry(attempt, {attempts: 2, delays: [600, 1500], signal});
    }
    return attempt();
  }

  /* ---------------------------------------------------------
     دریافت نشست فعلی
     --------------------------------------------------------- */

  async function refreshInputMode() {
    try {
      const response = await api('session');
      const data = await response.json();
      if (Object.prototype.hasOwnProperty.call(data, 'input_mode')) {
        actionOnlyInput = data.input_mode === 'action_only';
        updateControls();
      }
    } catch (error) {
      /* وضعیت قبلی حفظ می‌شود؛ قفل سرور همچنان برقرار است. */
    }
  }

  async function load() {
    window.clearTimeout(poll);
    resetPageLoader();

    try {
      const response = await api('session');
      const state = await response.json();
      // Deep links (story link / shared ad / campaign) replace the whole
      // conversation with their own content. Rendering the session history
      // behind the loader would flash an unrelated chat before the link
      // content arrives.
      if (deepLinkPending) state.messages = [];
      // A scheduled welcome poll must not replace the story or its contact actions.
      if (storyLinkFromLocation() && state.intro_pending) state.active = false;

      sync(state);
      void refreshStoryAccess(true, true);

      ready = true;
      hidePageLoader();
      busy = Boolean(state.active);
      outageBanner(false);

      if (state.active) {
        announce('پاسخ در حال تولید است…');
        hideToast();

        poll = window.setTimeout(
          load,
          1000
        );
      } else {
        notice('');
        // Nothing is generating and the server still wants the saved
        // contact (e.g. right after «گفت‌وگوی جدید» deleted the old
        // session): retry the silent registration instead of leaving
        // every button disabled until a manual reload.
        if (state.contact_required && !storyLinkFromLocation() && autoContactState === 'idle') {
          const savedContact = readStoredContact();
          if (savedContact.name && savedContact.mobile) autoRegisterContact();
        }
      }
    } catch (error) {
      const message = error.message || 'ارتباط برقرار نشد؛ دوباره تلاش کنید.';
      if (!loaderHidden && pageLoader) showPageLoaderError(message);
      else if (isOutage(error)) {
        outageBanner(true, {
          retryAfter: error && error.retryAfter,
          retry: () => {
            outageBanner(false);
            void load();
          }
        });
      } else notice(message);

      poll = window.setTimeout(
        load,
        5000
      );
    }

    updateControls();
  }

  // توضیح اختیاری بازدید تا تأیید نهایی، حتی بعد از بستن دیالوگ، می‌ماند.
  const visitNoteField = $('visit-note');
  if (visitNoteField) {
    visitNoteField.addEventListener('input', () => {
      if (visitDialogCard) writeVisitNote(visitDialogCard, visitNoteField.value.trim());
    });
  }

  if (contactForm) {
    // N04/F02: در شکست، مقادیر هر دو ورودی دست‌نخورده می‌مانند و خطا با
    // «تلاش دوباره» درون‌خطی کنار همان فرم نشان داده می‌شود.
    const showContactError = (error) => {
      if (!contactError) return;
      contactError.textContent = '';
      contactError.append(el('span', (error && error.message) || 'ثبت اطلاعات ممکن نشد؛ دوباره تلاش کنید.'));
      const retry = el('button', 'تلاش دوباره', 'retry-inline contact-retry');
      retry.type = 'button';
      retry.addEventListener('click', () => {
        if (typeof contactForm.requestSubmit === 'function') contactForm.requestSubmit();
        else contactForm.dispatchEvent(new Event('submit', {cancelable: true, bubbles: true}));
      });
      contactError.append(retry);
      const footer = requestIdFooter(error && error.requestId);
      if (footer) contactError.append(footer);
      if (isOutage(error)) {
        outageBanner(true, {
          retryAfter: error && error.retryAfter,
          retry: () => {
            if (typeof contactForm.requestSubmit === 'function') contactForm.requestSubmit();
            else contactForm.dispatchEvent(new Event('submit', {cancelable: true, bubbles: true}));
          }
        });
      }
    };
    contactForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      contactError.textContent = '';
      const form = new FormData(contactForm);
      const name = String(form.get('name') || '').trim().replace(/\s+/g, ' ');
      const mobile = normalizeMobile(form.get('mobile'));
      if (name.length < 2) {
        $('contact-name').after(contactError);
        contactError.textContent = 'نام را وارد کنید.';
        $('contact-name')?.focus();
        return;
      }
      if (!validMobile(mobile)) {
        $('contact-mobile').after(contactError);
        contactError.textContent = 'شماره موبایل معتبر نیست؛ نمونه: 09121234567';
        $('contact-mobile')?.focus();
        return;
      }
      const submit = contactForm.querySelector('button[type="submit"]');
      const submitLabel = submit ? submit.textContent : '';
      if (submit) { submit.disabled = true; submit.textContent = 'در حال ثبت…'; submit.setAttribute('aria-busy', 'true'); }
      try {
        await api('contact', {
          method: 'POST',
          body: JSON.stringify({
            name, mobile, edit: editingContact && !contactRequired
          })
        });
        storeContact(name, mobile);
        if (editingContact) {
          contactRequired = false;
          editingContact = false;
          closeContactDialog();
          renderProfilePanel();
          updateControls();
          notice('اطلاعات ذخیره شد.');
          void refreshStoryAccess(true, true);
          return;
        }
        if (afterStoryContact) {
          const resume = afterStoryContact;
          afterStoryContact = null;
          contactRequired = false;
          closeContactDialog();
          updateControls();
          await resume();
          void refreshStoryAccess(true, true);
          return;
        }
        await load();
        const sharedCodeAfterContact = sharedCodeFromLocation();
        if (sharedCodeAfterContact) await adoptSharedCard(sharedAdMessages.get(sharedCodeAfterContact));
        closeContactDialog();
        if (pendingSimilarCode && !contactRequired) {
          const code = pendingSimilarCode;
          pendingSimilarCode = '';
          void loadSimilarCards(code);
        }
        void contactRequired;
        outageBanner(false);
      } catch (error) {
        showContactError(error);
      } finally {
        if (submit) { submit.disabled = false; submit.removeAttribute('aria-busy'); if (submitLabel) submit.textContent = submitLabel; }
      }
    });
  }

  /* ---------------------------------------------------------
     اندازهٔ کادر نوشتن
     --------------------------------------------------------- */

  function resizeInput() {
    updateControls();
  }

  /* ---------------------------------------------------------
     پردازش رویدادهای SSE
     --------------------------------------------------------- */

  function parseEventBlock(block) {
    let eventName = '';
    let eventId = '';
    const dataLines = [];

    block
      .replace(/\r\n?/g, '\n')
      .split('\n')
      .forEach((line) => {
        if (line.startsWith('id:')) {
          eventId = line.slice(3).trim();
        } else if (line.startsWith('event:')) {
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
      id: eventId,
      data: JSON.parse(dataLines.join('\n'))
    };
  }

  /* ---------------------------------------------------------
     ارسال پیام و دریافت استریم
     --------------------------------------------------------- */

  // ۴۰۹ idempotent: همان پیام قبلاً ثبت شده است (F01/C12).
  function isDuplicateMessageError(error) {
    if (!error) return false;
    if (error.code === 'duplicate_message') return true;
    return /قبلاً ثبت شده/.test(String(error.message || ''));
  }

  async function send(text, retry = '', options = {}) {
    const normalizedText = String(text || '').trim();
    const sendKey = retry ? `retry:${retry}` : normalizedText;

    if (
      busy ||
      sendInFlightKey ||
      !ready ||
      (!normalizedText && !retry)
    ) {
      return;
    }
    if (sharedOnlyMode || (retry && !messages.some(m => m.id === retry))) return;
    panelFresh.delete('history');
    sendInFlightKey = sendKey;
    activeSearchText = normalizedText;
    activeSearchState = isSearchTrigger(normalizedText) ? 'searching'
      : isNextPageLabel(normalizedText) ? 'next-loading' : '';

    window.clearTimeout(poll);

    busy = true;
    controller = new AbortController();

    const activeController = controller;

    follow = true;
    scrollFreezeTop = null;
    cancelBottomSettle();
    hideToast();
    announce('در حال دریافت پاسخ دستیار مهندس احمدی.');

    // L04: اگر جست‌وجو بیش از ۸ ثانیه طول کشید، توضیح کوتاه + لغو.
    let slowSearchTimer = 0;
    if (isSearchTrigger(normalizedText)) {
      slowSearchTimer = window.setTimeout(() => {
        slowSearchTimer = 0;
        if (!busy) return;
        const box = document.querySelector('.search-loading');
        if (!box || box.dataset.slow === '1') return;
        box.dataset.slow = '1';
        box.append(el(
          'p',
          'این جست‌وجو کمی طول کشیده است؛ می‌توانی صبر کنی یا لغو کنی و بعداً دوباره تلاش کنی.',
          'search-loading-slow'
        ));
        const cancel = el('button', 'لغو جست‌وجو', 'retry-inline search-cancel');
        cancel.type = 'button';
        cancel.addEventListener('click', () => {
          if (controller) {
            activeSearchState = 'cancelled';
            controller.abort();
          }
        });
        box.append(cancel);
      }, 8000);
    }

    const previousMessages = messages.slice();

    const isNextPage = isNextPageLabel(normalizedText);
    if (isNextPage && !pendingBatchToken) {
      pendingBatchToken = typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `batch-${Date.now()}-${Math.floor(Math.random() * 1e9)}`;
    }

    const seenEvents = new Set();
    let started = false;
    let done = false;
    let duplicateRecorded = false;

    if (retry) {
      const retryIndex = messages.findIndex(
        (message) => message.id === retry
      );

      messages = messages.slice(0, retryIndex);
    } else {
      var clientMessageId = options.messageId || createMessageId();
      messages.push({
        id: clientMessageId,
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

    updateControls();

    try {
      const response = await api('messages', {
        method: 'POST',
        body: JSON.stringify(
          retry
            ? {retry}
            : {message: normalizedText, message_id: clientMessageId,
               ...(isNextPage && pendingBatchToken ? {batch_token: pendingBatchToken} : {})}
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

        // Only deduplicate identified events. Repeated text can be intentional.
        if (done || (parsed.id && seenEvents.has(parsed.id))) return;
        if (parsed.id) seenEvents.add(parsed.id);
        const kind = parsed.event;
        if (started && kind === 'start') return;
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

              if (follow) scrollToLatestBottom();
            });
          }

          return;
        }

        if (kind === 'buttons') {
          answer.buttons = Array.isArray(data.buttons) ? data.buttons : [];
          render(answer);
          renderGroupAnchors();
          if (follow) scheduleSettledBottom();
          return;
        }

        if (kind === 'cards') {
          answer.cards = Array.isArray(data.cards) ? data.cards : [];
          render(answer);
          renderGroupAnchors();
          if (follow) scheduleSettledBottom();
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
      const wasSearch = isSearchTrigger(normalizedText) || isNextPageLabel(normalizedText);
      if (isDuplicateMessageError(error)) {
        // سرور همین پیام را از قبل ثبت کرده است؛ «ثبت‌شده» تلقی می‌شود و
        // نشست از سرور بازخوانی می‌شود — بدون کارت خطا و بدون toast.
        duplicateRecorded = true;
        activeSearchState = '';
        answer.status = 'complete';
        notice('');
        return;
      }
      activeSearchState = error.name === 'AbortError' ? 'cancelled' : wasSearch ? 'error' : '';
      answer.status = 'interrupted';

      if (error.name === 'AbortError') {
        notice('تولید پاسخ متوقف شد.');
      } else if (isOutage(error)) {
        // خروجی: یک بنر غیرمسدودکننده با «تلاش دوباره» که همان payload و
        // همان message_id/batch_token را دوباره می‌فرستد.
        const retryAction = () => {
          outageBanner(false);
          if (retry) void send('', retry);
          else void send(normalizedText, '', {messageId: clientMessageId});
        };
        outageBanner(true, {retryAfter: error.retryAfter, retry: retryAction});
      } else {
        notice(
          error.message ||
          'دریافت پاسخ با خطا روبه‌رو شد.'
        );
      }

      if (!started) {
        sync({messages: previousMessages});
        if (wasSearch) {
          document.querySelector('.search-failed')?.remove();
          list.append(searchFailure(normalizedText, error.name === 'AbortError'
            ? 'جست‌وجو لغو شد.' : 'دریافت فایل‌ها کامل نشد.'));
          if (follow) alignLatestQuestion();
        }

        void retry;
        void normalizedText;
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
      if (slowSearchTimer) { window.clearTimeout(slowSearchTimer); slowSearchTimer = 0; }

      if (started) {
        render(answer);
        renderGroupAnchors();
      }

      controller = null;
      busy = false;
      sendInFlightKey = '';
      if (done && isSearchTrigger(normalizedText)) {
        activeSearchState = (answer.cards && answer.cards.length) ? '' : 'empty';
      } else if (!isSearchTrigger(normalizedText)) {
        activeSearchState = '';
      }
      updateControls();

      // Cards rendered while busy carry disabled next-buttons (the
      // in-card «مشاهده فایل بعدی» button binds disabled=busy at render
      // time); redraw the results run now that busy has cleared.
      if (started) renderGroupAnchors();
      // Only the NEWEST card may keep an actionable next button: remove
      // stale buttons left on earlier cards by mid-stream renders so a
      // later click can never re-request an already-shown card.
      const cardNodes = [...document.querySelectorAll('.property-card')];
      cardNodes.forEach((cardNode, index) => {
        const stale = cardNode.querySelector('.next-property-btn');
        if (!stale || stale.hasAttribute('data-story-next')) return;
        if (index === cardNodes.length - 1) {
          stale.disabled = false;
          stale.classList.remove('is-loading');
        } else {
          stale.disabled = true;
          stale.replaceChildren('پایان فایل‌ها');
          stale.className = 'listing-jump';
        }
      });

      pendingNextCardScroll = false;
      if (started && done) notice('');
      updateControls();
      if (follow && (started || isNextPage)) scheduleSettledBottom();

      if (started && scriptedFlowEnabled) {
        refreshRegionState().then(() => { if (follow) scheduleSettledBottom(); });
        refreshBudgetState().then(() => { if (follow) scheduleSettledBottom(); });
        refreshInputMode();
      }

      if (isNextPage && started && done && !emptyReply(answer)) {
        pendingBatchToken = '';
      }
      // موفقیت ⇒ بنر قطعی جمع می‌شود؛ ۴۰۹ تکراری ⇒ نشست از سرور بازخوانی.
      if (started && done) outageBanner(false);
      if (duplicateRecorded) window.setTimeout(() => { void load(); }, 0);
      pendingChoiceLabel = '';
      document.querySelectorAll('.flow-choice.is-pending-click').forEach(btn => {
        btn.classList.remove('is-pending-click', 'is-loading');
        btn.style.animation = '';
      });
      document.querySelectorAll('.message.is-choices-pending').forEach(clearChoicesPending);
      suppressNextBottom = false;
      announce('دریافت پاسخ پایان یافت.');
    }
  }

  /* ---------------------------------------------------------
     رویدادهای فرم
     --------------------------------------------------------- */

  document
    .querySelectorAll('[data-prompt]')
    .forEach((button) => {
      button.addEventListener('click', () => {
        if (busy || actionOnlyInput) return;
        send(button.dataset.prompt || '');
      });
    });

  if (stopButton) {
    stopButton.addEventListener('click', () => {
      if (controller) {
        activeSearchState = 'cancelled';
        controller.abort();
      }
    });
  }

  /* ---------------------------------------------------------
     رویدادهای اسکرول
     --------------------------------------------------------- */

  if (area) {
    // وقتی مشتری عمداً بالا می‌رود تا پیام‌های قبلی را بخواند، دنبال‌کردن
    // خودکار و هر اسکرول معلق به انتها را فوراً متوقف می‌کنیم.
    // اسکرول‌های ناشی از رندر/تغییر ارتفاع محتوا نباید follow را خاموش کنند؛
    // بنابراین خاموش‌کردن آن تنها با ورودی صریح کاربر انجام می‌شود.
    function stopFollowingForManualRead() {
      if (!follow) return;
      follow = false;
      cancelBottomSettle();
      clearCardScrollSuppression();
      syncToBottomButton();
    }

    // وقتی کاربر نوار اسکرول را با ماوس/انگشت می‌کشد، جایگاه اسکرول
    // تعیین‌کننده است؛ در حالت غیرتعاملی فقط بازگشت به انتها، follow را
    // دوباره روشن می‌کند.
    let pointerDraggingScroll = false;
    area.addEventListener('pointerdown', (event) => {
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      pointerDraggingScroll = true;
    });
    window.addEventListener('pointerup', () => { pointerDraggingScroll = false; });
    window.addEventListener('pointercancel', () => { pointerDraggingScroll = false; });

    area.addEventListener(
      'scroll',
      () => {
        const nearBottom =
          area.scrollHeight - area.scrollTop - area.clientHeight < FOLLOW_BOTTOM_THRESHOLD;
        if (nearBottom) {
          follow = true;
        } else if (pointerDraggingScroll) {
          follow = false;
          cancelBottomSettle();
        }
        // اگر دور از انتها و بدون درگ کاربر، follow دست‌نخورده می‌ماند
        // تا اسکرول ناشی از رندر، دنبال‌کردن را قطع نکند.
        syncToBottomButton();
      },
      {passive: true}
    );

    // حتی یک حرکت کوتاه به بالا (کمتر از آستانهٔ انتها) نباید توسط
    // اسکرول خودکار خنثی شود؛ بنابراین قصد کاربر را مستقیم تشخیص می‌دهیم.
    area.addEventListener('wheel', (event) => {
      if (event.deltaY < 0) stopFollowingForManualRead();
    }, {passive: true});

    let touchStartY = null;
    area.addEventListener('touchstart', (event) => {
      touchStartY = event.touches && event.touches.length
        ? event.touches[0].clientY : null;
    }, {passive: true});
    area.addEventListener('touchmove', (event) => {
      if (touchStartY === null || !event.touches || !event.touches.length) return;
      // انگشت به پایین کشیده می‌شود ⇒ محتوا به بالا می‌رود ⇒ خواندن پیام‌های قبلی.
      if (event.touches[0].clientY - touchStartY > 4) stopFollowingForManualRead();
    }, {passive: true});

    area.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowUp' || event.key === 'PageUp' || event.key === 'Home') {
        stopFollowingForManualRead();
      }
    });
  }

  if (toBottomButton) {
    toBottomButton.addEventListener('click', () => {
      follow = true;
      cancelBottomSettle();
      clearCardScrollSuppression();
      area.scrollTop = area.scrollHeight;
      if (scrollFreezeTop !== null) scrollFreezeTop = area.scrollTop;
      toBottomButton.hidden = true;
    });
  }

  /* ---------------------------------------------------------
     گفت‌وگوی جدید
     --------------------------------------------------------- */

  const cancelReset = $('cancel-reset');
  const confirmReset = $('confirm-reset');
  const resetError = $('reset-error');
  let resetting = false;

  const newChatFloat = $('new-chat');
  const newChatTarget = newChatFloat || newChatButton;
  if (newChatTarget && resetDialog) {
    newChatTarget.addEventListener('click', () => {
      if (resetError) resetError.textContent = '';
      if (!messages.length) {
        load();
        return;
      }
      resetDialog.showModal();
    });
  }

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
      if (resetting) return;
      resetting = true;
      const originalLabel = confirmReset.textContent;
      confirmReset.disabled = true;
      if (cancelReset) cancelReset.disabled = true;
      confirmReset.textContent = 'در حال شروع…';
      if (resetError) resetError.textContent = '';

      if (controller) {
        controller.abort();
      }

      window.clearTimeout(poll);

      try {
        await api('session', {
          method: 'DELETE'
        });

        panelFresh.clear();
        if (campaignCodeFromLocation()) {
          location.replace('/ai-chat');
          return;
        }
        autoContactState = 'idle';
        ready = false;
        sync({messages: []});
        resizeInput();
        resetDialog.close();

        await load();

        announce('گفت‌وگوی جدید آغاز شد.');
      } catch (error) {
        // Keep the dialog open and show the failure where the user can
        // see it; the old code only set a screen-reader announcement, so
        // a failed reset looked exactly like a button that does nothing.
        const text = error.message || 'شروع گفت‌وگوی جدید ممکن نشد؛ دوباره تلاش کنید.';
        if (resetError) resetError.textContent = text;
        announce(text);
        try {
          await load();
        } catch (loadError) {
          /* load() already schedules its own retry poll. */
        }
      } finally {
        resetting = false;
        confirmReset.disabled = false;
        if (cancelReset) cancelReset.disabled = false;
        confirmReset.textContent = originalLabel;
      }
    });
  }

  /* ---------------------------------------------------------
     تب‌های پایین: چت، بازدیدها، پروفایل
     --------------------------------------------------------- */

  const CONTACT_STORAGE_KEY = 'advisor24-ai-chat-contact-v1';
  const tabBar = document.querySelector('.tabbar');
  const tabPanels = {campaigns: $('panel-campaigns'), visits: $('panel-visits'), profile: $('panel-profile')};
  let autoContactState = 'idle';

  const VISIT_STATUS_LABELS = {
    pending: 'در انتظار بررسی',
    pending_assignment: 'در انتظار تخصیص کارشناس',
    unassigned: 'در انتظار تخصیص مشاور',
    new: 'درخواست جدید',
    assigned: 'در انتظار هماهنگی',
    scheduled: 'بازدید هماهنگ‌شده',
    completed: 'بازدید انجام‌شده',
    done: 'بازدید انجام‌شده',
    cancelled: 'لغوشده',
    canceled: 'لغوشده',
    no_result: 'بدون نتیجه',
    no_show: 'مشتری حاضر نشد'
  };
  // اگر نام و شماره قبلاً در همین مرورگر ذخیره شده باشد، در گفت‌وگوی
  // جدید بی‌صدا ثبت می‌شود و دوباره از کاربر پرسیده نمی‌شود.
  function autoRegisterContact() {
    if (autoContactState !== 'idle') return;
    const contact = readStoredContact();
    if (!contact.name || !contact.mobile) return;
    autoContactState = 'running';
    api('contact', {method: 'POST', body: JSON.stringify(contact)})
      .then(() => {
        autoContactState = 'done';
        return load();
      })
      .catch(() => {
        // Silent registration can fail transiently (the server also
        // rejects a contact posted against a just-deleted session).
        // Reset to idle instead of opening the dialog: the next poll
        // retries, and only an empty saved contact opens the form.
        autoContactState = 'idle';
      });
  }

  function storeContact(name, mobile) {
    const next = {name: String(name || ''), mobile: String(mobile || '')};
    if (!next.name && !next.mobile) return;
    try {
      localStorage.setItem(CONTACT_STORAGE_KEY, JSON.stringify(next));
    } catch (_) { /* ذخیره‌سازی مرورگر در دسترس نیست */ }
  }

  function readStoredContact() {
    try {
      const data = JSON.parse(localStorage.getItem(CONTACT_STORAGE_KEY) || 'null');
      return {name: String(data && data.name || ''), mobile: String(data && data.mobile || '')};
    } catch (_) {
      return {name: '', mobile: ''};
    }
  }

  function tabRow(label, value) {
    const row = el('div', undefined, 'tab-row');
    row.append(el('span', label), el('b', value));
    return row;
  }

  function renderProfilePanel() {
    const box = $('profile-rows');
    if (!box) return;
    const contact = readStoredContact();
    if (!contact.name && !contact.mobile) {
      box.replaceChildren(el('p', 'اطلاعات تماس ثبت نشده. در گفت‌وگو نام و شماره‌ات را وارد کن.', 'tab-empty'));
      return;
    }
    // P04: شماره در نمای عمومی ماسک می‌شود؛ مقدار کامل فقط در دیالوگ ویرایش.
    const mobileRow = tabRow('موبایل', contact.mobile ? maskPhone(contact.mobile) : 'ثبت نشده');
    mobileRow.dataset.masked = '1';
    box.replaceChildren(
      tabRow('نام', contact.name || 'ثبت نشده'),
      mobileRow
    );
  }

  /* ---------------------------------------------------------
     هیستوری: آگهی‌های دیده شده + بازدیدهای ثبت شده
     --------------------------------------------------------- */

  const HISTORY_KEY = 'advisor24-ai-chat-history-v1';
  const HISTORY_LIMIT = 40;

  function readHistory() {
    try {
      const data = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]');
      return Array.isArray(data) ? data.filter((item) => item && item.code) : [];
    } catch (_) {
      return [];
    }
  }

  function historyCardOf(entry) {
    // Full card when it was stored; old entries carry only code/title/price/image.
    const full = entry && entry.card && entry.card.code ? entry.card : null;
    if (full) {
      const images = Array.isArray(full.images) && full.images.length
        ? full.images
        : (entry.image ? [entry.image] : (full.image_url ? [full.image_url] : []));
      return {...full, images};
    }
    return {code: entry.code, title: entry.title, price_text: entry.price, image_url: entry.image};
  }

  function recordHistory(card) {
    if (!card || !card.code) return;
    // Keep the whole card (details/options/description) so the history
    // dialog reopens with full details even before the details fetch
    // returns — old entries only kept title/price/code and opened empty.
    const keep = {...card};
    delete keep.liked;
    const raw = Array.isArray(card.images) && card.images.length
      ? card.images[0]
      : (card.image_url || card.thumbnail || '');
    const entry = {
      code: String(card.code),
      title: displayPropertyTitle(card),
      price: cardPriceText(card),
      image: raw ? String(raw) : '',
      card: keep,
      at: Date.now()
    };
    const list = readHistory().filter((item) => String(item.code) !== entry.code);
    panelFresh.delete('visits');
    list.unshift(entry);
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(list.slice(0, HISTORY_LIMIT)));
    } catch (_) { /* ذخیره‌سازی مرورگر در دسترس نیست */ }
  }

  function historyRow(entry, liked) {
    const row = el('button', undefined, 'history-item');
    row.type = 'button';
    if (entry.image) {
      const image = document.createElement('img');
      image.loading = 'lazy';
      image.decoding = 'async';
      image.alt = '';
      image.src = mediaUrl(entry.image, THUMB_IMAGE_WIDTH);
      row.append(image);
    }
    const text = el('div', undefined, 'history-text');
    text.append(el('b', entry.title || 'آگهی ملکی'), el('span', entry.price || 'بدون قیمت'));
    row.append(text);
    row.addEventListener('click', () => {
      const card = {...historyCardOf(entry), liked};
      showLightbox(getCardImages(card, GALLERY_IMAGE_WIDTH), 0, card, null);
    });
    return row;
  }

  function activityCard(title, lines) {
    const card = el('div', undefined, 'tab-card');
    card.append(el('b', title, 'tab-card-title'));
    lines.forEach((line) => card.append(el('p', line, 'tab-card-sub')));
    return card;
  }

  function statusLabelFor(status) {
    return VISIT_STATUS_LABELS[String(status || '').toLowerCase()] || 'در حال بررسی';
  }

  async function renderHistoryPanel() {
    const box = $('visit-list');
    if (!box) return;
    if (!box.childElementCount) panelState(box, {state: 'loading', title: 'در حال بازیابی فعالیت‌ها…'});
    let activity = null;
    try {
      const response = await api('activity');
      activity = await response.json();
    } catch (error) {
      panelState(box, {
        state: 'error',
        code: (error && error.code) || '',
        title: 'دریافت فعالیت‌ها ممکن نشد.',
        body: (error && error.message) || 'اتصال را بررسی کن و دوباره تلاش کن.',
        retry: () => { void renderHistoryPanel(); }
      });
      if (isOutage(error)) {
        outageBanner(true, {
          retryAfter: error && error.retryAfter,
          retry: () => { outageBanner(false); void renderHistoryPanel(); }
        });
      }
      return;
    }
    const blocks = [];
    if (!activity || activity.registered === false) {
      panelState(box, {
        state: 'empty',
        title: 'برای مشاهده فعالیت‌ها نام و شماره موبایل خود را ثبت کنید.',
        body: 'بعد از ثبت، بازدیدها و فایل‌های پسندیده‌شده‌ات اینجا نمایش داده می‌شوند.'
      });
      return;
    }
    const visits = Array.isArray(activity.visits) ? activity.visits : [];
    const liked = Array.isArray(activity.liked) ? activity.liked : [];
    const recent = readHistory();
    blocks.push(el('h3', 'بازدیدها', 'tab-subtitle'));
    if (visits.length) {
      visits.slice(0, 20).forEach((v) => {
        const codes = (v.codes || []).map((c) => faDigits(c)).join('، ');
        const created = Number(v.created_at) * 1000;
        blocks.push(activityCard('وضعیت: ' + statusLabelFor(v.status), [
          codes ? ('فایل‌ها: ' + codes) : 'بدون فایل',
          created ? ('تاریخ ثبت: ' + faDigits(new Date(created).toLocaleDateString('fa-IR'))) : ''
        ].filter(Boolean)));
      });
    } else {
      blocks.push(el('p', 'هنوز درخواست بازدیدی ثبت نکردی.', 'tab-empty'));
    }
    blocks.push(el('h3', 'فایل‌های پسندیده‌شده', 'tab-subtitle'));
    const likedCodes = new Set(liked.map(item => String(item.code)));
    if (!liked.length) blocks.push(el('p', 'هنوز فایلی را نپسندیدی.', 'tab-empty'));
    liked.forEach(item => {
      const saved = recent.find(entry => String(entry.code) === String(item.code));
      blocks.push(historyRow(saved || {...item, price: item.price_text, title: item.title || 'آگهی ملکی'}, true));
    });
    blocks.push(el('h3', 'فایل‌های مشاهده‌شدهٔ اخیر', 'tab-subtitle'));
    if (!recent.length) blocks.push(el('p', 'هنوز فایلی را باز نکردی.', 'tab-empty'));
    recent.forEach(entry => blocks.push(historyRow(entry, likedCodes.has(String(entry.code)))));
    panelState(box, {state: 'ready'});
    box.replaceChildren(...blocks);
    panelFresh.set('visits', Date.now());
  }

  async function shareCampaignLink(item) {
    const clean = String(item.short_id || '').trim();
    const url = item.public_url || (clean ? location.origin + '/ai-chat/c/' + encodeURIComponent(clean) : '');
    if (!url) return;
    const title = item.title || 'کمپین ملکی';
    if (navigator.share) {
      try { await navigator.share({title, url}); return; }
      catch (error) { if (error && error.name === 'AbortError') return; }
    }
    try {
      await navigator.clipboard.writeText(url);
      notice('لینک کمپین کپی شد');
    } catch (error) {
      const field = document.createElement('textarea');
      field.value = url; field.setAttribute('readonly', ''); field.style.position = 'fixed'; field.style.opacity = '0';
      document.body.append(field); field.select();
      let copied = false;
      try { copied = document.execCommand('copy'); } catch (_) { /* clipboard unavailable */ }
      field.remove();
      if (copied) notice('لینک کمپین کپی شد');
      else if (typeof window.prompt === 'function') window.prompt('لینک کمپین', url);
    }
  }

  function fitCampaignFacts(card) {
    if (!card) return;
    card.querySelectorAll('.campaign-fact-value').forEach((node) => {
      node.style.fontSize = '';
      let size = 14;
      let guard = 0;
      while (node.scrollWidth > node.clientWidth + 1 && size > 9 && guard < 30) {
        size -= 0.5;
        node.style.fontSize = size.toFixed(1) + 'px';
        guard += 1;
      }
    });
  }

  /* ---------------------------------------------------------
     Architectural Atlas — ویترین ملک تبریز
     فقط داده‌های واقعی API /ai-chat/campaigns؛ بدون عدد یا کمپین ساختگی.
     --------------------------------------------------------- */
  const ATLAS_BASE = '/static/media/atlas/';
  const ATLAS_CATEGORY_ASSET = {
    golden: '04-golden-listings.webp',
    apartment: '01-apartment.webp',
    house: '02-villa-courtyard.webp',
    shop: '03-shop.webp',
    villa: '02-villa-courtyard.webp'
  };
  const ATLAS_CATEGORY_ORDER = ['golden', 'apartment', 'house', 'shop', 'villa'];
  const ATLAS_STATE_KEY = 'advisor24-atlas-state-v1';
  let atlasCurrentCategory = '';
  let atlasCurrentSubmenu = '';

  function atlasEnDigits(value) {
    return String(value ?? '').replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)));
  }

  function atlasReadState() {
    try {
      const raw = sessionStorage.getItem(ATLAS_STATE_KEY);
      const parsed = raw ? JSON.parse(raw) : null;
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function atlasSaveState(state) {
    try { sessionStorage.setItem(ATLAS_STATE_KEY, JSON.stringify(state)); } catch (_) { /* storage unavailable */ }
  }

  function atlasPersist(category, submenu, scrollOverride) {
    const panel = $('panel-campaigns');
    const scroll = scrollOverride !== undefined
      ? scrollOverride
      : (panel ? Math.round(panel.scrollTop) : 0);
    atlasSaveState({category: category || '', submenu: submenu || '', scroll: scroll});
  }

  function atlasAssetUrl(key) {
    return ATLAS_BASE + (ATLAS_CATEGORY_ASSET[key] || ATLAS_CATEGORY_ASSET.apartment);
  }

  function atlasIsPlaceholder(value) {
    const text = String(value || '').trim();
    return !text || text === 'سراسر تبریز' || text === 'بدون محدودیت' || text === 'بدون محدودیت متراژ';
  }

  function atlasBudgetParts(label) {
    const raw = faDigits(String(label || '').trim());
    if (!raw || atlasIsPlaceholder(raw)) return {main: raw, unit: ''};
    if (raw.includes('میلیارد')) {
      const main = raw.replace(/\s*میلیارد\s*/g, ' ').replace(/\s*تومان\s*/g, ' ').replace(/\s+/g, ' ').trim();
      return {main, unit: 'میلیارد تومان'};
    }
    if (raw.includes('تومان')) {
      return {main: raw.replace(/\s*تومان\s*/g, ' ').trim(), unit: 'تومان'};
    }
    return {main: raw, unit: ''};
  }

  function atlasBudgetSortKey(label) {
    const text = atlasEnDigits(label || '').replace(/[،,]/g, '').trim();
    const nums = (text.match(/\d+(?:\.\d+)?/g) || []).map(Number);
    const low = /^تا\s/.test(text) ? 0 : (nums[0] || 0);
    const high = nums.length > 1 ? nums[1] : (nums[0] || 0);
    return [low, high];
  }

  function atlasIsBudgetItem(item) {
    const label = String((item && item.budget_label) || '').trim();
    return Boolean(label) && !atlasIsPlaceholder(label) && /میلیارد|میلیون|تومان/.test(label);
  }

  function atlasNeighborhoodName(item) {
    const area = String((item && item.area_label) || '').trim();
    if (!atlasIsPlaceholder(area)) return faDigits(area);
    return faDigits(String((item && item.title) || '').trim() || 'کمپین ملکی');
  }

  function atlasFilterLine(item) {
    const parts = [];
    if (!atlasIsPlaceholder(item.space_label)) parts.push(faDigits(item.space_label));
    if (!atlasIsPlaceholder(item.budget_label)) parts.push(faDigits(item.budget_label));
    return parts.join(' · ');
  }

  function atlasOpenCampaign(item) {
    const clean = String((item && item.short_id) || '').trim();
    if (clean) location.assign('/ai-chat?campaign=' + encodeURIComponent(clean));
  }

  // برچسب زبانه دقیقاً از عنوان واقعی زیرمنو می‌آید؛ هیچ عنوان ثابت یا جایگزین دستی وجود ندارد.
  function atlasFitTab(btn) {
    if (!btn || !btn.clientWidth || getComputedStyle(btn).whiteSpace !== 'nowrap') return;
    btn.style.fontSize = '';
    let size = parseFloat(window.getComputedStyle(btn).fontSize) || 13.5;
    let guard = 0;
    while (btn.scrollWidth > btn.clientWidth + 1 && size > 8.5 && guard < 30) {
      size -= 0.5;
      btn.style.fontSize = size.toFixed(1) + 'px';
      guard += 1;
    }
  }

  function atlasFitTileMain(tile) {
    const node = tile && tile.querySelector('.atlas-tile-main');
    if (!node || !node.clientWidth) return;
    node.style.fontSize = '';
    let size = parseFloat(window.getComputedStyle(node).fontSize) || 33;
    let guard = 0;
    while (node.scrollWidth > node.clientWidth + 1 && size > 20 && guard < 30) {
      size -= 1;
      node.style.fontSize = size.toFixed(0) + 'px';
      guard += 1;
    }
  }

  // Kept for the atlas "campaign card" contract used by tests/other panels.
  function campaignCard(item) {
    return atlasTile(item, {kind: 'neighborhood'});
  }
  // Legacy label kept for the campaign-card UI contract.
  const CAMPAIGN_VIEW_LABEL = ['مشاهده آگهی‌ها', 'tab-card-action'];

  function atlasTile(item, options) {
    const opts = options || {};
    const budget = opts.kind === 'budget' && atlasIsBudgetItem(item);
    const featured = Boolean(opts.featured);
    const article = el('article', undefined, 'atlas-tile '
      + (budget ? 'is-budget' : 'is-neighborhood')
      + (featured ? ' is-featured' : ''));
    const title = String(item.title || 'کمپین ملکی').trim();

    const open = el('button', undefined, 'atlas-tile-open');
    open.type = 'button';
    open.setAttribute('aria-label', title + '، ' + faDigits(item.count || 0) + ' آگهی');
    open.title = title;

    const share = el('button', undefined, 'atlas-tile-share');
    share.type = 'button';
    share.setAttribute('aria-label', 'اشتراک‌گذاری لینک کمپین: ' + title);
    share.title = 'اشتراک‌گذاری';
    share.append(icon('shareNodes'));
    share.addEventListener('click', (event) => {
      event.stopPropagation();
      void shareCampaignLink(item);
    });

    const body = el('span', undefined, 'atlas-tile-body');
    if (budget) {
      const parts = atlasBudgetParts(item.budget_label);
      body.append(el('span', parts.main, 'atlas-tile-main'));
      if (parts.unit) body.append(el('span', parts.unit, 'atlas-tile-unit'));
    } else {
      const area = String((item && item.area_label) || '').trim();
      const filters = atlasFilterLine(item);
      // اگر محله placeholder است («سراسر تبریز»/«بدون محدودیت»)، عنوان کامل را
      // در main و کپشن دوبار نچاپ؛ برچسب واقعی دسته از API در main می‌آید.
      const mainLabel = !atlasIsPlaceholder(area)
        ? atlasNeighborhoodName(item)
        : faDigits(String(item.category_label || '').trim() || 'ملک');
      body.append(el('span', mainLabel, 'atlas-tile-main is-neighborhood-name'));
      if (filters) body.append(el('span', filters, 'atlas-tile-unit'));
    }
    // عنوان واقعی کمپین به‌صورت مرئی زیر عدد/محله نمایش داده می‌شود؛
    // نام دسترس‌پذیر دکمه از aria-label کامل بالا تأمین می‌شود.
    body.append(el('span', faDigits(title), 'atlas-tile-title'));
    const foot = el('span', undefined, 'atlas-tile-foot');
    const arrow = el('span', undefined, 'atlas-tile-arrow');
    arrow.setAttribute('aria-hidden', 'true');
    arrow.append(icon('next'));
    foot.append(arrow, el('span', faDigits(item.count || 0) + ' آگهی'));
    body.append(foot);
    open.append(body);

    const motif = el('span', undefined, 'atlas-tile-motif');
    motif.setAttribute('aria-hidden', 'true');
    article.append(share, open, motif);
    open.addEventListener('click', () => atlasOpenCampaign(item));
    window.requestAnimationFrame(() => atlasFitTileMain(article));
    return article;
  }

  function atlasCollectGroup(sub) {
    const seen = new Set();
    const out = [];
    function walk(node) {
      (node.campaigns || []).forEach((item) => {
        const key = String(item.short_id || item.title || '');
        if (key && !seen.has(key)) { seen.add(key); out.push(item); }
      });
      (node.children || []).forEach(walk);
    }
    walk(sub);
    return out;
  }

  function atlasSubmenuTabs(cat) {
    const subs = Array.isArray(cat.submenus) ? cat.submenus : [];
    return subs.map((sub) => ({
      id: String(sub.id),
      title: String(sub.title || ''),
      items: atlasCollectGroup(sub)
    })).filter((group) => group.items.length > 0);
  }

  function atlasTileGrid(items, kind) {
    const grid = el('div', undefined, 'atlas-tiles' + (kind === 'budget' ? ' is-budget-grid' : ''));
    const ordered = kind === 'budget'
      ? [...items].sort((a, b) => {
          const ka = atlasBudgetSortKey(a.budget_label);
          const kb = atlasBudgetSortKey(b.budget_label);
          return ka[0] - kb[0] || ka[1] - kb[1];
        })
      : [...items];
    ordered.forEach((item, index) => {
      grid.append(atlasTile(item, {kind, featured: kind === 'budget' && index === 0}));
    });
    return grid;
  }

  function atlasCategoryCard(cat) {
    const card = el('button', undefined, 'atlas-category-card cat-' + cat.value);
    card.type = 'button';
    card.dataset.category = cat.value;
    card.setAttribute('aria-expanded', 'false');
    card.setAttribute('aria-label', cat.label + '، ' + faDigits(cat.count || 0) + ' کمپین');
    const bg = el('span', undefined, 'atlas-category-bg');
    bg.style.backgroundImage = 'url("' + atlasAssetUrl(cat.value) + '")';
    bg.setAttribute('aria-hidden', 'true');
    const overlay = el('span', undefined, 'atlas-category-overlay');
    overlay.setAttribute('aria-hidden', 'true');
    const content = el('span', undefined, 'atlas-category-content');
    content.append(
      el('span', faDigits(cat.label), 'atlas-category-title'),
      el('span', faDigits(cat.count || 0) + ' کمپین', 'atlas-category-count')
    );
    const arrow = el('span', undefined, 'atlas-category-arrow');
    arrow.setAttribute('aria-hidden', 'true');
    arrow.textContent = '←';
    content.append(arrow);
    card.append(bg, overlay, content);
    return card;
  }

  function atlasDetailView(cat, initialSub, onBack, onSubChange) {
    const root = el('div', undefined, 'cmp-menu atlas-menu atlas-detail cat-' + cat.value);
    const tabs = atlasSubmenuTabs(cat);
    const direct = Array.isArray(cat.campaigns) ? cat.campaigns : [];
    let selected = tabs.some((tab) => tab.id === initialSub) ? initialSub : (tabs[0] ? tabs[0].id : '');
    atlasCurrentCategory = cat.value;
    atlasCurrentSubmenu = selected;

    const head = el('header', undefined, 'atlas-detail-head');
    const art = el('span', undefined, 'atlas-detail-art');
    art.style.backgroundImage = 'url("' + atlasAssetUrl(cat.value) + '")';
    art.setAttribute('aria-hidden', 'true');
    const inner = el('div', undefined, 'atlas-detail-inner');
    const back = el('button', undefined, 'atlas-back');
    back.type = 'button';
    back.setAttribute('aria-label', 'بازگشت به ویترین ملک تبریز');
    back.append(icon('next'));
    back.addEventListener('click', onBack);
    const copy = el('div', undefined, 'atlas-detail-copy');
    const title = el('h2', undefined, 'atlas-detail-title');
    title.textContent = faDigits(cat.label);
    const count = el('p', faDigits(cat.count || 0) + ' کمپین', 'atlas-detail-count');
    copy.append(title, count);
    inner.append(back, copy);
    head.append(art, inner);
    root.append(head);

    let tabsNav = null;
    const stage = el('div', undefined, 'atlas-detail-stage');

    function paint() {
      stage.replaceChildren();
      if (tabsNav) {
        tabsNav.querySelectorAll('.atlas-tab').forEach((btn) => {
          const on = btn.dataset.sub === selected;
          btn.classList.toggle('is-active', on);
          btn.setAttribute('aria-selected', String(on));
        });
      }
      // وقتی دسته تنها یک زیرمنو دارد، عنوان واقعی همان زیرمنو را به‌جای
      // تب‌لیست تک‌ گزینه‌ای نمایش می‌دهیم تا عنوان حذف نشود.
      if (tabs.length === 1) {
        stage.append(el('h3', faDigits(tabs[0].title), 'atlas-submenu-label'));
        stage.append(el('p', faDigits(tabs[0].items.length) + ' کمپین', 'atlas-submenu-count'));
      }
      const group = tabs.find((tab) => tab.id === selected);
      if (group) {
        const budgetLike = /بودجه|قیمت/.test(group.title)
          || group.items.every((item) => atlasIsBudgetItem(item));
        stage.append(atlasTileGrid(group.items, budgetLike ? 'budget' : 'neighborhood'));
      } else if (direct.length) {
        stage.append(atlasTileGrid(direct, direct.every(atlasIsBudgetItem) ? 'budget' : 'neighborhood'));
      }
      if (tabs.length && direct.length) {
        const extra = el('section', undefined, 'atlas-extra');
        extra.append(el('h3', faDigits(cat.label), 'atlas-extra-title'));
        extra.append(atlasTileGrid(direct, direct.every(atlasIsBudgetItem) ? 'budget' : 'neighborhood'));
        stage.append(extra);
      }
    }

    if (tabs.length > 1) {
      tabsNav = el('nav', undefined, 'atlas-tabs');
      tabsNav.setAttribute('role', 'tablist');
      tabsNav.setAttribute('aria-label', 'دسته‌بندی کمپین‌های ' + cat.label);
      tabs.forEach((tab) => {
        const btn = el('button', faDigits(tab.title), 'atlas-tab');
        btn.type = 'button';
        btn.setAttribute('role', 'tab');
        btn.setAttribute('aria-label', faDigits(tab.title));
        btn.title = faDigits(tab.title);
        btn.dataset.sub = tab.id;
        btn.addEventListener('click', () => {
          if (selected === tab.id) return;
          selected = tab.id;
          atlasCurrentSubmenu = selected;
          paint();
          atlasPersist(cat.value, selected);
          if (typeof onSubChange === 'function') onSubChange(selected);
        });
        tabsNav.append(btn);
        window.requestAnimationFrame(() => atlasFitTab(btn));
      });
      root.append(tabsNav);
    }
    root.append(stage);
    paint();
    return root;
  }

  function atlasMenuView(categories) {
    const root = el('div', undefined, 'cmp-menu atlas-menu');
    const stored = atlasReadState();
    let openCategory = stored.category && categories.some((cat) => cat.value === stored.category)
      ? stored.category : '';
    let activeSubmenu = stored.submenu || '';
    let homeScroll = 0;

    function paint() {
      root.replaceChildren();
      const panel = $('panel-campaigns');
      if (panel) panel.classList.toggle('atlas-detail-open', Boolean(openCategory));
      if (!openCategory) {
        atlasCurrentCategory = '';
        atlasCurrentSubmenu = '';
        const home = el('div', undefined, 'atlas-home');
        ATLAS_CATEGORY_ORDER.forEach((key) => {
          const cat = categories.find((entry) => entry.value === key);
          if (!cat) return;
          const card = atlasCategoryCard(cat);
          card.addEventListener('click', () => {
            const panel = $('panel-campaigns');
            homeScroll = panel ? panel.scrollTop : 0;
            openCategory = cat.value;
            activeSubmenu = '';
            atlasPersist(openCategory, activeSubmenu, 0);
            paint();
            if (panel) panel.scrollTop = 0;
          });
          home.append(card);
        });
        root.append(home);
      } else {
        const cat = categories.find((entry) => entry.value === openCategory);
        if (!cat) {
          openCategory = '';
          activeSubmenu = '';
          atlasPersist('', '', 0);
          paint();
          return;
        }
        root.append(atlasDetailView(cat, activeSubmenu, () => {
          const target = homeScroll;
          openCategory = '';
          activeSubmenu = '';
          atlasPersist('', '', target);
          paint();
          const panel = $('panel-campaigns');
          if (panel) panel.scrollTop = target;
        }, (sub) => { activeSubmenu = sub; }));
      }
    }

    paint();
    return root;
  }

  const CAMPAIGN_CATEGORY_ORDER = ATLAS_CATEGORY_ORDER;
  const CAMPAIGN_CATEGORY_LABELS = {
    golden: 'فایل‌های طلایی', apartment: 'آپارتمان', house: 'خانه و حیاط',
    shop: 'مغازه', villa: 'ویلا'
  };

  function fallbackCampaignCategories(items) {
    const map = new Map();
    items.forEach((item) => {
      const key = CAMPAIGN_CATEGORY_ORDER.includes(item.category) ? item.category : 'golden';
      if (!map.has(key)) map.set(key, {
        value: key, label: item.category_label || CAMPAIGN_CATEGORY_LABELS[key],
        count: 0, campaigns: [], submenus: []
      });
      const bucket = map.get(key);
      bucket.campaigns.push(item);
      bucket.count += 1;
    });
    return CAMPAIGN_CATEGORY_ORDER.filter((key) => map.has(key)).map((key) => map.get(key));
  }

  // حفظ دقیق اسکرول هنگام بازگشت از کمپین/آگهی (یک بار برای پنل کمپین‌ها).
  const atlasPanelEl = $('panel-campaigns');
  if (atlasPanelEl) {
    let atlasScrollFrame = 0;
    atlasPanelEl.addEventListener('scroll', () => {
      if (!atlasCurrentCategory || atlasScrollFrame) return;
      atlasScrollFrame = window.requestAnimationFrame(() => {
        atlasScrollFrame = 0;
        if (atlasCurrentCategory) atlasPersist(atlasCurrentCategory, atlasCurrentSubmenu);
      });
    }, {passive: true});
  }

  async function renderCampaignsPanel() {
    const box = $('campaign-list');
    if (!box) return;
    if (!box.childElementCount) {
      panelState(box, {state: 'loading', title: 'در حال آماده‌سازی ویترین ملک تبریز…'});
      box.classList.add('atlas-skeleton');
    }
    try {
      const response = await api('campaigns');
      const data = await response.json();
      panelFresh.set('campaigns', Date.now());
      const items = Array.isArray(data && data.items) ? data.items : [];
      let categories = Array.isArray(data && data.categories) ? data.categories : [];
      if (!categories.length && items.length) categories = fallbackCampaignCategories(items);
      categories = categories.filter((cat) => Number(cat.count || 0) > 0
        || (cat.campaigns || []).length > 0 || (cat.submenus || []).length > 0);
      if (!items.length || !categories.length) {
        box.classList.remove('atlas-skeleton');
        $('panel-campaigns')?.classList.remove('atlas-detail-open');
        panelState(box, {
          state: 'empty',
          title: 'در حال حاضر کمپین فعالی وجود ندارد',
          body: 'به‌زودی کمپین‌ها و پیشنهادهای ویژه در این بخش نمایش داده می‌شوند.'
        });
        return;
      }
      const restore = atlasReadState();
      const hasRestore = Boolean(restore.category && categories.some((cat) => cat.value === restore.category));
      box.classList.remove('atlas-skeleton');
      panelState(box, {state: 'ready'});
      box.append(atlasMenuView(categories));
      if (hasRestore) {
        const panel = $('panel-campaigns');
        if (panel) panel.scrollTop = Number(restore.scroll || 0);
      }
    } catch (e) {
      box.classList.remove('atlas-skeleton');
      $('panel-campaigns')?.classList.remove('atlas-detail-open');
      panelState(box, {
        state: 'error',
        code: (e && e.code) || '',
        title: 'دریافت کمپین‌ها ناموفق بود',
        body: (e && e.message) || 'اتصال را بررسی کن و دوباره تلاش کن.',
        retry: () => { void renderCampaignsPanel(); }
      });
      if (isOutage(e)) {
        outageBanner(true, {
          retryAfter: e && e.retryAfter,
          retry: () => { outageBanner(false); void renderCampaignsPanel(); }
        });
      }
    }
  }

  function setTab(next) {
    const active = next === 'campaigns' || next === 'visits' || next === 'profile' ? next : 'chat';
    const previous = tabBar?.dataset.active || 'chat';
    if (previous !== active) panelScroll.set(previous, (tabPanels[previous] || area).scrollTop);
    if (tabBar) {
      tabBar.dataset.active = active;
      tabBar.querySelectorAll('.tab').forEach((button) => {
        const on = button.dataset.tab === active;
        button.classList.toggle('is-active', on);
        button.setAttribute('aria-selected', String(on));
      });
    }
    Object.keys(tabPanels).forEach((name) => {
      if (tabPanels[name]) tabPanels[name].hidden = name !== active;
    });
    const appEl = document.querySelector('.app');
    if (appEl) appEl.classList.toggle('tabs-open', active !== 'chat');
    if (active !== 'campaigns' && previous === 'campaigns') atlasPersist('', '', 0);
    if (active === 'campaigns') void showPanel(active, renderCampaignsPanel);
    if (active === 'visits') void showPanel(active, renderHistoryPanel);
    if (active === 'profile') {
      const contact = JSON.stringify(readStoredContact());
      if (renderedContact !== contact) {
        renderProfilePanel();
        renderedContact = contact;
      }
      void showPanel(active, () => refreshStoryAccess(true));
    }
    if (active !== previous && panelScroll.has(active)) {
      (tabPanels[active] || area).scrollTop = panelScroll.get(active);
    }
  }

  if (tabBar) {
    tabBar.addEventListener('click', (event) => {
      const button = event.target.closest('.tab');
      if (button) setTab(button.dataset.tab);
    });
  }

  /* ---------------------------------------------------------
     تاریخچه گفت‌وگو: کشوی همبرگری (فهرست/ویرایش عنوان/حذف/بازکردن)
     --------------------------------------------------------- */
  const historyDrawer = $('history-drawer');
  const historyBackdrop = $('history-backdrop');
  const historyListEl = $('chat-history-list');
  const historyEmptyEl = $('history-empty');
  const historyOpenButton = $('history-open');
  let historyChats = [];
  let historyReturnFocus = null;

  const historyFocusable = () => focusableIn(historyDrawer);

  // P08/G12: فهرست عناصر قابل focus داخل یک ظرف + قفل Tab.
  function focusableIn(container) {
    if (!container) return [];
    return [...container.querySelectorAll(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
    )].filter((node) => !node.hidden && !node.disabled && node.offsetParent !== null);
  }

  function trapFocus(container) {
    if (!container) return;
    container.dataset.focusTrap = '1';
    container.addEventListener('keydown', (event) => {
      if (event.key !== 'Tab') return;
      const items = focusableIn(container);
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
  }

  function openHistory() {
    if (!historyDrawer) return;
    historyReturnFocus = document.activeElement;
    historyDrawer.hidden = false;
    if (historyBackdrop) historyBackdrop.hidden = false;
    historyDrawer.setAttribute('role', 'dialog');
    historyDrawer.setAttribute('aria-modal', 'true');
    if (historyOpenButton) historyOpenButton.setAttribute('aria-expanded', 'true');
    if (historyDrawer.dataset.focusTrap !== '1') trapFocus(historyDrawer);
    const first = historyDrawer.querySelector('#history-close') || historyFocusable()[0];
    if (first) first.focus({preventScroll: true});
  }

  function closeHistory() {
    const wasOpen = historyDrawer && !historyDrawer.hidden;
    if (historyDrawer) historyDrawer.hidden = true;
    if (historyBackdrop) historyBackdrop.hidden = true;
    if (historyOpenButton) {
      historyOpenButton.setAttribute('aria-expanded', 'false');
      if (wasOpen) {
        const target = historyReturnFocus && document.contains(historyReturnFocus)
          ? historyReturnFocus
          : historyOpenButton;
        if (target && typeof target.focus === 'function') target.focus({preventScroll: true});
      }
    }
    historyReturnFocus = null;
  }

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (historyDrawer && !historyDrawer.hidden) {
      event.preventDefault();
      closeHistory();
    }
  });

  let historyRequest = 0;
  function historyStatus(message) {
    const status = el('p', message);
    status.setAttribute('role', 'status');
    historyListEl.querySelector('[role="status"]')?.remove();
    historyListEl.prepend(status);
  }

  async function renderChatHistory() {
    if (!historyListEl) return;
    const request = ++historyRequest;
    if (!historyChats.length) {
      if (historyEmptyEl) historyEmptyEl.hidden = true;
      panelState(historyListEl, {state: 'loading', title: 'در حال دریافت تاریخچه…'});
    }
    try {
      const response = await api('history');
      const data = await response.json();
      if (request !== historyRequest) return;
      panelFresh.set('history', Date.now());
      historyChats = Array.isArray(data.chats) ? data.chats : [];
      panelState(historyListEl, {state: 'ready'});
    } catch (e) {
      if (request === historyRequest) {
        panelState(historyListEl, {
          state: 'error',
          code: (e && e.code) || '',
          title: 'تاریخچه در دسترس نیست.',
          body: (e && e.message) || 'اتصال را بررسی کن و دوباره تلاش کن.',
          retry: () => { void renderChatHistory(); }
        });
        if (isOutage(e)) {
          outageBanner(true, {
            retryAfter: e && e.retryAfter,
            retry: () => { outageBanner(false); void renderChatHistory(); }
          });
        }
      }
      return;
    }
    if (!historyChats.length) {
      if (historyEmptyEl) historyEmptyEl.hidden = true;
      panelState(historyListEl, {
        state: 'empty',
        title: 'هنوز گفت‌وگوی دیگری ثبت نشده است.',
        body: 'گفت‌وگوهای این نشست اینجا نگه داشته می‌شوند تا بعداً برگردی.'
      });
      return;
    }
    if (historyEmptyEl) historyEmptyEl.hidden = historyChats.length > 0;
    historyChats.forEach((chat) => {
      const item = el('div', undefined, 'history-item' + (chat.current ? ' is-current' : ''));
      const main = el('button', undefined, 'history-item-main');
      main.type = 'button';
      const created = Number(chat.created_at) * 1000;
      main.append(
        el('span', chat.title || 'گفت‌وگو', 'history-item-title'),
        el('span', created ? faDigits(new Date(created).toLocaleDateString('fa-IR')) : '', 'history-item-date'));
      main.addEventListener('click', async () => {
        if (main.disabled) return;
        main.disabled = true;
        try {
          if (controller) controller.abort();
          controller = null;
          window.clearTimeout(poll);
          busy = false;
          sendInFlightKey = '';
          ready = false;
          pendingChoiceLabel = '';
          activeSearchText = '';
          activeSearchState = '';
          pendingBatchToken = '';
          pendingNextCardScroll = false;
          scrollFreezeTop = null;
          clearCardScrollSuppression();
          follow = true;
          regionSelected = [];
          regionAnywhere = false;
          regionOpen = null;
          regionStep = null;
          regionConfirming = false;
          budgetConfirming = false;
          budgetDirty = false;
          autoContactState = 'idle';
          sharedOnlyMode = false;
          if (campaignOnlyMode) {
            campaignOnlyMode = false;
            campaignMessages.clear();
            window.history.replaceState(null, '', location.pathname);
          }
          document.querySelectorAll('.flow-choice.is-pending-click, .flow-choice.is-loading, .next-property-btn.is-loading')
            .forEach((btn) => btn.classList.remove('is-pending-click', 'is-loading'));
          document.querySelectorAll('.message.is-choices-pending').forEach(clearChoicesPending);
          hideToast();

          // Atomically bind the session and reconcile the central flow state
          // before any new input is sent; otherwise the server still sees the
          // previous conversation's state/lease and returns HTTP 409.
          await api('history/' + encodeURIComponent(chat.id) + '/activate', {
            method: 'POST', body: '{}'
          });
          panelFresh.delete('history');
          closeHistory();
          setTab('chat');
          await load();
          window.requestAnimationFrame(() => bottom());
        } catch (e) {
          notice(e.message || 'این گفت‌وگو در دسترس نیست.');
          void load();
        } finally {
          main.disabled = false;
        }
      });
      const edit = el('button', undefined, 'history-edit');
      edit.type = 'button';
      edit.append(icon('pencil'));
      edit.setAttribute('aria-label', 'ویرایش عنوان گفت‌وگو');
      edit.title = 'ویرایش عنوان';
      edit.addEventListener('click', () => {
        const input = el('input', undefined, 'history-title-input');
        input.type = 'text';
        input.value = chat.title || '';
        input.maxLength = 80;
        input.setAttribute('aria-label', 'عنوان جدید گفت‌وگو');
        const saveButton = el('button', '✓', 'history-edit');
        saveButton.type = 'button';
        saveButton.setAttribute('aria-label', 'ذخیره عنوان');
        const restore = () => item.replaceChildren(main, edit, del);
        const save = async () => {
          if (saveButton.disabled || !input.isConnected) return;
          const title = input.value.trim();
          if (!title || title === chat.title) return restore();
          saveButton.disabled = input.disabled = true;
          try {
            const response = await api('history/' + encodeURIComponent(chat.id), {method: 'PATCH', body: JSON.stringify({title})});
            chat.title = (await response.json()).title || title;
            main.querySelector('.history-item-title').textContent = chat.title;
            restore();
          } catch (e) {
            saveButton.disabled = input.disabled = false;
            historyStatus(e.message || 'ذخیره عنوان ممکن نشد.');
            input.focus();
          }
        };
        input.addEventListener('keydown', (event) => {
          if (event.isComposing) return;
          if (event.key === 'Enter') save();
          if (event.key === 'Escape') { event.stopPropagation(); restore(); }
        });
        saveButton.addEventListener('click', save);
        item.replaceChildren(input, saveButton);
        input.focus();
        input.select?.();
      });
      const del = el('button', undefined, 'history-delete');
      del.type = 'button';
      del.append(icon('trash'));
      del.setAttribute('aria-label', 'حذف گفت‌وگو');
      del.title = 'حذف گفت‌وگو';
      del.addEventListener('click', async () => {
        if (del.disabled || !window.confirm('این گفت‌وگو حذف شود؟')) return;
        del.disabled = edit.disabled = main.disabled = true;
        try {
          const response = await api('history/' + encodeURIComponent(chat.id), {method: 'DELETE'});
          await response.json();
          if (chat.current) { closeHistory(); await load(); }
          await renderChatHistory();
        } catch (e) {
          del.disabled = edit.disabled = main.disabled = false;
          historyStatus(e.message || 'حذف ممکن نشد.');
        }
      });
      item.append(main, edit, del);
      historyListEl.append(item);
    });
  }

  historyOpenButton?.addEventListener('click', async () => {
    openHistory();
    await showPanel('history', renderChatHistory);
  });
  $('history-close')?.addEventListener('click', closeHistory);
  historyBackdrop?.addEventListener('click', closeHistory);

  /* ---------------------------------------------------------
     منوی اصلی: برگشت به منوی اولیه گفت‌وگو (خرید/فروش/اجاره)
     --------------------------------------------------------- */

  const mainMenuButton = $('main-menu');

  if (mainMenuButton) {
    mainMenuButton.addEventListener('click', async () => {
      if (mainMenuButton.disabled) return;
      if (campaignCodeFromLocation()) { location.assign('/ai-chat'); return; }
      mainMenuButton.disabled = true;
      if (controller) controller.abort();
      window.clearTimeout(poll);
      try {
        await api('main-menu', {method: 'POST', body: JSON.stringify({})});
        scrollFreezeTop = null;
        follow = true;
        await load();
        bottom();
        announce('منوی اصلی گفت‌وگو باز شد.');
      } catch (error) {
        notice(error.message);
      } finally {
        mainMenuButton.disabled = false;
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

    pauseTour();
    film.pause();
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
  const bootSharedCode = sharedCodeFromLocation();
  const bootCampaignCode = campaignCodeFromLocation();
  const bootStoryCode = storyLinkFromLocation();
  deepLinkPending = Boolean(bootSharedCode || bootCampaignCode || bootStoryCode);
  document.addEventListener('click', (event) => {
    if (event.target && event.target.closest && event.target.closest('.card-action-menu, .card-menu-btn')) return;
    document.querySelectorAll('.card-action-menu').forEach((menu) => { menu.hidden = true; });
  });
  load().finally(() => {
    if (bootSharedCode) void openSharedAd(bootSharedCode);
    else if (bootCampaignCode) void openCampaign(bootCampaignCode);
    else if (bootStoryCode) void openStoryLink(bootStoryCode);
    else if (atlasReadState().category) setTab('campaigns');
  });
})();
