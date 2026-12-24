"""Shared release detection and cache keys for the chat and CRM shells."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re

from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response

ROOT = Path(__file__).resolve().parents[1]
PANELS = ROOT / "panels"
WEB = ROOT / "web"
PANEL_IMAGES = ROOT.parent / "assets" / "images" / "panels"
NO_CACHE = {"Cache-Control": "no-store"}


@lru_cache(maxsize=256)
def _digest(path, mtime_ns, size, inode):
    return sha256(path.read_bytes()).digest()


def version(panel):
    files = [PANELS / "pwa.js", PANELS / "sw.js", Path(__file__)]
    if panel == "chat":
        files.extend([WEB / "templates/ai_chat.html", WEB / "static/js/ai-chat.js",
                      WEB / "static/css/ai-chat.css", WEB / "ai_chat_routes.py"])
    else:
        files.append(WEB / "ai_chat_crm_auth_app.py")
        for directory in (PANELS, PANELS / panel, PANELS / "campaigns"):
            files.extend(sorted(directory.glob("*.js")))
            files.extend(sorted(directory.glob("*.css")))
            files.extend(sorted(directory.glob("*.html")))
        # Include PWA icon/logo images so replacing them bumps the release rev
        # and forces browsers / installed PWAs to refresh their cached icons.
        images_dir = PANEL_IMAGES / panel
        if images_dir.is_dir():
            files.extend(sorted(images_dir.rglob("*.png")))
            files.extend(sorted(images_dir.rglob("*.webp")))
        manifest = PANELS / panel / "manifest.webmanifest"
        if manifest.is_file():
            files.append(manifest)
    digest = sha256()
    for path in files:
        stat = path.stat()
        digest.update(_digest(path, stat.st_mtime_ns, stat.st_size, stat.st_ino))
    return digest.hexdigest()[:16]


def shell(panel, html=None, headers=None):
    chat = panel == "chat"
    if html is None:
        template = WEB / "templates/ai_chat.html" if chat else PANELS / panel / "panel.html"
        html = template.read_text(encoding="utf-8")
    rev = version(panel)
    prefix = "/ai-chat" if chat else ""
    # Version every panel asset (styles, scripts, icons, manifests, logos) so
    # cached PWA icons/favicons refresh as soon as the logo files change.
    exts = r"(?:css|js)" if chat else r"(?:css|js|png|webp|webmanifest)"
    html = re.sub(r'((?:src|href)="/(?:panel-assets|superadmin-assets|static)/[^"?]+\.' + exts + r')(?:\?[^"]*)?"',
                  lambda m: m[1] + '?v=' + rev + '"', html)
    script = f'<script src="{prefix}/pwa.js?v={rev}" data-release="{rev}" data-app="{panel}"></script>'
    html = html.replace("</head>", script + "</head>", 1)
    return HTMLResponse(html, headers={**(headers or {}), **NO_CACHE})


def manifest(panel):
    """Serve a panel webmanifest with versioned icon URLs so installed PWAs
    refresh their home-screen icon on logo changes."""
    import json
    data = json.loads((PANELS / panel / "manifest.webmanifest").read_text(encoding="utf-8"))
    rev = version(panel)
    for icon in data.get("icons", []):
        src = icon.get("src", "")
        if src.startswith("/panel-assets/"):
            icon["src"] = src + ("&" if "?" in src else "?") + "v=" + rev
    return Response(json.dumps(data, ensure_ascii=False),
                    media_type="application/manifest+json", headers=NO_CACHE)


def mount(app, panel):
    prefix = "/ai-chat" if panel == "chat" else ""

    @app.get(prefix + "/pwa.js", include_in_schema=False)
    def pwa_script():
        return FileResponse(PANELS / "pwa.js", media_type="application/javascript", headers=NO_CACHE)

    @app.get(prefix + "/pwa-version", include_in_schema=False)
    def pwa_version():
        return PlainTextResponse(version(panel), headers=NO_CACHE)

    @app.get(prefix + "/sw.js", include_in_schema=False)
    def pwa_worker():
        return FileResponse(PANELS / "sw.js", media_type="application/javascript",
                            headers={**NO_CACHE, "Service-Worker-Allowed": prefix or "/"})
