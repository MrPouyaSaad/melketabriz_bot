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
  function dtFa(ts) {
    if (!ts) return "—";
    try {
      var n = Number(ts);
      if (n > 1e12) n = n / 1000;
      if (!isFinite(n) || n <= 0) return "—";
      return new Intl.DateTimeFormat("fa-IR", { dateStyle: "medium", timeStyle: "short" }).format(new Date(n * 1000));
    } catch (e) { return "—"; }
  }
  function numberFa(value) {
    try {
      return String(Number(value || 0).toLocaleString("en-US")).replace(/[0-9]/g, function (d) { return FA[+d]; }).replace(/,/g, "٬");
    } catch (e) { return fa(value); }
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
      title: "", description: "", codesMode: false, codesText: "",
      trade: "", ptype: "", construct_types: [], deed_types: [],
      area_ids: [], area_group_ids: [], area_all_selected: false,
      areaSearch: "",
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
        f[key] = filters[key] == null ? "" : String(filters[key]);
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

  function renderChips(labels) {
    if (!labels || !labels.length) return "";
    return '<div class="cmp-chip-row">' + labels.map(function (label) {
      return '<span class="cmp-mini-chip">' + esc(label) + "</span>";
    }).join("") + "</div>";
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
      search: "",
      showDeleted: false,
      modalOpen: false,
      timer: null
    };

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

    function skeleton() {
      ctx.root.innerHTML =
        '<div class="cmp-root">' +
          '<div class="cmp-top">' +
            '<div class="cmp-top-title"><h2>مدیریت کمپین‌ها</h2><p>کمپین‌های واقعی، لینک اختصاصی و کش فایل‌ها</p></div>' +
            '<button type="button" class="btn small" data-act="new">کمپین جدید</button>' +
          '</div>' +
          '<div id="cmpStats" class="cmp-stats"></div>' +
          '<div class="cmp-toolbar">' +
            '<input id="cmpSearch" type="search" placeholder="جستجو در نام کمپین، سازنده یا فیلتر..." aria-label="جستجوی کمپین">' +
            '<select id="cmpStatus" aria-label="فیلتر وضعیت"><option value="all">همه وضعیت‌ها</option><option value="active">فعال</option><option value="inactive">غیرفعال</option><option value="preparing">در حال دریافت</option><option value="error">خطا</option><option value="draft">پیش‌نویس</option><option value="deleted">حذف‌شده</option></select>' +
            '<label class="cmp-tab" style="display:flex;align-items:center;gap:6px;cursor:pointer"><input type="checkbox" id="cmpDeleted" style="width:14px;height:14px"> نمایش حذف‌شده‌ها</label>' +
          '</div>' +
          '<div id="cmpTabs" class="cmp-tabs"></div>' +
          '<div id="cmpListArea" class="cmp-loading">در حال دریافت کمپین‌ها...</div>' +
          (ctx.showCreators ? '<div id="cmpCreatorsWrap"><div class="cmp-section-title">عملکرد سازندگان</div><div id="cmpCreators" class="cmp-creators"></div></div>' : '') +
        '</div>';
      bindRootEvents();
    }

    function bindRootEvents() {
      var search = rootEl("#cmpSearch");
      var status = rootEl("#cmpStatus");
      var deleted = rootEl("#cmpDeleted");
      if (search) search.addEventListener("input", function () { state.search = search.value; renderList(); });
      if (status) status.addEventListener("change", function () { state.filter = status.value; renderList(); });
      if (deleted) deleted.addEventListener("change", function () { state.showDeleted = deleted.checked; loadList(); });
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

    function filteredItems() {
      var query = (state.search || "").trim().toLowerCase();
      return (state.items || []).filter(function (item) {
        if (state.filter !== "all" && item.status !== state.filter) return false;
        if (state.filter === "inactive" && item.status !== "inactive" && item.status !== "draft") return false;
        if (!query) return true;
        var haystack = [item.title, item.builder, item.description, (item.filter_labels || []).join(" ")].join(" ").toLowerCase();
        return haystack.indexOf(query) !== -1;
      });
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
        var chips = renderChips((item.filter_labels || []).slice(0, 4));
        var creator = item.created_by_name || item.builder || "—";
        return '<tr data-id="' + item.id + '">' +
          '<td><div class="cmp-name">' + esc(item.title || "کمپین بدون نام") + '</div>' + chips + (item.description ? '<div class="cmp-sub">' + esc(item.description) + '</div>' : '') + '</td>' +
          '<td><div class="cmp-name" style="font-size:12px">' + esc(creator) + '</div><div class="cmp-sub">' + (item.created_at ? "ایجاد: " + dtFa(item.created_at) : "") + '</div></td>' +
          '<td><div class="cmp-name" style="font-size:15px">' + numberFa(item.file_count || 0) + '</div><div class="cmp-sub">' + numberFa(item.entry_count || 0) + " بازدید</div></td>" +
          '<td>' + statusBadge(item.status) + progress + (item.cache_error ? '<div class="cmp-sub" style="color:#FCA5A5">' + esc(item.cache_error) + '</div>' : '') + '</td>' +
          '<td><div class="cmp-sub">' + (item.last_cache_refresh_at ? dtFa(item.last_cache_refresh_at) : "—") + '</div>' + (item.last_cache_attempt_at ? '<div class="cmp-sub">تلاش: ' + dtFa(item.last_cache_attempt_at) + '</div>' : '') + '</td>' +
          '<td><button type="button" class="cmp-copy" data-act="copy" data-link="' + esc(link) + '" ' + (link ? '' : 'disabled') + '>' + (link ? 'کپی لینک' : 'لینک ندارد') + '</button></td>' +
          '<td><div class="cmp-actions">' +
            '<button type="button" class="btn small ghost" data-act="detail" data-id="' + item.id + '">مشاهده</button>' +
            '<button type="button" class="btn small" data-act="edit" data-id="' + item.id + '">ویرایش</button>' +
            '<button type="button" class="btn small ghost" data-act="refresh" data-id="' + item.id + '">به‌روزرسانی</button>' +
            (item.status === "deleted" ? '' : '<button type="button" class="btn small ghost" data-act="toggle" data-id="' + item.id + '" data-active="' + (item.is_active ? "0" : "1") + '">' + (item.is_active ? "غیرفعال‌سازی" : "فعال‌سازی") + '</button>') +
            '<button type="button" class="btn small danger" data-act="delete" data-id="' + item.id + '">حذف</button>' +
          '</div></td>' +
        '</tr>';
      }).join("");
      area.innerHTML = '<div class="cmp-table-wrap"><table class="cmp-table"><thead><tr>' +
        '<th>نام کمپین</th><th>سازنده</th><th>فایل‌ها</th><th>وضعیت</th><th>آخرین به‌روزرسانی</th><th>لینک</th><th>عملیات</th>' +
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
      var target = event.target.closest("[data-act]");
      if (!target) return;
      var action = target.getAttribute("data-act");
      var id = Number(target.getAttribute("data-id") || 0);
      if (action === "new") { openModal(null); return; }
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

      function updateArea(target) {
        var value = target.value;
        form.area_ids = form.area_ids || [];
        if (target.checked) {
          if (form.area_ids.indexOf(value) === -1) form.area_ids.push(value);
        } else {
          form.area_ids = form.area_ids.filter(function (item) { return item !== value; });
        }
        var selected = modal.querySelector("#cmpAreaSelected");
        if (selected) selected.textContent = numberFa(form.area_ids.length) + " منطقه انتخاب شده";
      }

      function toggleGroup(group) {
        var ids = (group.region_ids || []).map(String);
        ids.forEach(function (id) {
          if (form.area_ids.indexOf(id) === -1) form.area_ids.push(id);
        });
        if (form.area_group_ids.indexOf(group.id) === -1) form.area_group_ids.push(group.id);
        renderStep();
      }

      function renderStep() {
        renderPills();
        var body = modal.querySelector("#cmpStepBody");
        if (!body) return;
        var html = "";
        if (step === 1) {
          html = '<div class="cmp-form-grid">' +
            '<div class="cmp-field"><label>نام کمپین</label><input type="text" data-f="title" value="' + esc(form.title) + '" placeholder="مثلاً کمپین آپارتمان‌های مرکز شهر"><div class="hint">نامی که در فهرست و جزئیات کمپین نمایش داده می‌شود.</div></div>' +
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
          html = '<div class="cmp-area-search"><input type="search" data-area-search="1" value="' + esc(form.areaSearch || "") + '" placeholder="جستجوی منطقه یا محله"><button type="button" class="btn small ghost" data-act="clear-areas">پاک کردن</button></div>' +
            '<div class="cmp-groups">' + groups.map(function (group) {
              return '<button type="button" class="cmp-group-btn" data-group="' + group.id + '">' + esc(group.name) + ' (' + numberFa((group.region_ids || []).length) + ')</button>';
            }).join("") + '</div>' +
            '<div class="cmp-area-box" id="cmpAreaBox">' + (areas.length ? filteredAreas.map(function (area) {
              return '<label class="cmp-check" data-area-name="' + esc(area.label) + '"><input type="checkbox" data-area="1" value="' + esc(area.value) + '" ' + (form.area_ids.indexOf(String(area.value)) !== -1 ? "checked" : "") + '><span title="' + esc(area.label) + '">' + esc(area.label) + '</span></label>';
            }).join("") : '<div class="cmp-empty">فهرست مناطق در دسترس نیست.</div>') + '</div>' +
            '<div class="cmp-selection" id="cmpAreaSelected">' + numberFa(form.area_ids.length) + ' منطقه انتخاب شده</div>' +
            '<label class="cmp-check" style="margin-top:10px"><input type="checkbox" data-f="area_all_selected" ' + (form.area_all_selected ? "checked" : "") + '><span>انتخاب همه مناطق منبع</span></label>';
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
        bindStepEvents(body);
        if (step === 6) runPreview();
      }

      function rangeField(minKey, maxKey, minLabel, maxLabel) {
        return '<div class="cmp-field"><label>' + esc(minLabel) + '</label><input type="text" inputmode="numeric" data-f="' + minKey + '" value="' + esc(form[minKey]) + '"></div>' +
          '<div class="cmp-field"><label>' + esc(maxLabel) + '</label><input type="text" inputmode="numeric" data-f="' + maxKey + '" value="' + esc(form[maxKey]) + '"></div>';
      }

      function bindStepEvents(body) {
        body.addEventListener("change", function (event) {
          var target = event.target;
          if (target.getAttribute("data-f")) updateField(target);
          if (target.getAttribute("data-multi")) updateMulti(target);
          if (target.getAttribute("data-area")) updateArea(target);
          if (target.getAttribute("data-feature")) {
            form.features = form.features || {};
            form.features[target.getAttribute("data-feature")] = !!target.checked;
            var label = target.closest(".cmp-check");
            if (label) label.classList.toggle("checked", target.checked);
          }
        });
        body.addEventListener("input", function (event) {
          var target = event.target;
          if (target.getAttribute("data-f")) updateField(target);
          if (target.getAttribute("data-area-search")) {
            form.areaSearch = target.value;
            var box = body.querySelector("#cmpAreaBox");
            if (box) {
              box.querySelectorAll("[data-area-name]").forEach(function (label) {
                var name = label.getAttribute("data-area-name") || "";
                label.style.display = !target.value || name.toLowerCase().indexOf(target.value.toLowerCase()) !== -1 ? "" : "none";
              });
            }
          }
        });
        body.addEventListener("click", function (event) {
          var target = event.target.closest("[data-close],[data-nav],[data-act],[data-group],[data-step]");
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
          if (target.getAttribute("data-act") === "clear-areas") {
            form.area_ids = [];
            form.area_group_ids = [];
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
        });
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
        var body = { title: form.title.trim(), description: form.description.trim(), filters: filters };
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
        body.innerHTML =
          '<div class="cmp-detail-meta">' +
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

    function mount() {
      skeleton();
      loadOptions().then(function () { loadList(); });
    }

    return { mount: mount };
  }

  window.AIChatCampaigns = {
    mount: function (root, config) {
      if (!root) return;
      var controller = CampaignController(root, config || {});
      controller.mount();
      return controller;
    }
  };
})();
