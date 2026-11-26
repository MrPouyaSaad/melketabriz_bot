(function () {
  'use strict';

  var page = document.querySelector('.share-page');
  if (!page) return;

  var message = page.dataset.message || '';
  var shareUrl = page.dataset.shareUrl || window.location.href;
  var officialUrl = page.dataset.officialUrl || shareUrl;
  var logoUrl = page.dataset.logoUrl || '';
  var title = page.dataset.title || 'دستیار مشاور ۲۴';
  var ref = page.dataset.ref || '';
  var endpoint = page.dataset.eventEndpoint || '';
  var status = page.querySelector('[data-status]');
  var copyButton = page.querySelector('[data-copy]');
  var shareButton = page.querySelector('[data-share]');
  var openButton = page.querySelector('[data-open]');
  var statusTimer = null;

  function setStatus(text, error, timeout) {
    if (!status) return;
    if (statusTimer) window.clearTimeout(statusTimer);
    status.textContent = text || '';
    status.classList.toggle('error', Boolean(error));
    status.classList.toggle('is-visible', Boolean(text));
    if (text) {
      statusTimer = window.setTimeout(function () {
        status.classList.remove('is-visible');
      }, timeout || (error ? 6000 : 3800));
    }
  }

  function eventSource() {
    return (window.Bale && window.Bale.WebApp) ? 'bale' : 'browser';
  }

  function record(eventName) {
    if (!endpoint || !window.fetch) return;
    try {
      window.fetch(endpoint, {
        method: 'POST',
        credentials: 'omit',
        keepalive: true,
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({event: eventName, ref: ref, source: eventSource()})
      }).catch(function () {});
    } catch (_) {}
  }

  function legacyCopy(value) {
    var field = document.createElement('textarea');
    field.value = value;
    field.setAttribute('readonly', '');
    field.style.position = 'fixed';
    field.style.top = '0';
    field.style.left = '0';
    field.style.opacity = '0';
    document.body.appendChild(field);
    field.select();
    field.setSelectionRange(0, field.value.length);
    var copied = false;
    try { copied = document.execCommand('copy'); } catch (_) { copied = false; }
    field.remove();
    return copied;
  }

  function writeClipboard() {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        return Promise.resolve(navigator.clipboard.writeText(message));
      } catch (_) {}
    }
    return legacyCopy(message)
      ? Promise.resolve()
      : Promise.reject(new Error('copy-unavailable'));
  }

  function copyMessage(successText) {
    if (copyButton && copyButton.disabled) return Promise.resolve(false);
    var label = copyButton && copyButton.querySelector('[data-copy-label]');
    var idleText = label ? label.textContent : '';
    if (copyButton) {
      copyButton.disabled = true;
      copyButton.setAttribute('aria-busy', 'true');
    }
    if (label) label.textContent = 'در حال کپی...';
    return writeClipboard().then(function () {
      record('copy');
      setStatus(successText || 'متن و لینک کپی شد.');
      return true;
    }).catch(function () {
      setStatus('کپی خودکار در این محیط پشتیبانی نمی‌شود؛ متن را انتخاب و کپی کنید.', true);
      return false;
    }).then(function (result) {
      if (copyButton) {
        copyButton.disabled = false;
        copyButton.removeAttribute('aria-busy');
      }
      if (label) label.textContent = idleText;
      return result;
    });
  }

  function loadLogoFile() {
    if (!logoUrl || typeof File !== 'function' || !navigator.canShare || !window.fetch) {
      return Promise.resolve(null);
    }
    return window.fetch(logoUrl, {credentials: 'omit'}).then(function (response) {
      if (!response.ok) throw new Error('logo-unavailable');
      return response.blob();
    }).then(function (blob) {
      var file = new File([blob], 'assistant-logo.png', {type: blob.type || 'image/png'});
      try {
        return navigator.canShare({files: [file]}) ? file : null;
      } catch (_) {
        return null;
      }
    }).catch(function () { return null; });
  }

  function setShareBusy(busy) {
    if (!shareButton) return;
    shareButton.disabled = busy;
    shareButton.classList.toggle('is-loading', busy);
    shareButton.setAttribute('aria-busy', busy ? 'true' : 'false');
    var label = shareButton.querySelector('[data-share-label]');
    if (label) label.textContent = busy ? 'در حال آماده‌سازی...' : 'ارسال به دیگران';
  }

  function shareMessage() {
    if (shareButton && shareButton.disabled) return Promise.resolve(false);
    setShareBusy(true);
    if (!navigator.share) {
      return copyMessage('ارسال مستقیم در این محیط در دسترس نیست؛ متن و لینک کپی شد.')
        .then(function (result) {
          setShareBusy(false);
          return result;
        });
    }

    record('share_sheet_request');
    var shareData = {title: title, text: message, url: officialUrl};
    return loadLogoFile().then(function (file) {
      if (file) shareData.files = [file];
      return navigator.share(shareData);
    }).then(function () {
      record('share');
      setStatus('پنجرهٔ اشتراک‌گذاری باز شد.');
      return true;
    }).catch(function (error) {
      if (error && error.name === 'AbortError') {
        setStatus('اشتراک‌گذاری لغو شد.');
        return false;
      }
      return copyMessage('ارسال مستقیم در این محیط در دسترس نبود؛ متن و لینک کپی شد.');
    }).then(function (result) {
      setShareBusy(false);
      return result;
    });
  }

  if (copyButton) copyButton.addEventListener('click', function () { copyMessage(); });
  if (shareButton) shareButton.addEventListener('click', shareMessage);
  if (openButton) openButton.addEventListener('click', function () { record('open'); });

  var bale = window.Bale && window.Bale.WebApp;
  if (bale && typeof bale.ready === 'function') {
    try { bale.ready(); } catch (_) {}
  }
})();
