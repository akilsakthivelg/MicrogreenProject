# Cloud deployment preparation: Stages 1–4

This stage prepares configuration and safety boundaries; it does not make the application ready for public use.

## Safe defaults

- `ENABLE_DATABASE`, `ENABLE_MQTT_INGESTION`, `ENABLE_SCHEDULER`, and `ENABLE_DEVICE_COMMANDS` default to `false`.
- `PUBLIC_DEPLOYMENT` defaults to `true`. Health is minimal; data routes require dashboard authentication, and camera uploads require the separate camera token.
- Scheduler startup is opt-in and also requires device commands and MQTT ingestion. The existing one-minute interval is unchanged.
- Device commands are rejected before MQTT publishing and command-history writes unless explicitly enabled. The standalone command publisher no longer connects or sends a hardcoded test command when imported or run without the flag.
- CORS allows only explicit origins. Configure exact origins for separately hosted frontends in `CORS_ORIGINS`; wildcard origins are rejected. When Railway supplies `RAILWAY_PUBLIC_DOMAIN`, the app adds its HTTPS origin for the same-origin dashboard.
- Camera uploads have a configurable size cap and must begin and end with JPEG markers. Upload responses contain no filesystem path.
- Camera storage is selected with `CAMERA_STORAGE_BACKEND=local|s3`. S3 images are read and returned through the backend; no public object URLs or public ACLs are created.
- All data routes except the device-authenticated `POST /camera/upload` and minimal `GET /health` require a valid dashboard session. Public startup fails unless an Argon2id password hash and exact dashboard origin are configured.
- Device authorization is separate: commands require an authenticated `admin` role and `ENABLE_DEVICE_COMMANDS=true`, plus the already-required MQTT/database settings. The flag remains `false` by default. Public scheduler startup is rejected.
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

The ESP32-CAM firmware source is not present in this repository, so its current upload implementation could not be verified or changed. Before use, update its HTTP uploader to send `X-Camera-Upload-Token` and use HTTPS with CA certificate verification for the backend hostname. Never use `setInsecure()` in a production firmware build. Any token embedded in device firmware can potentially be extracted; scope it to camera upload only and be ready to revoke and replace it. Do not place it in a URL, frontend code, source control, or logs.

The configured `AUTH_ROLE` is `viewer` by default. Device commands additionally require the separate `ENABLE_DEVICE_COMMANDS=true` flag and the `admin` role. Enabling this flag also requires MQTT ingestion and database configuration; it does not enable the scheduler. The scheduler remains disabled by default and cannot be enabled in public mode.

Sessions are process-local and are invalidated when the backend restarts. Run a single backend worker until a shared session store is implemented; multi-worker and multi-instance deployments need a shared session backend. Configure trusted proxy/client-IP handling and edge rate limits before relying on application login throttling alone.

The dashboard reads a non-secret API URL from the `api-base-url` meta tag in `frontend/index.html`. The empty default uses same-origin API requests. Set it to the HTTPS backend URL only when frontend and API are hosted separately, and configure `CORS_ORIGINS` to the exact frontend origin. The browser sends cookies with `credentials: include`; no password hash or server secret belongs in frontend files.

## Database schema migration

`migrations/001_initial_history_schema.sql` is a versioned, manually applied migration. It creates the three tables used by `database.py`:

- `sensor_history`: `id`, `timestamp`, `temperature`, `humidity`, `moisture`.
- `device_history`: `id`, `timestamp`, `online`, `fan`, `ventilation_fan`, `peltier`, `pump`, `humidifier`, `grow_light`.
- `command_history`: `id`, `timestamp`, `device`, `action`, `duration`, `source`.

Each table has an auto-increment unsigned `BIGINT` primary key, a millisecond timestamp defaulting to the current time, and a timestamp index. Sensor readings use nullable `DECIMAL(8,3)` columns; device state columns use `TINYINT(1) NOT NULL DEFAULT 0`; command device/action/source use `VARCHAR(64/16/32)`, and duration is nullable `INT UNSIGNED`. The migration has not been applied. Verify sensor value ranges and any existing cloud schema before applying it.

## Camera storage

The local adapter remains available for development. For cloud storage, set `CAMERA_STORAGE_BACKEND=s3` and configure `S3_BUCKET`, `S3_REGION`, and, for S3-compatible providers, `S3_ENDPOINT_URL`. Access key variables are optional as a pair so cloud workload identity/role credentials can be used. `S3_FORCE_PATH_STYLE` supports compatible endpoints that require path-style addressing.

Use a private bucket with public access blocks enabled, a TLS-only bucket policy, encryption at rest, and a least-privilege workload identity limited to the configured camera prefix. The backend does not create public ACLs, signed URLs, or direct object URLs. Camera uploads require `CAMERA_UPLOAD_TOKEN`; image retrieval remains protected by dashboard session authentication. Keep public bucket access disabled.

## Blockers before public deployment

1. Configure production authentication values and dashboard origin; ensure the password hash uses Argon2id parameters accepted by `config.py`.
2. Configure TLS at the hosting proxy and verify secure cookie behavior on the real HTTPS hostname.
3. Verify existing database contents, sensor ranges, and target engine version before manually applying migration `001`; migrations are not run by application startup.
4. Configure private durable object storage, retention, encryption, public-access blocks, and least-privilege access.
5. Configure a unique high-entropy `CAMERA_UPLOAD_TOKEN` in the backend secret store. Update the ESP32-CAM uploader to send it only in `X-Camera-Upload-Token` and verify the backend HTTPS certificate against a trusted CA. The firmware source is not in this repository and has not been inspected or modified.
6. Use a shared session store before adding backend workers or replicas. Add proxy-aware and edge login rate limiting.
7. Review upload quotas, rate limits, image processing limits, retention, and security monitoring. Ensure the device token is revocable and replaceable; a token in firmware can be extracted. Keep the scheduler disabled and device commands disabled until a separate hardware-control review.

## Local offline checks

From `backend`, run `python -m unittest test_config test_api test_schema test_camera_storage test_auth`. The tests disable dotenv loading where the app is imported and use dummy values/mocked password verification. They exercise the in-process ASGI app, authentication/session logic, and fake/local storage adapters; they do not launch a listening server or connect to a database, broker, cloud storage, or hardware.
