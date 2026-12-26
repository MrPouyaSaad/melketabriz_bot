(function () {
  "use strict";
  var FA = "۰۱۲۳۴۵۶۷۸۹";
  function fa(value) {
    try {
      var n = Number(value);
      if (!isFinite(n)) return String(value == null ? "—" : value);
      return n.toLocaleString("fa-IR");
    } catch (e) { return String(value == null ? "—" : value); }
  }
  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c];
    });
  }
  var _DTF_FULL = new Intl.DateTimeFormat("fa-IR", { dateStyle: "medium", timeStyle: "short" });
  function dtFa(ts) {
    if (!ts) return "—";
    try {
      var n = Number(ts);
      if (n > 1e12) n = n / 1000;
      if (!isFinite(n) || n <= 0) return "—";
      return _DTF_FULL.format(new Date(n * 1000));
    } catch (e) { return "—"; }
  }
  function numberFa(value) {
    try {
      return String(Number(value || 0).toLocaleString("en-US")).replace(/[0-9]/g, function (d) { return FA[+d]; }).replace(/,/g, "٬");
    } catch (e) { return fa(value); }
  }
  var BUDGET_KEYS = { price_min: true, price_max: true };
  function isBudgetKey(key) { return !!BUDGET_KEYS[key]; }
  function latinDigits(value) {
    return String(value == null ? "" : value).replace(/[۰-۹]/g, function (d) {
      return String(d.charCodeAt(0) - 0x06f0);
    }).replace(/[٠-٩]/g, function (d) {
      return String(d.charCodeAt(0) - 0x0660);
    });
  }
  function formatBudget(value) {
    var digits = latinDigits(value).replace(/[^0-9]/g, "").replace(/^0+(?=[0-9])/, "");
    if (!digits) return "";
    return digits.replace(/\B(?=([0-9]{3})+(?![0-9]))/g, "٬").replace(/[0-9]/g, function (d) {
      return FA[+d];
    });
  }
  function formatBudgetInput(input) {
    var value = String(input.value || "");
    var focused = document.activeElement === input;
    var caret = input.selectionStart == null ? value.length : input.selectionStart;
    var digitsBefore = latinDigits(value.slice(0, caret)).replace(/[^0-9]/g, "").length;
    var formatted = formatBudget(value);
    if (input.value !== formatted) input.value = formatted;
    if (focused && typeof input.setSelectionRange === "function") {
      var pos = 0;
      if (digitsBefore > 0) {
        var seen = 0;
        while (pos < formatted.length && seen < digitsBefore) {
          if (/[0-9۰-۹]/.test(formatted.charAt(pos))) seen += 1;
          pos += 1;
        }
      }
      try { input.setSelectionRange(pos, pos); } catch (e) {}
    }
    return formatted;
  }
  function imageProxy(src) {
    if (!src) return "";
    if (String(src).charAt(0) === "/") return src;
    return "/ai-chat/media?src=" + encodeURIComponent(src);
  }

  var STATUS_FA = { active: "فعال", inactive: "غیرفعال", preparing: "در حال دریافت", error: "خطا", draft: "پیش‌نویس", deleted: "حذف‌شده" };
  var STATUS_CLASS = { active: "active", inactive: "inactive", preparing: "preparing", error: "error", draft: "draft", deleted: "deleted" };
  var FEATURES = [
    { value: "elevator", label: "آسانسور" }, { value: "parking", label: "پارکینگ" },
    { value: "warehouse", label: "انباری" }, { value: "installation", label: "نصبیات" },
    { value: "luxury", label: "لوکس" }, { value: "ocasion", label: "معاوضه" },
    { value: "urgent", label: "فوری" }
  ];
  var CONSTRUCTS = [
    { value: "complex", label: "مجتمع" }, { value: "personal", label: "شخصی‌ساز" },
    { value: "tower", label: "برج" }
  ];
  var DEEDS = [{ value: "sixdong", label: "شش‌دانگ" }];
  var TRADES = [{ value: "خرید", label: "خرید" }, { value: "رهن و اجاره", label: "رهن و اجاره" }];
  var PTYPES = [{ value: "آپارتمان", label: "آپارتمان" }, { value: "خانه", label: "خانه ویلایی" }, { value: "مغازه", label: "مغازه" }];
  var CATEGORY_ICON = { golden: "lucide:sparkles", apartment: "lucide:building-2", house: "lucide:house", shop: "lucide:store", villa: "lucide:tree-palm" };
  var DEFAULT_CATEGORIES = [
    { value: "golden", label: "فایل‌های طلایی" }, { value: "apartment", label: "آپارتمان" },
    { value: "house", label: "خانه و حیاط" }, { value: "shop", label: "مغازه" }, { value: "villa", label: "ویلا" }
  ];

  function splitCodes(text) {
    var out = [], seen = {};
    String(text || "").split(/[\s,،;؛]+/).forEach(function (token) {
      token = token.trim().replace(/[۰-۹٠-٩]/g, function (d) {
        return String(d.charCodeAt(0) - (d >= "۰" ? 0x06f0 : 0x0660));
      });
      if (!token || seen[token]) return;
      if (!/^[0-9]{1,32}$/.test(token)) return;
      seen[token] = true;
      out.push(token);
    });
    return out;
  }

  function defaultForm() {
    return {
      title: "", description: "", category: "golden", submenu_id: "", codesMode: false, codesText: "",
      trade: "", ptype: "", construct_types: [], deed_types: [],
      area_ids: [], area_group_ids: [], area_all_selected: false,
      areaSearch: "", areaTab: "categories", areaCategory: "",
      price_min: "", price_max: "", space_min: "", space_max: "",
      rooms_min: "", rooms_max: "", floor_min: "", floor_max: "",
      total_floors_min: "", total_floors_max: "", units_min: "", units_max: "",
      features: {}
    };
  }

  function formFromItem(item) {
    var f = defaultForm();
    f.title = item.title || "";
    f.description = item.description || "";
    f.category = item.category || "golden";
    f.submenu_id = item.submenu_id ? String(item.submenu_id) : "";
    var filters = item.filters || {};
    if (filters.mode === "codes") {
      f.codesMode = true;
      f.codesText = (filters.codes || []).join("\n");
    } else {
      f.trade = filters.trade || "";
      f.ptype = filters.ptype || "";
      f.area_ids = (filters.area_ids || []).map(String);
      f.area_group_ids = (filters.area_group_ids || []).map(Number);
      f.area_all_selected = !!filters.area_all_selected;
      ["price_min", "price_max", "space_min", "space_max", "rooms_min", "rooms_max",
        "floor_min", "floor_max", "total_floors_min", "total_floors_max", "units_min", "units_max"].forEach(function (key) {
        f[key] = filters[key] == null ? "" : (isBudgetKey(key) ? formatBudget(filters[key]) : String(filters[key]));
      });
      f.construct_types = (filters.construct_types || []).slice();
      f.deed_types = (filters.deed_types || []).slice();
      FEATURES.forEach(function (feat) {
        if (filters[feat.value] === true) f.features[feat.value] = true;
      });
    }
    return f;
  }

  function collectFilters(form) {
    if (form.codesMode) {
      var codes = splitCodes(form.codesText);
      return { mode: "codes", codes: codes };
    }
    var filters = { mode: "filters" };
    if (form.trade) filters.trade = form.trade;
    if (form.ptype) filters.ptype = form.ptype;
    filters.area_ids = (form.area_ids || []).slice();
    filters.area_group_ids = (form.area_group_ids || []).slice();
    filters.area_all_selected = !!form.area_all_selected;
    ["price_min", "price_max", "space_min", "space_max", "rooms_min", "rooms_max",
      "floor_min", "floor_max", "total_floors_min", "total_floors_max", "units_min", "units_max"].forEach(function (key) {
      if (form[key] !== "" && form[key] != null) filters[key] = form[key];
    });
    if (form.construct_types && form.construct_types.length) filters.construct_types = form.construct_types.slice();
    if (form.deed_types && form.deed_types.length) filters.deed_types = form.deed_types.slice();
    FEATURES.forEach(function (feat) {
      if (form.features && form.features[feat.value]) filters[feat.value] = true;
    });
    return filters;
  }

  function hasAnyFilter(filters) {
    if (filters.mode === "codes") return (filters.codes || []).length > 0;
    for (var key in filters) {
      if (key === "mode") continue;
      var value = filters[key];
      if (Array.isArray(value) ? value.length : value != null && value !== "" && value !== false) return true;
    }
    return false;
  }

  function statusBadge(status) {
    var cls = STATUS_CLASS[status] || "inactive";
    var label = STATUS_FA[status] || "نامشخص";
    var extra = status === "preparing" ? '<span class="cmp-spin"></span>' : '<span class="cmp-dot"></span>';
    return '<span class="cmp-badge ' + cls + '">' + extra + " " + esc(label) + "</span>";
  }

  function renderChips(labels, total) {
    if (!labels || !labels.length) return "";
    var extra = (total == null ? labels.length : total) - labels.length;
    return '<div class="cmp-chip-row">' + labels.map(function (label) {
      return '<span class="cmp-mini-chip">' + esc(label) + "</span>";
    }).join("") + (extra > 0 ? '<span class="cmp-mini-chip cmp-mini-more">+' + numberFa(extra) + "</span>" : "") + "</div>";
  }

  function CampaignController(root, config) {
    var ctx = {
      root: root,
      base: config.apiPrefix || "",
      request: config.request,
      notify: config.toast || function (msg) { window.alert(msg); },
      showCreators: !!config.showCreators,
      esc: config.esc || esc,
      fa: config.fa || fa,
      dt: config.dt || dtFa
    };
    var state = {
      options: null,
      items: [],
      summary: {},
      creators: [],
      filter: "all",
      categoryFilter: "all",
      menuCategory: "golden",
      search: "",
      showDeleted: false,
      modalOpen: false,
      timer: null
    };

    function categories() {
      var list = (state.options && state.options.categories) || [];
      return list.length ? list : DEFAULT_CATEGORIES;
    }

    function categoryMeta(value) {
      var key = String(value || "golden");
      var found = categories().filter(function (item) { return item.value === key; })[0];
      return found || { value: "golden", label: "فایل‌های طلایی" };
    }

    function categoryIcon(value) {
      return CATEGORY_ICON[String(value || "golden")] || "lucide:folder";
    }

    function submenuList() {
      return (state.options && state.options.submenus) || [];
    }

    function submenuLabelPath(item) {
      var parent = item.parent_id ? submenuList().filter(function (row) { return Number(row.id) === Number(item.parent_id); })[0] : null;
      return (parent ? parent.title + " / " : "") + item.title;
    }

    async function call(path, opts) {
      var result = await ctx.request(ctx.base + path, opts || {});
      var r = result.r || {};
      var d = result.d || {};
      if (!r.ok) {
        var message = (d && (d.detail || d.message)) || ("خطای سرور (" + (r.status || "؟") + ")");
        throw new Error(message);
      }
      return d;
    }

    function rootEl(selector) { return ctx.root.querySelector(selector); }

    function shortDate(value) {
      if (!value) return "";
      return String(dtFa(value)).split(" ")[0];
    }

    function skeleton() {
      ctx.root.innerHTML =
        '<div class="cmp-root">' +
          '<div class="cmp-top">' +
            '<div class="cmp-top-title"><h2>مدیریت کمپین‌ها</h2><p>کمپین‌های واقعی، لینک اختصاصی و کش فایل‌ها</p></div>' +
            '<div class="cmp-top-actions">' +
              '<button type="button" class="btn small ghost" data-act="menus">مدیریت منوها</button>' +
              '<button type="button" class="btn small" data-act="new">کمپین جدید</button>' +
            '</div>' +
          '</div>' +
          '<div id="cmpStats" class="cmp-stats"></div>' +
          '<div class="cmp-toolbar">' +
            '<input id="cmpSearch" type="search" placeholder="جستجو در نام کمپین، سازنده یا فیلتر..." aria-label="جستجوی کمپین">' +
            '<label class="cmp-tab cmp-deleted-toggle"><input type="checkbox" id="cmpDeleted"> نمایش حذف‌شده‌ها</label>' +
          '</div>' +
          '<div id="cmpTabs" class="cmp-tabs"></div>' +
          '<div id="cmpCats" class="cmp-tabs cmp-cat-tabs" aria-label="فیلتر دسته‌بندی"></div>' +
          '<div id="cmpListArea" class="cmp-loading">در حال دریافت کمپین‌ها...</div>' +
          (ctx.showCreators ? '<div id="cmpCreatorsWrap"><div class="cmp-section-title">عملکرد سازندگان</div><div id="cmpCreators" class="cmp-creators"></div></div>' : '') +
        '</div>';
      bindRootEvents();
    }

    function bindRootEvents() {
      var search = rootEl("#cmpSearch");
      var deleted = rootEl("#cmpDeleted");
      if (search) search.addEventListener("input", function () { state.search = search.value; renderList(); });
      if (deleted) deleted.addEventListener("change", function () { state.showDeleted = deleted.checked; loadList(); });
      // The panel re-runs the loader every time the page is opened; never stack
      // click listeners on the same root or one click would open two modals.
      if (ctx.root.__cmpClickHandler) ctx.root.removeEventListener("click", ctx.root.__cmpClickHandler);
      ctx.root.__cmpClickHandler = handleRootClick;
      ctx.root.addEventListener("click", handleRootClick);
    }

    async function loadOptions() {
      try {
        state.options = await call("/options", { method: "GET" });
      } catch (error) {
        state.options = { ok: false, error: error.message };
      }
    }

    async function loadList(silent) {
      var area = rootEl("#cmpListArea");
      if (!area) return;
      if (!silent) area.innerHTML = '<div class="cmp-loading">در حال دریافت کمپین‌ها...</div>';
      try {
        var query = "?include_deleted=" + (state.showDeleted ? "true" : "false");
        var data = await call(query, { method: "GET" });
        state.items = data.items || [];
        state.summary = data.summary || {};
        state.creators = data.creators || [];
        renderStats();
        renderTabs();
        renderCats();
        renderList();
        renderCreators();
        schedulePoll();
      } catch (error) {
        area.innerHTML = '<div class="cmp-empty"><b>دریافت کمپین‌ها ناموفق بود</b>' + esc(error.message) + "</div>";
      }
    }

    function renderStats() {
      var stats = rootEl("#cmpStats");
      if (!stats) return;
      var s = state.summary || {};
      var cards = [
        { label: "همه کمپین‌ها", value: s.total || 0, icon: "lucide:layers", cls: "" },
        { label: "کمپین‌های فعال", value: s.active || 0, icon: "lucide:check-circle-2", cls: "emerald" },
        { label: "فایل‌های کش‌شده", value: s.files || 0, icon: "lucide:hard-drive", cls: "orange" },
        { label: "کمپین‌های دارای خطا", value: s.error || 0, icon: "lucide:alert-octagon", cls: "red" }
      ];
      stats.innerHTML = cards.map(function (card) {
        return '<div class="cmp-stat ' + card.cls + '"><div class="cmp-stat-ic"><iconify-icon icon="' + card.icon + '"></iconify-icon></div><div><div class="cmp-stat-label">' + esc(card.label) + '</div><div class="cmp-stat-val">' + numberFa(card.value) + '</div></div></div>';
      }).join("");
    }

    function renderTabs() {
      var tabs = rootEl("#cmpTabs");
      if (!tabs) return;
      var values = [
        { key: "all", label: "همه", count: (state.summary.total || 0) },
        { key: "active", label: "فعال", count: (state.summary.active || 0) },
        { key: "preparing", label: "در حال دریافت", count: (state.summary.preparing || 0) },
        { key: "error", label: "خطا", count: (state.summary.error || 0) },
        { key: "inactive", label: "غیرفعال/پیش‌نویس", count: (state.summary.inactive || 0) }
      ];
      tabs.innerHTML = values.map(function (item) {
        return '<button type="button" class="cmp-tab ' + (state.filter === item.key ? "active" : "") + '" data-filter="' + item.key + '">' + esc(item.label) + ' <span style="opacity:.7">' + numberFa(item.count) + '</span></button>';
      }).join("");
      tabs.querySelectorAll("[data-filter]").forEach(function (button) {
        button.addEventListener("click", function () {
          state.filter = button.getAttribute("data-filter");
          renderTabs();
          renderList();
        });
      });
    }

    function renderCats() {
      var box = rootEl("#cmpCats");
      if (!box) return;
      var summaryCats = (state.summary && state.summary.categories) || [];
      var counts = {};
      summaryCats.forEach(function (item) { counts[item.value] = item.count || 0; });
      var total = 0;
      Object.keys(counts).forEach(function (key) { total += Number(counts[key] || 0); });
      var html = '<button type="button" class="cmp-tab ' + (state.categoryFilter === "all" ? "active" : "") + '" data-cat-filter="all">همه دسته‌ها <span style="opacity:.7">' + numberFa(total) + '</span></button>';
      html += categories().map(function (cat) {
        var on = state.categoryFilter === cat.value;
        return '<button type="button" class="cmp-tab cmp-cat-tab cat-' + esc(cat.value) + (on ? " active" : "") + '" data-cat-filter="' + esc(cat.value) + '"><iconify-icon icon="' + categoryIcon(cat.value) + '"></iconify-icon>' + esc(cat.label) + ' <span style="opacity:.7">' + numberFa(counts[cat.value] || 0) + '</span></button>';
      }).join("");
      box.innerHTML = html;
      box.querySelectorAll("[data-cat-filter]").forEach(function (button) {
        button.addEventListener("click", function () {
          state.categoryFilter = button.getAttribute("data-cat-filter") || "all";
          renderCats();
          renderList();
        });
      });
    }

    function filteredItems() {
      var query = (state.search || "").trim().toLowerCase();
      return (state.items || []).filter(function (item) {
        if (state.filter !== "all" && item.status !== state.filter) return false;
        if (state.filter === "inactive" && item.status !== "inactive" && item.status !== "draft") return false;
        if (state.categoryFilter !== "all" && item.category !== state.categoryFilter) return false;
        if (!query) return true;
        var haystack = [item.title, item.builder, item.description, item.category_label,
          (item.submenu_path || []).join(" "), (item.filter_labels || []).join(" ")].join(" ").toLowerCase();
        return haystack.indexOf(query) !== -1;
      });
    }

    function categoryBadge(item) {
      var key = item.category || "golden";
      var label = item.category_label || categoryMeta(key).label;
      return '<span class="cmp-cat-badge cat-' + esc(key) + '"><iconify-icon icon="' + categoryIcon(key) + '"></iconify-icon>' + esc(label) + '</span>';
    }

    function renderList() {
      var area = rootEl("#cmpListArea");
      if (!area) return;
      var items = filteredItems();
      if (!items.length) {
        area.innerHTML = '<div class="cmp-empty"><b>کمپینی برای نمایش نیست</b>با دکمه «کمپین جدید» اولین کمپین را بسازید.</div>';
        return;
      }
      var rows = items.map(function (item) {
        var progress = item.status === "preparing"
          ? '<div class="cmp-progress"><i></i></div><div class="cmp-sub">در حال دریافت فایل‌ها...</div>'
          : "";
        var link = item.public_url || item.link || "";
        var allLabels = item.filter_labels || [];
        var chips = renderChips(allLabels.slice(0, 3), allLabels.length);
        var refreshDate = item.last_cache_refresh_at ? shortDate(item.last_cache_refresh_at) : "—";
        var attemptDate = shortDate(item.last_cache_attempt_at);
        var creator = item.created_by_name || item.builder || "—";
        var menuPath = (item.submenu_path && item.submenu_path.length ? item.submenu_path : (item.submenu_title ? [item.submenu_title] : [])).join(" / ");
        var copyBtn = '<button type="button" class="cmp-copy" data-act="copy" data-link="' + esc(link) + '" ' + (link ? '' : 'disabled') + '>' + (link ? 'کپی لینک' : 'لینک ندارد') + '</button>';
        return '<tr data-id="' + item.id + '">' +
          '<td><div class="cmp-name">' + esc(item.title || "کمپین بدون نام") + '</div>' +
            '<div class="cmp-row-meta">' + categoryBadge(item) + (menuPath ? '<span class="cmp-sub">منو: ' + esc(menuPath) + '</span>' : '') + copyBtn + '</div>' +
            chips + (item.description ? '<div class="cmp-sub cmp-desc">' + esc(item.description) + '</div>' : '') + '</td>' +
          '<td><div class="cmp-name" style="font-size:12px">' + esc(creator) + '</div><div class="cmp-sub">' + (item.created_at ? "ایجاد: " + shortDate(item.created_at) : "") + '</div></td>' +
          '<td><div class="cmp-name" style="font-size:15px">' + numberFa(item.file_count || 0) + '</div><div class="cmp-sub">' + numberFa(item.entry_count || 0) + " بازدید</div></td>" +
          '<td>' + statusBadge(item.status) + progress + (item.cache_error ? '<div class="cmp-sub" style="color:#FCA5A5">' + esc(item.cache_error) + '</div>' : '') + '</td>' +
          '<td><div class="cmp-name" style="font-size:12px">' + refreshDate + '</div>' + (attemptDate ? '<div class="cmp-sub">تلاش: ' + attemptDate + '</div>' : '') + '</td>' +
          '<td><div class="cmp-actions">' +
            '<button type="button" class="btn small ghost" data-act="detail" data-id="' + item.id + '">مشاهده</button>' +
            '<button type="button" class="btn small" data-act="edit" data-id="' + item.id + '">ویرایش</button>' +
            '<button type="button" class="cmp-ibtn" data-act="refresh" data-id="' + item.id + '" title="به‌روزرسانی فایل‌ها" aria-label="به‌روزرسانی فایل‌ها"><iconify-icon icon="lucide:refresh-cw"></iconify-icon></button>' +
            (item.status === "deleted" ? '' : '<button type="button" class="cmp-ibtn" data-act="toggle" data-id="' + item.id + '" data-active="' + (item.is_active ? "0" : "1") + '" title="' + (item.is_active ? "غیرفعال‌سازی کمپین" : "فعال‌سازی کمپین") + '" aria-label="' + (item.is_active ? "غیرفعال‌سازی کمپین" : "فعال‌سازی کمپین") + '"><iconify-icon icon="lucide:' + (item.is_active ? "pause" : "play") + '"></iconify-icon></button>') +
            '<button type="button" class="cmp-ibtn danger" data-act="delete" data-id="' + item.id + '" title="حذف کمپین" aria-label="حذف کمپین"><iconify-icon icon="lucide:trash-2"></iconify-icon></button>' +
          '</div></td>' +
        '</tr>';
      }).join("");
      area.innerHTML = '<div class="cmp-table-wrap"><table class="cmp-table"><thead><tr>' +
        '<th>نام کمپین</th><th>سازنده</th><th>فایل‌ها</th><th>وضعیت</th><th>آخرین به‌روزرسانی</th><th>عملیات</th>' +
        '</tr></thead><tbody>' + rows + '</tbody></table></div>';
    }

    function renderCreators() {
      if (!ctx.showCreators) return;
      var wrap = rootEl("#cmpCreators");
      if (!wrap) return;
      if (!state.creators || !state.creators.length) {
        wrap.innerHTML = '<div class="cmp-empty">سازنده‌ای ثبت نشده است.</div>';
        return;
      }
      wrap.innerHTML = state.creators.map(function (creator) {
        return '<div class="cmp-creator"><b>' + esc(creator.name) + '</b>' +
          '<span>' + numberFa(creator.campaigns) + ' کمپین</span>' +
          '<span>' + numberFa(creator.files) + ' فایل</span>' +
          '<span>' + numberFa(creator.entries || 0) + ' بازدید</span>' +
          '<span>' + numberFa(creator.active) + ' فعال</span></div>';
      }).join("");
    }

    function schedulePoll() {
      clearTimeout(state.timer);
      if (state.items.some(function (item) { return item.status === "preparing"; })) {
        state.timer = setTimeout(function () {
          if (!state.modalOpen) loadList(true);
        }, 3500);
      }
    }

    function handleRootClick(event) {
      if (state.modalOpen) return;
      var target = event.target.closest("[data-act]");
      if (!target) return;
      var action = target.getAttribute("data-act");
      var id = Number(target.getAttribute("data-id") || 0);
      if (action === "new") { openModal(null); return; }
      if (action === "menus") { openMenusModal(); return; }
      if (action === "detail" && id) { openDetail(id); return; }
      if (action === "edit" && id) { openEdit(id); return; }
      if (action === "refresh" && id) { refreshCampaign(id); return; }
      if (action === "toggle" && id) { toggleCampaign(id, target.getAttribute("data-active") === "1"); return; }
      if (action === "delete" && id) { deleteCampaign(id); return; }
      if (action === "copy") {
        var link = target.getAttribute("data-link") || "";
        if (link) copyLink(link);
      }
    }

    async function copyLink(link) {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(link);
          ctx.notify("لینک کپی شد.");
          return;
        }
      } catch (e) {}
      window.prompt("لینک را کپی کنید:", link);
    }

    async function refreshCampaign(id) {
      try {
        var data = await call("/" + id + "/refresh", { method: "POST" });
        var refresh = data.refresh || {};
        if (refresh.already_running) ctx.notify("دریافت فایل‌ها از قبل در حال اجراست.");
        else ctx.notify("دریافت فایل‌ها آغاز شد.");
        await loadList(true);
      } catch (error) {
        ctx.notify(error.message);
      }
    }

    async function toggleCampaign(id, active) {
      try {
        await call("/" + id + "/toggle", { method: "POST", body: JSON.stringify({ active: !!active }) });
        ctx.notify(active ? "کمپین فعال شد." : "کمپین غیرفعال شد.");
        await loadList(true);
      } catch (error) {
        ctx.notify(error.message);
      }
    }

    async function deleteCampaign(id) {
      if (!window.confirm("آیا از حذف این کمپین مطمئن هستید؟ لینک عمومی آن غیرفعال می‌شود.")) return;
      try {
        await call("/" + id, { method: "DELETE" });
        ctx.notify("کمپین حذف شد.");
        await loadList(true);
      } catch (error) {
        ctx.notify(error.message);
      }
    }

    function openEdit(id) {
      var item = state.items.filter(function (row) { return Number(row.id) === Number(id); })[0];
      if (!item) return;
      openModal(item);
    }

    function openModal(item) {
      state.modalOpen = true;
      var editing = !!item;
      var form = item ? formFromItem(item) : defaultForm();
      var modal = document.createElement("div");
      modal.className = "cmp-modal-back";
      modal.innerHTML =
        '<div class="cmp-modal" role="dialog" aria-modal="true">' +
          '<div class="cmp-modal-head"><h3>' + (editing ? "ویرایش کمپین" : "ایجاد کمپین جدید") + '</h3><button type="button" class="cmp-modal-close" data-close="1">×</button></div>' +
          '<div class="cmp-modal-body">' +
            '<div id="cmpStepPills" class="cmp-steps"></div>' +
            '<div id="cmpStepBody"></div>' +
          '</div>' +
          '<div class="cmp-modal-foot">' +
            '<div class="cmp-foot-actions">' +
              '<button type="button" class="btn small ghost" data-nav="prev">قبلی</button>' +
              '<button type="button" class="btn small" data-nav="next">بعدی</button>' +
            '</div>' +
            '<div class="cmp-foot-actions">' +
              (!editing ? '<button type="button" class="btn small ghost" data-act="draft">ذخیره پیش‌نویس</button>' : '') +
              '<button type="button" class="btn small" data-act="submit">' + (editing ? "ذخیره تغییرات" : "ایجاد کمپین و لینک") + '</button>' +
            '</div>' +
          '</div>' +
        '</div>';
      document.body.appendChild(modal);

      var step = 1;
      var previewToken = 0;

      function closeModal() {
        state.modalOpen = false;
        if (modal.parentNode) modal.parentNode.removeChild(modal);
      }

      function stepLabels() {
        return ["اطلاعات", "نوع معامله", "مناطق", "بودجه و متراژ", "امکانات", "پیش‌نمایش"];
      }

      function renderPills() {
        var pills = modal.querySelector("#cmpStepPills");
        if (!pills) return;
        pills.innerHTML = stepLabels().map(function (label, index) {
          var number = index + 1;
          return '<button type="button" class="cmp-step-pill ' + (step === number ? "active" : "") + '" data-step="' + number + '"><i>' + number + '</i>' + esc(label) + '</button>';
        }).join("");
        pills.querySelectorAll("[data-step]").forEach(function (button) {
          button.addEventListener("click", function () {
            var next = Number(button.getAttribute("data-step"));
            if (next > step && step === 1 && !form.title.trim()) {
              ctx.notify("نام کمپین را وارد کنید.");
              return;
            }
            step = next;
            renderStep();
          });
        });
      }

      function updateField(target) {
        var key = target.getAttribute("data-f");
        if (!key) return;
        if (key === "codesMode") {
          form.codesMode = !!target.checked;
          renderStep();
          return;
        }
        if (key === "area_all_selected") {
          form.area_all_selected = !!target.checked;
          if (form.area_all_selected) {
            form.area_ids = [];
            form.area_group_ids = [];
          }
          renderStep();
          return;
        }
        if (isBudgetKey(key)) {
          form[key] = formatBudgetInput(target);
          return;
        }
        form[key] = target.type === "checkbox" ? !!target.checked : target.value;
      }

      function updateMulti(target) {
        var key = target.getAttribute("data-multi");
        if (!key) return;
        var value = target.value;
        form[key] = form[key] || [];
        if (target.checked) {
          if (form[key].indexOf(value) === -1) form[key].push(value);
        } else {
          form[key] = form[key].filter(function (item) { return item !== value; });
        }
      }

      function areaSelectionText() {
        if (form.area_all_selected) return "سراسر تبریز (بدون محدودیت منطقه) انتخاب شده";
        return numberFa(form.area_ids.length) + " منطقه انتخاب شده";
      }

      function addAreaIds(ids) {
        form.area_ids = form.area_ids || [];
        (ids || []).forEach(function (id) {
          id = String(id);
          if (id && form.area_ids.indexOf(id) === -1) form.area_ids.push(id);
        });
        if ((ids || []).length) form.area_all_selected = false;
      }

      function removeAreaIds(ids) {
        var removeSet = {};
        (ids || []).forEach(function (id) { removeSet[String(id)] = true; });
        form.area_ids = (form.area_ids || []).filter(function (id) { return !removeSet[String(id)]; });
      }

      function updateArea(target) {
        var value = String(target.value);
        form.area_ids = form.area_ids || [];
        if (target.checked) {
          addAreaIds([value]);
        } else {
          form.area_ids = form.area_ids.filter(function (item) { return item !== value; });
        }
        var label = target.closest(".cmp-check");
        if (label) label.classList.toggle("checked", target.checked);
        var selected = modal.querySelector("#cmpAreaSelected");
        if (selected) selected.textContent = areaSelectionText();
      }

      function toggleGroup(group) {
        var ids = (group.region_ids || []).map(String);
        var allSelected = ids.length > 0 && ids.every(function (id) { return form.area_ids.indexOf(id) !== -1; });
        if (allSelected) {
          removeAreaIds(ids);
          form.area_group_ids = (form.area_group_ids || []).filter(function (id) { return String(id) !== String(group.id); });
        } else {
          addAreaIds(ids);
          if (form.area_group_ids.indexOf(group.id) === -1) form.area_group_ids.push(group.id);
        }
        renderStep();
      }

      function regionCategories() {
        return (state.options && state.options.region_categories) || [];
      }

      function findRegionCategory(name) {
        return regionCategories().filter(function (cat) { return cat.name === name; })[0] || null;
      }

      function setRegionCategorySelected(cat, selected) {
        if (!cat) return;
        if (selected) addAreaIds(cat.area_ids || []);
        else removeAreaIds(cat.area_ids || []);
        renderStep();
      }

      function renderAllAreasPane(options, areas, groups, search, filteredAreas) {
        var searchRow = '<div class="cmp-area-search">' +
          '<input type="search" data-area-search="1" value="' + esc(form.areaSearch || "") + '" placeholder="جستجوی منطقه یا محله">' +
          '<button type="button" class="btn small" data-act="select-all-areas">انتخاب همه</button>' +
          '<button type="button" class="btn small ghost" data-act="clear-areas">پاک کردن</button></div>';
        var groupsHtml = groups.length
          ? '<div class="cmp-section-title" style="margin-top:0">گروه‌های مناطق آماده</div><div class="cmp-groups">' + groups.map(function (group) {
              var ids = (group.region_ids || []).map(String);
              var active = ids.length > 0 && ids.every(function (id) { return form.area_ids.indexOf(id) !== -1; });
              return '<button type="button" class="cmp-group-btn' + (active ? " active" : "") + '" data-group="' + group.id + '">' + esc(group.name) + ' (' + numberFa(ids.length) + ')</button>';
            }).join("") + '</div>'
          : "";
        var boxHtml = '<div class="cmp-area-box" id="cmpAreaBox">' + (areas.length
          ? (filteredAreas.length ? filteredAreas.map(function (area) {
              var value = String(area.value);
              var checked = form.area_ids.indexOf(value) !== -1;
              return '<label class="cmp-check' + (checked ? " checked" : "") + '" data-area-name="' + esc(area.label) + '"><input type="checkbox" data-area="1" value="' + esc(value) + '" ' + (checked ? "checked" : "") + '><span title="' + esc(area.label) + '">' + esc(area.label) + '</span></label>';
            }).join("") : '<div class="cmp-empty">منطقه‌ای با این جستجو پیدا نشد.</div>')
          : '<div class="cmp-empty">فهرست مناطق در دسترس نیست.</div>') + '</div>';
        return searchRow + groupsHtml + boxHtml;
      }

      function renderCategoriesPane(options) {
        var cats = regionCategories();
        if (!cats.length) {
          return '<div class="cmp-empty">دسته‌بندی مناطق در دسترس نیست؛ از تب «کل مناطق» استفاده کنید.</div>';
        }
        var current = form.areaCategory ? findRegionCategory(form.areaCategory) : null;
        if (current) {
          var q = String(form.areaSearch || "").toLowerCase();
          var matched = 0;
          var itemsHtml = (current.items || []).map(function (item, index) {
            var ids = (item.area_ids || []).map(String);
            var chosenCount = ids.filter(function (id) { return form.area_ids.indexOf(id) !== -1; }).length;
            var checked = ids.length > 0 && chosenCount === ids.length;
            var partial = chosenCount > 0 && !checked;
            var hidden = q && String(item.label || "").toLowerCase().indexOf(q) === -1;
            if (!hidden) matched += 1;
            var title = ids.length > 1 ? (ids.length + " منطقه در منبع") : (ids.length ? item.label : "در فهرست فعلی منبع یافت نشد");
            return '<label class="cmp-check' + (checked ? " checked" : "") + (ids.length ? "" : " cmp-area-disabled") + '" data-area-name="' + esc(item.label) + '" style="' + (hidden ? "display:none" : "") + '">' +
              '<input type="checkbox" data-cat-item="' + index + '" value="' + esc(item.label) + '" ' + (checked ? "checked" : "") + ' ' + (partial ? 'data-indeterminate="1"' : "") + (ids.length ? "" : "disabled") + '>' +
              '<span title="' + esc(title) + '">' + esc(item.label) + '</span></label>';
          }).join("");
          var allIds = (current.area_ids || []).map(String);
          var selectedCount = allIds.filter(function (id) { return form.area_ids.indexOf(id) !== -1; }).length;
          var allSelected = allIds.length > 0 && selectedCount === allIds.length;
          return '<div class="cmp-area-subbar">' +
              '<button type="button" class="btn small ghost" data-area-back="1">→ بازگشت به دسته‌بندی‌ها</button>' +
              '<strong style="font-size:13px">' + esc(current.name) + '</strong>' +
            '</div>' +
            '<div class="cmp-area-subbar">' +
              '<span class="cmp-selection" style="margin:0">' + numberFa(selectedCount) + ' از ' + numberFa(allIds.length) + ' منطقهٔ این دسته انتخاب شده</span>' +
              '<div style="display:flex;gap:6px">' +
                '<button type="button" class="btn small" data-cat-select="' + esc(current.name) + '">' + (allSelected ? "لغو کل دسته" : "انتخاب کل دسته") + '</button>' +
                '<button type="button" class="btn small ghost" data-cat-clear="' + esc(current.name) + '">لغو مناطق دسته</button>' +
              '</div>' +
            '</div>' +
            '<div class="cmp-area-search"><input type="search" data-area-search="1" value="' + esc(form.areaSearch || "") + '" placeholder="جستجو در مناطق این دسته"></div>' +
            '<div class="cmp-area-box" id="cmpAreaBox">' + itemsHtml + '</div>' +
            '<div class="cmp-empty" id="cmpAreaSearchEmpty" style="' + (matched || !current.items.length ? "display:none" : "") + '">منطقه‌ای با این جستجو در این دسته پیدا نشد.</div>';
        }
        return '<div class="cmp-note" style="margin-bottom:10px">دسته‌بندی‌های مناطق، همان دسته‌های موجود در AI Chat است. می‌توانید کل یک دسته را انتخاب کنید یا وارد آن شوید مناطق دلخواه را بردارید.</div>' +
          '<div class="cmp-region-cats">' + cats.map(function (cat) {
            var ids = (cat.area_ids || []).map(String);
            var selCount = ids.filter(function (id) { return form.area_ids.indexOf(id) !== -1; }).length;
            var allSelected = ids.length > 0 && selCount === ids.length;
            return '<div class="cmp-region-cat-card' + (selCount ? " has-selected" : "") + '">' +
              '<div class="cmp-region-cat-head"><span class="cmp-region-cat-title">' + esc(cat.name) + '</span><span class="cmp-region-cat-meta">' + numberFa(cat.region_count || (cat.items || []).length) + ' منطقه</span></div>' +
              '<div class="cmp-region-cat-meta">' + (selCount ? numberFa(selCount) + ' منطقه از این دسته انتخاب شده' : 'هنوز منطقه‌ای از این دسته انتخاب نشده') + '</div>' +
              '<div class="cmp-region-cat-actions">' +
                '<button type="button" class="btn small ' + (allSelected ? "ghost" : "") + '" data-cat-toggle="' + esc(cat.name) + '"' + (ids.length ? "" : " disabled") + '>' + (allSelected ? "لغو انتخاب دسته" : "انتخاب کل دسته") + '</button>' +
                '<button type="button" class="btn small ghost" data-cat-open="' + esc(cat.name) + '">مشاهده و انتخاب مناطق</button>' +
              '</div></div>';
          }).join("") + '</div>';
      }

      function submenuOptions(category, selected) {
        var all = submenuList().filter(function (row) { return row.category === category; });
        var parentIds = {};
        all.forEach(function (row) { if (row.parent_id) parentIds[Number(row.parent_id)] = true; });
        var leaves = all.filter(function (row) {
          return !parentIds[Number(row.id)] && (row.is_active || String(row.id) === String(selected));
        });
        var html = '<option value="">بدون منو — نمایش مستقیم زیر دسته</option>';
        leaves.forEach(function (row) {
          html += '<option value="' + esc(row.id) + '" ' + (String(selected || "") === String(row.id) ? "selected" : "") + '>' +
            esc(submenuLabelPath(row)) + (row.is_active ? "" : " (غیرفعال)") + '</option>';
        });
        if (selected && !leaves.some(function (row) { return String(row.id) === String(selected); })) {
          html += '<option value="' + esc(selected) + '" selected>منوی نامعتبر — انتخاب دوباره</option>';
        }
        return html;
      }

      function renderStep() {
        renderPills();
        var body = modal.querySelector("#cmpStepBody");
        if (!body) return;
        var html = "";
        if (step === 1) {
          html = '<div class="cmp-form-grid">' +
            '<div class="cmp-field"><label>نام کمپین</label><input type="text" data-f="title" value="' + esc(form.title) + '" placeholder="مثلاً کمپین آپارتمان‌های مرکز شهر"><div class="hint">نامی که در فهرست و جزئیات کمپین نمایش داده می‌شود.</div></div>' +
            '<div class="cmp-field"><label>دسته‌بندی کمپین</label>' +
              '<div class="cmp-cat-picker" id="cmpCatPicker">' + categories().map(function (cat) {
                var active = form.category === cat.value;
                return '<button type="button" class="cmp-cat-opt cat-' + esc(cat.value) + (active ? " active" : "") + '" data-pick-cat="' + esc(cat.value) + '"><iconify-icon icon="' + categoryIcon(cat.value) + '"></iconify-icon><span>' + esc(cat.label) + '</span></button>';
              }).join("") + '</div>' +
              '<div class="hint">دسته‌بندی مشخص می‌کند این کمپین در کدام بخش از منوی کاربر نمایش داده شود.</div>' +
            '</div>' +
            '<div class="cmp-field"><label>منوی نمایش (اختیاری)</label><select data-f="submenu_id">' + submenuOptions(form.category, form.submenu_id) + '</select>' +
              '<div class="hint">می‌توانید کمپین را به منوی نهایی این دسته وصل کنید، یا بدون منو مستقیماً زیر خود دسته نمایش دهید. منوها از دکمه «مدیریت منوها» ساخته می‌شوند.</div>' +
            '</div>' +
            '<div class="cmp-field"><label>توضیحات (اختیاری)</label><textarea data-f="description" placeholder="هدف کمپین، مخاطب یا توضیح کوتاه">' + esc(form.description) + '</textarea></div>' +
            '<div class="cmp-note">فیلتر سال ساخت در مسیر جستجوی واقعی منبع پشتیبانی نمی‌شود و در فرم نمایش داده نمی‌شود.</div>' +
            '<div class="cmp-field"><label style="display:flex;align-items:center;gap:8px;cursor:pointer"><input type="checkbox" data-f="codesMode" ' + (form.codesMode ? "checked" : "") + ' style="width:15px;height:15px"> استفاده از کدهای آگهی به‌جای فیلترها (پیشرفته)</label>' +
              (form.codesMode ? '<textarea data-f="codesText" placeholder="هر کد را در یک خط یا با فاصله وارد کنید">' + esc(form.codesText) + '</textarea>' : '') +
            '</div>' +
          '</div>';
        } else if (step === 2) {
          html = '<div class="cmp-form-grid two">' +
            '<div class="cmp-field"><label>نوع معامله</label><select data-f="trade"><option value="">همه</option>' + TRADES.map(function (item) { return '<option value="' + esc(item.value) + '" ' + (form.trade === item.value ? "selected" : "") + '>' + esc(item.label) + '</option>'; }).join("") + '</select></div>' +
            '<div class="cmp-field"><label>نوع ملک</label><select data-f="ptype"><option value="">همه</option>' + PTYPES.map(function (item) { return '<option value="' + esc(item.value) + '" ' + (form.ptype === item.value ? "selected" : "") + '>' + esc(item.label) + '</option>'; }).join("") + '</select></div>' +
          '</div>' +
          '<div class="cmp-section-title">نوع ساخت</div><div class="cmp-check-grid">' + CONSTRUCTS.map(function (item) {
            return '<label class="cmp-check ' + (form.construct_types.indexOf(item.value) !== -1 ? "checked" : "") + '"><input type="checkbox" data-multi="construct_types" value="' + esc(item.value) + '" ' + (form.construct_types.indexOf(item.value) !== -1 ? "checked" : "") + '><span>' + esc(item.label) + '</span></label>';
          }).join("") + '</div>' +
          '<div class="cmp-section-title">نوع سند</div><div class="cmp-check-grid">' + DEEDS.map(function (item) {
            return '<label class="cmp-check ' + (form.deed_types.indexOf(item.value) !== -1 ? "checked" : "") + '"><input type="checkbox" data-multi="deed_types" value="' + esc(item.value) + '" ' + (form.deed_types.indexOf(item.value) !== -1 ? "checked" : "") + '><span>' + esc(item.label) + '</span></label>';
          }).join("") + '</div>';
        } else if (step === 3) {
          var options = state.options || {};
          var areas = options.areas || [];
          var groups = options.region_groups || [];
          var search = form.areaSearch || "";
          var filteredAreas = areas.filter(function (area) {
            return !search || String(area.label || "").toLowerCase().indexOf(search.toLowerCase()) !== -1;
          });
          var areaTab = form.areaTab === "all" ? "all" : "categories";
          html = '<div class="cmp-area-tabs">' +
              '<button type="button" class="cmp-area-tab' + (areaTab === "categories" ? " active" : "") + '" data-area-tab="categories"><iconify-icon icon="lucide:layers"></iconify-icon> دسته‌بندی‌ها</button>' +
              '<button type="button" class="cmp-area-tab' + (areaTab === "all" ? " active" : "") + '" data-area-tab="all"><iconify-icon icon="lucide:map"></iconify-icon> کل مناطق</button>' +
            '</div>' +
            (areaTab === "all" ? renderAllAreasPane(options, areas, groups, search, filteredAreas) : renderCategoriesPane(options)) +
            '<div class="cmp-selection" id="cmpAreaSelected">' + areaSelectionText() + '</div>' +
            '<label class="cmp-check' + (form.area_all_selected ? " checked" : "") + '" style="margin-top:10px"><input type="checkbox" data-f="area_all_selected" ' + (form.area_all_selected ? "checked" : "") + '><span>بدون محدودیت منطقه (سراسر تبریز)</span></label>';
          if (options.area_source_error) html += '<div class="cmp-error-box">' + esc(options.area_source_error) + '</div>';
        } else if (step === 4) {
          html = '<div class="cmp-form-grid two">' +
            rangeField("price_min", "price_max", "حداقل بودجه (تومان)", "حداکثر بودجه (تومان)") +
            rangeField("space_min", "space_max", "حداقل متراژ (متر)", "حداکثر متراژ (متر)") +
            rangeField("rooms_min", "rooms_max", "حداقل تعداد اتاق", "حداکثر تعداد اتاق") +
            rangeField("floor_min", "floor_max", "حداقل طبقه", "حداکثر طبقه") +
            rangeField("total_floors_min", "total_floors_max", "حداقل کل طبقات", "حداکثر کل طبقات") +
            rangeField("units_min", "units_max", "حداقل واحد در طبقه", "حداکثر واحد در طبقه") +
          '</div>';
        } else if (step === 5) {
          html = '<div class="cmp-section-title">امکانات</div><div class="cmp-check-grid features">' + FEATURES.map(function (item) {
            return '<label class="cmp-check ' + (form.features[item.value] ? "checked" : "") + '"><input type="checkbox" data-feature="' + item.value + '" ' + (form.features[item.value] ? "checked" : "") + '><span>' + esc(item.label) + '</span></label>';
          }).join("") + '</div>';
        } else {
          html = '<div class="cmp-preview-box"><h4>پیش‌نمایش فیلترها</h4><div id="cmpPreviewChips" class="cmp-preview-chips"></div><div id="cmpCountBox" class="cmp-count-box"><span class="cmp-count-val muted">برای شمارش فایل‌های منطبق، دکمهٔ زیر را بزنید.</span></div><button type="button" class="btn small ghost" id="cmpPreviewBtn" style="margin-top:12px">بررسی تعداد فایل‌های منطبق</button></div>';
        }
        body.innerHTML = html;
        body.querySelectorAll('[data-indeterminate="1"]').forEach(function (input) { input.indeterminate = true; });
        bindStepEvents(body);
        if (step === 6) runPreview();
      }

      function rangeField(minKey, maxKey, minLabel, maxLabel) {
        var minBudget = isBudgetKey(minKey);
        var maxBudget = isBudgetKey(maxKey);
        var budgetAttrs = ' dir="ltr" autocomplete="off" placeholder="مثلاً ۵٬۰۰۰٬۰۰۰٬۰۰۰" data-budget="1"';
        return '<div class="cmp-field"><label>' + esc(minLabel) + '</label><input type="text" inputmode="numeric"' + (minBudget ? budgetAttrs : '') + ' data-f="' + minKey + '" value="' + esc(form[minKey]) + '"></div>' +
          '<div class="cmp-field"><label>' + esc(maxLabel) + '</label><input type="text" inputmode="numeric"' + (maxBudget ? budgetAttrs : '') + ' data-f="' + maxKey + '" value="' + esc(form[maxKey]) + '"></div>';
      }

      function bindStepEvents(body) {
        // Assign handlers instead of stacking addEventListener on every renderStep();
        // otherwise non-idempotent toggles fire multiple times and cancel themselves.
        body.onchange = function (event) {
          var target = event.target;
          if (target.getAttribute("data-f")) updateField(target);
          if (target.getAttribute("data-multi")) updateMulti(target);
          if (target.getAttribute("data-area")) updateArea(target);
          if (target.getAttribute("data-cat-item") != null && target.getAttribute("data-cat-item") !== "") {
            var cat = findRegionCategory(form.areaCategory);
            var item = cat && (cat.items || [])[Number(target.getAttribute("data-cat-item"))];
            if (item) {
              if (target.checked) addAreaIds(item.area_ids || []);
              else removeAreaIds(item.area_ids || []);
              renderStep();
            }
          }
          if (target.getAttribute("data-feature")) {
            form.features = form.features || {};
            form.features[target.getAttribute("data-feature")] = !!target.checked;
            var label = target.closest(".cmp-check");
            if (label) label.classList.toggle("checked", target.checked);
          }
        };
        body.oninput = function (event) {
          var target = event.target;
          if (target.getAttribute("data-f")) updateField(target);
          if (target.getAttribute("data-area-search")) {
            form.areaSearch = target.value;
            var box = body.querySelector("#cmpAreaBox");
            var visibleCount = 0;
            if (box) {
              box.querySelectorAll("[data-area-name]").forEach(function (label) {
                var name = label.getAttribute("data-area-name") || "";
                var show = !target.value || name.toLowerCase().indexOf(target.value.toLowerCase()) !== -1;
                label.style.display = show ? "" : "none";
                if (show) visibleCount += 1;
              });
            }
            var emptyBox = body.querySelector("#cmpAreaSearchEmpty");
            if (emptyBox) emptyBox.style.display = visibleCount ? "none" : "";
          }
        };
        body.onclick = function (event) {
          var target = event.target.closest("[data-close],[data-nav],[data-act],[data-group],[data-step],[data-pick-cat],[data-area-tab],[data-area-back],[data-cat-open],[data-cat-toggle],[data-cat-select],[data-cat-clear]");
          if (!target) return;
          if (target.getAttribute("data-nav") === "prev") {
            if (step > 1) { step -= 1; renderStep(); }
            return;
          }
          if (target.getAttribute("data-nav") === "next") {
            if (step === 1 && !form.title.trim()) { ctx.notify("نام کمپین را وارد کنید."); return; }
            if (step < 6) { step += 1; renderStep(); }
            return;
          }
          if (target.getAttribute("data-close")) { closeModal(); return; }
          var pickedCat = target.getAttribute("data-pick-cat");
          if (pickedCat) {
            if (form.category !== pickedCat) {
              form.category = pickedCat;
              form.submenu_id = "";
              renderStep();
            }
            return;
          }
          var areaTabBtn = target.getAttribute("data-area-tab");
          if (areaTabBtn) {
            form.areaTab = areaTabBtn === "all" ? "all" : "categories";
            form.areaCategory = "";
            form.areaSearch = "";
            renderStep();
            return;
          }
          if (target.getAttribute("data-area-back")) {
            form.areaCategory = "";
            form.areaSearch = "";
            renderStep();
            return;
          }
          var openCatName = target.getAttribute("data-cat-open");
          if (openCatName) {
            form.areaCategory = openCatName;
            form.areaSearch = "";
            renderStep();
            return;
          }
          var toggleCatName = target.getAttribute("data-cat-toggle");
          if (toggleCatName) {
            var toggleCat = findRegionCategory(toggleCatName);
            var tIds = ((toggleCat && toggleCat.area_ids) || []).map(String);
            var tAll = tIds.length > 0 && tIds.every(function (id) { return form.area_ids.indexOf(id) !== -1; });
            setRegionCategorySelected(toggleCat, !tAll);
            return;
          }
          var selectCatName = target.getAttribute("data-cat-select");
          if (selectCatName) {
            var selCat = findRegionCategory(selectCatName);
            var sIds = ((selCat && selCat.area_ids) || []).map(String);
            var sAll = sIds.length > 0 && sIds.every(function (id) { return form.area_ids.indexOf(id) !== -1; });
            setRegionCategorySelected(selCat, !sAll);
            return;
          }
          var clearCatName = target.getAttribute("data-cat-clear");
          if (clearCatName) {
            setRegionCategorySelected(findRegionCategory(clearCatName), false);
            return;
          }
          if (target.getAttribute("data-act") === "select-all-areas") {
            var allSourceIds = ((state.options || {}).areas || []).map(function (a) { return String(a.value); });
            form.area_ids = [];
            addAreaIds(allSourceIds);
            renderStep();
            return;
          }
          if (target.getAttribute("data-act") === "clear-areas") {
            form.area_ids = [];
            form.area_group_ids = [];
            form.area_all_selected = false;
            form.areaSearch = "";
            renderStep();
            return;
          }
          var groupId = target.getAttribute("data-group");
          if (groupId) {
            var options = state.options || {};
            var group = (options.region_groups || []).filter(function (item) { return String(item.id) === String(groupId); })[0];
            if (group) toggleGroup(group);
          }
          if (target.id === "cmpPreviewBtn") runPreview();
        };
      }

      async function runPreview() {
        var chips = modal.querySelector("#cmpPreviewChips");
        var countBox = modal.querySelector("#cmpCountBox");
        if (!chips || !countBox) return;
        var filters = collectFilters(form);
        if (!hasAnyFilter(filters)) {
          chips.innerHTML = "";
          countBox.innerHTML = '<span class="cmp-count-val muted">برای شمارش فایل‌ها حداقل یک فیلتر انتخاب کنید.</span>';
          return;
        }
        chips.innerHTML = '<span class="cmp-count-note">در حال بررسی فیلترها...</span>';
        countBox.innerHTML = "";
        try {
          var data = await call("/preview", { method: "POST", body: JSON.stringify({ filters: filters }) });
          var labels = data.filter_labels || [];
          chips.innerHTML = labels.length ? labels.map(function (label) {
            return '<span class="cmp-mini-chip">' + esc(label) + '</span>';
          }).join("") : '<span class="cmp-count-note">فیلتری انتخاب نشده است.</span>';
          var countText = numberFa(data.count || 0) + (data.exact ? " فایل منطبق" : " فایل (حداقل)");
          countBox.innerHTML = '<span class="cmp-count-val">' + countText + '</span><span class="cmp-count-note">' + esc(data.note || "") + '</span>';
        } catch (error) {
          chips.innerHTML = "";
          countBox.innerHTML = '<span class="cmp-count-val muted">' + esc(error.message) + '</span>';
        }
      }

      async function submit(draft) {
        var filters = collectFilters(form);
        if (!form.title.trim()) { ctx.notify("نام کمپین را وارد کنید."); step = 1; renderStep(); return; }
        var body = {
          title: form.title.trim(), description: form.description.trim(),
          category: form.category || "golden",
          submenu_id: form.submenu_id ? Number(form.submenu_id) : null,
          filters: filters
        };
        if (draft) body.draft = true;
        try {
          if (editing) {
            await call("/" + item.id, { method: "PATCH", body: JSON.stringify(body) });
            ctx.notify("کمپین ذخیره شد. در صورت تغییر فیلترها، دریافت فایل‌ها آغاز می‌شود.");
          } else {
            await call("", { method: "POST", body: JSON.stringify(body) });
            ctx.notify(draft ? "پیش‌نویس کمپین ذخیره شد." : "کمپین ایجاد شد و دریافت فایل‌ها آغاز شد.");
          }
          closeModal();
          await loadList(true);
        } catch (error) {
          ctx.notify(error.message);
        }
      }

      modal.addEventListener("click", function (event) {
        var target = event.target;
        if (target === modal) { closeModal(); return; }
        if (target.getAttribute && target.getAttribute("data-close")) { closeModal(); return; }
      });
      modal.querySelector("[data-close]").addEventListener("click", closeModal);
      modal.querySelector('[data-nav="prev"]').addEventListener("click", function () {
        if (step > 1) { step -= 1; renderStep(); }
      });
      modal.querySelector('[data-nav="next"]').addEventListener("click", function () {
        if (step === 1 && !form.title.trim()) { ctx.notify("نام کمپین را وارد کنید."); return; }
        if (step < 6) { step += 1; renderStep(); }
      });
      var draftButton = modal.querySelector('[data-act="draft"]');
      if (draftButton) draftButton.addEventListener("click", function () { submit(true); });
      modal.querySelector('[data-act="submit"]').addEventListener("click", function () { submit(false); });

      renderStep();
    }

    async function openDetail(id) {
      state.modalOpen = true;
      var modal = document.createElement("div");
      modal.className = "cmp-modal-back";
      modal.innerHTML = '<div class="cmp-modal small" role="dialog" aria-modal="true"><div class="cmp-modal-head"><h3>جزئیات کمپین</h3><button type="button" class="cmp-modal-close" data-close="1">×</button></div><div class="cmp-modal-body"><div class="cmp-loading">در حال دریافت جزئیات...</div></div><div class="cmp-modal-foot"><div class="cmp-foot-actions"><button type="button" class="btn small ghost" data-close="1">بستن</button></div><div class="cmp-foot-actions" id="cmpDetailActions"></div></div></div>';
      document.body.appendChild(modal);
      var closeModal = function () {
        state.modalOpen = false;
        if (modal.parentNode) modal.parentNode.removeChild(modal);
      };
      modal.addEventListener("click", function (event) {
        if (event.target === modal || (event.target.getAttribute && event.target.getAttribute("data-close"))) closeModal();
      });
      modal.querySelector("[data-close]").addEventListener("click", closeModal);

      var body = modal.querySelector(".cmp-modal-body");
      var actions = modal.querySelector("#cmpDetailActions");
      try {
        var data = await call("/" + id, { method: "GET" });
        var item = data.item || {};
        var rows = data.item && data.item.preview_rows ? data.item.preview_rows : [];
        var history = data.history || [];
        var menuPath = (item.submenu_path && item.submenu_path.length ? item.submenu_path : (item.submenu_title ? [item.submenu_title] : [])).join(" / ");
        body.innerHTML =
          '<div class="cmp-detail-meta">' +
            metaItem("دسته‌بندی", categoryBadge(item)) +
            metaItem("منو", menuPath ? esc(menuPath) : "بدون منو (مستقیم زیر دسته)") +
            metaItem("وضعیت", statusBadge(item.status)) +
            metaItem("سازنده", esc(item.created_by_name || item.builder || "—")) +
            metaItem("فایل‌ها", numberFa(item.file_count || 0)) +
            metaItem("بازدید لینک", numberFa(item.entry_count || 0)) +
            metaItem("گفت‌وگو از لینک", numberFa(item.chat_entry_count || 0)) +
            metaItem("آخرین به‌روزرسانی", dtFa(item.last_cache_refresh_at)) +
          '</div>' +
          (item.description ? '<div class="cmp-note">' + esc(item.description) + '</div>' : '') +
          '<div class="cmp-section-title">فیلترهای ثبت‌شده</div>' + (renderChips(item.filter_labels) || '<div class="cmp-sub">فیلتری ثبت نشده است.</div>') +
          '<div class="cmp-section-title">لینک اختصاصی</div>' +
          '<div class="cmp-link-row"><code>' + esc(item.public_url || item.link || "—") + '</code><button type="button" class="btn small ghost" data-copy-link="' + esc(item.public_url || item.link || "") + '">کپی</button><a class="btn small ghost" href="' + esc(item.public_url || item.link || "#") + '" target="_blank" rel="noopener">باز کردن</a></div>' +
          (item.cache_error ? '<div class="cmp-error-box">' + esc(item.cache_error) + '</div>' : '') +
          (item.status === "preparing" ? '<div class="cmp-progress" style="width:100%;margin-top:10px"><i></i></div>' : '') +
          '<div class="cmp-section-title">پیش‌نمایش فایل‌ها (' + numberFa(rows.length) + ')</div>' +
          (rows.length ? '<div class="cmp-preview-grid">' + rows.map(previewCard).join("") + '</div>' : '<div class="cmp-empty">فایلی در کش آماده نیست.</div>') +
          '<div class="cmp-section-title">تاریخچه عملیات</div>' +
          (history.length ? '<div class="cmp-history">' + history.map(function (entry) {
            return '<div class="cmp-history-item"><div><b>' + esc(entry.action_fa || entry.action) + '</b><div class="who">' + esc(entry.actor_name || "سامانه") + (entry.detail ? " · " + esc(entry.detail) : "") + '</div></div><div class="when">' + dtFa(entry.created_at) + '</div></div>';
          }).join("") + '</div>' : '<div class="cmp-empty">تاریخچه‌ای ثبت نشده است.</div>');
        actions.innerHTML =
          '<button type="button" class="btn small" data-detail-act="edit" data-id="' + item.id + '">ویرایش</button>' +
          '<button type="button" class="btn small ghost" data-detail-act="refresh" data-id="' + item.id + '">به‌روزرسانی فایل‌ها</button>' +
          (item.status === "deleted" ? '' : '<button type="button" class="btn small ghost" data-detail-act="toggle" data-id="' + item.id + '" data-active="' + (item.is_active ? "0" : "1") + '">' + (item.is_active ? "غیرفعال‌سازی" : "فعال‌سازی") + '</button>') +
          '<button type="button" class="btn small danger" data-detail-act="delete" data-id="' + item.id + '">حذف</button>';
        actions.addEventListener("click", function (event) {
          var target = event.target.closest("[data-detail-act]");
          if (!target) return;
          var action = target.getAttribute("data-detail-act");
          var actionId = Number(target.getAttribute("data-id") || 0);
          if (action === "edit") { closeModal(); openEdit(actionId); }
          if (action === "refresh") { refreshCampaign(actionId).then(function () { openDetail(actionId); }).catch(function () {}); }
          if (action === "toggle") { toggleCampaign(actionId, target.getAttribute("data-active") === "1").then(function () { openDetail(actionId); }).catch(function () {}); }
          if (action === "delete") { deleteCampaign(actionId).then(function () { closeModal(); }).catch(function () {}); }
        });
        body.addEventListener("click", function (event) {
          var target = event.target.closest("[data-copy-link]");
          if (target) copyLink(target.getAttribute("data-copy-link") || "");
        });
      } catch (error) {
        body.innerHTML = '<div class="cmp-empty"><b>دریافت جزئیات ناموفق بود</b>' + esc(error.message) + '</div>';
      }
    }

    function metaItem(label, value) {
      return '<div class="cmp-meta-item"><span>' + esc(label) + ': </span><b>' + value + '</b></div>';
    }

    function previewCard(row) {
      var img = imageProxy(row.image || (row.images && row.images[0]));
      var media = img
        ? '<img src="' + esc(img) + '" alt="' + esc(row.title || "") + '" loading="lazy" onerror="this.style.display=\'none\';this.parentNode.classList.add(\'noimg\')">'
        : '<div class="noimg">بدون تصویر</div>';
      return '<div class="cmp-preview-card">' + (img ? '<div class="cmp-media">' + media + '</div>' : '<div class="noimg">بدون تصویر</div>') +
        '<div class="pc-body"><div class="pc-title">' + esc(row.title || "فایل ملکی") + '</div>' +
        '<div class="pc-sub">' + esc(row.area || "") + (row.price_text ? " · " + esc(row.price_text) : "") + '</div>' +
        '<div class="pc-sub">' + esc((row.space_text || "") + (row.rooms ? " · " + fa(row.rooms) + " اتاق" : "")) + '</div>' +
        '</div></div>';
    }

    function openMenusModal() {
      state.modalOpen = true;
      var activeCat = (state.categoryFilter && state.categoryFilter !== "all")
        ? state.categoryFilter : (state.menuCategory || "golden");
      var editingId = null;
      var modal = document.createElement("div");
      modal.className = "cmp-modal-back";
      modal.innerHTML =
        '<div class="cmp-modal" role="dialog" aria-modal="true">' +
          '<div class="cmp-modal-head"><h3>مدیریت منوهای کمپین</h3><button type="button" class="cmp-modal-close" data-close="1">×</button></div>' +
          '<div class="cmp-modal-body">' +
            '<div class="cmp-note">منوها زیر هر دسته‌بندی به‌صورت دو سطحی تعریف می‌شوند: کاربر دسته را باز می‌کند، زیرمنوها را می‌بیند و با انتخاب منوی نهایی، کمپین‌های همان منو نمایش داده می‌شود. منوها و کمپین‌های بدون فایل به کاربر نشان داده نمی‌شوند.</div>' +
            '<div id="cmpMenuCats" class="cmp-cat-picker cmp-menu-cats"></div>' +
            '<div class="cmp-menu-form">' +
              '<div class="cmp-form-grid three">' +
                '<div class="cmp-field"><label>منوی والد</label><select id="cmpMenuParent"></select><div class="hint">برای ساخت منوی سطح اول «بدون والد» را انتخاب کنید.</div></div>' +
                '<div class="cmp-field"><label>عنوان منو</label><input type="text" id="cmpMenuTitle" maxlength="200" placeholder="مثلاً با بودجه‌ام چی بخرم"></div>' +
                '<div class="cmp-field"><label>ترتیب نمایش</label><input type="number" id="cmpMenuOrder" min="0" step="1" placeholder="خودکار"></div>' +
              '</div>' +
              '<div class="cmp-menu-form-actions">' +
                '<label class="cmp-check"><input type="checkbox" id="cmpMenuActive" checked><span>فعال (نمایش به کاربر)</span></label>' +
                '<div class="cmp-actions">' +
                  '<button type="button" class="btn small" id="cmpMenuSave">افزودن منو</button>' +
                  '<button type="button" class="btn small ghost" id="cmpMenuCancel" hidden>انصراف از ویرایش</button>' +
                '</div>' +
              '</div>' +
            '</div>' +
            '<div class="cmp-section-title">منوهای این دسته‌بندی</div>' +
            '<div id="cmpMenuList" class="cmp-menu-list"></div>' +
          '</div>' +
          '<div class="cmp-modal-foot"><div class="cmp-foot-actions"><button type="button" class="btn small ghost" data-close="1">بستن</button></div></div>' +
        '</div>';
      document.body.appendChild(modal);

      var catsBox = modal.querySelector("#cmpMenuCats");
      var parentSel = modal.querySelector("#cmpMenuParent");
      var titleInput = modal.querySelector("#cmpMenuTitle");
      var orderInput = modal.querySelector("#cmpMenuOrder");
      var activeInput = modal.querySelector("#cmpMenuActive");
      var saveBtn = modal.querySelector("#cmpMenuSave");
      var cancelBtn = modal.querySelector("#cmpMenuCancel");
      var listBox = modal.querySelector("#cmpMenuList");

      function closeModal() {
        state.modalOpen = false;
        if (modal.parentNode) modal.parentNode.removeChild(modal);
      }

      function byOrder(a, b) { return (a.sort_order || 0) - (b.sort_order || 0) || a.id - b.id; }

      function renderCats() {
        catsBox.innerHTML = categories().map(function (cat) {
          var count = submenuList().filter(function (row) { return row.category === cat.value; }).length;
          return '<button type="button" class="cmp-cat-opt cat-' + esc(cat.value) + (activeCat === cat.value ? " active" : "") + '" data-menu-cat="' + esc(cat.value) + '">' +
            '<iconify-icon icon="' + categoryIcon(cat.value) + '"></iconify-icon><span>' + esc(cat.label) + '</span>' +
            (count ? '<em>' + numberFa(count) + '</em>' : '') + '</button>';
        }).join("");
      }

      function renderParents(preferred) {
        var parents = submenuList().filter(function (row) {
          return row.category === activeCat && !row.parent_id;
        });
        var selected = preferred != null ? String(preferred) : (parentSel.value || "");
        parentSel.innerHTML = '<option value="">بدون والد (منوی سطح اول)</option>' + parents.map(function (row) {
          return '<option value="' + esc(row.id) + '"' + (String(row.id) === selected ? " selected" : "") + '>' + esc(row.title) + '</option>';
        }).join("");
        parentSel.disabled = false;
      }

      function resetForm() {
        editingId = null;
        titleInput.value = "";
        orderInput.value = "";
        activeInput.checked = true;
        saveBtn.textContent = "افزودن منو";
        cancelBtn.hidden = true;
        renderParents("");
      }

      function startEdit(item) {
        editingId = Number(item.id);
        titleInput.value = item.title || "";
        orderInput.value = item.sort_order == null ? "" : String(item.sort_order);
        activeInput.checked = !!item.is_active;
        saveBtn.textContent = "ذخیره تغییرات";
        cancelBtn.hidden = false;
        renderParents(item.parent_id || "");
        parentSel.disabled = true;
        titleInput.focus();
      }

      function menuRow(item, isChild, siblings, index) {
        var up = index > 0;
        var down = index < siblings.length - 1;
        return '<div class="cmp-menu-row' + (isChild ? " is-child" : "") + '" data-menu-row="' + esc(item.id) + '">' +
          '<span class="cmp-menu-ic"><iconify-icon icon="' + (isChild ? "lucide:corner-down-left" : "lucide:list-tree") + '"></iconify-icon></span>' +
          '<div class="cmp-menu-info"><b>' + esc(item.title) + '</b><span>ترتیب ' + numberFa(item.sort_order || 0) + ' · ' + numberFa(item.campaign_count || 0) + ' کمپین متصل</span></div>' +
          '<span class="cmp-badge ' + (item.is_active ? "active" : "inactive") + '"><span class="cmp-dot"></span>' + (item.is_active ? "فعال" : "غیرفعال") + '</span>' +
          '<div class="cmp-actions">' +
            '<button type="button" class="btn small ghost" data-menu-act="up" data-menu-id="' + item.id + '" ' + (up ? "" : "disabled") + ' title="انتقال به بالا">↑</button>' +
            '<button type="button" class="btn small ghost" data-menu-act="down" data-menu-id="' + item.id + '" ' + (down ? "" : "disabled") + ' title="انتقال به پایین">↓</button>' +
            '<button type="button" class="btn small ghost" data-menu-act="edit" data-menu-id="' + item.id + '">ویرایش</button>' +
            (isChild ? "" : '<button type="button" class="btn small ghost" data-menu-act="add-child" data-menu-id="' + item.id + '">+ زیرمنو</button>') +
            '<button type="button" class="btn small ghost" data-menu-act="toggle" data-menu-id="' + item.id + '">' + (item.is_active ? "غیرفعال‌سازی" : "فعال‌سازی") + '</button>' +
            '<button type="button" class="btn small danger" data-menu-act="delete" data-menu-id="' + item.id + '">حذف</button>' +
          '</div>' +
        '</div>';
      }

      function renderList() {
        var items = submenuList().filter(function (row) { return row.category === activeCat; });
        if (!items.length) {
          listBox.innerHTML = '<div class="cmp-empty"><b>منویی برای این دسته ساخته نشده است</b>با فرم بالا اولین منو را اضافه کنید؛ کاربر ابتدا دسته و سپس منوها را به‌صورت بازشونده می‌بیند.</div>';
          return;
        }
        var parents = items.filter(function (row) { return !row.parent_id; }).sort(byOrder);
        var children = items.filter(function (row) { return !!row.parent_id; }).sort(byOrder);
        var html = "";
        parents.forEach(function (parent, index) {
          var kids = children.filter(function (row) { return Number(row.parent_id) === Number(parent.id); }).sort(byOrder);
          html += '<div class="cmp-menu-node">' + menuRow(parent, false, parents, index);
          if (kids.length) {
            html += '<div class="cmp-menu-children">' + kids.map(function (kid, kidIndex) {
              return menuRow(kid, true, kids, kidIndex);
            }).join("") + '</div>';
          }
          html += '</div>';
        });
        children.filter(function (row) {
          return !parents.some(function (parent) { return Number(parent.id) === Number(row.parent_id); });
        }).forEach(function (row, index, arr) { html += menuRow(row, true, arr, index); });
        listBox.innerHTML = html;
      }

      async function reloadSubmenus() {
        var data = await call("/submenus", { method: "GET" });
        if (!state.options) state.options = {};
        state.options.submenus = data.items || [];
        renderCats();
        renderList();
        await loadList(true);
      }

      async function moveItem(item, dir) {
        var siblings = submenuList().filter(function (row) {
          return row.category === activeCat && (row.parent_id || null) === (item.parent_id || null);
        }).sort(byOrder);
        var index = siblings.findIndex(function (row) { return Number(row.id) === Number(item.id); });
        var target = siblings[index + dir];
        if (index < 0 || !target) return;
        var ids = siblings.map(function (row) { return Number(row.id); });
        var tmp = ids[index];
        ids[index] = ids[index + dir];
        ids[index + dir] = tmp;
        try {
          for (var i = 0; i < ids.length; i += 1) {
            var row = siblings.filter(function (entry) { return Number(entry.id) === ids[i]; })[0];
            if (row && Number(row.sort_order || 0) !== i + 1) {
              await call("/submenus/" + row.id, { method: "PATCH", body: JSON.stringify({ sort_order: i + 1 }) });
            }
          }
          await reloadSubmenus();
          renderParents(item.parent_id || "");
        } catch (error) {
          ctx.notify(error.message);
        }
      }

      async function saveMenu() {
        var title = titleInput.value.trim();
        if (title.length < 2) { ctx.notify("عنوان منو را وارد کنید (حداقل ۲ نویسه)."); titleInput.focus(); return; }
        var payload = { title: title, is_active: !!activeInput.checked };
        if (orderInput.value.trim() !== "") payload.sort_order = Number(orderInput.value);
        try {
          if (editingId) {
            await call("/submenus/" + editingId, { method: "PATCH", body: JSON.stringify(payload) });
            ctx.notify("منو ویرایش شد.");
          } else {
            payload.category = activeCat;
            payload.parent_id = parentSel.value ? Number(parentSel.value) : null;
            await call("/submenus", { method: "POST", body: JSON.stringify(payload) });
            ctx.notify("منو اضافه شد.");
          }
          await reloadSubmenus();
          resetForm();
        } catch (error) {
          ctx.notify(error.message);
        }
      }

      modal.addEventListener("click", async function (event) {
        var target = event.target;
        if (target === modal) { closeModal(); return; }
        if (target.closest("[data-close]")) { closeModal(); return; }
        var catBtn = target.closest("[data-menu-cat]");
        if (catBtn) {
          activeCat = catBtn.getAttribute("data-menu-cat") || "golden";
          state.menuCategory = activeCat;
          resetForm();
          renderCats();
          renderList();
          return;
        }
        var actBtn = target.closest("[data-menu-act]");
        if (!actBtn) return;
        var action = actBtn.getAttribute("data-menu-act");
        var id = Number(actBtn.getAttribute("data-menu-id") || 0);
        var item = submenuList().filter(function (row) { return Number(row.id) === id; })[0];
        if (!item) return;
        if (action === "edit") { startEdit(item); return; }
        if (action === "add-child") { resetForm(); parentSel.value = String(item.id); titleInput.focus(); return; }
        if (action === "toggle") {
          try {
            await call("/submenus/" + id, { method: "PATCH", body: JSON.stringify({ is_active: !item.is_active }) });
            await reloadSubmenus();
            if (editingId === id) { renderParents(item.parent_id || ""); parentSel.disabled = true; }
          } catch (error) { ctx.notify(error.message); }
          return;
        }
        if (action === "delete") {
          if (!window.confirm("این منو حذف شود؟ کمپین‌های متصل به آن مستقیماً زیر دسته‌بندی نمایش داده می‌شوند.")) return;
          try {
            await call("/submenus/" + id, { method: "DELETE" });
            ctx.notify("منو حذف شد.");
            if (editingId === id) resetForm();
            await reloadSubmenus();
          } catch (error) { ctx.notify(error.message); }
          return;
        }
        if (action === "up") { await moveItem(item, -1); return; }
        if (action === "down") { await moveItem(item, 1); return; }
      });
      cancelBtn.addEventListener("click", resetForm);
      saveBtn.addEventListener("click", saveMenu);
      titleInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") { event.preventDefault(); saveMenu(); }
      });

      renderCats();
      resetForm();
      renderList();
    }

    function destroy() {
      clearTimeout(state.timer);
      if (ctx.root.__cmpClickHandler === handleRootClick) {
        ctx.root.removeEventListener("click", handleRootClick);
        ctx.root.__cmpClickHandler = null;
      }
      if (ctx.root.__cmpController === controller) ctx.root.__cmpController = null;
      // Modals live on <body>; drop any left open by the previous mount.
      document.querySelectorAll(".cmp-modal-back").forEach(function (back) {
        if (back.parentNode) back.parentNode.removeChild(back);
      });
      state.modalOpen = false;
    }

    function mount() {
      skeleton();
      loadOptions().then(function () { loadList(); });
    }

    var controller = { mount: mount, destroy: destroy };
    return controller;
  }

  window.AIChatCampaigns = {
    mount: function (root, config) {
      if (!root) return;
      if (root.__cmpController && typeof root.__cmpController.destroy === "function") {
        root.__cmpController.destroy();
      }
      var controller = CampaignController(root, config || {});
      root.__cmpController = controller;
      controller.mount();
      return controller;
    }
  };
})();
