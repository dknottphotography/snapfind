# SnapFind Events API (inside Moments backend)

Guest events on the Moments site: **QR → selfie → only-my-photos**
(Amazon Rekognition, threshold 90). Couple-gallery endpoints are
unchanged; this document covers only the new Events endpoints.

- Base URL: same API as Moments (`NEXT_PUBLIC_API_URL`), e.g.
  `https://<api-id>.execute-api.ap-southeast-2.amazonaws.com`
- All bodies JSON unless stated. Errors: `{"error": "message"}`
  with a 4xx/5xx status.
- Admin auth: **separate Events admin login** (Moments and Events
  accounts do not interfere, even on the same domain/backend).
  `POST /api/auth/login` with `"product": "events"` returns a JWT
  carrying `product: "events"` / `scope: "events:admin"`; send it as
  `Authorization: Bearer <token>`. A Moments admin token on Events
  endpoints (and vice versa) gets `403`; non-admins `403`; no/invalid
  token `401`. See "Auth separation" below.
- Guest endpoints need **no signup/account**. Optional per-event PIN
  (default **off**).
- Clean photo originals are **never** returned. Every photo URL is a
  presigned (1 h) watermarked preview/full copy.
- Guest selfies are held in memory for one Rekognition call only —
  never stored, never logged.

## Concepts / defaults

| Thing | Default | Notes |
|---|---|---|
| Event slug | from name, deduped (`reshma-wedding`, `-2`, …) | guest URL `{FRONTEND}/event?slug=<slug>` |
| PIN | **on for new events** (auto-generated if not chosen; explicit opt-out; existing events unchanged) | 4 digits |
| Search cap | 2000 searches/event | hard cap; each search = 1 paid Rekognition call |
| Retention | 60 days | then S3 + DynamoDB + face collection auto-deleted (daily job) |
| Face threshold | 90 | server-side env, not per-event |
| Upload formats | JPEG/PNG photos only | Rekognition cannot index WebP/video |
| S3 layout | `snapfind/events/<slug>/originals\|previews\|full/…` | same private bucket as galleries |
| Rekognition | collection `snapfind-<slug>` | created lazily at first indexing |

Media lifecycle: `processing` (presigned) → `uploaded` (original in
S3) → `ready` (watermarked preview/full built). Face indexing is
tracked separately: `index_status` = `pending | indexed | no_faces |
failed`, plus `face_count`. A photo can be `ready` but not yet
searchable while `index_status` is `pending`.

---

## Auth separation (Moments vs Events)

Accounts belong to exactly one product (`user.product`:
`"moments"` | `"events"`). The same email may hold one account per
product, with separate passwords; neither login works for the other
product. Legacy accounts/tokens with no product are Moments.

```json
// POST /api/auth/login  (signup: POST /api/auth/signup, same field)
{ "email": "admin@example.com", "password": "…", "product": "events" }
// 200 →
{ "token": "<jwt>", "product": "events", "scope": "events:admin",
  "user": { "id": "…", "email": "…", "role": "admin",
            "product": "events", "is_active": true, … } }
```

- `product` omitted/empty defaults to `"moments"` (legacy clients);
  any other value → `400`.
- Token claims: `sub`, `role`, `product`, `scope`
  (`"<product>:<role>"`), 7-day expiry. A token whose product does
  not match its account is invalid (`401`).
- Gallery + `/api/admin/users` endpoints require scope
  `moments:admin`; Events admin endpoints require `events:admin`.
  Valid login, wrong product → `403` with
  `{ "error": …, "product": …, "required_product": … }`.
- `GET /api/auth/me` returns the account plus its `product`, `scope`
  and per-product `is_owner`.
- The owner admin is seeded per product from the same
  `ADMIN_EMAIL`/`ADMIN_PASSWORD` env: separate Moments and Events
  records, created only if missing (existing records/passwords are
  never overwritten). Change each product's password independently
  afterwards.
- Guest PIN/selfie flow is unchanged and needs no account.

## Admin endpoints

Primary paths mirror couple galleries (`/api/admin/events…`).
Aliases without `/admin` exist for create/list/update/delete/
presign/complete/stats (`POST|GET /api/events`,
`PATCH|DELETE /api/events/<event_id>`, …) — same handlers, same
`events:admin` scope requirement. Prefer the `/api/admin/…` forms
in new code.

