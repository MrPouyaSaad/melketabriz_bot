"""Review every panel page in a real browser at desktop, tablet and mobile widths.

Runs against the local preview server (scripts/preview_ui.py, port 8091).
Reports HTTP status, console errors, horizontal overflow and the widest
offending element for each page and viewport.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACCESS = json.loads((ROOT / ".ui-work" / "access.json").read_text(encoding="utf-8"))
BASE = "http://127.0.0.1:8091"
OUT = ROOT / ".ui-work" / "panel-review"
OUT.mkdir(parents=True, exist_ok=True)

ROUTES = [
    ("dashboard", "/dashboard"),
    ("bots", "/admin/bots"),
    ("bot-detail", "/admin/bots/ui_advisor"),
    ("orders", "/admin/orders"),
    ("receipts", "/admin/orders/receipts"),
    ("users", "/admin/users"),
    ("subscriptions", "/admin/subscriptions"),
    ("plans", "/admin/plans"),
    ("health", "/admin/health"),
    ("owners", "/admin/owners"),
    ("analytics", "/admin/analytics"),
    ("sales", "/admin/sales"),
    ("support", "/admin/support"),
    ("price-analysis", "/panel/price-analysis"),
    ("ai-chat-dashboard", "/panel/ai-chat-dashboard"),
    ("ai-chat", "/panel/ai-chat"),
    ("bot-features", "/admin/bot-features"),
    ("reporter", "/admin/reporter"),
    ("region-groups", "/admin/region-groups"),
    ("releases", "/admin/releases"),
    ("sales-settings", "/admin/sales-settings"),
    ("divar-searches", "/admin/divar/searches"),
    ("divar-jobs", "/admin/divar/jobs"),
    ("divar-posts", "/admin/divar/posts"),
    ("divar-observations", "/admin/divar/observations"),
    ("divar-errors", "/admin/divar/errors"),
    ("divar-settings", "/admin/divar/settings"),
    ("owner-panel", "/panel"),
    ("owner-features", "/panel/features"),
    ("link-builder", "/panel/link-builder"),
    ("management", "/panel/management"),
    ("catalogs", "/panel/catalogs"),
    ("golden-radar", "/panel/golden-radar"),
    ("publishing", "/panel/publishing"),
    ("share", "/panel/share"),
]

VIEWPORTS = [(1440, 1000, "desktop"), (1024, 900, "tablet"), (390, 844, "mobile")]
DARK = "--dark" in sys.argv

PROBE = """
() => {
  const doc = document.documentElement;
  const overflow = doc.scrollWidth - window.innerWidth;
  const offenders = [];
  if (overflow > 2) {
    for (const el of document.querySelectorAll('body *')) {
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) continue;
      if (r.right <= window.innerWidth + 2) continue;
      if (el.closest('.sidebar') || el.closest('.bottom-nav')) continue;
      let clipped = false;
      for (let p = el.parentElement; p; p = p.parentElement) {
        const s = getComputedStyle(p);
        if (s.overflowX !== 'visible' && p.getBoundingClientRect().right <= window.innerWidth + 2) {
          clipped = true;
          break;
        }
      }
      if (clipped) continue;
      offenders.push({ tag: el.tagName.toLowerCase(), cls: (el.className || '').toString().slice(0, 80), right: Math.round(r.right), width: Math.round(r.width) });
      if (offenders.length >= 5) break;
    }
  }
  const sidebar = document.querySelector('.sidebar');
  const topbar = document.querySelector('.topbar');
  return {
    overflow,
    offenders,
    sidebarWidth: sidebar ? Math.round(sidebar.getBoundingClientRect().width) : null,
    topbarHeight: topbar ? Math.round(topbar.getBoundingClientRect().height) : null,
    isDark: document.documentElement.dataset.theme,
  };
}
"""

from playwright.sync_api import sync_playwright  # noqa: E402

report: list[dict] = []
errors_global: list[str] = []

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()

    for width, height, label in VIEWPORTS:
        context = browser.new_context(viewport={"width": width, "height": height})
        if DARK:
            context.add_init_script("localStorage.setItem('advisor24-theme', 'dark')")
        page = context.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        page.goto(f"{BASE}/login", wait_until="domcontentloaded")
        page.fill('input[name="username"]', ACCESS["username"])
        page.fill('input[name="password"]', ACCESS["password"])
        page.click('button:has-text("ورود امن")')
        page.wait_for_load_state("networkidle")

        for name, path in ROUTES:
            console_errors.clear()
            response = page.goto(f"{BASE}{path}", wait_until="domcontentloaded")
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(900)
            probe = page.evaluate(PROBE)
            shot = OUT / f"{name}-{label}{'-dark' if DARK else ''}.png"
            page.screenshot(path=str(shot), full_page=label == "mobile")
            report.append({
                "page": name,
                "path": path,
                "viewport": label,
                "status": response.status if response else None,
                "consoleErrors": list(console_errors),
                **probe,
            })
            print(f"[{label}] {name}: status={response.status if response else '-'} overflow={probe['overflow']} errors={len(console_errors)}")

        context.close()

    browser.close()

(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
problems = [r for r in report if (r["status"] or 0) >= 400 or r["consoleErrors"] or r["overflow"] > 2]
print(f"\nTOTAL={len(report)} PROBLEMS={len(problems)}")
for p in problems:
    print(json.dumps(p, ensure_ascii=False))
sys.exit(0)
