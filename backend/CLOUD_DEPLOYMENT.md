# Cloud deployment preparation: Stages 1–4

This stage prepares configuration and safety boundaries; it does not make the application ready for public use.

## Safe defaults

- `ENABLE_DATABASE`, `ENABLE_MQTT_INGESTION`, `ENABLE_SUPABASE_SENSOR_HISTORY`, `ENABLE_SUPABASE_COMMAND_HISTORY`, `ENABLE_SCHEDULER`, `ENABLE_DEVICE_COMMANDS`, `ENABLE_AI_ANALYSIS`, `ENABLE_AI_SCHEDULER`, and `ENABLE_AI_COMMAND_APPROVALS` default to `false`.
- `PUBLIC_DEPLOYMENT` defaults to `true`. Health is minimal; data routes require dashboard authentication, and camera uploads require the separate camera token.
- Scheduler startup is opt-in and also requires device commands and MQTT ingestion. The existing one-minute interval is unchanged.
- Device commands are rejected before MQTT publishing and command-history writes unless explicitly enabled. The standalone command publisher no longer connects or sends a hardcoded test command when imported or run without the flag.
- CORS allows only explicit origins. Configure exact origins for separately hosted frontends in `CORS_ORIGINS`; wildcard origins are rejected. When Railway supplies `RAILWAY_PUBLIC_DOMAIN`, the app adds its HTTPS origin for the same-origin dashboard.
- Camera uploads have a configurable size cap and must begin and end with JPEG markers. Upload responses contain no filesystem path.
- Camera storage must be selected explicitly with `CAMERA_STORAGE_BACKEND=local|s3|r2|supabase`. Local storage is for development only; cloud objects remain private and are read through the authenticated backend. No public URLs or ACLs are created.
- All data routes except the device-authenticated `POST /camera/upload` and minimal `GET /health` require a valid dashboard session. Public startup fails unless an Argon2id password hash and exact dashboard origin are configured.
- Device authorization is separate: commands require an authenticated `admin` role and `ENABLE_DEVICE_COMMANDS=true`, plus MQTT ingestion and a configured command-history database. The flag remains `false` by default. Public scheduler startup is rejected.
- Login uses Argon2id password verification, short-lived opaque server-side sessions, HttpOnly/Secure/SameSite cookies in public mode, CSRF tokens, exact-origin checks, and per-client login throttling.

## Configuration

Copy `.env.example` to a private local `.env`, replace placeholders locally, and keep `.env` out of version control. Generate an Argon2id password hash locally with `argon2-cffi` and set `AUTH_USERNAME` and `AUTH_PASSWORD_HASH`; plaintext passwords and weak/non-Argon2id hashes are rejected. For local public deployment or a separately hosted frontend, set `CORS_ORIGINS` to exact HTTPS origins. On Railway, the app uses the provider-supplied `RAILWAY_PUBLIC_DOMAIN` to allow the same-origin HTTPS dashboard; set `CORS_ORIGINS` only for any additional frontend origins. Keep `AUTH_ROLE=viewer` unless device-control authorization has been separately reviewed. MySQL settings are required only with `ENABLE_DATABASE=true`; MQTT settings are required only with `ENABLE_MQTT_INGESTION=true`. Public MySQL access additionally requires the provider CA path via `MYSQL_SSL_CA` and certificate/identity verification.

Web-only mode requires no database or MQTT credentials. Data routes remain behind dashboard authentication while `PUBLIC_DEPLOYMENT=true`; camera uploads additionally require `CAMERA_UPLOAD_TOKEN`.

## Railway web-only service setup

The app serves the dashboard shell at `GET /` and its static assets at `GET /style.css` and `GET /app.js`. Those three paths are public so visitors can reach the login form; sensor, status, history, camera retrieval, and other data routes still require dashboard authentication. The dashboard uses same-origin API requests when its `api-base-url` meta value is empty.

For a Railway service built from this repository, set **Root Directory** to `/` so the runtime can access both `backend/` and the sibling `frontend/` directory. The root `requirements.txt` is the canonical runtime dependency list and is self-contained so Railpack can install it in its dependency layer. Leave the custom build command empty to avoid repeating dependency installation. `backend/requirements.txt` includes the root list for installs started from `backend/`. Use start command `cd backend && uvicorn main:app --host 0.0.0.0 --port $PORT` and health check path `/health`. Railway provides `PORT` and `RAILWAY_PUBLIC_DOMAIN`; the app derives the HTTPS same-origin allowlist entry from the latter. Set `CORS_ORIGINS` only if a separately hosted frontend needs access, and list its exact HTTPS origin. Configure a non-placeholder `AUTH_USERNAME` and secure Argon2id `AUTH_PASSWORD_HASH` in Railway's secret settings. Keep database, MQTT ingestion, scheduler, and device commands disabled for the initial web-only launch.

