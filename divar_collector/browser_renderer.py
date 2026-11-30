"""Optional, bounded browser DOM input for the existing collector pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import time
import json
import logging
from urllib.parse import urljoin, urlsplit

from . import fetcher, pagination, policy, result_parser
from .selectors import RESULT_SELECTORS
from .store import digest

# Exact telemetry requests observed in the controlled run, not result URLs.
# Everything else remains conservatively eligible for the bounded wait.
_BACKGROUND_REQUESTS = frozenset({
    ('POST', 'actionlog.divar.ir', '/log'),
    ('POST', 'api.divar.ir', '/v8/actionlog/send'),
    ('POST', 'api.divar.ir', '/v1/client-exporter/send-report'),
})


def _request_key(request):
    parts = urlsplit(request.url)
    return request.method, (parts.hostname or '').lower(), parts.path


def _post_ids(hrefs):
    return {post_id for href in hrefs if (post_id := result_parser._post_id_from_href(href))}


@dataclass
class RenderedResult(fetcher.FetchResult):
    dom_card_count: int = 0
    dom_samples: list = field(default_factory=list)
    navigation_count: int = 1
    document_status: int | None = None
    continuation: str | None = None
    continuation_evidence: dict = field(default_factory=dict)
    browser_checkpoint: dict = field(default_factory=dict)


def _playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise fetcher.FetchError("browser_unavailable", retryable=False) from None
    return sync_playwright()


# Inspect the actual card's scroll ancestors, without site-specific selectors
# or constructing a cursor, endpoint or page number.
_SCROLLER = """(anchor, advance) => {
  let scroller = anchor.parentElement;
  while (scroller) {
    const style = getComputedStyle(scroller);
    if (/(auto|scroll)/.test(style.overflowY) && scroller.scrollHeight > scroller.clientHeight + 1) break;
    scroller = scroller.parentElement;
  }
  scroller = scroller || document.scrollingElement;
  const info = {tag: scroller.tagName, id: scroller.id, class: scroller.className,
    scroll_top: scroller.scrollTop, scroll_height: scroller.scrollHeight,
    client_height: scroller.clientHeight,
    can_scroll: scroller.scrollHeight > scroller.clientHeight + 1};
  if (advance && info.can_scroll) scroller.scrollBy({top: scroller.clientHeight, behavior: 'instant'});
  return info;
}"""


class BrowserRenderer:
    """One browser/context/page per Worker job, closed on every exit path."""

    def __init__(self, *, timeout=45, max_pages=1, sample_limit=5, stop=None, resume=None,
                 deadline=None, max_navigations=None):
        self.timeout = timeout
        self.max_pages = max_pages
        self.sample_limit = sample_limit
        self.stop = stop
        self.resume = resume or {}
        self.deadline = deadline
        self.max_navigations = max_navigations
        self.manager = self.browser = self.page = None
        self.restricted = {}
        self.navigations = self.steps = 0
        self.history = []
        self.last_hrefs = set()
        self.last_result = None
        self.next_action = None
        self.navigation_allowed = False
        self.pending_results = set()
        self.pending_background = set()
        self.last_result_activity = None
        self.seen_result_ids = set()
        self.wait_diagnostics = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        try:
            if self.browser is not None:
                self.browser.close()
        finally:
            if self.manager is not None:
                self.manager.__exit__(*args)

    def _start(self):
        self.manager = _playwright()
        runtime = self.manager.__enter__()
        self.browser = runtime.chromium.launch(headless=True, args=["--no-proxy-server"],
                                              timeout=self._timeout_ms())
        context = self.browser.new_context(viewport={"width": 1365, "height": 900})
        self.page = context.new_page()
        self.page.set_default_timeout(max(1, self.timeout * 1000))

        def guard(route):
            request = route.request
            if self.restricted or (self.stop is not None and self.stop.is_set()):
                route.abort()
                return
            if request.is_navigation_request() and request.frame == self.page.main_frame:
                try:
                    fetcher.validate_destination(request.url)
                except fetcher.FetchError:
                    self.restricted.update(code="host_not_allowed", status=None)
                    route.abort()
                    return
                if request.redirected_from is None:
                    if not self.navigation_allowed or (self.max_navigations is not None and
                                                       self.navigations >= self.max_navigations):
                        route.abort()
                        return
                    self.navigation_allowed = False
                    self.navigations += 1
            route.continue_()

        def observe(response):
            host = (urlsplit(response.url).hostname or "").lower()
            if (host == "divar.ir" or host.endswith(".divar.ir")) and \
                    response.request.resource_type in {"document", "xhr", "fetch"} and \
                    response.status in policy.BLOCKING_STATUSES:
                self.restricted.update(status=response.status, url=response.url)

        def failed(request):
            self.pending_results.discard(request)
            self.pending_background.discard(request)
            host = (urlsplit(request.url).hostname or "").lower()
            if (host == "divar.ir" or host.endswith(".divar.ir")) and \
                    request.resource_type in {"document", "xhr", "fetch"} and \
                    "TIMED_OUT" in (request.failure or ""):
                self.restricted.update(code="browser_timeout", status=None)

        def requested(request):
            host = (urlsplit(request.url).hostname or '').lower()
            if (host == 'divar.ir' or host.endswith('.divar.ir')) and request.resource_type in {'xhr', 'fetch'}:
                if _request_key(request) in _BACKGROUND_REQUESTS:
                    self.pending_background.add(request)
                else:
                    self.pending_results.add(request)
                    self.last_result_activity = time.monotonic()

        def finished(request):
            if request in self.pending_results:
                # requestfinished can precede JavaScript committing the new
                # cards. Give that DOM the existing settling interval.
                self.last_result_activity = time.monotonic()
            self.pending_results.discard(request)
            self.pending_background.discard(request)

        context.route("**/*", guard)
        context.on('request', requested)
        context.on('requestfinished', finished)
        context.on("requestfailed", failed)
        context.on("response", observe)

    def _check_stop(self):
        if self.restricted.get("code"):
            raise fetcher.FetchError(self.restricted["code"], retryable=False)
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise fetcher.FetchError("browser_timeout", retryable=False)
        if self.stop is not None and self.stop.is_set():
            raise fetcher.FetchError("browser_cancelled", retryable=False)

    def _timeout_ms(self):
        self._check_stop()
        remaining = self.timeout if self.deadline is None else min(self.timeout, self.deadline - time.monotonic())
        return max(1, remaining * 1000)

    def fetch_page(self, url, *, max_bytes=fetcher.MAX_RESPONSE_BYTES, throttle=None):
        fetcher.validate_destination(url)
        if not policy.browser_renderer_enabled():
            raise fetcher.FetchError("browser_disabled", retryable=False)
        try:
            # Rebuild only saved UI history and verify every DOM fingerprint.
            # A changed result set fails safely instead of guessing a cursor.
            history = self.resume.get("history", []) if self.page is None else []
            if history:
                if len(history) > self.max_pages:
                    raise fetcher.FetchError("browser_cursor_invalid", retryable=False)
                for saved in history:
                    current = self._fetch_once(saved["url"], max_bytes, throttle)
                    if current.blocked:
                        return current
                    if self.history[-1]["fingerprint"] != saved["fingerprint"]:
                        raise fetcher.FetchError("browser_cursor_invalid", retryable=False)
                if self.resume.get("pending_page"):
                    return current
            return self._fetch_once(url, max_bytes, throttle)
        except fetcher.FetchError as exc:
            exc.diagnostics = dict(self.wait_diagnostics)
            if exc.code == 'browser_timeout':
                logging.getLogger(__name__).warning('divar_browser_wait %s', json.dumps(exc.diagnostics, ensure_ascii=True))
            raise
        except Exception as exc:
            timed_out = type(exc).__name__ == "TimeoutError" or "net::ERR_TIMED_OUT" in str(exc)
            error = fetcher.FetchError("browser_timeout" if timed_out else "browser_error", retryable=False)
            error.diagnostics = dict(self.wait_diagnostics)
            raise error from None

    def _fetch_once(self, url, max_bytes, throttle):
        self.wait_diagnostics = dict(stop_reason='navigation_or_scroll', scroll_history=[])
        self._check_stop()
        if self.restricted.get("status") and self.last_result is not None:
            return replace(self.last_result, status_code=self.restricted["status"], body="",
                           dom_card_count=0, dom_samples=[], continuation=None,
                           headers={"x-divar-rendered": "1", "x-divar-blocked-url": self.restricted.get("url", "")})
        if self.steps >= self.max_pages:
            raise fetcher.FetchError("browser_page_limit", retryable=False)
        if throttle is not None:
            wait = throttle()
            if wait and wait > 0:
                time.sleep(min(wait, 5))
        started = time.monotonic()
        deadline = started + self.timeout
        if self.deadline is not None:
            deadline = min(deadline, self.deadline)
        previous_hrefs = self.last_hrefs.copy()
        previous_ids = _post_ids(previous_hrefs)
        known_ids = self.seen_result_ids.copy()
        previous = self.last_result
        if previous is not None:
            deadline = min(deadline, started + 12)
        if self.page is None:
            self._start()
        self.page.set_default_timeout(max(1, (deadline - time.monotonic()) * 1000))
        action = self.next_action
        self.steps += 1
        response = None
        scroll_before = None
        try:
            if previous is None or (action and action["kind"] == pagination.NEXT_URL):
                if self.max_navigations is not None and self.navigations >= self.max_navigations:
                    raise fetcher.FetchError("browser_navigation_limit", retryable=False)
                if previous is not None and url != action["url"]:
                    raise fetcher.FetchError("browser_cursor_invalid", retryable=False)
                self.navigation_allowed = True
                response = self.page.goto(url, wait_until="domcontentloaded",
                                          timeout=max(1, (deadline - time.monotonic()) * 1000))
            elif action and action["kind"] == pagination.LOAD_MORE:
                self.page.locator(action["selector"]).click()
            elif action and action["kind"] == "SCROLL":
                scroll_before = self.page.locator(RESULT_SELECTORS["card"]).last.evaluate(_SCROLLER, True)
            else:
                raise fetcher.FetchError("browser_no_continuation", retryable=False)
        except Exception:
            if not self.restricted:
                raise
        status = response.status if response is not None else (
            previous.document_status if previous is not None else self.restricted.get("status"))
        headers = response.headers if response is not None else {}
        content_type = headers.get("content-type", "text/html")

        def result(body, count=0, samples=None, continuation=None, evidence=None):
            if self.restricted.get("code"):
                raise fetcher.FetchError(self.restricted["code"], retryable=False)
            return RenderedResult(
                url=url, status_code=self.restricted.get("status") or status, content_type=content_type,
                body=body, elapsed_ms=int((time.monotonic() - started) * 1000),
                redirected=self.page.url != url, final_url=self.page.url,
                headers={"x-divar-rendered": "1", "x-divar-blocked-url": self.restricted.get("url", "")},
                dom_card_count=count, dom_samples=samples or [], navigation_count=self.navigations,
                document_status=status, continuation=continuation, continuation_evidence=evidence or {},
                browser_checkpoint={"history": list(self.history)})

        if self.restricted:
            return result("")
        if response is not None:
            initial = response.text()
            if len(initial.encode("utf-8")) > max_bytes:
                raise fetcher.FetchError("payload_limit", retryable=False, http_status=status)
            if policy.inspect_response(status, initial).blocked:
                return result(initial)
        elif previous is None:
            raise fetcher.FetchError("browser_no_response", retryable=False)
        stable_ids = None
        stable_since = time.monotonic()
        extra_scrolls = 0
        scroll_history = [dict(scroll_before)] if isinstance(scroll_before, dict) else []
        self.wait_diagnostics = dict(stop_reason='waiting', scroll_history=scroll_history)
        while time.monotonic() < deadline:
            self._check_stop()
            if self.restricted:
                return result("")
            self.page.set_default_timeout(max(1, (deadline - time.monotonic()) * 1000))
            body = self.page.content()
            if self.restricted:
                return result("")
            if len(body.encode("utf-8")) > max_bytes:
                raise fetcher.FetchError("payload_limit", retryable=False, http_status=status)
            if policy.challenge_marker(body):
                return result(body)
            anchors = self.page.locator(RESULT_SELECTORS["card"])
            count = anchors.count()
            if count or self.page.locator(RESULT_SELECTORS["empty"]).count():
                # One browser round trip per snapshot instead of several per
                # card on every poll. Parser caching remains keyed by public ID.
                captured = anchors.evaluate_all("""(nodes, args) => ({cards: nodes.map((n, i) => ({
                    href: n.getAttribute('href'), title: i < args.limit ?
                    (n.querySelector(args.title)?.textContent?.trim().replace(/\\s+/g, ' ') || null) : null
                })), body: document.documentElement.outerHTML})""", {'limit': self.sample_limit, 'title': RESULT_SELECTORS['title']})
                snapshot, body = captured['cards'], captured['body']
                count = len(snapshot)
                if len(body.encode('utf-8')) > max_bytes:
                    raise fetcher.FetchError('payload_limit', retryable=False, http_status=status)
                if policy.challenge_marker(body):
                    return result(body)
                hrefs = {item['href'] for item in snapshot}
                ids = _post_ids(hrefs)
                new_ids = ids - known_ids
                samples = snapshot[:self.sample_limit]
                info = anchors.last.evaluate(_SCROLLER, False) if count else {}
                if not scroll_history or info != scroll_history[-1]:
                    scroll_history.append(dict(info))
                    del scroll_history[:-16]
                self.wait_diagnostics.update(elapsed_ms=int((time.monotonic()-started)*1000),
                    card_count=count, unique_ids=len(ids), new_ids=sorted(new_ids),
                    last_post_ids=[result_parser._post_id_from_href(item['href']) for item in snapshot[-10:]],
                    scroll=dict(info), at_scroll_boundary=bool(info and
                        info.get('scroll_top',0)+info.get('client_height',0)>=info.get('scroll_height',0)-1),
                    pending_result_requests=[dict(method=_request_key(request)[0], host=_request_key(request)[1],
                        path=_request_key(request)[2]) for request in self.pending_results],
                    pending_background_count=len(self.pending_background), extra_scrolls=extra_scrolls)
                no_new_ids = False
                # Virtualization can replace rather than append cards. Require
                # actual new public IDs and a stable snapshot after a continuation.
                if previous is not None:
                    if ids != stable_ids:
                        stable_ids, stable_since = ids, time.monotonic()
                    idle = time.monotonic() - max(stable_since,
                        self.last_result_activity if self.last_result_activity is not None else stable_since)
                    if not new_ids and idle >= 1 and not self.pending_results and action and action['kind'] == 'SCROLL':
                        remaining = info.get('scroll_height', 0) - info.get('client_height', 0) - info.get('scroll_top', 0)
                        if remaining > 1 and extra_scrolls < 2 and self.steps < self.max_pages:
                            # A virtual window can already contain the last
                            # loaded card while the actual scroller is not yet
                            # at its loading boundary. Advance only real space.
                            if throttle is not None:
                                wait = throttle()
                                if wait and wait > 0:
                                    time.sleep(min(wait, 5))
                            self._check_stop()
                            anchors.last.evaluate(_SCROLLER, True)
                            extra_scrolls += 1
                            self.steps += 1
                            stable_since = time.monotonic()
                            continue
                    no_new_ids = not new_ids and idle >= 4 and not self.pending_results
                    if not no_new_ids and (not new_ids or idle < .25):
                        self.page.wait_for_timeout(min(250, max(1, (deadline - time.monotonic()) * 1000)))
                        continue
                    if action and action["kind"] == "SCROLL" and not (ids & previous_ids):
                        # A bounded viewport step must overlap the preceding
                        # virtualized window; otherwise continuity is unproved.
                        raise fetcher.FetchError("browser_cursor_invalid", retryable=False)
                if self.restricted:
                    return result("")
                evidence = {}
                next_href = pagination.next_page_link(body)
                more = pagination.load_more_control(body)
                self.next_action = None
                if no_new_ids:
                    self.wait_diagnostics['stop_reason'] = 'no_new_ids'
                    evidence = dict(self.wait_diagnostics)
                    logging.getLogger(__name__).info('divar_browser_wait %s', json.dumps(evidence, ensure_ascii=True))
                elif next_href:
                    next_url = urljoin(self.page.url, next_href)
                    fetcher.validate_destination(next_url)
                    self.next_action = {"kind": pagination.NEXT_URL, "url": next_url}
                elif more:
                    self.next_action = {"kind": pagination.LOAD_MORE, "selector": more}
                elif count:
                    if isinstance(info, dict) and info.get("can_scroll"):
                        self.next_action = {"kind": "SCROLL"}
                        evidence = info
                self.history.append({"url": self.page.url, "fingerprint": digest(sorted(hrefs))})
                output = result(body, count, samples,
                                self.next_action["kind"] if self.next_action else None, evidence)
                self.last_hrefs, self.last_result = hrefs, output
                self.seen_result_ids.update(ids)
                return output
            self.page.wait_for_timeout(min(250, max(1, (deadline - time.monotonic()) * 1000)))
        self.wait_diagnostics['stop_reason'] = ('continuation_pending_timeout' if self.pending_results else 'dom_wait_timeout')
        raise fetcher.FetchError("browser_timeout", retryable=False, http_status=status)


def render_public_page(url, *, timeout=45, max_bytes=fetcher.MAX_RESPONSE_BYTES, throttle=None, session=None):
    """Keep the single-page FetchResult API; Worker can supply its job session."""
    if session is not None:
        return session.fetch_page(url, max_bytes=max_bytes, throttle=throttle)
    with BrowserRenderer(timeout=timeout) as renderer:
        return renderer.fetch_page(url, max_bytes=max_bytes, throttle=throttle)