### Create event
`POST /api/admin/events` · admin

```json
// request — only "name" is required
{
  "name": "Reshma Wedding",
  "event_date": "2026-12-25",     // optional, free-form date string
  "pin": "4321",                  // optional; sending it turns PIN on
  "pin_enabled": true,            // default true on create; false = opt out
  "search_cap": 2000,             // optional, 1..100000
  "retention_days": 60            // optional, 1..365
}
// 201 response
{ "event": { …event object, see below… } }
```

`400` on missing name, non-4-digit PIN, or out-of-range
cap/retention. `pin_enabled:true` without a PIN auto-generates one
(owner sees it as `pin_display`).

### List / get events
`GET /api/admin/events` · admin → `{ "events": [event, …] }` (newest first)
`GET /api/admin/events/<event_id>` · admin → `{ "event": event }`
`403` if the event belongs to another admin.

### Update event
`PATCH /api/admin/events/<event_id>` · admin — any subset of
`name`, `event_date`, `search_cap`, `retention_days`, `pin`,
`pin_enabled`. `{"pin_enabled": false}` clears the PIN and reopens
guest access. Changing `retention_days` recomputes `expires_at` from
`created_at`. Slug never changes. → `{ "event": event }`

### Delete event
`DELETE /api/admin/events/<event_id>` · admin

Deletes **everything**: S3 originals/previews/full (incl. versions
and orphans under the event prefix), DynamoDB media + event rows,
and the Rekognition collection `snapfind-<slug>`.

```json
{ "ok": true, "slug": "reshma-wedding", "media_deleted": 312,
  "orphan_objects_swept": 0, "collection_deleted": true }
```

### Stats
`GET /api/admin/events/<event_id>/stats` · admin

```json
{ "event_id": "…", "slug": "reshma-wedding",
  "expires_at": "2027-02-18T…",
  "stats": { "photos": 312, "photos_ready": 310,
             "photos_indexed": 308, "photos_failed": 1,
             "faces": 1140, "searches": 87,
             "search_cap": 2000, "searches_remaining": 1913 } }
```

### QR / join link
`GET /api/admin/events/<event_id>/qr` · admin →
```json
{ "slug": "reshma-wedding",
  "join_url": "https://dknott.dknottphotography.in/event?slug=reshma-wedding",
  "qr_url": "https://<api>/api/admin/events/<event_id>/qr.png" }
```
`GET /api/admin/events/<event_id>/qr.png` · admin → PNG image of the
join URL (send the admin `Authorization` header; fetch as blob).
The event object also carries `join_url` + `qr_url`, so the frontend
may render its own QR from `join_url` instead.

### Upload photos (direct-to-S3, same 2-step flow as galleries)

**Step 1** `POST /api/admin/events/<event_id>/media/presign` · admin
```json
// request (max 200 files per call)
{ "files": [ { "filename": "IMG_1.jpg",
               "content_type": "image/jpeg", "size": 4200000 } ] }
// 201 response (400 if every file was rejected)
{ "uploads": [ { "media_id": "…", "filename": "IMG_1.jpg",
                 "upload_url": "https://…presigned PUT…",
                 "key": "snapfind/events/reshma-wedding/originals/…-IMG_1.jpg",
                 "headers": { "Content-Type": "image/jpeg" },
                 "expires_in": 3600 } ],
  "errors": [ "clip.mp4: event photos must be JPEG or PNG …" ] }
```
Browser `PUT`s each file straight to `upload_url` with exactly the
given `Content-Type` header.

**Step 2** `POST /api/admin/events/<event_id>/media/complete` · admin
```json
{ "media_ids": ["…", "…"] }
// 201 response
{ "media": [media, …], "stats": {…}, "errors": [] }
```
Confirms the originals landed. Watermarked derivatives + face
indexing then run in the S3-triggered Lambda (seconds); poll
`GET …/media` or `…/stats` until `status:"ready"` /
`index_status:"indexed"`. (Local dev only: `EVENTS_PROCESS_SYNC=1`
runs processing inline in this call.)

### List event media (admin)
`GET /api/admin/events/<event_id>/media` · admin →
`{ "media": [media, …], "join_url": "…", "stats": {…} }` (newest first)