These instructions do not configure a Railway project or confirm a deployment. Verify the service's root directory, build/start commands, variables, health check, HTTPS domain, and deployment logs in Railway before considering it live. Keep a single instance until sessions use shared storage, and configure private persistent object storage before relying on camera uploads.

## Authentication and authorization

The browser signs in at `/auth/login`. The API stores only a digest of a cryptographically random opaque session ID in process memory; login creates a fresh ID, and logout revokes it. Session cookies are HttpOnly, Secure in public mode, and SameSite Strict by default. `AUTH_COOKIE_SAMESITE=none` is available only in public mode for a cross-site hosted dashboard and requires HTTPS; exact CORS origins and CSRF checks remain required. Mutating browser requests need the CSRF cookie and `X-CSRF-Token` header, and must have an allowed `Origin`. Login attempts are throttled by client address.

### ESP32-CAM upload authentication

`POST /camera/upload` uses a separate `CAMERA_UPLOAD_TOKEN` in the `X-Camera-Upload-Token` header. This token does not create a dashboard session and grants no access to sensor, status, history, image-retrieval, or command routes. Missing token configuration disables uploads; missing or invalid request tokens are rejected. Generate a unique token with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and set it only in the backend secret store or private local environment. Do not reuse dashboard or MQTT credentials. The backend validates the token in constant time, enforces the configured upload size and JPEG markers, and rate-limits attempts per client using `CAMERA_UPLOAD_MAX_ATTEMPTS` and `CAMERA_UPLOAD_RATE_WINDOW_SECONDS`. The in-process limiter needs an edge rate limit as well, and is not shared between workers.

Uploads use multipart JPEG field `file`; an optional `request_id` text field associates the image with an MQTT capture. Successful responses retain `success` and generated `filename` fields and echo `request_id` when supplied. Camera status is subscribed on `microgreen/box1/camera/status`; correlated status objects use `request_id` and `status` (`capturing` or `failed`). The backend reports `uploaded` only after storage confirms the image write. `POST /camera/capture` is dashboard-authenticated and CSRF-protected; it publishes `{"action":"CAPTURE","request_id":"<uuid>"}` to `microgreen/box1/camera/commands`. `ENABLE_MQTT_INGESTION=true` is required; device commands and scheduler flags remain separate and disabled.

The ESP32-CAM firmware source is not present in this repository, so its current upload implementation could not be verified or changed. Before use, update its HTTP uploader to send `X-Camera-Upload-Token` and use HTTPS with CA certificate verification for the backend hostname. Never use `setInsecure()` in a production firmware build. Any token embedded in device firmware can potentially be extracted; scope it to camera upload only and be ready to revoke and replace it. Do not place it in a URL, frontend code, source control, or logs.

The configured `AUTH_ROLE` is `viewer` by default. Device commands additionally require the separate `ENABLE_DEVICE_COMMANDS=true` flag and the `admin` role. Enabling this flag also requires MQTT ingestion and command-history storage in MySQL or Supabase; it does not enable the scheduler. The scheduler remains disabled by default and cannot be enabled in public mode.

Sessions are process-local and are invalidated when the backend restarts. Run a single backend worker until a shared session store is implemented; multi-worker and multi-instance deployments need a shared session backend. Configure trusted proxy/client-IP handling and edge rate limits before relying on application login throttling alone.

The dashboard reads a non-secret API URL from the `api-base-url` meta tag in `frontend/index.html`. The empty default uses same-origin API requests. Set it to the HTTPS backend URL only when frontend and API are hosted separately, and configure `CORS_ORIGINS` to the exact frontend origin. The browser sends cookies with `credentials: include`; no password hash or server secret belongs in frontend files.

## Database schema migration

`migrations/001_initial_history_schema.sql` is a versioned, manually applied migration. It creates the three tables used by `database.py`:

- `sensor_history`: `id`, `timestamp`, `temperature`, `humidity`, `moisture`.
- `device_history`: `id`, `timestamp`, `online`, `fan`, `ventilation_fan`, `peltier`, `pump`, `humidifier`, `grow_light`.
- `command_history`: `id`, `timestamp`, `device`, `action`, `duration`, `source`.

Each table has an auto-increment unsigned `BIGINT` primary key, a millisecond timestamp defaulting to the current time, and a timestamp index. Sensor readings use nullable `DECIMAL(8,3)` columns; device state columns use `TINYINT(1) NOT NULL DEFAULT 0`; command device/action/source use `VARCHAR(64/16/32)`, and duration is nullable `INT UNSIGNED`. The migration has not been applied. Verify sensor value ranges and any existing cloud schema before applying it.

