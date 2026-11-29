# Property lookup API

The web app exposes an authenticated JSON API for published property lookups. It uses the existing `bot.api_client.fetch_property_by_code` integration, so the web app remains the intermediary between the client and Melketabriz.

## Configure the API key

Set `PROPERTY_LOOKUP_API_KEY` in the web service's environment before publishing. Use a long, random secret, keep it out of source control, and give the same value to the client. If it is unset, these endpoints return `503 api_not_configured` and will not serve property data.

Requests must send:

```http
Authorization: Bearer YOUR_PROPERTY_LOOKUP_API_KEY
Accept: application/json
```

The API is also listed in the web app's Swagger UI at `/docs`; use **Authorize** there and enter the API key as a Bearer token.

## One property

```http
GET /api/v1/properties/123456
```

Example with curl:

```sh
curl -H "Authorization: Bearer YOUR_PROPERTY_LOOKUP_API_KEY" \
  -H "Accept: application/json" \
  https://YOUR_HOST/api/v1/properties/123456
```

Successful response (`200`):

```json
{
  "ok": true,
  "data": {
    "code": "123456",
    "title": "آپارتمان ۱۲۰ متری",
    "city": "تبریز",
    "area": "ولیعصر",
    "space": 120,
    "is_rental": false,
    "images": [{"image": "https://www.melketabriz.com/uploads/properties/example.jpg"}],
    "publication_status": "published",
    "is_published": true,
    "link": "/p/123456",
    "full_link": "https://www.melketabriz.com/p/123456",
    "ptype": "آپارتمان",
    "trade_type": "فروش",
    "price": 8500000000,
    "deposit": null,
    "rent": null,
    "rooms": "۲",
    "amenities": "پارکینگ، آسانسور"
  }
}
```

`data` contains only the explicit public property fields normalized by the bot. Raw upstream `source_data`, realtor/owner details, and internal source configuration are never included. Only HTTPS gallery images are returned. Optional property fields are omitted when not present.

## Multiple properties

```http
POST /api/v1/properties/batch
Content-Type: application/json
```

Request body:

```json
{
  "codes": ["123456", "234567", "345678"]
}
```

Example with curl:

```sh
curl -X POST https://YOUR_HOST/api/v1/properties/batch \
  -H "Authorization: Bearer YOUR_PROPERTY_LOOKUP_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"codes":["123456","234567","345678"]}'
```

Successful response (`200`):

```json
{
  "ok": true,
  "count": 3,
  "found": 2,
  "not_found": 1,
  "unavailable": 0,
  "results": [
    {"code": "123456", "status": "found", "data": {"code": "123456", "title": "آپارتمان ۱۲۰ متری"}},
    {"code": "234567", "status": "not_found", "data": null},
    {"code": "345678", "status": "found", "data": {"code": "345678", "title": "خانه ویلایی"}}
  ]
}
```

Codes are looked up one at a time in request order. Duplicate codes are de-duplicated while preserving their first position. A batch can contain up to 5 codes; each code must contain 3–32 digits. Persian and Arabic-Indic digits are accepted and returned as Latin digits. The upstream client uses bounded HTTP connect/read timeouts and retries; an upstream timeout is returned as `source_unavailable` instead of leaking an exception.

## Error responses

| HTTP | Error | Meaning |
|---|---|---|
| `401` | `unauthorized` | Missing or invalid Bearer key |
| `404` | `not_found` | No published listing for the requested code |
| `422` | `invalid_code` | Code is not 3–32 digits, or the batch exceeds the size limit |
| `502` | `source_unavailable` | Melketabriz could not be reached; batch results identify affected codes |
| `503` | `api_not_configured` | `PROPERTY_LOOKUP_API_KEY` has not been set on the web service |

For production, configure the API key in the hosting provider's secret/environment settings, deploy the web service, and test `/docs` or these routes using the assigned key. Responses use `Cache-Control: no-store`.
