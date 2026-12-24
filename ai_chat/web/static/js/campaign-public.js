(function () {
  "use strict";

  var FA = "۰۱۲۳۴۵۶۷۸۹";
  function fa(value) {
    return String(value == null ? "" : value).replace(/[0-9]/g, function (d) { return FA[+d]; });
  }
  function numberFa(value) {
    var n = Number(value || 0);
    try { return fa(n.toLocaleString("en-US")).replace(/,/g, "٬"); } catch (e) { return fa(n); }
  }
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }
  function timeFa(ts) {
    if (!ts) return "";
    try {
      var date = new Date(Number(ts) * 1000);
      var d = new Intl.DateTimeFormat("fa-IR", { month: "long", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(date);
      return d;
    } catch (e) { return ""; }
  }
  function imageProxy(src, width) {
    if (!src) return "";
    var value = String(src);
    if (value.charAt(0) === "/") return value;
    var size = width ? "&w=" + encodeURIComponent(width) : "";
    return "/ai-chat/media?src=" + encodeURIComponent(value) + size;
  }
  function shortId() {
    var m = location.pathname.match(/\/ai-chat\/c\/([A-Za-z0-9_-]{6,40})(?:\/|$)/);
    return m ? m[1] : "";
  }

  var id = shortId();
  var titleEl = document.getElementById("cpTitle");
  var descEl = document.getElementById("cpDescription");
  var filtersEl = document.getElementById("cpFilters");
  var metaEl = document.getElementById("cpMeta");
  var stateEl = document.getElementById("cpState");
  var gridEl = document.getElementById("cpGrid");
  var navEl = document.getElementById("cpNav");
  var prevEl = document.getElementById("cpPrev");
  var nextEl = document.getElementById("cpNext");
  var counterEl = document.getElementById("cpCounter");
  var emptyEl = document.getElementById("cpEmpty");
  var startEl = document.getElementById("cpStart");

  var rows = [];
  var index = 0;

  function setState(htmlText, spin) {
    stateEl.textContent = "";
    if (spin) stateEl.appendChild(el("span", "cp-spinner"));
    stateEl.appendChild(el("p", "", htmlText));
    stateEl.hidden = false;
  }

  function renderStateOnly(message, title) {
    if (title) titleEl.textContent = title;
    gridEl.hidden = true;
    navEl.hidden = true;
    emptyEl.hidden = true;
    setState(message, false);
    startEl.hidden = true;
  }

  function specs(row) {
    var out = [];
    if (row.space_text) out.push(row.space_text);
    if (row.rooms != null && row.rooms !== "") out.push(fa(row.rooms) + " اتاق");
    if (row.floor_text) out.push("طبقه " + row.floor_text);
    if (row.build_type) out.push(row.build_type);
    if (row.doc_type) out.push(row.doc_type);
    if (row.year) out.push("سال " + fa(row.year));
    return out;
  }

  function mediaImage(src, width, alt, className) {
    var img = el("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = alt || "تصویر فایل";
    if (className) img.className = className;
    var base = imageProxy(src, width);
    var delays = [450, 1100, 2000];
    var attempt = 0;
    var timer = 0;
    function retry() {
      if (attempt < delays.length) {
        var wait = delays[attempt];
        attempt += 1;
        window.clearTimeout(timer);
        timer = window.setTimeout(function () {
          if (!img.isConnected) return;
          img.src = base + (base.indexOf("?") >= 0 ? "&" : "?") + "retry=" + Date.now();
        }, wait);
        return;
      }
      var box = img.parentNode;
      img.remove();
      if (box && !box.querySelector(".cp-noimg")) {
        box.appendChild(el("span", "cp-noimg", "تصویر در دسترس نیست"));
      }
    }
    img.addEventListener("load", function () { window.clearTimeout(timer); });
    img.addEventListener("error", function () {
      if (!img.getAttribute("src")) return;
      retry();
    });
    img.src = base;
    return img;
  }

  function card(row) {
    var article = el("article", "cp-card is-single");
    var media = el("div", "cp-media");
    var allImages = (Array.isArray(row.images) && row.images.length ? row.images : [row.image]).filter(Boolean);
    var mainSrc = allImages[0] || row.image || "";
    if (mainSrc) {
      var mainImg = mediaImage(mainSrc, 800, row.title || "تصویر فایل", "cp-main-img");
      media.appendChild(mainImg);
      if (allImages.length > 1) {
        var gallery = el("div", "cp-gallery");
        allImages.slice(0, 5).forEach(function (src, i) {
          var thumb = mediaImage(src, 320, "تصویر " + fa(i + 1));
          thumb.className = "cp-thumb" + (i === 0 ? " is-active" : "");
          thumb.addEventListener("click", function () {
            if (!mainImg.isConnected) return;
            mainImg.src = imageProxy(src, 800);
            gallery.querySelectorAll(".cp-thumb").forEach(function (node) {
              node.classList.toggle("is-active", node === thumb);
            });
          });
          gallery.appendChild(thumb);
        });
        media.appendChild(gallery);
      }
    } else {
      media.appendChild(el("span", "cp-noimg", "تصویر ثبت نشده"));
    }
    article.appendChild(media);

    var body = el("div", "cp-body");
    if (row.area) body.appendChild(el("div", "cp-location", row.area));
    body.appendChild(el("h3", "cp-title", row.title || "فایل ملکی"));
    body.appendChild(el("div", "cp-price", row.price_text || "قیمت ثبت نشده"));
    var specBox = el("div", "cp-specs");
    specs(row).forEach(function (text) { specBox.appendChild(el("span", "cp-spec", text)); });
    if (specBox.childNodes.length) body.appendChild(specBox);
    if (row.description) body.appendChild(el("p", "cp-desc-text", row.description));

    var foot = el("div", "cp-card-foot");
    foot.appendChild(el("span", "cp-code", row.code ? "کد فایل: " + fa(row.code) : ""));
    var ask = el("a", "cp-ask", "پرسش درباره این فایل");
    ask.href = "/ai-chat/c/" + encodeURIComponent(id) + "/start";
    foot.appendChild(ask);
    body.appendChild(foot);
    article.appendChild(body);
    return article;
  }

  function updateNav() {
    var total = rows.length;
    if (!total) {
      navEl.hidden = true;
      return;
    }
    navEl.hidden = total <= 1;
    if (counterEl) counterEl.textContent = "فایل " + fa(index + 1) + " از " + fa(total);
    if (prevEl) {
      prevEl.disabled = index <= 0;
      prevEl.setAttribute("aria-disabled", String(index <= 0));
    }
    if (nextEl) {
      var last = index >= total - 1;
      nextEl.disabled = last;
      nextEl.setAttribute("aria-disabled", String(last));
      nextEl.textContent = last ? "آخرین فایل" : "فایل بعدی";
    }
  }

  function showRow(nextIndex) {
    if (!rows.length) return;
    index = Math.max(0, Math.min(rows.length - 1, nextIndex));
    gridEl.textContent = "";
    gridEl.appendChild(card(rows[index]));
    gridEl.hidden = false;
    updateNav();
  }

  function step(delta) {
    if (!rows.length) return;
    var target = index + delta;
    if (target < 0 || target >= rows.length) return;
    showRow(target);
    if (gridEl.scrollIntoView) {
      try { gridEl.scrollIntoView({ block: "start", behavior: "smooth" }); } catch (e) { /* older browsers */ }
    }
  }

  if (prevEl) prevEl.addEventListener("click", function () { step(-1); });
  if (nextEl) nextEl.addEventListener("click", function () { step(1); });
  document.addEventListener("keydown", function (event) {
    if (!rows.length || navEl.hidden) return;
    if (event.key === "ArrowLeft") step(1);
    else if (event.key === "ArrowRight") step(-1);
  });

  function render(payload) {
    if (!payload || !payload.ok) {
      var state = payload && payload.state;
      if (state === "disabled") renderStateOnly("این لینک در حال حاضر غیرفعال است.", "کمپین غیرفعال");
      else if (state === "not_found") renderStateOnly("لینک موردنظر پیدا نشد.", "لینک نامعتبر");
      else renderStateOnly("در حال حاضر امکان نمایش فایل‌ها نیست؛ لطفاً بعداً دوباره تلاش کنید.", "موقتاً در دسترس نیست");
      return;
    }
    titleEl.textContent = payload.title || "فایل‌های پیشنهادی";
    document.title = (payload.title || "فایل‌های پیشنهادی") + " | ملک تبریز";
    if (payload.description) { descEl.textContent = payload.description; descEl.hidden = false; }
    filtersEl.textContent = "";
    if (payload.category_label) {
      var catChip = el("span", "cp-chip cp-chip-cat", payload.category_label);
      filtersEl.appendChild(catChip);
    }
    (payload.filter_labels || []).forEach(function (label) { filtersEl.appendChild(el("span", "cp-chip", label)); });
    metaEl.textContent = "";
    if (payload.count) {
      var count = el("span");
      count.appendChild(el("b", "", numberFa(payload.count)));
      count.appendChild(document.createTextNode(" فایل منطبق"));
      metaEl.appendChild(count);
    }
    if (payload.last_refresh_at) {
      var fresh = el("span");
      fresh.appendChild(document.createTextNode("آخرین به‌روزرسانی: "));
      fresh.appendChild(el("b", "", timeFa(payload.last_refresh_at)));
      metaEl.appendChild(fresh);
    }
    if (payload.chat_url) startEl.href = payload.chat_url;
    else startEl.href = "/ai-chat/c/" + encodeURIComponent(id) + "/start";

    stateEl.hidden = true;
    rows = Array.isArray(payload.rows) ? payload.rows : [];
    if (!rows.length) {
      gridEl.hidden = true;
      gridEl.textContent = "";
      navEl.hidden = true;
      emptyEl.hidden = false;
      if (payload.cache_state === "preparing") {
        setState("دریافت فایل‌های این کمپین در حال انجام است؛ چند دقیقه دیگر دوباره سر بزنید.", true);
        emptyEl.hidden = true;
      }
      return;
    }
    emptyEl.hidden = true;
    showRow(0);
  }

  function load() {
    if (!id) {
      renderStateOnly("لینک کمپین معتبر نیست.", "لینک نامعتبر");
      return;
    }
    setState("در حال بارگذاری فایل‌های منتخب…", true);
    fetch("/ai-chat/c/" + encodeURIComponent(id) + "/data", {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-AI-Chat": "1" }
    }).then(function (response) {
      if (!response.ok) throw new Error("http");
      return response.json();
    }).then(render).catch(function () {
      renderStateOnly("ارتباط برقرار نشد؛ اتصال خود را بررسی کنید و دوباره تلاش کنید.", "خطا در بارگذاری");
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", load);
  else load();
})();