## Camera storage

For persistent Supabase storage, set `CAMERA_STORAGE_BACKEND=supabase`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `SUPABASE_STORAGE_BUCKET` (defaults to `microgreen-images`). The service-role key is backend-only and must never be sent to a browser or camera. Create the bucket as private and manually apply `migrations/002_camera_captures.sql` in the Supabase SQL Editor. This migration creates capture metadata and indexes, enables row-level security, and grants table access only to `service_role`; it is not run at startup. Objects use a date-partitioned path with a unique filename. The metadata row stores capture/request IDs, UTC timestamp, object path, camera ID, upload status, optional sensor readings, and JSONB extension points for future AI results and recommendations. If object upload succeeds but metadata insertion fails, the API returns an error and leaves the object in place for reconciliation; it never claims that the capture completed.

Supabase recommends its newer backend-only secret key. Configure either that key or the legacy service-role JWT in `SUPABASE_SERVICE_ROLE_KEY`: the backend sends a newer `sb_secret_` key only in the `apikey` header, while a legacy JWT is sent in both `apikey` and `Authorization: Bearer` headers. Never use a publishable key for backend storage access.

The local adapter remains available only when explicitly selected and is not persistent on Render Free. For other S3-compatible providers, use `CAMERA_STORAGE_BACKEND=s3` and configure `S3_BUCKET`, `S3_REGION`, and optionally `S3_ENDPOINT_URL`.

The existing Cloudflare R2 adapter remains supported for deployments already configured with `CAMERA_STORAGE_BACKEND=r2`; new persistent camera setup in this guide uses Supabase. Do not remove old R2 environment settings until the Supabase migration and image history have been verified.

Keep the Supabase bucket private and do not create public policies. Only the backend's service role reads/writes objects; camera uploads require `CAMERA_UPLOAD_TOKEN`, and image retrieval first resolves a stored metadata row and remains protected by dashboard session authentication. Keep `SUPABASE_SERVICE_ROLE_KEY` in the hosting secret manager and rotate it if exposed. Set `SUPABASE_TIMEOUT_SECONDS` to a bounded request timeout (default 10 seconds).

## Supabase sensor history

To store MQTT sensor readings in Supabase, keep `CAMERA_STORAGE_BACKEND=supabase` and configure the existing `SUPABASE_URL` and server-only `SUPABASE_SERVICE_ROLE_KEY`. Manually apply `migrations/003_sensor_history_supabase.sql` in the Supabase SQL Editor, then set `ENABLE_MQTT_INGESTION=true` and `ENABLE_SUPABASE_SENSOR_HISTORY=true`. The sensor-history flag defaults off and requires MQTT ingestion plus Supabase configuration. It does not enable scheduler or device commands. `/history/sensors` retains its existing API default; the dashboard explicitly requests the latest 10. The migration keeps the table private under RLS and grants access only to `service_role`. Verify records arrive and the dashboard displays them before considering device control.

## Device commands remain a separate step

The `migrations/004_command_history_supabase.sql` migration creates a private command-history table; apply it manually before enabling `ENABLE_SUPABASE_COMMAND_HISTORY=true`. It uses the existing Supabase service-role configuration and does not enable device commands. `/history/commands` then reads the recent command records, and accepted dashboard command requests are recorded there. These rows indicate a command request was published by the backend; they are not proof that a physical device completed it.

Do not enable `ENABLE_DEVICE_COMMANDS` as part of history setup. Commands publish MQTT messages to physical devices and require MQTT ingestion, an authenticated admin role, and command-history storage (MySQL or the Supabase command-history flag). Before enabling them, separately verify authorization, inspect the target firmware's handling, and approve a controlled hardware test. Scheduler startup remains disabled.

## Gemini RAG analysis

The dashboard's `/ai/insights` endpoint and panel show private analysis records. The API key stays in the backend environment; the browser never receives it. The RAG retrieval source is the versioned Markdown in `backend/knowledge`, indexed locally by ChromaDB. Configure `MODEL_API_KEY` in Render's secret environment, plus `AI_MODEL=gemini-3.8-flash`, `AI_FALLBACK_MODEL=gemini-3.5-flash-lite`, and `AI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/`. The fallback is attempted only when the primary model returns HTTP 503; it cannot prevent provider-wide outages or quota failures. Google receives sensor readings, retrieved knowledge excerpts, and (for image analysis) camera JPEG bytes. Do not use the feature if that external processing is unacceptable. Outputs are unverified advice and are never executed automatically.

