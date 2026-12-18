# Moments — private couple galleries for photographers

Moments is DKNOTT Photography's private gallery app. The photographer
creates a gallery per couple, uploads their photos and videos, sets a
4-digit PIN, and sends the couple a private link (or QR code). The
couple opens the link, enters only the PIN — no account, no signup —
and views and downloads their gallery, organised into ceremony folders
(Pre-Wedding, Haldi, Wedding, …) with the studio watermark on every
delivered photo.

## Architecture

```
Browser ──► Vercel (Next.js static frontend, moments.dknottphotography.in)
   │
   │  JSON API calls (NEXT_PUBLIC_API_URL)
   ▼
API Gateway HTTP API ──► Lambda: ApiFunction (Flask, lambda_handler.handler)
   │                        │
   │                        ├── DynamoDB: moments-users / moments-galleries / moments-media
   │                        └── S3 (private bucket): presigned URLs only
   │
   │  photo/video bytes: browser PUTs DIRECTLY to S3 (presigned URL,
   │  never through Lambda/API Gateway)
   ▼
S3 bucket dknott-moments-media (ap-southeast-2, private, versioning on)
   │  originals/…  ── ObjectCreated notification ──►
   ▼
Lambda: DerivativeFunction (lambda_handler.derivative_handler)
   └── writes watermarked previews/full copies under previews/…,
       flips the media record processing → ready in DynamoDB
```

- **Frontend:** Next.js 14 (Pages Router, static export) on **Vercel**,
  root directory `frontend/`.
- **Backend:** Flask on **AWS Lambda** (python3.12, arm64) behind an
  **API Gateway HTTP API**, deployed with **SAM** (`template.yaml`).
- **Database:** **DynamoDB** (provisioned, sized inside the always-free
  allowance — see below). All IDs are uuid strings.
- **Storage:** the client's existing **private S3 bucket**
  `dknott-moments-media` in Sydney (`ap-southeast-2`). The bucket is
  never public: uploads and downloads use short-lived presigned URLs,
  and the clean original is never exposed — couples only ever receive
  watermarked copies.
- No Render, no Cloudinary, no Neon/Postgres, no always-on server.

Upload flow (admin): `POST …/media/presign` returns one presigned S3
PUT URL per file → the browser PUTs each file straight to S3 with
progress/cancel → `POST …/media/complete` registers them → the S3
notification triggers the derivative Lambda, which builds the
watermarked preview. Until then a photo's `status` is `processing`
and its URLs are empty; the admin grid shows a "Processing…" tile.

## Project structure

```
├── template.yaml            # SAM: HTTP API + 2 Lambdas + 3 DynamoDB tables
├── scripts/
│   └── build_lambda_zip.sh  # fallback: build dist/moments-lambda.zip by hand
├── backend/
│   ├── lambda_handler.py    # handler (API) + derivative_handler (S3 events)
│   ├── app.py               # Flask API (auth, galleries, presign/complete, OG)
│   ├── store.py             # DynamoDB records (users / galleries / media)
│   ├── gallery_s3.py        # S3 keys, presigned URLs, derivatives
│   ├── config.py            # env-driven config
│   ├── assets/              # DKNOTT watermark logos
│   └── requirements.txt
└── frontend/                # Vercel root directory
    ├── pages/               # index, login, signup, admin, couple-gallery
    ├── components/
    ├── lib/api.js           # API client incl. direct-to-S3 upload flow
    └── vercel.json          # crawler (WhatsApp/FB/…) preview redirect → API OG
```

## Local development

Backend code targets Lambda + DynamoDB + S3, so the practical local
setup is: deploy the backend once (below), then run only the frontend
locally against it.

```bash
cd frontend
cp .env.local.example .env.local
# set NEXT_PUBLIC_API_URL=<ApiUrl from the SAM deploy, no trailing slash>
npm install
npm run dev        # → http://localhost:3000
```

`http://localhost:3000` is already in the API CORS allow-list and must
also be in the bucket CORS origins (below) for local uploads to work.
Backend unit tests run with the dev requirements in `backend/`.

## AWS Lambda deployment

Everything runs in **ap-southeast-2 (Sydney)** — the region of the
existing bucket. The SAM stack creates the HTTP API, both Lambda
functions and the three DynamoDB tables. It does **not** create or
manage the S3 bucket (it already exists, private, versioning on), so
bucket CORS, the derivative notification and the lifecycle rule are
one-time CLI steps after the first deploy (steps 3–5). That split is
deliberate: a SAM S3 event source would try to own the bucket, and a
custom resource rewriting the bucket's notification configuration
would silently replace any other notifications on it.

