# Persado Martech API — what the client implements

Source: the published reference at
[api.persado.com/api/reference.html](https://api.persado.com/api/reference.html).
That page renders in the browser; the same content is machine-readable at
`api.persado.com/api/persado-api.json` (OpenAPI), which is what this was
written from. Quotes below are from it.

## Endpoint

```
POST {base}/v1/performance            default base: https://api.persado.com/api
Authorization: Bearer pmk_<id>_<secret>
```

`PERSADO_API_URL` is the base; a full endpoint URL is also accepted, and only
its base is used.

- **Synchronous**: "the response carries the scores, and no job is created."
- **Up to 10 variants per call**, so nearly every A/B test is one call. Larger
  tests are split across calls, which changes no score: "each variant is
  scored with the model its touchpoints select".

## Request

```json
{
  "channel": "EMAIL_SUBJECT",
  "account": {"name": "Acme Bank", "industry": "FINANCIAL_SERVICES",
              "country": "US", "language": "en"},
  "variants": [{"text": "Your new card is waiting"}]
}
```

- `account.name` is **required**, 1-256 characters: "the brand the copy is
  for". A request without it is refused with `400`. Supplied by `--account` or
  an account column. It changes the score only for a brand Persado already
  works with.
- `account.industry` **changes the score**, so give the industry the copy was
  written for. One of 19 keys, the same list `GET /v1/catalogue`
  returns: `AUTOMOTIVE`, `B2B_SERVICES`, `CHARITIES_GOOD_WILL`,
  `CONSUMER_GOODS_SERVICES`, `DATING`, `EDUCATION`, `ENERGY`,
  `FASHION_APPAREL`, `FINANCIAL_SERVICES`, `GAMING_GAMBLING`, `HEALTHCARE`,
  `INSURANCE`, `INTERNET_CABLE`, `MEDIA_ENTERTAINMENT`, `OTHER`,
  `RETAIL_ECOMMERCE`, `TECHNOLOGY_APPS_SOFTWARE`, `TELECOMMUNICATIONS`,
  `TRAVEL_HOTELS`. The client upper-cases and underscores what the file says
  (`Financial Services` → `FINANCIAL_SERVICES`) and does not guess further.
- `account.country` defaults to `US`; when `language` is omitted, "scoring
  uses the language that corresponds to the country".
- `account` does not decide who is billed: "that is determined by the key".
- `variants`: **1 to 10 per call**, each a map of touchpoint keys to text.
  Keys must belong to the channel (`EMAIL_SUBJECT` takes `text` or
  `subject_line`).
- Unknown fields, nested ones included, are rejected with `400`. The request
  carries copy, channel and account identity, and nothing else.
- The request costs one run unit per variant.

## Response

```json
{"model": "SL", "resolvedLanguage": "en", "localeSource": "account_language",
 "clientModel": false,
 "results": [{"text": "Your new card is waiting", "performance": 22.22}]}
```

- `results`: "one result per variant". Each has `text` (the variant's
  touchpoints flattened to one string) and `performance`, 0-100 "with two
  decimals", or `null`.
- **There is no index**, and input order is not stated. The client reads
  results by position and checks each echoed `text` against what it sent; a
  result carrying another variant's text is raised as out of order. (A text
  the service normalised, e.g. whitespace, is not mistaken for a reorder.)
- **`performance: null`** means "the score is not available; treat it as
  missing, not as zero". The client raises.

### Rounding

The client rounds `performance` **half up to an integer** (64.5 → 65), in
`scorers.round_half_up`. The model-evaluation workbook is filled with
whole-number scores, and ties in the scores decide which tests the workbook
judges, so the harness must see the same whole numbers.

## Errors

| status | code | what the client does |
|---|---|---|
| 400 | `invalid_request` | raises; the test is reported as a scorer error |
| 401 | `unauthorized` | raises |
| 413 | `payload_too_large` (body over 1 MiB) | raises |
| 422 | `sensitive_data_detected` — personal data in the copy | raises for that test |
| 429 | `rate_limited`, with `Retry-After` | waits, shared by all workers (below) |
| 429 | `quota_exhausted`, no `Retry-After` | **stops the run** |
| 500 | `internal` | retried with backoff |
| 503 | `unavailable`, `sensitive_data_check_unavailable`, with `Retry-After` | retried |
| — | no connection (refused, DNS, connect timeout) | retried with backoff: nothing was sent |
| — | timeout or dropped connection after the request was sent | **not retried**: it may have been scored and charged |

A personal-data refusal "found by the pattern check is not charged to the run
quota; a refusal found by the language-model check is."

## Rate limits and quota

The key has a token bucket for runs and another for reads. Every response
carries `X-RateLimit-Limit` (the bucket's burst size) and
`X-RateLimit-Remaining`; on a key with a run quota they report the quota and
the units left instead. The bucket sizes themselves — `runPerMinute`,
`runBurst`, `readPerMinute`, `readBurst` — are returned when the key is
verified.

- **`rate_limited`** means the bucket is empty. The pause is shared by every
  worker in the process (`scorers.RATE_LIMIT`), so a limit the server states
  once is honoured by all of them instead of being rediscovered by each in
  turn. 8 attempts, backing off to 60s, or whatever `Retry-After` asks for, an
  explicit `0` included.
- **`quota_exhausted`** means the key's lifetime run budget is spent. There is
  no `Retry-After` because waiting does not help, so the client raises at once
  and the run stops rather than being refused on every remaining test. Scores
  already received are in the cache.

Runs make one call at a time by default (`--concurrency`). The key's rate
limit sets how fast a run goes, not the number of calls in flight: a run
that keeps meeting `rate_limited` at one call at a time will not go faster at
four, it only collects more refusals. A `rate_limited` answer slows a run down
rather than failing it, since every worker waits it out together. Raise
`--concurrency` only for a key whose limit allows it, and lower it again if a
run ends with tests failed on `429`.