With AI analysis enabled, an authenticated admin can use the dashboard's **Analyze sensor history** and **Capture and analyze image** buttons. These call `POST /ai/analyze/sensor` and `POST /ai/analyze/image`; they work with the scheduler disabled. The image action requests one camera capture and waits for its correlated upload before calling Gemini. It does not enable device commands. Use these one-off actions to verify sensor and camera analysis before enabling scheduled analysis.

Manually apply `migrations/005_ai_insights.sql` and `migrations/006_ai_command_approvals.sql` in Supabase. Migration 006 adds the `recommendations` column used by current AI writes; it also creates the private approval ledger, but device-control approvals remain disabled unless their separate flags are explicitly enabled. Configure `CAMERA_STORAGE_BACKEND=supabase`, `ENABLE_MQTT_INGESTION=true`, `ENABLE_SUPABASE_SENSOR_HISTORY=true`, and a valid `CAMERA_UPLOAD_TOKEN`. Set `ENABLE_AI_ANALYSIS=true` to enable the feature and `ENABLE_AI_SCHEDULER=true` to schedule both jobs: sensor analysis every 3 hours and a fresh camera-only capture followed by image analysis every 8 hours. The camera must be connected to MQTT, subscribed to the existing camera command topic, and able to upload successfully. This scheduler never switches lights or sends relay commands; keep the existing `ENABLE_SCHEDULER=false`.

AI results may include structured actuator proposals. They never execute on a schedule. To allow a signed-in admin to explicitly review and send one through the existing MQTT command path, manually apply `migrations/006_ai_command_approvals.sql`, set `ENABLE_DEVICE_COMMANDS=true`, choose a bench-tested `AI_COMMAND_MAX_DURATION_SECONDS` (1–3600), then set `ENABLE_AI_COMMAND_APPROVALS=true`. The approval route is disabled by default, requires an admin session and device-command gate, caps ON duration, and allows each recommendation to be claimed only once. OFF proposals have no duration. Do not enable this gate until each relay/device and its safe maximum run time have been verified. AI output is untrusted; an admin must inspect the live conditions and rationale before approving. This is human-approved prototype control, not autonomous closed-loop control.

For Render, use build command `python -m pip install -r requirements.txt && python backend/ingest_knowledge.py`; keep the repository root as the root directory and the existing backend Uvicorn start command. Chroma's index is generated from GitHub knowledge files during build and is excluded from Git. The in-process intervals are measured from service start and do not run immediately or catch up after downtime. Render Free web services spin down after 15 minutes without inbound traffic, so these intervals are not reliable on a sleeping instance; use an always-on instance or a separately managed scheduler for dependable timing. Test the first sensor and image results before relying on them.

## Blockers before public deployment

1. Configure production authentication values and dashboard origin; ensure the password hash uses Argon2id parameters accepted by `config.py`.
2. Configure TLS at the hosting proxy and verify secure cookie behavior on the real HTTPS hostname.
3. Verify existing database contents, sensor ranges, and target engine version before manually applying migration `001`; migrations are not run by application startup.
4. Create the private Supabase Storage bucket and manually apply migration `002_camera_captures.sql`; configure Supabase secrets in Render. On Render Free, do not use the local adapter for durable images.
5. Configure a unique high-entropy `CAMERA_UPLOAD_TOKEN` in the backend secret store and the local ignored camera secrets header. `firmware/GreenWavesCameraCloud.ino` sends the token in `X-Camera-Upload-Token`, includes the correlated `request_id` multipart field, and verifies HTTPS with a configured CA. The repository source matches the backend contract; verify that the board is running that source and its local secrets header has the current values before testing.
6. Verify the camera status JSON shape on the actual firmware before relying on progress/failure states. Scheduled captures should use an NTP-based eight-hour schedule on the ESP32-CAM only after firmware review; no Render scheduler is added.
7. The camera single-flight guard is in-process. Keep one backend instance and one worker while relying on it; use a shared coordination store before adding workers or replicas. Use a shared session store before adding backend workers or replicas. Add proxy-aware and edge login rate limiting.
8. Review upload quotas, rate limits, image processing limits, retention, and security monitoring. Ensure the device token is revocable and replaceable; a token in firmware can be extracted. Keep the scheduler disabled and device commands disabled until a separate hardware-control review.

## Local offline checks

From `backend`, run `python -m unittest test_config test_api test_schema test_camera_storage test_camera_capture test_mqtt_camera test_supabase_camera test_auth`. The tests disable dotenv loading where the app is imported and use dummy values/mocked password verification. They exercise the in-process ASGI app, authentication/session logic, and fake/local storage, metadata, and MQTT adapters; they do not launch a listening server or connect to a database, broker, cloud storage, or hardware. For Render setup, see the root [`DEPLOYMENT.md`](../DEPLOYMENT.md).