### 1. Deploy the backend — GitHub Actions (primary route)

`.github/workflows/deploy-backend.yml` runs the backend tests, then
`sam build` + `sam deploy`, then the bucket CORS / notification /
lifecycle steps (3–5 below, merged idempotently — unrelated existing
rules are preserved) and a `/api/health` smoke test. It triggers on
push to `main` touching `backend/**`, `template.yaml` or the workflow
itself, and manually via **Actions → Deploy Moments backend → Run
workflow**. Pull requests run tests only.

Authentication is a scoped IAM user access key stored in GitHub
Secrets. The AWS Free plan locks IAM OIDC identity providers
(unlocking them needs the Paid upgrade + advanced features, which
permanently removes the spend-limit cap), so OIDC is deferred until
the later Mumbai migration / Paid upgrade — at that point switch the
workflow to a web-identity deploy role restricted to this repo's
`main` branch and delete the access key.

One-time setup:

1. **IAM deploy user**: `moments-github-deploy`, with a permissions
   policy scoped to what SAM/CloudFormation needs for this stack in
   `ap-southeast-2`: CloudFormation (stack `moments-backend`),
   Lambda, API Gateway, DynamoDB (the three `moments-*` tables), IAM
   role creation/pass-role for the Lambda execution roles, S3 (SAM
   artifact bucket via `--resolve-s3`, plus CORS/notification/
   lifecycle on `dknott-moments-media`), and CloudWatch Logs.
2. **GitHub repo settings** (Settings → Secrets and variables →
   Actions):
   - Secret `AWS_ACCESS_KEY_ID` — the deploy user's access key ID.
   - Secret `AWS_SECRET_ACCESS_KEY` — its secret (shown once by AWS;
     copy it straight into GitHub, never into chat or the repo).
   - Variable `ADMIN_EMAIL` — the photographer's admin login email.
   - Secret `ADMIN_PASSWORD` — admin login password (≥ 10 chars).
   - Secret `JWT_SECRET` — ≥ 32 chars, e.g. `openssl rand -hex 32`.
3. Push to `main` (or run the workflow manually). The job summary
   prints `ApiUrl` and `DerivativeFunctionArn` (needed for Vercel,
   step 6).

Secrets reach SAM through a `samconfig.toml` generated on the runner
from environment variables with shell-quoted parameter overrides, so
passwords containing spaces or special characters deploy intact. The
file exists only on the ephemeral runner and is gitignored.

### 1b. Alternative: deploy the backend with SAM (AWS CloudShell)

Open **CloudShell** in the AWS console (region: Asia Pacific —
Sydney), then:

```bash
git clone <this-repo-url> moments
cd moments
sam --version
sam build
sam deploy --guided
```

`sam build` pip-installs `backend/requirements.txt` for python3.12 /
arm64 (Pillow ships manylinux aarch64 wheels). Answer the guided
prompts:

| Prompt | Value |
|---|---|
| Stack Name | `moments-backend` |
| AWS Region | `ap-southeast-2` |
| Parameter AdminEmail | the photographer's login email |
| Parameter AdminName | `Admin` (or the photographer's name) |
| Parameter AdminPassword | a strong password (hidden input; ≥10 chars) |
| Parameter JwtSecret | output of `openssl rand -hex 32` (run it first, save it in a password manager) |
| Parameter FrontendUrl | `https://moments.dknottphotography.in` |
| Parameter BucketName | `dknott-moments-media` |
| Parameter GalleryTokenTtlHours | `24` |
| Confirm changes before deploy | `y` |
| Allow SAM CLI IAM role creation | `y` |
| Disable rollback | `N` (default) |
| Save arguments to configuration file | `y` |

> ⚠️ The saved `samconfig.toml` contains the AdminPassword and
> JwtSecret **in plain text**. It is in `.gitignore` — never commit
> or share it. Later deploys are just `sam build && sam deploy`.

When the deploy finishes, note the **Outputs**, especially:

- `ApiUrl` — e.g. `https://abc123.execute-api.ap-southeast-2.amazonaws.com`
  (needed for Vercel + `frontend/vercel.json`, step 6)
- `DerivativeFunctionArn` — needed for the bucket notification (step 4)

You can re-print them anytime:

```bash
aws cloudformation describe-stacks --stack-name moments-backend \
  --region ap-southeast-2 --query "Stacks[0].Outputs" --output table
```

Backend environment variables are set by the template: `S3_BUCKET`,
`USERS_TABLE` / `GALLERIES_TABLE` / `MEDIA_TABLE` (defaults
`moments-users` / `moments-galleries` / `moments-media`),
`FRONTEND_URL`, `BACKEND_URL` (empty = derive from request host),
`ADMIN_EMAIL` / `ADMIN_NAME` / `ADMIN_PASSWORD`, `JWT_SECRET`,
`GALLERY_TOKEN_TTL_HOURS`. No AWS access keys anywhere — the Lambda
execution roles carry least-privilege DynamoDB + bucket policies.

**DynamoDB capacity:** provisioned throughput totals **17 RCU / 17
WCU** (users 3/3 + email-index 2/2, galleries 3/3 + slug-index 2/2 +
admin-index 2/2, media 3/3 + gallery-index 2/2), inside the
always-free 25 RCU + 25 WCU account allowance. Tables have
`DeletionPolicy: Retain` — deleting the stack does not delete data
(but redeploying with the same table names then fails until the
retained tables are removed or imported). Point-in-time recovery is
off (billed per GB-month); turn it on in the console if wanted.

### 2. Verify the API

```bash
curl https://<api-id>.execute-api.ap-southeast-2.amazonaws.com/api/health
# {"status":"ok","gallery_storage":"s3","database":"dynamodb",
#  "s3_bucket":"dknott-moments-media","s3_region":"ap-southeast-2",
#  "dynamodb_tables":{"users":"moments-users","galleries":"moments-galleries","media":"moments-media"}}
```

### 3. Bucket CORS (one-time — required for browser uploads; workflow applies it automatically)

The browser PUTs files straight to S3, so the bucket must allow the
frontend origin. This **replaces** the bucket's CORS configuration;
check the current one first (`aws s3api get-bucket-cors --bucket
dknott-moments-media`) and merge if something else is there.

```bash
cat > cors.json <<'EOF'
{
  "CORSRules": [
    {
      "AllowedOrigins": [
        "https://moments.dknottphotography.in",
        "http://localhost:3000"
      ],
      "AllowedMethods": ["PUT", "GET", "HEAD"],
      "AllowedHeaders": ["*"],
      "ExposeHeaders": ["ETag"],
      "MaxAgeSeconds": 3600
    }
  ]
}
EOF
aws s3api put-bucket-cors --bucket dknott-moments-media \
  --cors-configuration file://cors.json
aws s3api get-bucket-cors --bucket dknott-moments-media
```

(The stack output `BucketCorsCommand` prints the same command in
one-line form.)

### 4. Bucket notification → derivative Lambda (one-time; workflow applies it automatically)

So every uploaded original under `originals/` triggers preview
building. The stack already created the Lambda permission for S3;
this wires the bucket to it. ⚠️
`put-bucket-notification-configuration` **replaces the bucket's whole
notification configuration** — first run
`aws s3api get-bucket-notification-configuration --bucket
dknott-moments-media` and merge if other notifications exist.

```bash
# Replace the ARN with the DerivativeFunctionArn stack output.
cat > notification.json <<'EOF'
{
  "LambdaFunctionConfigurations": [
    {
      "Id": "moments-derivatives",
      "LambdaFunctionArn": "arn:aws:lambda:ap-southeast-2:<account-id>:function:<DerivativeFunctionName>",
      "Events": ["s3:ObjectCreated:*"],
      "Filter": {
        "Key": {
          "FilterRules": [{ "Name": "prefix", "Value": "originals/" }]
        }
      }
    }
  ]
}
EOF
aws s3api put-bucket-notification-configuration \
  --bucket dknott-moments-media \
  --notification-configuration file://notification.json
aws s3api get-bucket-notification-configuration --bucket dknott-moments-media
```

The `originals/` prefix matters: derivatives are written under
`previews/`, so they never re-trigger the function. (Stack output
`BucketNotificationCommand` prints this with the real ARN filled in.)

### 5. Bucket lifecycle (one-time, cost control)

Originals are the archive copy (couples only download watermarked
copies), so move them — and the watermarked full-size copies under
`previews/` (tagged `moments-tier=full`) — to Glacier Instant
Retrieval after 30 days; preview/poster copies stay on Standard for
fast delivery. Also abort abandoned multipart uploads and expire
noncurrent versions (versioning is on, so deletes otherwise keep
paying for old versions forever). The GitHub Actions workflow applies
this automatically (merging with any unrelated rules); the manual
equivalent is below. ⚠️ `put-bucket-lifecycle-configuration`
replaces the bucket's whole lifecycle configuration — check
`aws s3api get-bucket-lifecycle-configuration --bucket
dknott-moments-media` first and merge if rules already exist.

```bash
cat > lifecycle.json <<'EOF'
{
  "Rules": [
    {
      "ID": "originals-to-glacier-ir",
      "Status": "Enabled",
      "Filter": { "Prefix": "originals/" },
      "Transitions": [
        { "Days": 30, "StorageClass": "GLACIER_IR" }
      ]
    },
    {
      "ID": "full-copies-to-glacier-ir",
      "Status": "Enabled",
      "Filter": {
        "And": {
          "Prefix": "previews/",
          "Tags": [{ "Key": "moments-tier", "Value": "full" }]
        }
      },
      "Transitions": [
        { "Days": 30, "StorageClass": "GLACIER_IR" }
      ]
    },
    {
      "ID": "cleanup",
      "Status": "Enabled",
      "Filter": { "Prefix": "" },
      "AbortIncompleteMultipartUpload": { "DaysAfterInitiation": 7 },
      "NoncurrentVersionExpiration": { "NoncurrentDays": 30 },
      "Expiration": { "ExpiredObjectDeleteMarker": true }
    }
  ]
}
EOF
aws s3api put-bucket-lifecycle-configuration \
  --bucket dknott-moments-media \
  --lifecycle-configuration file://lifecycle.json
```

Tagging is done by the backend: originals are tagged
`moments-tier=original`, watermarked full copies `moments-tier=full`,
previews/posters `moments-tier=preview`. The first rule archives
everything under `originals/` by prefix; the second archives only
the full copies under `previews/` by tag, so delivered previews stay
on Standard and galleries keep opening instantly.

### 6. Frontend on Vercel

1. In `frontend/vercel.json`, replace `REPLACE-WITH-API-ID` with the
   `ApiUrl` host from step 1 (e.g.
   `abc123.execute-api.ap-southeast-2.amazonaws.com`), commit and push.
   This is the crawler-preview redirect: WhatsApp/Facebook/etc.
   user-agents hitting `/couple-gallery?gallery=<slug>` get a 307 to
   `GET <ApiUrl>/api/og/gallery?gallery=<slug>`, which returns the OG
   tags (cover photo, couple's name) for the link preview. A redirect
   is used on purpose — the static couple-gallery page exists on
   Vercel's filesystem and filesystem hits beat rewrites, so a rewrite
   would never reach the API. Humans never match the user-agent rule.
2. Vercel → **Add New Project** → import this repo →
   **Root Directory: `frontend`** → framework preset **Next.js**
   (defaults are fine; the app is a static export).
3. Environment variable (Production, and Preview if wanted):
   `NEXT_PUBLIC_API_URL` = the `ApiUrl` from step 1, **no trailing
   slash**. It is baked in at build time — changing it needs a
   redeploy.
4. Deploy, then **Settings → Domains** → add
   `moments.dknottphotography.in` and create the DNS record Vercel
   shows (typically a `CNAME` for `moments` →
   `cname.vercel-dns.com`) at the domain's DNS host.
5. If the final frontend domain ever differs from the `FrontendUrl`
   stack parameter, update the parameter and redeploy the stack
   (CORS, share links and OG URLs all derive from it), and update the
   bucket CORS origins to match.

### 7. Smoke test

1. `curl <ApiUrl>/api/health` → `gallery_storage: "s3"`,
   `database: "dynamodb"` (step 2).
2. Open `https://moments.dknottphotography.in/login` and sign in with
   the `AdminEmail` / `AdminPassword` from the deploy (the admin
   account is seeded from those values). If login fails, check the
   ApiFunction CloudWatch logs.
3. Photographer Studio → create a test gallery → set a 4-digit PIN →
   upload a photo. It should appear as "Processing…" and, after a
   refresh a few seconds later, show the watermarked preview. If it
   stays processing, check the DerivativeFunction CloudWatch logs and
   that step 4's notification exists.
4. Open the gallery link in a private/incognito window, enter the
   PIN, view + download the photo.
5. Crawler preview: `curl -I -A "WhatsApp/2.0"
   "https://moments.dknottphotography.in/couple-gallery?gallery=<slug>"`
   → `307` with `Location: <ApiUrl>/api/og/gallery?gallery=<slug>`;
   then paste the link into WhatsApp and confirm the cover preview.
6. Delete the test gallery when done.

### Updating / rolling back

- Backend change: push to `main` — GitHub Actions tests, deploys and
  smoke-tests automatically (or run the workflow manually). CloudShell
  fallback: `sam build && sam deploy` (saved `samconfig.toml` carries
  the parameters). Frontend change: push to git; Vercel redeploys.
- Manual zip fallback (console upload):
  `./scripts/build_lambda_zip.sh` builds `dist/moments-lambda.zip`
  (python3.12/arm64 wheels; boto3 excluded — the Lambda runtime
  provides it) for both functions.
- Deleting the stack removes the API and functions but **retains**
  the DynamoDB tables and never touches the bucket.

## API reference

| Method | Route | Auth | Description |
|--------|-------|------|-------------|
| GET | `/api/health` | – | `{status, gallery_storage:"s3", database:"dynamodb", s3_bucket, s3_region, dynamodb_tables}` |
| POST | `/api/auth/signup` | – | `{name,email,password,phone}` → `{token,user}` |
| POST | `/api/auth/login` | – | `{email,password}` → `{token,user}` |
| GET | `/api/auth/me` | Bearer | Current user |
| GET | `/api/gallery/<slug>` | – | Public gallery info: name + media count only (no URLs) |
| POST | `/api/gallery/<slug>/unlock` | – | `{passcode}` → gallery-scoped JWT |
| GET | `/api/gallery/<slug>/media` | Gallery JWT | Media with presigned S3 URLs, `media_type`, `status` |
| GET | `/api/gallery/<slug>/qr.png` | – | QR code image for the share link |
| GET | `/api/og/gallery?gallery=<slug>` | – | HTML with OG tags for link-preview crawlers |
| GET | `/api/admin/galleries` | Admin | List own galleries |
| POST | `/api/admin/galleries` | Admin | `{name}` → create gallery |
| DELETE | `/api/admin/galleries/<id>` | Admin | Delete gallery |
| PUT | `/api/admin/galleries/<id>/passcode` | Admin | Set/change the 4-digit PIN |
| PUT | `/api/admin/galleries/<id>/cover` | Admin | `{media_id}` WhatsApp display picture |
| PUT | `/api/admin/galleries/<id>/rename` | Admin | Rename (slug/link unchanged) |
| POST | `/api/admin/galleries/<id>/media/presign` | Admin | `{folder, files:[{filename,content_type,size}]}` → `{uploads:[{media_id,filename,upload_url,key,headers,expires_in}], errors}` |
| POST | `/api/admin/galleries/<id>/media/complete` | Admin | `{media_ids:[…]}` after direct-to-S3 PUTs → `{media, gallery_media_count, errors}` |
| GET | `/api/admin/galleries/<id>/media` | Admin | List gallery media |
| DELETE | `/api/admin/gallery-media/<id>` | Admin | Delete one media item |
| PUT | `/api/admin/gallery-media/<id>/watermark` | Admin | `{size}` logo size % for one photo |
| PUT | `/api/admin/galleries/<id>/watermark` | Admin | `{size}` logo size % for the whole gallery |
| GET | `/api/admin/users` | Admin | List users |
| PATCH | `/api/admin/users/<id>` | Admin | `{is_active}` / `{role}` access control |

Media payloads carry `status`: `processing` (preview being built,
URLs may be empty), `uploaded`, or `ready`.

## Security notes

- The S3 bucket stays fully private (Block Public Access on); every
  upload/download is a short-lived presigned URL, and clean originals
  are never served — only watermarked copies.
- Without the PIN the API returns no media URLs at all; the public
  gallery endpoint reveals only the name and media count, and a wrong
  PIN gets a 401 with no hint. PINs are stored hashed, never plaintext.
- No AWS keys, passwords or secrets in git. Deploy-time secrets live
  in Lambda environment variables (and, locally, the gitignored
  `samconfig.toml`).

## License

MIT — free for commercial and personal use.