### Reindex one photo
`POST /api/admin/events/<event_id>/media/<media_id>/reindex` · admin
→ `{ "media": media }`. Rebuilds derivatives and re-indexes faces
(old faces deleted first). Use for `index_status:"failed"`.

### Bulk reindex failed photos
`POST /api/admin/events/<event_id>/media/reindex-failed` · admin
body `{ "limit": 25, "exclude_ids": [...] }` (limit ≤ 50) →
`{ "ok": true, "queued": true, "processed": n, "remaining": n,
"failed_total": n }` (202 when queued to the derivative Lambda;
200 with inline results in local/no-Lambda mode). One batch per
call — loop with `exclude_ids` until `remaining` is 0. Only
`index_status:"failed"` rows are claimed (failed → pending) and
reindexed; the photo itself stays `status:"ready"` throughout.

### Delete one photo
`DELETE /api/admin/event-media/<media_id>` · admin → `{ "ok": true }`
Removes its faces, S3 objects and row.

### Event object
```json
{ "id": "9f2…", "name": "Reshma Wedding", "slug": "reshma-wedding",
  "event_date": "2026-12-25",
  "join_url": "https://dknott.dknottphotography.in/event?slug=reshma-wedding",
  "qr_url": "https://<api>/api/admin/events/9f2…/qr.png",
  "pin_enabled": false, "has_pin": false, "pin_required": false,
  "search_cap": 2000, "search_count": 87,
  "retention_days": 60, "expires_at": "2027-02-18T10:00:00",
  "status": "active", "created_at": "2026-12-20T10:00:00",
  "stats": { …as in Stats above… } }
```

### Media object
```json
{ "id": "…", "media_id": "…", "event_id": "…",
  "filename": "IMG_1.jpg", "media_type": "photo",
  "status": "ready", "index_status": "indexed", "face_count": 4,
  "preview_url": "https://…-preview.jpg?…",   // = display_url
  "display_url": "https://…-preview.jpg?…",
  "full_url": "https://…-full.jpg?…",          // = url
  "url": "https://…-full.jpg?…",
  "download_url": "https://…-full.jpg?…attachment…",
  "created_at": "…" }
```
URLs are empty strings until `status:"ready"`. Search matches add
`"similarity": 97.5`.

---

## Guest endpoints (no signup)

### Event public info
`GET /api/events/<slug>` → 
```json
{ "event": { "name": "Reshma Wedding", "slug": "reshma-wedding",
             "event_date": "2026-12-25", "pin_required": false,
             "photo_count": 310, "expires_at": "2027-02-18T…" } }
```
No photo URLs here. `404` unknown slug, `410` expired event.
Events are **not** publicly listable — guests arrive via QR/link.

### Unlock (only when PIN enabled)
`POST /api/events/<slug>/unlock`  `{ "pin": "4321" }` →
```json
{ "pin_required": true, "token": "<jwt>", "expires_in_hours": 6,
  "event": { "name": "…", "slug": "…" } }
```
Wrong PIN → `401`. PIN off → `{ "pin_required": false, "token": null, … }`.
Send the token as `Authorization: Bearer <token>` on search, or skip
unlock and send the PIN with the search itself (below).

### Selfie search — only my photos
`POST /api/events/<slug>/search`

Multipart form (preferred): field **`selfie`** = JPEG/PNG file
(max 5 MB; resize/compress client-side — a ~800px JPEG is plenty).
Optional form field `pin`. PIN may alternatively come via
`X-Event-Pin` header or the unlock Bearer token.

JSON alternative: `{ "selfie_base64": "<base64 or data: URL>",
"pin": "4321" }`.

```json
// 200 response — only matched, watermarked photos, best match first
{ "matches": [ { …media object…, "similarity": 97.5 } ],
  "count": 12, "searches_remaining": 1912 }
```

Status codes:
- `400` selfie missing/not JPEG-PNG/over 5 MB, or no clear face found
  ("try again facing the camera in good light")
- `401` PIN required but missing/wrong (`{"pin_required": true, …}`)
- `404` unknown slug · `410` expired event
- `429` event search cap reached — show "ask your photographer"
- `502` face-search service error

Notes for the guest UI:
- Zero matches is a normal `200` with `"count": 0` (also before any
  photos are indexed).
- Each search that reaches Rekognition consumes 1 from the cap,
  including no-face `400`s after validation. Invalid files and
  PIN failures do not consume.
