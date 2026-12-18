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
  function imageProxy(src) {
    if (!src) return "";
    if (src.charAt(0) === "/") return src;
    return "/ai-chat/media?src=" + encodeURIComponent(src);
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
  var emptyEl = document.getElementById("cpEmpty");
  var startEl = document.getElementById("cpStart");

  function setState(htmlText, spin) {
    stateEl.textContent = "";
    if (spin) stateEl.appendChild(el("span", "cp-spinner"));
    stateEl.appendChild(el("p", "", htmlText));
    stateEl.hidden = false;
  }

  function renderStateOnly(message, title) {
    if (title) titleEl.textContent = title;
    gridEl.hidden = true;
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

  function card(row) {
    var article = el("article", "cp-card");
    var media = el("div", "cp-media");
    var imgSrc = imageProxy(row.image || (row.images && row.images[0]));
    if (imgSrc) {
      var img = el("img");
      img.loading = "lazy";
      img.decoding = "async";
      img.alt = row.title || "تصویر فایل";
      img.src = imgSrc;
      img.addEventListener("error", function () {
        img.remove();
        media.appendChild(el("span", "cp-noimg", "تصویر در دسترس نیست"));
      });
      media.appendChild(img);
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

    if (row.images && row.images.length > 1) {
      var gallery = el("div", "cp-gallery");
      (row.thumbnails || row.images).slice(1, 3).forEach(function (src) {
        var thumb = el("img");
        thumb.loading = "lazy";
        thumb.alt = "تصویر بیشتر";
        thumb.src = imageProxy(src);
        thumb.addEventListener("error", function () { thumb.remove(); });
        gallery.appendChild(thumb);
      });
      if (gallery.childNodes.length) article.appendChild(gallery);
    }
    return article;
  }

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
    var rows = Array.isArray(payload.rows) ? payload.rows : [];
    if (!rows.length) {
      gridEl.hidden = true;
      gridEl.textContent = "";
      emptyEl.hidden = false;
      if (payload.cache_state === "preparing") {
        setState("دریافت فایل‌های این کمپین در حال انجام است؛ چند دقیقه دیگر دوباره سر بزنید.", true);
        emptyEl.hidden = true;
      }
      return;
    }
    emptyEl.hidden = true;
    gridEl.textContent = "";
    rows.forEach(function (row) { gridEl.appendChild(card(row)); });
    gridEl.hidden = false;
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
