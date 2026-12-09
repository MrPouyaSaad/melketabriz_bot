/* =========================================================
   مشاور ۲۴ — public.js
   اسکریپت صفحهٔ عمومی معرفی
   ========================================================= */

(() => {
  'use strict';

  const root = document.documentElement;
  const body = document.body;

  const prefersReducedMotion = window.matchMedia(
    '(prefers-reduced-motion: reduce)'
  );

  const canHover = window.matchMedia(
    '(hover: hover) and (pointer: fine)'
  );

  /* ---------------------------------------------------------
     ابزارهای عمومی
     --------------------------------------------------------- */

  const clamp = (value, min, max) => Math.min(Math.max(value, min), max);

  const toPersianDigits = (value) => {
    const digits = '۰۱۲۳۴۵۶۷۸۹';

    return String(value).replace(/\d/g, (digit) => digits[Number(digit)]);
  };

  const getFocusableElements = (container) => {
    if (!container) return [];

    return Array.from(
      container.querySelectorAll(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    ).filter((element) => {
      return !element.hasAttribute('hidden') &&
        element.getAttribute('aria-hidden') !== 'true';
    });
  };

  /* ---------------------------------------------------------
     تم روشن و تیره
     --------------------------------------------------------- */

  const themeButtons = document.querySelectorAll('[data-theme-toggle]');

  const getSavedTheme = () => {
    try {
      return localStorage.getItem('advisor24-theme');
    } catch (error) {
      return null;
    }
  };

  const saveTheme = (theme) => {
    try {
      localStorage.setItem('advisor24-theme', theme);
    } catch (error) {
      /* ذخیره‌سازی مرورگر در دسترس نیست. */
    }
  };

  const getPreferredTheme = () => {
    const savedTheme = getSavedTheme();

    if (savedTheme === 'dark' || savedTheme === 'light') {
      return savedTheme;
    }

    return window.matchMedia('(prefers-color-scheme: dark)').matches
      ? 'dark'
      : 'light';
  };

  const updateThemeButtons = (theme) => {
    const isDark = theme === 'dark';

    themeButtons.forEach((button) => {
      button.textContent = isDark ? '☀' : '☾';
      button.setAttribute(
        'aria-label',
        isDark ? 'فعال کردن پوسته روشن' : 'فعال کردن پوسته تیره'
      );
      button.setAttribute('aria-pressed', String(isDark));
      button.title = isDark ? 'پوسته روشن' : 'پوسته تیره';
    });
  };

  const applyTheme = (theme, persist = false) => {
    const normalizedTheme = theme === 'dark' ? 'dark' : 'light';

    root.dataset.theme = normalizedTheme;
    root.style.colorScheme = normalizedTheme;

    updateThemeButtons(normalizedTheme);

    const themeMeta = document.querySelector('meta[name="theme-color"]');

    if (themeMeta) {
      themeMeta.setAttribute(
        'content',
        normalizedTheme === 'dark' ? '#07111F' : '#F8FAFC'
      );
    }

    if (persist) {
      saveTheme(normalizedTheme);
    }
  };

  applyTheme(getPreferredTheme());

  themeButtons.forEach((button) => {
    button.addEventListener('click', () => {
      const currentTheme = root.dataset.theme;
      const nextTheme = currentTheme === 'dark' ? 'light' : 'dark';

      applyTheme(nextTheme, true);
    });
  });

  const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');

  const handleSystemThemeChange = (event) => {
    if (!getSavedTheme()) {
      applyTheme(event.matches ? 'dark' : 'light');
    }
  };

  if (typeof systemTheme.addEventListener === 'function') {
    systemTheme.addEventListener('change', handleSystemThemeChange);
  } else if (typeof systemTheme.addListener === 'function') {
    systemTheme.addListener(handleSystemThemeChange);
  }

  /* ---------------------------------------------------------
     هدر چسبان
     --------------------------------------------------------- */

  const publicHeader = document.querySelector('[data-public-header]');

  const updateHeader = () => {
    if (!publicHeader) return;

    publicHeader.classList.toggle('is-scrolled', window.scrollY > 18);
  };

  updateHeader();

  window.addEventListener('scroll', updateHeader, {
    passive: true
  });

  /* ---------------------------------------------------------
     منوی موبایل
     --------------------------------------------------------- */

  const menuButton = document.querySelector('[data-public-menu]');
  const publicNav =
    document.querySelector('.public-menu-links') ||
    document.querySelector('.public-nav nav');

  const isMobileNavigation = () => {
    return window.matchMedia('(max-width: 900px)').matches;
  };

  const setMenuState = (open, focusFirstItem = false) => {
    if (!menuButton || !publicNav) return;

    const shouldOpen = Boolean(open) && isMobileNavigation();

    publicNav.dataset.open = shouldOpen ? '1' : '0';
    menuButton.setAttribute('aria-expanded', String(shouldOpen));
    body.classList.toggle('menu-open', shouldOpen);

    if (shouldOpen && focusFirstItem) {
      const firstFocusable = getFocusableElements(publicNav)[0];

      if (firstFocusable) {
        window.requestAnimationFrame(() => firstFocusable.focus());
      }
    }
  };

  if (menuButton && publicNav) {
    menuButton.addEventListener('click', () => {
      const isOpen = publicNav.dataset.open === '1';
      setMenuState(!isOpen);
    });

    publicNav.querySelectorAll('a[href]').forEach((link) => {
      link.addEventListener('click', () => {
        setMenuState(false);
      });
    });

    document.addEventListener('click', (event) => {
      if (publicNav.dataset.open !== '1') return;

      const clickedInsideNav = publicNav.contains(event.target);
      const clickedMenuButton = menuButton.contains(event.target);

      if (!clickedInsideNav && !clickedMenuButton) {
        setMenuState(false);
      }
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && publicNav.dataset.open === '1') {
        setMenuState(false);
        menuButton.focus();
        return;
      }

      if (
        event.key === 'Tab' &&
        publicNav.dataset.open === '1' &&
        isMobileNavigation()
      ) {
        const focusableElements = [
          menuButton,
          ...getFocusableElements(publicNav)
        ];

        if (!focusableElements.length) return;

        const firstElement = focusableElements[0];
        const lastElement = focusableElements[focusableElements.length - 1];

        if (event.shiftKey && document.activeElement === firstElement) {
          event.preventDefault();
          lastElement.focus();
        } else if (
          !event.shiftKey &&
          document.activeElement === lastElement
        ) {
          event.preventDefault();
          firstElement.focus();
        }
      }
    });

    window.addEventListener('resize', () => {
      if (!isMobileNavigation()) {
        setMenuState(false);
      }
    });
  }

  /* ---------------------------------------------------------
     اسکرول نرم لینک‌های داخلی
     --------------------------------------------------------- */

  const internalLinks = document.querySelectorAll('a[href^="#"]');

  internalLinks.forEach((link) => {
    link.addEventListener('click', (event) => {
      const targetId = link.getAttribute('href');

      if (!targetId || targetId === '#') return;

      let target;

      try {
        target = document.querySelector(targetId);
      } catch (error) {
        return;
      }

      if (!target) return;

      event.preventDefault();

      target.scrollIntoView({
        behavior: prefersReducedMotion.matches ? 'auto' : 'smooth',
        block: 'start'
      });

      if (targetId !== '#main-content') {
        try {
          history.replaceState(null, '', targetId);
        } catch (error) {
          /* تغییر آدرس ضروری نیست. */
        }
      }
    });
  });

  /* ---------------------------------------------------------
     نمایش عناصر هنگام ورود به صفحه
     --------------------------------------------------------- */

  const revealElements = Array.from(
    document.querySelectorAll('[data-reveal]')
  );

  if (!prefersReducedMotion.matches && 'IntersectionObserver' in window) {
    root.classList.add('has-motion');

    const revealObserver = new IntersectionObserver(
      (entries, observer) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;

          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        });
      },
      {
        threshold: 0.12,
        rootMargin: '0px 0px -8% 0px'
      }
    );

    revealElements.forEach((element) => {
      revealObserver.observe(element);
    });
  } else {
    revealElements.forEach((element) => {
      element.classList.add('is-visible');
    });
  }

  /* ---------------------------------------------------------
     شمارنده‌های متحرک
     --------------------------------------------------------- */

  const counters = Array.from(
    document.querySelectorAll('[data-count]')
  );

  const animateCounter = (element) => {
    if (element.dataset.counted === '1') return;

    const target = Number(element.dataset.count);

    if (!Number.isFinite(target)) return;

    element.dataset.counted = '1';

    if (prefersReducedMotion.matches) {
      element.textContent = toPersianDigits(target);
      return;
    }

    const duration = clamp(700 + target * 12, 900, 1800);
    const startTime = performance.now();

    const draw = (currentTime) => {
      const elapsed = currentTime - startTime;
      const progress = clamp(elapsed / duration, 0, 1);
      const easedProgress = 1 - Math.pow(1 - progress, 3);
      const currentValue = Math.round(target * easedProgress);

      element.textContent = toPersianDigits(currentValue);

      if (progress < 1) {
        window.requestAnimationFrame(draw);
      } else {
        element.textContent = toPersianDigits(target);
      }
    };

    window.requestAnimationFrame(draw);
  };

  if ('IntersectionObserver' in window) {
    const counterObserver = new IntersectionObserver(
      (entries, observer) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;

          animateCounter(entry.target);
          observer.unobserve(entry.target);
        });
      },
      {
        threshold: 0.45
      }
    );

    counters.forEach((counter) => {
      counterObserver.observe(counter);
    });
  } else {
    counters.forEach(animateCounter);
  }

  /* ---------------------------------------------------------
     Tilt سه‌بعدی کارت‌ها
     --------------------------------------------------------- */

  const tiltCards = Array.from(
    document.querySelectorAll('[data-tilt]')
  );

  const resetTiltCard = (card) => {
    card.classList.remove('is-tilting');
    card.style.setProperty('--tx', '0deg');
    card.style.setProperty('--ty', '0deg');
    card.style.setProperty('--mx', '50%');
    card.style.setProperty('--my', '50%');
  };

  const activateTiltCards = () => {
    if (!canHover.matches || prefersReducedMotion.matches) {
      tiltCards.forEach(resetTiltCard);
      return;
    }

    tiltCards.forEach((card) => {
      if (card.dataset.tiltReady === '1') return;

      card.dataset.tiltReady = '1';

      card.addEventListener('pointerenter', () => {
        card.classList.add('is-tilting');
      });

      card.addEventListener('pointermove', (event) => {
        const rect = card.getBoundingClientRect();

        if (!rect.width || !rect.height) return;

        const x = clamp((event.clientX - rect.left) / rect.width, 0, 1);
        const y = clamp((event.clientY - rect.top) / rect.height, 0, 1);

        const rotateY = (x - 0.5) * 12;
        const rotateX = (0.5 - y) * 10;

        card.style.setProperty('--tx', `${rotateX.toFixed(2)}deg`);
        card.style.setProperty('--ty', `${rotateY.toFixed(2)}deg`);
        card.style.setProperty('--mx', `${(x * 100).toFixed(1)}%`);
        card.style.setProperty('--my', `${(y * 100).toFixed(1)}%`);
      });

      card.addEventListener('pointerleave', () => {
        resetTiltCard(card);
      });

      card.addEventListener('pointercancel', () => {
        resetTiltCard(card);
      });
    });
  };

  activateTiltCards();

  /* ---------------------------------------------------------
     حرکت عمقی صحنهٔ هیرو
     --------------------------------------------------------- */

  const heroScenes = Array.from(
    document.querySelectorAll('[data-tilt-scene]')
  );

  const resetHeroScene = (scene) => {
    scene.style.setProperty('--rx', '0deg');
    scene.style.setProperty('--ry', '0deg');
  };

  const activateHeroScenes = () => {
    heroScenes.forEach((scene) => {
      if (
        !canHover.matches ||
        prefersReducedMotion.matches
      ) {
        resetHeroScene(scene);
        return;
      }

      if (scene.dataset.sceneReady === '1') return;

      scene.dataset.sceneReady = '1';

      scene.addEventListener('pointermove', (event) => {
        const rect = scene.getBoundingClientRect();

        if (!rect.width || !rect.height) return;

        const x = clamp((event.clientX - rect.left) / rect.width, 0, 1);
        const y = clamp((event.clientY - rect.top) / rect.height, 0, 1);

        const rotateY = (x - 0.5) * 7;
        const rotateX = (0.5 - y) * 6;

        scene.style.setProperty('--rx', `${rotateX.toFixed(2)}deg`);
        scene.style.setProperty('--ry', `${rotateY.toFixed(2)}deg`);
      });

      scene.addEventListener('pointerleave', () => {
        resetHeroScene(scene);
      });

      scene.addEventListener('pointercancel', () => {
        resetHeroScene(scene);
      });
    });
  };

  activateHeroScenes();

  /* ---------------------------------------------------------
     فعال شدن لینک منو مطابق بخش در حال نمایش
     --------------------------------------------------------- */

  const sectionLinks = Array.from(
    document.querySelectorAll(
      '.public-menu-links a[href^="#"], .public-footer a[href^="#"]'
    )
  );

  const observedSections = Array.from(
    new Set(
      sectionLinks
        .map((link) => {
          const selector = link.getAttribute('href');

          if (!selector || selector === '#') return null;

          try {
            return document.querySelector(selector);
          } catch (error) {
            return null;
          }
        })
        .filter(Boolean)
    )
  );

  const setActiveNavigation = (sectionId) => {
    document
      .querySelectorAll('.public-menu-links a[href^="#"]')
      .forEach((link) => {
        const isActive = link.getAttribute('href') === `#${sectionId}`;

        link.classList.toggle('active', isActive);

        if (isActive) {
          link.setAttribute('aria-current', 'location');
        } else {
          link.removeAttribute('aria-current');
        }
      });
  };

  if ('IntersectionObserver' in window && observedSections.length) {
    const sectionVisibility = new Map();

    const sectionObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          sectionVisibility.set(
            entry.target.id,
            entry.isIntersecting ? entry.intersectionRatio : 0
          );
        });

        const activeSection = Array.from(sectionVisibility.entries())
          .filter(([, ratio]) => ratio > 0)
          .sort((a, b) => b[1] - a[1])[0];

        if (activeSection) {
          setActiveNavigation(activeSection[0]);
        }
      },
      {
        threshold: [0.15, 0.3, 0.5, 0.7],
        rootMargin: '-20% 0px -55% 0px'
      }
    );

    observedSections.forEach((section) => {
      sectionVisibility.set(section.id, 0);
      sectionObserver.observe(section);
    });
  }

  /* ---------------------------------------------------------
     FAQ: فقط یک مورد هم‌زمان باز باشد
     --------------------------------------------------------- */

  const faqItems = Array.from(
    document.querySelectorAll('.faq-list details')
  );

  faqItems.forEach((item) => {
    item.addEventListener('toggle', () => {
      if (!item.open) return;

      faqItems.forEach((otherItem) => {
        if (otherItem !== item && otherItem.open) {
          otherItem.open = false;
        }
      });
    });
  });

  /* ---------------------------------------------------------
     توقف موشن‌ها وقتی صفحه در پس‌زمینه است
     --------------------------------------------------------- */

  document.addEventListener('visibilitychange', () => {
    root.classList.toggle('page-hidden', document.hidden);
  });

  /* ---------------------------------------------------------
     واکنش به تغییر تنظیمات حرکت و نوع ورودی
     --------------------------------------------------------- */

  const handleMotionPreference = () => {
    if (prefersReducedMotion.matches) {
      root.classList.remove('has-motion');

      revealElements.forEach((element) => {
        element.classList.add('is-visible');
      });

      tiltCards.forEach(resetTiltCard);
      heroScenes.forEach(resetHeroScene);
      counters.forEach(animateCounter);
    }
  };

  if (typeof prefersReducedMotion.addEventListener === 'function') {
    prefersReducedMotion.addEventListener(
      'change',
      handleMotionPreference
    );

    canHover.addEventListener('change', () => {
      activateTiltCards();
      activateHeroScenes();
    });
  } else {
    prefersReducedMotion.addListener(handleMotionPreference);
  }
})();