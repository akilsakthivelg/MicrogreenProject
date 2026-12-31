# GreenWaves

### IoT-Based Intelligent Microgreen Cultivation System

GreenWaves is a prototype for monitoring and managing a microgreen growing environment. The repository combines a FastAPI backend, a static browser dashboard, MQTT and MySQL integration code, camera upload and storage components, authentication, and a crop-focused knowledge base.

> **Status:** Prototype under development. The repository contains application components and offline tests; it does not include ESP32 or ESP32-CAM firmware. End-to-end hardware behavior and production deployment have not been established by this repository snapshot.

## Project overview

The intended system connects environmental sensing and device status to a dashboard, stores selected history in MySQL, and accepts images from an ESP32-CAM. MQTT ingestion, the scheduler, and device commands are separate, configurable features. They are disabled by default in the example configuration.

### Included in this repository

- A FastAPI application with authentication, health, sensor, status, history, command, and camera routes.
- An HTML, CSS, and JavaScript dashboard served by FastAPI at `/`, `/style.css`, and `/app.js`. The login page and assets are public; application data and API routes remain protected.
- MQTT and MySQL client modules with environment-based configuration.
- A versioned initial MySQL schema migration. It has **not** been applied automatically.
- Authenticated camera capture/status APIs, a recent-image gallery, upload validation, private Supabase Storage with persistent PostgreSQL metadata, and local/S3-compatible development adapters.
- Markdown crop, cultivation, safety, and evidence knowledge documents.
- RAG analysis using the project knowledge files, Gemini-compatible inference, scheduled Supabase insight storage, and a dashboard insights panel. AI actuator proposals require a separate disabled-by-default gate and explicit authenticated admin approval.
- Offline backend test modules. Their presence is not a claim that hardware or cloud integration has been tested.

### Not included or not verified

- ESP32 controller and ESP32-CAM firmware are absent from the committed repository.
- No end-to-end camera, sensor, actuator, or deployment workflow is verified here.
- The MySQL migration is provided for review; it must be applied deliberately to the intended database.
- AI-generated cultivation guidance has not been validated as an agronomic recommendation system; it is advisory and must not control hardware.
- No production hosting, persistent cloud storage, or public deployment is configured.

## Architecture

```text
Sensors and actuators -- ESP32 firmware not included -- MQTT broker
                                                        |
                                                        v
                                               FastAPI backend
                                                |      |      |
                                              MySQL  Camera   REST API
                                                     storage    |
                                                               v
                                                    Static dashboard

ESP32-CAM firmware not included -- HTTPS upload --> FastAPI camera route

Knowledge documents --> optional local RAG components --> optional model API
```

This shows the intended system boundaries, not a claim that every connection has been exercised end to end.

## Technology

| Area | Repository components |
|---|---|
| Backend | Python, FastAPI, Uvicorn |
| Messaging | Paho MQTT client |
| History database | MySQL Connector/Python and SQL migration |
| Dashboard | HTML, CSS, JavaScript |
| Authentication | Session-based components and Argon2id password-hash validation |
| Camera storage | Private Supabase Storage and persistent capture metadata (manual SQL setup required); local/S3-compatible adapters also remain |
| Optional RAG | OpenAI-compatible client, ChromaDB, Markdown knowledge files |
| Tests | Python `unittest` modules |

## Repository layout

```text
.
├── backend/
│   ├── knowledge/                 # Cultivation and safety documents
│   ├── migrations/                # Versioned SQL schema
│   ├── .env.example               # Safe configuration template
│   ├── auth.py
│   ├── camera_auth.py
│   ├── camera_command.py
│   ├── camera_storage.py
│   ├── config.py
│   ├── database.py
│   ├── main.py                    # FastAPI application and routes
│   ├── mqtt_client.py
│   ├── rag_engine.py              # Optional RAG utilities
│   ├── requirements.txt           # Backend dependencies
│   ├── requirements-rag.txt       # Optional RAG dependencies
│   └── test_*.py                  # Offline test modules
├── frontend/
│   ├── app.js
│   ├── index.html
│   └── style.css
├── .gitignore
└── README.md
```

## Local setup

The commands below use Windows PowerShell. Run backend commands from `backend/`.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `backend/.env` locally before starting the application. At minimum, configure a dashboard username, an Argon2id password hash, and the exact dashboard origin in `CORS_ORIGINS`. The example file contains placeholders, not runnable credentials. Keep `.env` private and out of Git.

The example sets `PUBLIC_DEPLOYMENT=true` and leaves `ENABLE_DATABASE`, `ENABLE_MQTT_INGESTION`, `ENABLE_SCHEDULER`, and `ENABLE_DEVICE_COMMANDS` disabled. Web-only startup does not require MySQL or MQTT credentials. Keep those features disabled unless their separate configuration and safety requirements have been reviewed. See [`backend/CLOUD_DEPLOYMENT.md`](backend/CLOUD_DEPLOYMENT.md) for configuration details.

### Start the API

With the environment configured, from `backend/`:

```powershell
uvicorn main:app --host 127.0.0.1 --port 8000
```

This binds the development server to loopback. The API health check is `GET /health`. Do not expose the development server publicly; production requires HTTPS, a reviewed authentication setup, restrictive CORS, and private persistent storage.

### Serve the dashboard

The FastAPI app serves the dashboard from the repository's `frontend/` directory. With the backend running, open:

`http://127.0.0.1:8000/`

