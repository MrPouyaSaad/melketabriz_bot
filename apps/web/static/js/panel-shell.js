/* Panel shell: collapse, menu filter, topbar shadow, KPI count-up. */
(() => {
  'use strict';
  const root = document.documentElement;
  const sidebar = document.getElementById('sidebar');
  const collapse = document.querySelector('[data-sidebar-collapse]');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* --- Sidebar collapse (desktop only, saved locally) --- */
  const applyCollapse = collapsed => {
    root.dataset.sidebar = collapsed ? 'collapsed' : 'expanded';
    if (collapse) {
      collapse.setAttribute('aria-pressed', String(collapsed));
      collapse.title = collapsed ? 'باز کردن منو' : 'جمع‌کردن منو';
      collapse.setAttribute('aria-label', collapse.title);
    }
  };

  let collapsed = false;
  try { collapsed = localStorage.getItem('advisor24-sidebar') === 'collapsed'; } catch (error) { collapsed = false; }
  if (collapsed && window.innerWidth >= 1200) applyCollapse(true);

  collapse?.addEventListener('click', () => {
    if (window.innerWidth < 1200) return;
    collapsed = root.dataset.sidebar !== 'collapsed';
    applyCollapse(collapsed);
    try { localStorage.setItem('advisor24-sidebar', collapsed ? 'collapsed' : 'expanded'); } catch (error) { /* ignore */ }
  });

  /* --- Menu search --- */
  const search = document.querySelector('[data-nav-search]');
  const empty = document.querySelector('[data-nav-empty]');
  const links = [...(sidebar?.querySelectorAll('.nav-link[data-nav-text]') || [])];
  const groups = [...(sidebar?.querySelectorAll('.nav-group') || [])];

  const filterMenu = () => {
    const query = (search?.value || '').trim().toLowerCase();
    let shown = 0;
    links.forEach(link => {
      const text = (link.dataset.navText || link.textContent || '').toLowerCase();
      const match = !query || text.includes(query);
      link.hidden = !match;
      if (match) shown += 1;
    });
    groups.forEach(group => {
      const visible = [...group.querySelectorAll('.nav-link[data-nav-text]')].some(link => !link.hidden);
      group.hidden = Boolean(query) && !visible;
    });
    if (empty) empty.hidden = !query || shown > 0;
    sidebar?.classList.toggle('is-filtering', Boolean(query));
  };

  search?.addEventListener('input', filterMenu);
  search?.addEventListener('keydown', event => {
    if (event.key === 'Escape') { search.value = ''; filterMenu(); search.blur(); }
  });

  /* --- Topbar shadow on scroll --- */
  const topbar = document.querySelector('.topbar');
  let ticking = false;
  const onScroll = () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => {
      topbar?.classList.toggle('is-scrolled', window.scrollY > 4);
      ticking = false;
    });
  };
  addEventListener('scroll', onScroll, { passive: true });
  onScroll();

  /* --- KPI count-up --- */
  const fa = new Intl.NumberFormat('fa-IR');
  const counters = [...document.querySelectorAll('.stats-grid [data-number], .dashboard-kpis [data-number]')]
    .filter(node => Number.isFinite(Number(node.dataset.number)));

  if (!reduced && counters.length) {
    const animate = node => {
      const target = Number(node.dataset.number);
      const duration = 900;
      const started = performance.now();
      const step = now => {
        const progress = Math.min(1, (now - started) / duration);
        const eased = 1 - Math.pow(1 - progress, 3);
        node.textContent = fa.format(Math.round(target * eased));
        if (progress < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    };
    if ('IntersectionObserver' in window) {
      const observer = new IntersectionObserver(entries => {
        entries.forEach(entry => {
          if (!entry.isIntersecting) return;
          observer.unobserve(entry.target);
          animate(entry.target);
        });
      }, { threshold: 0.4 });
      counters.forEach(node => observer.observe(node));
    } else {
      counters.forEach(animate);
    }
  }
})();
