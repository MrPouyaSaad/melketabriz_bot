/* Virtual tour demo for the superadmin panel.
   Stack: Photo Sphere Viewer v5.15 (MIT, self-hosted bundle) + virtual-tour / markers / gyroscope plugins.
   Sample panoramas: Poly Haven (CC0) resized to 4096x2048. */
(function () {
  'use strict';

  var BASE = '/panel-assets/superadmin/tour-demo/';
  var ORDER = ['entrance', 'lounge', 'kitchen', 'bedroom', 'bathroom'];

  /* plan = schematic position in meters for the mini-map */
  var SPOTS = [
    {
      id: 'entrance', name: 'ورودی و راهرو', pano: 'panos/entrance.jpg', thumb: 'thumbs/entrance.jpg',
      plan: { x: 2.2, y: 5.2 },
      links: [{ to: 'lounge', yaw: 8, pitch: -20 }]
    },
    {
      id: 'lounge', name: 'نشیمن', pano: 'panos/lounge.jpg', thumb: 'thumbs/lounge.jpg',
      plan: { x: 7.0, y: 5.4 },
      links: [{ to: 'entrance', yaw: 112, pitch: -20 }, { to: 'kitchen', yaw: -170, pitch: -20 }]
    },
    {
      id: 'kitchen', name: 'آشپزخانه', pano: 'panos/kitchen.jpg', thumb: 'thumbs/kitchen.jpg',
      plan: { x: 12.4, y: 6.4 },
      links: [{ to: 'lounge', yaw: -165, pitch: -20 }, { to: 'bedroom', yaw: 105, pitch: -20 }]
    },
    {
      id: 'bedroom', name: 'اتاق خواب', pano: 'panos/bedroom.jpg', thumb: 'thumbs/bedroom.jpg',
      plan: { x: 7.2, y: 11.2 },
      links: [{ to: 'kitchen', yaw: -125, pitch: -20 }, { to: 'bathroom', yaw: -98, pitch: -20 }]
    },
    {
      id: 'bathroom', name: 'سرویس بهداشتی', pano: 'panos/bathroom.jpg', thumb: 'thumbs/bathroom.jpg',
      plan: { x: 2.4, y: 11.2 },
      links: [{ to: 'bedroom', yaw: 72, pitch: -20 }]
    }
  ];

  var ROOMS = [
    { name: 'ورودی', x: 0, y: 2.5, w: 4.2, h: 5.9 },
    { name: 'نشیمن', x: 4.2, y: 2.2, w: 6.0, h: 6.6 },
    { name: 'آشپزخانه', x: 10.2, y: 3.2, w: 5.0, h: 6.2 },
    { name: 'اتاق خواب', x: 4.2, y: 8.8, w: 6.0, h: 5.2 },
    { name: 'سرویس', x: 0, y: 8.6, w: 4.2, h: 5.4 }
  ];

  function faDigits(n) {
    return String(n).replace(/[0-9]/g, function (d) { return '۰۱۲۳۴۵۶۷۸۹'[d]; });
  }

  function spotById(id) {
    for (var i = 0; i < SPOTS.length; i++) if (SPOTS[i].id === id) return SPOTS[i];
    return SPOTS[0];
  }

  function planSvg() {
    var S = 12, OX = 8, OY = 8, maxX = 15.2, maxY = 14;
    var W = Math.round(maxX * S + OX * 2), H = Math.round(maxY * S + OY * 2);
    var h = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="td-plan-svg" role="img" aria-label="نقشهٔ کوچک خانه">';
    ROOMS.forEach(function (r) {
      h += '<rect class="td-plan-room" x="' + (OX + r.x * S) + '" y="' + (OY + r.y * S) + '" width="' + (r.w * S) + '" height="' + (r.h * S) + '" rx="3"></rect>';
    });
    var seen = {};
    SPOTS.forEach(function (s) {
      s.links.forEach(function (l) {
        var key = [s.id, l.to].sort().join('|');
        if (seen[key]) return;
        seen[key] = 1;
        var b = spotById(l.to).plan;
        h += '<line class="td-plan-edge" data-a="' + s.id + '" data-b="' + l.to + '" x1="' + (OX + s.plan.x * S) + '" y1="' + (OY + s.plan.y * S) + '" x2="' + (OX + b.x * S) + '" y2="' + (OY + b.y * S) + '"></line>';
      });
    });
    SPOTS.forEach(function (s) {
      var cx = OX + s.plan.x * S, cy = OY + s.plan.y * S;
      h += '<g class="td-plan-spot" data-spot="' + s.id + '" role="button" tabindex="0" aria-label="' + s.name + '">' +
        '<title>' + s.name + '</title>' +
        '<circle class="td-plan-halo" cx="' + cx + '" cy="' + cy + '" r="11"></circle>' +
        '<circle class="td-plan-dot" cx="' + cx + '" cy="' + cy + '" r="5.5"></circle></g>';
    });
    h += '</svg>';
    return h;
  }

  function template() {
    var chips = SPOTS.map(function (s) {
      return '<button type="button" class="td-chip" data-spot="' + s.id + '"><span class="td-chip-dot"></span>' + s.name + '</button>';
    }).join('');
    return '' +
      '<div class="td-stage" id="tdStage">' +
        '<div class="td-viewer" id="tdViewer"></div>' +
        '<div class="td-top">' +
          '<div class="td-room-pill"><span class="td-room-name" id="tdRoomName">—</span><span class="td-room-count" id="tdRoomCount"></span></div>' +
          '<div class="td-actions">' +
            '<button type="button" class="td-btn" id="tdAuto"><span class="td-btn-dot"></span>گردش خودکار</button>' +
          '</div>' +
        '</div>' +
        '<div class="td-plan" id="tdPlan">' + planSvg() + '</div>' +
      '</div>' +
      '<div class="td-chips" id="tdChips">' + chips + '</div>' +
      '<p class="td-hint">برای نگاه‌کردن بکشید (روی گوشی با دکمهٔ ژیروسکوپ گوشی را بچرخانید)، روی فلش‌های روی زمین بزنید تا در خانه قدم بزنید و با اسکرول یا پینچ زوم کنید. با «گردش خودکار» بدون لمس، کل خانه را ببینید.</p>' +
      '<div class="td-info">' +
        '<div class="td-card"><h3>این دمو چه چیزی را نشان می‌دهد؟</h3>' +
          '<p>پنج ایستگاه ۳۶۰ درجه که مثل یک خانه به هم وصل شده‌اند. در هر ایستگاه ۳۶۰ درجه می‌چرخید و با فلش‌های روی زمین به ایستگاه بعد می‌روید؛ یعنی واحد حرکت «ایستگاه» است نه «اتاق» — همان تجربهٔ قدم‌زدن در کل خانه.</p></div>' +
        '<div class="td-card"><h3>پشتهٔ اپن‌سورس</h3>' +
          '<p>نمایش: <b>Photo Sphere Viewer v5.15</b> + پلاگین‌های virtual-tour، markers و gyroscope (لایسنس MIT، self-host، باندل ۷۱۱KB). استیچ: <b>Hugin</b> (GPL). تصاویر نمونه: <b>Poly Haven</b> (CC0). همه‌چیز روی دامنهٔ خودمان، بدون CDN خارجی.</p></div>' +
        '<div class="td-card"><h3>اسکن ۳۶۰ درجه</h3>' +
          '<p>با دوربین پشت گوشی، نقطهٔ سبز را در حلقه نگه دارید و تصویر را ثبت کنید. ساخت نمای کروی به دسترسی آزمایشی نیاز دارد.</p>' +
          '<a class="td-linkbtn" href="' + BASE + 'capture.html" target="_blank" rel="noopener">باز کردن دموی ضبط هدایت‌شده (روی گوشی) ↗</a></div>' +
      '</div>';
  }

  function mount(root) {
    if (root.dataset.tdMounted === '1') return;
    root.dataset.tdMounted = '1';
    var B = window.PSVBundle;
    if (!B || !B.Viewer) {
      root.innerHTML = '<div class="state-box error"><div class="sb-title">کتابخانهٔ نمایشگر بارگذاری نشد</div><div>اتصال را بررسی و صفحه را دوباره باز کنید.</div></div>';
      return;
    }
    root.innerHTML = template();

    var nodes = SPOTS.map(function (s) {
      return {
        id: s.id,
        name: s.name,
        caption: s.name,
        panorama: BASE + s.pano,
        thumbnail: BASE + s.thumb,
        links: s.links.map(function (l) {
          return { nodeId: l.to, position: { yaw: l.yaw + 'deg', pitch: l.pitch + 'deg' } };
        })
      };
    });

    var viewer;
    try {
      viewer = new B.Viewer({
        container: document.getElementById('tdViewer'),
        plugins: [
          [B.MarkersPlugin, {}],
          [B.VirtualTourPlugin, {
            nodes: nodes,
            startNodeId: 'entrance',
            preload: true,
            renderMode: '3d',
            transitionOptions: { effect: 'fade', speed: '20rpm', rotation: true, showLoader: true },
            arrowsPosition: { minPitch: 0.3, maxPitch: Math.PI / 2, linkOverlapAngle: Math.PI / 4 },
            showLinkTooltip: true
          }],
          [B.GyroscopePlugin, { touchmove: true }]
        ],
        navbar: ['zoom', 'move', 'gyroscope', 'fullscreen'],
        defaultZoomLvl: 35,
        minFov: 30,
        maxFov: 90,
        loadingTxt: 'در حال بارگذاری پانوراما…'
      });
    } catch (err) {
      root.innerHTML = '<div class="state-box error"><div class="sb-title">راه‌اندازی نمایشگر ممکن نشد</div><div>' + String(err && err.message || err) + '</div></div>';
      return;
    }

    var vt = viewer.getPlugin(B.VirtualTourPlugin);
    var roomName = document.getElementById('tdRoomName');
    var roomCount = document.getElementById('tdRoomCount');
    var stage = document.getElementById('tdStage');
    var planEl = document.getElementById('tdPlan');
    var chipsEl = document.getElementById('tdChips');
    var autoBtn = document.getElementById('tdAuto');
    var page = document.getElementById('page-tour-demo');

    function setActive(id) {
      var idx = ORDER.indexOf(id);
      roomName.textContent = spotById(id).name;
      roomCount.textContent = 'ایستگاه ' + faDigits(idx + 1) + ' از ' + faDigits(SPOTS.length);
      root.querySelectorAll('.td-chip').forEach(function (b) { b.classList.toggle('active', b.getAttribute('data-spot') === id); });
      root.querySelectorAll('.td-plan-spot').forEach(function (g) { g.classList.toggle('active', g.getAttribute('data-spot') === id); });
      root.querySelectorAll('.td-plan-edge').forEach(function (l) {
        l.classList.toggle('active', l.getAttribute('data-a') === id || l.getAttribute('data-b') === id);
      });
    }

    vt.addEventListener('node-changed', function (e) { setActive(e.node.id); });
    setActive('entrance');

    var autoTimer = null;
    function stopAuto() {
      if (autoTimer) { clearInterval(autoTimer); autoTimer = null; }
      autoBtn.classList.remove('active');
      autoBtn.setAttribute('aria-pressed', 'false');
    }
    function startAuto() {
      autoBtn.classList.add('active');
      autoBtn.setAttribute('aria-pressed', 'true');
      var i = ORDER.indexOf(vt.getCurrentNode().id);
      if (i < 0) i = 0;
      autoTimer = setInterval(function () {
        if (page && !page.classList.contains('active')) { stopAuto(); return; }
        i = (i + 1) % ORDER.length;
        vt.setCurrentNode(ORDER[i]);
      }, 4200);
    }
    autoBtn.addEventListener('click', function () { if (autoTimer) stopAuto(); else startAuto(); });

    stage.addEventListener('pointerdown', function (e) {
      if (e.target && e.target.closest && e.target.closest('.td-actions')) return;
      stopAuto();
    }, true);

    chipsEl.addEventListener('click', function (e) {
      var b = e.target && e.target.closest ? e.target.closest('.td-chip') : null;
      if (!b) return;
      stopAuto();
      vt.setCurrentNode(b.getAttribute('data-spot'));
    });

    function jumpFromPlan(e) {
      var g = e.target && e.target.closest ? e.target.closest('.td-plan-spot') : null;
      if (!g) return;
      stopAuto();
      vt.setCurrentNode(g.getAttribute('data-spot'));
    }
    planEl.addEventListener('click', jumpFromPlan);
    planEl.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); jumpFromPlan(e); }
    });
  }

  window.TourDemo = { mount: mount };
})();
