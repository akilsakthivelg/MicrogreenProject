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
ENABLE_MQTT_INGESTION=false
ENABLE_SCHEDULER=false
ENABLE_DEVICE_COMMANDS=false
CAMERA_STORAGE_BACKEND=local
```

Render sets `RENDER_EXTERNAL_HOSTNAME` automatically. Do not manually invent its value. Leave `CORS_ORIGINS` empty for the default `onrender.com` hostname. If you use a custom domain or later host an additional frontend on another origin, add that exact HTTPS origin to `CORS_ORIGINS`; do not use `*`.

The following can remain unset for the initial web-only deployment:

- MySQL variables, because `ENABLE_DATABASE=false`.
- MQTT variables, because `ENABLE_MQTT_INGESTION=false`.
- `CAMERA_UPLOAD_TOKEN`, unless camera uploads are intentionally being tested. Without it, camera upload fails closed. Local camera files are ephemeral on Render Free.

Keep the scheduler and device-command flags disabled. Authentication does not enable these integrations.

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
5. Confirm device controls are unavailable. Do not enable MQTT ingestion, the scheduler, or device commands as part of this deployment check.

The app uses secure cookies in public mode and retains its CSRF and exact-origin checks. If login fails, inspect Render logs for the reported login rejection stage, without logging or pasting passwords, hashes, cookies, or tokens.

## Render Free limitations

Render Free web services spin down after 15 minutes without inbound traffic and can take about a minute to start again. Render may restart a free service. Its filesystem is ephemeral: locally stored camera images disappear when the service restarts, redeploys, or spins down. Do not treat local camera storage as persistent. See [Render's Free instance limitations](https://render.com/docs/free).

This makes the free service useful for a prototype, but not dependable always-on control of cultivation hardware. The app also keeps sessions in process memory, so signing out, restart, or instance replacement clears them; keep a single instance.

## Later integrations

- **MySQL:** Choose a MySQL-compatible provider deliberately, then configure `ENABLE_DATABASE=true`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, and (for public TLS connections) `MYSQL_SSL_CA`. Review and apply the versioned schema migration separately. Render's free Postgres is not a drop-in replacement for this MySQL-specific code.
- **HiveMQ Cloud:** After separately validating broker TLS and credentials, configure `ENABLE_MQTT_INGESTION=true`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, and `MQTT_PASSWORD`. Test ingestion before considering commands.
- **Camera:** Render Free local storage is temporary. Before relying on images, choose private persistent object storage, configure the S3-compatible variables, set a unique high-entropy `CAMERA_UPLOAD_TOKEN` in Render, and update the ESP32-CAM uploader to send it in the expected header over HTTPS with certificate verification. Firmware and hardware behavior require separate review and testing.
- **Device control:** Keep `ENABLE_DEVICE_COMMANDS=false` until database, broker, authorization role, and hardware safety behavior have all been verified. The scheduler remains separately gated and is rejected in public deployment mode.
