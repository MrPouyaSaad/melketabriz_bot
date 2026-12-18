# Divar browser discovery ? one Windows-local navigation

## Scope and result

- Browser: 158.0.8127.38 (installed Chrome; headed Playwright).
- Navigation: 1; scrolls: 0; endpoint replays: 0; proxy: none.
- Elapsed: 34.571 s; 92 resource requests; 76 response headers observed.
- The normal page emitted its own asset, telemetry, menu and map requests. These are not additional search-page navigations.
- No genuine challenge or 401/403/429 source restriction was observed. Browser closed after capture.
- No SSH, production, database, migration or application code changes.

## Initial document and rendered DOM

- Observed URL: https://divar.ir/s/tabriz/buy-apartment
- Method: GET; request payload: none; status: 200; Content-Type: text/html; charset=utf-8.
- Initial response size: 710829 bytes; parsed cards: 0; CAPTCHA configuration present, challenge marker: none.
- Initial main DOM: `<main><div class="component-place-holder ..."><div role="progressbar">...</div></div></main>`.
- Final selector `a.kt-post-card__action`: 9 matches; only five inspected.

## Observed JSON requests

| URL | Method | Status | Content-Type | Response meaning |
|---|---|---|---|---|
| https://api.divar.ir/v1/client-exporter/send-report | POST | 200 | application/json | `{}`; telemetry, no listing IDs/titles |
| https://api.divar.ir/v8/search-bookmark/web/get-search-bar-empty-state | POST | 200 | application/json | `{"widget_list": []}`; no listings |
| https://api.divar.ir/v8/my-divar/web/menu | POST | 200 | application/json | `widget_list[6]` menu entries; no listing IDs/titles |
| https://map.divar.ir/back/style/prod/style-light-view-port-v1.0.0-abef6830-balad.json | GET | 200 | application/json | Map style: version, sources, layers; no listings |
| https://map.divar.ir/back/style/prod/sprite/v1.0.0-abef6830/sprite.json | GET | 200 | application/json | Sprite coordinates; no listings |

Actual payloads, methods and statuses for every observed request are in [network.json](network.json). Full captured JSON bodies are in response-*.json; response schemas are in [report.json](report.json). No listing endpoint or pagination cursor is asserted.

Search-bar payload:

```json
{
  "recent_searches": [],
  "support_search_data": true,
  "city_ids": [
    "5"
  ],
  "user_selected_location": {
    "places": [
      {
        "place_id": "5"
      }
    ]
  }
}
```

Menu payload: `{"menu_id":"MY_DIVAR_MENU_ID_HEADER"}`. Map requests have no payload. Telemetry POST payloads contain `reports` and `device`, preserved in the network log.

## Five observed cards

| Literal URL ID | Title | Link |
|---|---|---|
| `waAwo6Y_` | ۹۸ متر دوخواب در کوی پرورش /حافظ/مارالان | [Observed link](https://divar.ir/v/%DB%B9%DB%B8-%D9%85%D8%AA%D8%B1-%D8%AF%D9%88%D8%AE%D9%88%D8%A7%D8%A8-%D8%AF%D8%B1-%DA%A9%D9%88%DB%8C-%D9%BE%D8%B1%D9%88%D8%B1%D8%B4-%D8%AD%D8%A7%D9%81%D8%B8-%D9%85%D8%A7%D8%B1%D8%A7%D9%84%D8%A7%D9%86/waAwo6Y_) |
| `gaMY2fON` | آپارتمان 120متری بهار خرم دل کوی قاجار | [Observed link](https://divar.ir/v/%D8%A2%D9%BE%D8%A7%D8%B1%D8%AA%D9%85%D8%A7%D9%86-120%D9%85%D8%AA%D8%B1%DB%8C-%D8%A8%D9%87%D8%A7%D8%B1-%D8%AE%D8%B1%D9%85-%D8%AF%D9%84-%DA%A9%D9%88%DB%8C-%D9%82%D8%A7%D8%AC%D8%A7%D8%B1/gaMY2fON) |
| `waIwThoG` | آپارتمان در اندیشه مجتمع کوثر ، با قیمت مناسب | [Observed link](https://divar.ir/v/%D8%A2%D9%BE%D8%A7%D8%B1%D8%AA%D9%85%D8%A7%D9%86-%D8%AF%D8%B1-%D8%A7%D9%86%D8%AF%DB%8C%D8%B4%D9%87-%D9%85%D8%AC%D8%AA%D9%85%D8%B9-%DA%A9%D9%88%D8%AB%D8%B1-%D8%A8%D8%A7-%D9%82%DB%8C%D9%85%D8%AA-%D9%85%D9%86%D8%A7%D8%B3%D8%A8/waIwThoG) |
| `ga931zsS` | واحد فروشی در بهشتی | [Observed link](https://divar.ir/v/%D9%88%D8%A7%D8%AD%D8%AF-%D9%81%D8%B1%D9%88%D8%B4%DB%8C-%D8%AF%D8%B1-%D8%A8%D9%87%D8%B4%D8%AA%DB%8C/ga931zsS) |
| `ganT2CS9` | فروش اپارتمان۱۱۵متری/نصف راه/کوچه باغ/آزادی | [Observed link](https://divar.ir/v/%D9%81%D8%B1%D9%88%D8%B4-%D8%A7%D9%BE%D8%A7%D8%B1%D8%AA%D9%85%D8%A7%D9%86%DB%B1%DB%B1%DB%B5%D9%85%D8%AA%D8%B1%DB%8C-%D9%86%D8%B5%D9%81-%D8%B1%D8%A7%D9%87-%DA%A9%D9%88%DA%86%D9%87-%D8%A8%D8%A7%D8%BA-%D8%A2%D8%B2%D8%A7%D8%AF%DB%8C/ganT2CS9) |

The current parser rejected `waAwo6Y_` because its ID predicate uses `isalnum()`; the real ID above is read directly from the observed href. This discovery did not modify the parser.

## Conclusion and evidence limit

JavaScript rendering produced listing cards. The unchanged Fetcher + DOM parser cannot extract them from this initial HTML alone. A BrowserRenderer is a demonstrated path for obtaining this DOM.

**No separate listing-bearing XHR/fetch response was observed.** The JSON requests above are not listing endpoints. Embedded bootstrap state is plausible, but its exact path and structure are unverified: sanitization removed inline scripts before retaining the response. A second navigation was not performed.

Screenshot: [final-page.png](../../assets/images/reference/divar-browser-discovery-20261129-192531/final-page.png). DOM captures: [initial](initial-sanitized.html), [rendered](final-sanitized.html).