- Presigned photo URLs last 1 h; re-searching mints fresh ones
  (and consumes cap), so cache matches in the page session.

---

## Environment variables (Lambda, set in template.yaml)

| Var | Default | Meaning |
|---|---|---|
| `EVENTS_TABLE` | `snapfind-events` | DynamoDB events table |
| `EVENT_MEDIA_TABLE` | `snapfind-media` | DynamoDB event-media table |
| `EVENTS_FACE_THRESHOLD` | `90` | SearchFacesByImage threshold |
| `EVENTS_SEARCH_CAP_DEFAULT` | `2000` | default per-event search cap |
| `EVENTS_RETENTION_DAYS_DEFAULT` | `60` | default retention days |
| `EVENT_TOKEN_TTL_HOURS` | = `GALLERY_TOKEN_TTL_HOURS` (6, max 12) | guest PIN token lifetime |
| `EVENTS_PROCESS_SYNC` | unset | local dev only: process uploads inline on complete |
| `S3_BUCKET`, `AWS_REGION`, `FRONTEND_URL`, `JWT_SECRET` | existing | shared with Moments |

SAM parameters mirror the three `EVENTS_*` defaults
(`EventsFaceThreshold`, `EventsSearchCapDefault`,
`EventsRetentionDaysDefault`).

## Backend internals (for maintainers)

- Code: `events_service.py` (S3 keys, derivatives via
  `gallery_s3.make_photo_derivatives`, Rekognition index/search,
  delete/expiry), routes in `app.py`, records in `store.py`
  (`Event`, `EventMedia`), S3/schedule dispatch in
  `lambda_handler.derivative_handler`.
- Indexing: `IndexFaces` with `QualityFilter=AUTO`,
  `ExternalImageId=<media_id>`, S3Object input (15 MB limit);
  collection `snapfind-<slug>` created if absent. Idempotent —
  duplicate S3 events don't duplicate faces.
- Search: `SearchFacesByImage`, threshold from env, selfie as Bytes
  in memory only. Cap consumed atomically in DynamoDB *before* the
  paid call (conditional `ADD`), so concurrency can't overshoot.
- Expiry: EventBridge `rate(1 day)` → derivative Lambda →
  `expire_events()` deletes S3 (version-purging, incl. orphan sweep
  of `snapfind/events/<slug>/`), rows, and the face collection.
  Same cleanup as admin delete.
- IAM (template.yaml): Rekognition actions scoped to
  `collection/snapfind-*`; explicit S3 statement scoped to
  `snapfind/events/*` (the pre-existing gallery statement already
  covers the bucket — narrowing it is a separate hardening step);
  DynamoDB CRUD on the two new tables + indexes. Bucket notification
  needs the added `snapfind/events/` prefix config — see the
  `BucketNotificationCommand` stack output (merge, don't replace
  blindly). **Nothing here is deployed yet.**


## Security notes (23 Dec 2026 hardening)

- Event PIN display is encrypted at rest (`PIN_ENCRYPTION_KEY` when
  set, else JWT-derived; legacy values migrate on read/write) and
  returned
  only on owner admin payloads.
- Guest event/gallery tokens live 6 h by default and are revoked
  when the PIN changes (token-version claim).
- PIN guessing is limited per IP (5/15 min) AND by a global
  per-event/gallery budget (30/hour default); the limiter fails
  closed for PIN/login.
- Uploads: photos ≤100 MB (videos ≤2 GB in galleries), magic-byte
  validation at complete, pixel cap before decode, per-gallery/event
  count+byte quotas, presign throttle.
- Account lifecycle: `POST /api/auth/change-password`,
  `POST /api/auth/logout-all`, owner user management for Moments
  (`/api/admin/users`) and Events (`/api/admin/events/users`:
  list/create/role/disable/password-reset, owner-only).
- Search responses no longer include similarity scores; a no-face
  selfie refunds the event search cap (per-IP meter still counts).


Search guarantees: at most 500 matched photos per search; per-IP
10/hour plus a per-event global 600/hour; the search cap is refunded
when no face is found or the face service errors. Send the PIN in
the `X-Event-Pin` header so it is verified before the selfie body is
parsed. The server cannot verify the selfie is live or belongs to
the submitter — PIN + rate limits + match cap are the mitigations;
do not promise liveness.