For split frontend/backend development, the static files may still be hosted separately. Set `CORS_ORIGINS` to the exact browser origin and set the non-secret `api-base-url` meta tag in `frontend/index.html` to the API origin. The browser uses session cookies and CSRF protection for authenticated requests.

## Railway deployment preparation

For a first Render Free web-only deployment, see [`DEPLOYMENT.md`](DEPLOYMENT.md). The guide keeps MQTT ingestion, the scheduler, and device commands disabled.

The repository is structured so a Railway service can build from the repository root and serve both the dashboard and API from one origin. These settings are deployment instructions, not evidence that a Railway deployment has been configured or tested:

1. Set the service **Root Directory** to `/` so both `backend/` and `frontend/` are available to the build and runtime.
2. Leave the custom build command empty so Railpack detects the root `requirements.txt` and installs the Python runtime and dependencies from it. This root file is the canonical runtime dependency list; `backend/requirements.txt` includes it for backend-local installs.
3. Set the start command to `cd backend && uvicorn main:app --host 0.0.0.0 --port $PORT`.
4. Set the health check path to `/health`. The app adds the HTTPS origin from Railway's runtime-provided `RAILWAY_PUBLIC_DOMAIN` to its origin allowlist for same-origin dashboard requests. Set `CORS_ORIGINS` only for any additional, separately hosted frontend origins. Keep database, MQTT ingestion, scheduler, and device-command flags disabled for the initial web-only deployment.
5. Configure a unique dashboard username, an accepted Argon2id password hash, and other required secrets through Railway's variable/secret settings. Do not add `.env` or secret values to Git.
6. Use one backend instance until sessions are moved to shared storage. Configure private persistent camera storage before relying on uploaded images; local disk may be ephemeral.

Railway supplies the `PORT` value to the start command. Review [`backend/CLOUD_DEPLOYMENT.md`](backend/CLOUD_DEPLOYMENT.md) for authentication, storage, and remaining security requirements. No Railway service configuration or deployment status is included in this repository.

## API routes

The committed FastAPI application defines these routes:

| Method | Path | Access summary |
|---|---|---|
| `GET` | `/health` | Minimal health response |
| `GET` | `/auth/csrf` | CSRF token for the browser login flow |
| `POST` | `/auth/login` | Dashboard login |
| `GET` | `/auth/session` | Current session status |
| `POST` | `/auth/logout` | End dashboard session |
| `GET` | `/` | Public dashboard shell; login required for application data |
| `GET` | `/style.css`, `/app.js` | Public dashboard assets |
| `GET` | `/sensors`, `/status` | Dashboard-authenticated data |
| `GET` | `/history/sensors`, `/history/devices`, `/history/commands` | Dashboard-authenticated history |
| `GET` | `/ai/insights` | Dashboard-authenticated advisory analysis history |
| `POST` | `/commands` | Authenticated admin plus explicit device-command configuration |
| `POST` | `/camera/upload` | Separate camera-upload token |
| `GET` | `/camera/latest`, `/camera/history`, `/camera/images/{filename}` | Dashboard-authenticated image access |

Camera upload authentication does not grant access to dashboard routes. Device commands remain disabled unless `ENABLE_DEVICE_COMMANDS` is explicitly enabled and the required authorization and service configuration are satisfied. AI proposals do not execute automatically; AI command approvals are separately disabled by default and require a bench-tested duration cap.

## RAG analysis

RAG dependencies are part of the root runtime requirements. From `backend/`, the convenience include can install the same canonical list:

```powershell
python -m pip install -r requirements-rag.txt
```

RAG analysis uses the Markdown files under `backend/knowledge`, a local ChromaDB index, and the Gemini API. `MODEL_API_KEY` is backend-only; the frontend never receives it. Sensor readings and camera images are sent to Google when analysis runs. The index is generated during deployment and `backend/data/chroma_db/` is ignored by Git. AI output can be wrong; proposed commands require an authenticated admin approval and remain disabled until a duration cap is configured. See [`backend/CLOUD_DEPLOYMENT.md`](backend/CLOUD_DEPLOYMENT.md) for Render setup and scheduling limitations.

## Offline tests

From `backend/`, the documented offline test command is:

```powershell
python -m unittest test_config test_api test_schema test_camera_storage test_camera_capture test_mqtt_camera test_supabase_camera test_auth
```

These tests use dummy configuration and mocked service adapters; they do not contact MQTT, MySQL, Supabase, or hardware. Passing offline tests does not establish cloud configuration or camera-firmware behavior.

## Security and deployment notes

- Never commit `.env`, service credentials, camera tokens, or model API keys.
- Use a unique high-entropy camera-upload token; firmware-embedded tokens may be extracted and must be revocable.
- Keep the object-storage bucket private. Image retrieval is served through the authenticated backend.
- Before public hosting, configure HTTPS and verify the camera firmware validates the backend certificate. Firmware is not present here, so its TLS behavior cannot be assessed from this repository.
- The migrations at `backend/migrations/001_initial_history_schema.sql` and `backend/migrations/002_camera_captures.sql` are manual and have not been applied. Review each against its target database before using it.
- Device commands and scheduler startup are not enabled by default. Do not enable them until hardware behavior has been reviewed and tested separately.
- Review [`backend/CLOUD_DEPLOYMENT.md`](backend/CLOUD_DEPLOYMENT.md) for the remaining cloud-hosting requirements.

## Contributing

Changes are welcome. Keep credentials out of source control, preserve the safety gates around device control, and document which tests or hardware workflows were actually run.

## License

No license file is included in this repository. No license has been specified.
