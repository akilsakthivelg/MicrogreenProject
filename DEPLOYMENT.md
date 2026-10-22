# Deploy GreenWaves to Render Free

This guide deploys the FastAPI backend and its dashboard together as one Render Web Service. It is an initial web-only setup; deployment has not been performed or verified from this repository.

## 1. Prepare the repository

Push the reviewed `free-hosting-migration` branch to your Git provider, then create a **Web Service** in Render and connect that repository. Select `free-hosting-migration` as the branch and set the root directory to `/` (or leave it at the repository root).

Use these commands:

- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `cd backend && uvicorn main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/health`

The root requirements file is the canonical dependency list. The backend requirements file includes it for local installs. The start command changes into `backend` so `main:app` resolves to `backend/main.py`; the application finds `frontend/` relative to that file. Render provides the hostname and port at runtime. The app uses `RENDER_EXTERNAL_HOSTNAME` to allow the service's HTTPS origin for same-origin login requests. Render documents this as the service's `onrender.com` hostname: [default environment variables](https://render.com/docs/environment-variables).

## 2. Configure environment variables

In the Render service's **Environment** page, add:

```text
PUBLIC_DEPLOYMENT=true
AUTH_USERNAME=<choose a dashboard username>
AUTH_PASSWORD_HASH=<locally generated Argon2id hash>
AUTH_ROLE=viewer
ENABLE_DATABASE=false
ENABLE_MQTT_INGESTION=true
ENABLE_SCHEDULER=false
ENABLE_DEVICE_COMMANDS=false
MQTT_HOST=<HiveMQ-hostname>
MQTT_PORT=8883
MQTT_USERNAME=<HiveMQ-username>
MQTT_PASSWORD=<HiveMQ-password>
CAMERA_STORAGE_BACKEND=supabase
CAMERA_UPLOAD_TOKEN=<generated-high-entropy-camera-token>
CAMERA_CAPTURE_TIMEOUT_SECONDS=120
CAMERA_DEVICE_ID=esp32-cam-1
SUPABASE_URL=<https-project-ref-supabase-co>
SUPABASE_SERVICE_ROLE_KEY=<server-only-service-role-key>
SUPABASE_STORAGE_BUCKET=microgreen-images
SUPABASE_TIMEOUT_SECONDS=10
```

Render sets `RENDER_EXTERNAL_HOSTNAME` automatically. Do not manually invent its value. Leave `CORS_ORIGINS` empty for the default `onrender.com` hostname. If you use a custom domain or later host an additional frontend on another origin, add that exact HTTPS origin to `CORS_ORIGINS`; do not use `*`.

In Supabase, open **Storage → New bucket**, name it `microgreen-images` (or configure another name), and leave **Public bucket** disabled. Set the bucket's allowed MIME type to `image/jpeg` and its maximum object size to match `CAMERA_UPLOAD_MAX_BYTES`. No public `storage.objects` policy is needed: only the backend uses the service key to access objects, and browser retrieval goes through the authenticated FastAPI route. In **SQL Editor**, review and manually run `backend/migrations/002_camera_captures.sql`; application startup never runs migrations. Copy the project URL and service-role key from Supabase into Render's protected environment settings. The service-role key stays on the backend and bypasses table RLS, so do not add it to frontend code or firmware. `SUPABASE_URL` must be the HTTPS project URL. Generate `CAMERA_UPLOAD_TOKEN` locally with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and enter it directly in Render. Do not put actual values in Git or frontend code.

The following can remain unset:

- MySQL variables, because `ENABLE_DATABASE=false`.

Manual camera capture uses the existing MQTT connection, so `ENABLE_MQTT_INGESTION=true` is required and starts the existing telemetry subscriptions as well. Keep `ENABLE_SCHEDULER=false` and `ENABLE_DEVICE_COMMANDS=false`; camera capture does not enable relay control. If you deploy before configuring Supabase, use `CAMERA_STORAGE_BACKEND=local` only as a temporary, non-persistent mode. Manual capture can still work when MQTT is configured, but local images and metadata may be lost on Render restart or spin-down.

### Generate the dashboard password hash on Windows

From the repository root, install the application dependencies in a local virtual environment if needed:

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Generate the hash without echoing the password in the terminal:

```powershell
backend\.venv\Scripts\python.exe -c "from argon2 import PasswordHasher; from getpass import getpass; print(PasswordHasher().hash(getpass('Dashboard password: ')))"
```

Copy the resulting hash directly into Render's `AUTH_PASSWORD_HASH` environment variable. Do not put it in source code, the frontend, this guide, or Git. `AUTH_PASSWORD_HASH` must be a valid Argon2id hash within the application's accepted parameter range.

## 3. Verify the deployment

After Render reports a successful deploy:

1. Open `https://<your-render-service-hostname>/health`; expect `{"status":"ok"}`.
2. Open the service root URL. Confirm the login page and its CSS/JavaScript load.
3. Sign in with the configured username and the password used to generate the hash. Confirm the dashboard session is established, then sign out and sign in again.
4. Confirm an unauthenticated request to `/sensors` is rejected. The dashboard can be viewed, but useful live telemetry and history may be empty while MQTT and MySQL are disabled.
5. Confirm device controls are unavailable. The scheduler and device commands must remain disabled.
6. After the ESP32-CAM firmware is updated to use the documented HTTPS, header, multipart, request-ID, and status formats, click **Capture now** once. Confirm the UI reports pending before upload and success only after the gallery shows the uploaded image. Do not enable scheduled firmware capture until this manual path is verified.
7. After a successful capture, restart/redeploy the web service and confirm the image and metadata remain visible. Only do this after the private bucket, migration, Render variables, and firmware changes are configured.

The app uses secure cookies in public mode and retains its CSRF and exact-origin checks. If login fails, inspect Render logs for the reported login rejection stage, without logging or pasting passwords, hashes, cookies, or tokens.

## Render Free limitations

Render Free web services spin down after 15 minutes without inbound traffic and can take about a minute to start again. Render may restart a free service. Its filesystem is ephemeral: locally stored camera images disappear when the service restarts, redeploys, or spins down. Do not treat local camera storage as persistent. See [Render's Free instance limitations](https://render.com/docs/free).

This makes the free service useful for a prototype, but not dependable always-on control of cultivation hardware. The app keeps sessions and immediate MQTT progress in process memory, so restart clears active sessions/progress. Once Supabase is configured and the migration applied, completed images and capture metadata remain in the private Supabase bucket and PostgreSQL table. Keep a single service instance.

## Later integrations

- **MySQL:** Choose a MySQL-compatible provider deliberately, then configure `ENABLE_DATABASE=true`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, and (for public TLS connections) `MYSQL_SSL_CA`. Review and apply the versioned schema migration separately. Render's free Postgres is not a drop-in replacement for this MySQL-specific code.
- **HiveMQ Cloud:** After separately validating broker TLS and credentials, configure `ENABLE_MQTT_INGESTION=true`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, and `MQTT_PASSWORD`. Test ingestion before considering commands.
- **Camera uploads:** `POST /camera/upload` accepts multipart JPEG field `file`, optional text field `request_id` (canonical UUID), and optional `captured_at` (ISO 8601 UTC), `camera_id`, `temperature`, `humidity`, and `moisture` fields. It requires `X-Camera-Upload-Token`. A successful JSON response contains `success`, generated `filename`, `capture_id`, and `request_id` when supplied. An upload is reported successful only after both the private object write and metadata write succeed. For requested captures, firmware passes through the MQTT request ID. The ESP32-CAM firmware is not in this repository and must be updated to use the Render HTTPS URL, send the token header and request ID, and validate the HTTPS certificate with a trusted CA. Never use `setInsecure()` in production.
- **Firmware HTTP contract:** use `POST https://<your-render-host>/camera/upload`; header `X-Camera-Upload-Token: <device token>`; multipart `file` (JPEG bytes), `request_id` (UUID for both manual and scheduled capture), and optionally `captured_at` (UTC ISO 8601), `camera_id`, `temperature`, `humidity`, `moisture`. Success is HTTP 200 with `{"success":true,"filename":"…jpg","capture_id":"…uuid…","request_id":"…uuid…"}`. Do not put the token in a URL. Configure the firmware with the trusted CA and verify TLS. A token compiled into firmware is extractable and must be replaceable.
- **Manual capture:** Authenticated, CSRF-protected `POST /camera/capture` sends `{"action":"CAPTURE","request_id":"<uuid>"}` on `microgreen/box1/camera/commands` and returns `202` with state `requested`. `GET /camera/captures/{request_id}` reports `requested`, `capturing`, `uploaded`, or `failed`; it becomes `uploaded` only after the image and metadata have been saved. The backend listens on `microgreen/box1/camera/status` for status objects `{"request_id":"<uuid>","status":"capturing"}` or `{"request_id":"<uuid>","status":"failed"}`. Device firmware must publish these correlated states for progress/failure reporting. Missing response transitions to failed when the configured timeout elapses.
- **Scheduled capture:** Do not use Render's scheduler. After firmware is updated and verified, implement the three-per-day, eight-hour cadence locally on the ESP32-CAM using NTP. For each scheduled capture, the firmware should generate a UUID and upload it in the same `request_id` form field. Scheduled capture is not enabled by this backend change.
- **Device control:** Keep `ENABLE_DEVICE_COMMANDS=false` until database, broker, authorization role, and hardware safety behavior have all been verified. The scheduler remains separately gated and is rejected in public deployment mode.
