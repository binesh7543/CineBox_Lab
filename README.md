# CineBox Renderer API

HTTP API that renders a scene plan (JSON) into an `.mp4` video and delivers
it to a Telegram chat. Stateless, synchronous, single-render-at-a-time.

- **Base URL (production):** `https://<your-service>.onrender.com`
- **Base URL (local dev):** `http://localhost:8080`
- **Content-Type:** `application/json`
- **Auth:** optional `X-Auth-Token` header (see [Authentication](#authentication))

---

## Table of Contents

1. [Quick Start](#quick-start)
2. [Endpoints](#endpoints)
   - [GET /health](#get-health)
   - [GET /](#get-)
   - [POST /render](#post-render)
3. [Authentication](#authentication)
4. [Request Examples](#request-examples)
5. [Response Codes](#response-codes)
6. [Error Handling](#error-handling)
7. [Concurrency & Limits](#concurrency--limits)
8. [Environment Variables](#environment-variables)
9. [Client Integration Snippets](#client-integration-snippets)
10. [Troubleshooting](#troubleshooting)

---

## Quick Start

```bash
# 1) Check server is alive
curl https://<your-service>.onrender.com/health

# 2) Trigger a render using the plan.json baked into the image
curl -X POST https://<your-service>.onrender.com/render

# 3) Trigger a render with an inline plan (custom scene)
curl -X POST https://<your-service>.onrender.com/render \
  -H "Content-Type: application/json" \
  --data @my-plan.json
```

On success the video is automatically posted to your configured Telegram chat.
The HTTP response just tells you whether the whole pipeline (render → upload)
succeeded.

---

## Endpoints

### `GET /health`

Liveness probe. Always fast (< 10 ms), never blocked by a running render.
Use this for uptime monitors, load balancers, and Render's health-check.

**Request**
```http
GET /health HTTP/1.1
```

**Response `200 OK`**
```json
{
  "status": "ok",
  "service": "cinebox-renderer",
  "render_running": false,
  "last_result": "success",
  "last_finished_at": "2026-12-08T18:42:11+00:00"
}
```

| Field              | Type    | Meaning                                            |
|--------------------|---------|----------------------------------------------------|
| `status`           | string  | Always `"ok"` when the process is healthy          |
| `service`          | string  | `"cinebox-renderer"`                               |
| `render_running`   | bool    | `true` while a render is in progress               |
| `last_result`      | string? | `"success"`, `"failed"`, `"validation_error: …"`, `"error: …"`, or `null` (never run) |
| `last_finished_at` | string? | ISO-8601 UTC timestamp of the last completed render, or `null` |

**Shell example**
```bash
curl -s https://<your-service>.onrender.com/health | jq
```

---

### `GET /`

Alias of `/health`. Useful for browser-based quick checks.

---

### `POST /render`

Runs the full pipeline **synchronously** — renders every frame, encodes the
video with ffmpeg, uploads to Telegram, deletes the temp file, then responds.

Typical duration: **15–40 s** (150 frames @ 720×1280, network-dependent upload).

**Request**
```http
POST /render HTTP/1.1
Content-Type: application/json
X-Auth-Token: <RENDER_SECRET>      (only if the server sets one)

{ ... plan.json object ... }        (optional — omit to use baked plan.json)
```

**Body rules**

| Body                     | Behaviour                                                       |
|--------------------------|-----------------------------------------------------------------|
| Empty / no `Content-Type`| Uses the `plan.json` baked into the container                   |
| Valid plan JSON object   | Renders that plan instead of the baked one                      |
| Non-object JSON / array  | `400` — plan must be a JSON object                              |
| Malformed JSON           | `400` — invalid JSON                                            |

A **plan object** must contain at least:
```json
{
  "meta":   { "canvas": { "width": 720, "height": 1280 }, "fps": 15, "lines": 10 },
  "world":  { "palette": { "background": "#0B1020" }, "elements": [ ... ] },
  "plan":   [ { "line": 0, "text": "...", "start_frame": 0, "end_frame": 16, ... } ],
  "frames": [ { "frame": 0, "active": [ ... ], "layers": [ ... ] }, ... ]
}
```

**Response `200 OK` — pipeline succeeded, video delivered to Telegram**
```json
{
  "ok": true,
  "result": "success",
  "finished_at": "2026-12-08T18:42:11+00:00"
}
```

**Response `400 Bad Request` — plan validation failed**
```json
{
  "ok": false,
  "error": "plan missing required keys: ['frames']"
}
```

**Response `401 Unauthorized` — wrong/missing `X-Auth-Token`**
```json
{ "ok": false, "error": "unauthorized" }
```

**Response `429 Too Many Requests` — a render is already running**
```json
{ "ok": false, "error": "render already in progress" }
```

**Response `500 Internal Server Error` — render or Telegram failed**
```json
{ "ok": false, "error": "pipeline failed — see server logs" }
```
> Detailed cause (ffmpeg error, Telegram rejection, etc.) is written to the
> server logs, not returned in the body, to avoid leaking internals.

---

## Authentication

Auth is **optional** and controlled entirely by the server-side env var
`RENDER_SECRET`.

| Server has `RENDER_SECRET` | Client must send `X-Auth-Token` |
|----------------------------|---------------------------------|
| Not set (`""` / missing)   | No — endpoint is open           |
| Set to any string          | Yes — must match exactly        |

**Example with auth**
```bash
curl -X POST https://<your-service>.onrender.com/render \
  -H "Content-Type: application/json" \
  -H "X-Auth-Token: my-super-secret" \
  --data @plan.json
```

> 🔐 **Recommendation:** always set `RENDER_SECRET` on a public deployment,
> otherwise anyone with the URL can burn your Telegram quota / bandwidth.

---

## Request Examples

### 1. Trigger render with baked plan

```bash
curl -i -X POST https://<your-service>.onrender.com/render
```

### 2. Trigger render with custom plan file

```bash
curl -i -X POST https://<your-service>.onrender.com/render \
  -H "Content-Type: application/json" \
  -H "X-Auth-Token: $RENDER_SECRET" \
  --data-binary @plan.json
```

### 3. Node.js / fetch

```js
const res = await fetch("https://<your-service>.onrender.com/render", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "X-Auth-Token": process.env.RENDER_SECRET,
  },
  body: JSON.stringify(planObject),
});

if (res.status === 200) {
  const data = await res.json();
  console.log("Video delivered at", data.finished_at);
} else if (res.status === 429) {
  console.warn("Another render is already running");
} else {
  const err = await res.json();
  console.error("Render failed:", err.error);
}
```

### 4. Python / requests

```python
import os, requests, json

url = "https://<your-service>.onrender.com/render"
headers = {
    "Content-Type": "application/json",
    "X-Auth-Token": os.environ["RENDER_SECRET"],
}
with open("plan.json", "rb") as f:
    r = requests.post(url, headers=headers, data=f, timeout=120)

if r.status_code == 200:
    print("OK:", r.json())
elif r.status_code == 429:
    print("Busy — retry later")
else:
    print("Failed:", r.status_code, r.text)
```

### 5. `curl` polling pattern (render + wait)

If you want a "fire and forget" trigger from a shell script:

```bash
# Trigger
curl -s -X POST https://<your-service>.onrender.com/render &

# Poll every 2s until render_running=false
while true; do
  running=$(curl -s https://<your-service>.onrender.com/health | jq -r .render_running)
  [ "$running" = "false" ] && break
  sleep 2
done

# Check final result
curl -s https://<your-service>.onrender.com/health | jq -r .last_result
```

---

## Response Codes

| Code  | When                                            | Body                                              |
|-------|-------------------------------------------------|---------------------------------------------------|
| `200` | Render + Telegram upload both succeeded         | `{"ok":true,"result":"success","finished_at":…}` |
| `400` | Plan is invalid (missing keys, wrong shape)     | `{"ok":false,"error":"<reason>"}`                |
| `401` | `X-Auth-Token` wrong or missing                 | `{"ok":false,"error":"unauthorized"}`            |
| `413` | Request body > 32 MB                            | Flask default HTML                                |
| `429` | Another render is running                       | `{"ok":false,"error":"render already in progress"}` |
| `500` | Render / ffmpeg / Telegram failure              | `{"ok":false,"error":"pipeline failed — see server logs"}` |

---

## Error Handling

Clients should treat the endpoint as **at-least-once safe**:

- If you get **`429`**, wait a few seconds and retry.
- If you get **`500`**, the server has already logged the cause — do **not**
  retry blindly; inspect `last_result` on `/health` first:
  ```bash
  curl -s https://<your-service>.onrender.com/health | jq -r .last_result
  ```
- If you get **`400`**, fix the plan. Common causes:
  - missing `meta`, `world`, `frames`
  - `meta.canvas.width` / `.height` missing
  - `frames` is not a non-empty array
- If you get **`401`**, verify `RENDER_SECRET` matches on both sides.

**Timeouts:** the server's own render+upload takes 15–40 s. Set your client
timeout to **≥ 120 s** so you don't cancel mid-render (the server will finish
anyway, but you'll lose the result).

---

## Concurrency & Limits

| Limit                         | Value         | Notes                                          |
|-------------------------------|---------------|------------------------------------------------|
| Concurrent renders            | **1**         | Second request gets `429`                      |
| Max request body              | **32 MB**     | Flask `MAX_CONTENT_LENGTH`                     |
| Render timeout (gunicorn)     | **300 s**     | Hard cap on a single request                   |
| Telegram upload size (Bot API)| **50 MB**     | Our 10 s videos are 2–4 MB — safely under      |

**Why single render at a time?**
The service is deployed with `gunicorn -w 1 --threads 4`. The render lock is
in-process; a second worker would allow duplicate Telegram deliveries.

**What if I need to trigger many renders?**
Chain them from your client:
```js
for (const plan of plans) {
  while (true) {
    const r = await fetch(url + "/render", { method: "POST", body: JSON.stringify(plan), ... });
    if (r.status === 429) { await sleep(3000); continue; }
    break;
  }
}
```

---

## Environment Variables

Set these on the Render dashboard (or `docker run -e ...`):

| Variable             | Required | Example                | Purpose                                  |
|----------------------|----------|------------------------|------------------------------------------|
| `TELEGRAM_BOT_TOKEN` | ✅        | `123456:ABC-DEF…`      | Bot token from `@BotFather`              |
| `TELEGRAM_CHAT_ID`   | ✅        | `-1003689077147`       | Target chat / channel / group ID         |
| `RENDER_SECRET`      | ⚠️ opt   | `my-super-secret`      | If set, `POST /render` needs `X-Auth-Token` |
| `PORT`               | auto     | `10000`                | Render sets it; don't override           |

**Getting `TELEGRAM_CHAT_ID`** for a channel/group:
1. Add your bot as admin in the channel/group.
2. Send any message in that chat.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates`.
4. Look for `"chat": {"id": -100...}` — that's your ID.

---

## Client Integration Snippets

### Minimal client (fetch health, then trigger, then poll)

```js
const BASE = "https://<your-service>.onrender.com";

async function health() {
  const r = await fetch(`${BASE}/health`);
  return r.json();
}

async function render(plan /* optional */) {
  const r = await fetch(`${BASE}/render`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Auth-Token": process.env.RENDER_SECRET ?? "",
    },
    body: plan ? JSON.stringify(plan) : undefined,
  });
  return { status: r.status, body: await r.json().catch(() => null) };
}

async function waitUntilIdle(pollMs = 2000, timeoutMs = 120_000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const h = await health();
    if (!h.render_running) return h;
    await new Promise(r => setTimeout(r, pollMs));
  }
  throw new Error("render poll timed out");
}
```

### Webhook-style usage

The API is **synchronous**; the simplest integration is:

```
┌────────────┐  POST /render   ┌────────────────────┐   sendVideo   ┌──────────┐
│ your app   │ ──────────────► │ cinebox-renderer   │ ────────────► │ Telegram │
└────────────┘                 └────────────────────┘               └──────────┘
       ▲                               │
       └──── 200/4xx/5xx ──────────────┘
```

If you need asynchronous behaviour, wrap the call in your own job queue
(Celery, BullMQ, Cloud Tasks) and poll `/health` for state.

---

## Troubleshooting

| Symptom                            | Likely cause                              | Fix                                                    |
|------------------------------------|-------------------------------------------|--------------------------------------------------------|
| `last_result` stuck at `"failed"`  | Telegram rejected or ffmpeg failed        | Check server logs on Render dashboard                  |
| `401 unauthorized`                 | Client missing/wrong `X-Auth-Token`       | Match `RENDER_SECRET` exactly                          |
| `429 render already in progress`   | Previous request still running            | Poll `/health` until `render_running=false`            |
| `400 plan missing required keys`   | JSON shape wrong                          | See [Body rules](#post-render)                         |
| `500` + no Telegram message        | Render succeeded but upload failed        | Server logs → Telegram error code (413 → file too big) |
| Health returns but `/render` 502s  | Gunicorn worker timeout (>300 s)          | Split plan into smaller frame counts                   |
| Build fails on `pycairo`           | Missing Cairo dev headers                 | Dockerfile already installs `libcairo2-dev` — verify branch |

---

## Changelog

| Version | Change                                                      |
|---------|-------------------------------------------------------------|
| 1.0     | Initial HTTP API: `/health`, `/render`; Telegram delivery   |

---

## License

Internal project — CineBox Lab. Contact the maintainer for usage terms.
