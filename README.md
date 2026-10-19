# GreenWaves

### IoT-Based Intelligent Microgreen Cultivation System

GreenWaves is a prototype for monitoring and managing a microgreen growing environment. The repository combines a FastAPI backend, a static browser dashboard, MQTT and MySQL integration code, camera upload and storage components, authentication, and a crop-focused knowledge base.

> **Status:** Prototype under development. The repository contains application components and offline tests; it does not include ESP32 or ESP32-CAM firmware. End-to-end hardware behavior and production deployment have not been established by this repository snapshot.

## Project overview

The intended system connects environmental sensing and device status to a dashboard, stores selected history in MySQL, and accepts images from an ESP32-CAM. MQTT ingestion, the scheduler, and device commands are separate, configurable features. They are disabled by default in the example configuration.

### Included in this repository

- A FastAPI application with authentication, health, sensor, status, history, command, and camera routes.
- A static HTML, CSS, and JavaScript dashboard. FastAPI does not serve the frontend files; host the dashboard separately.
- MQTT and MySQL client modules with environment-based configuration.
- A versioned initial MySQL schema migration. It has **not** been applied automatically.
- Camera upload authentication, upload validation, and local and S3-compatible storage adapters. Cloud storage is not configured here.
- Markdown crop, cultivation, safety, and evidence knowledge documents.
- Optional RAG modules and Muse API example scripts, with separate dependencies.
- Offline backend test modules. Their presence is not a claim that hardware or cloud integration has been tested.

### Not included or not verified

- ESP32 controller and ESP32-CAM firmware are absent from the committed repository.
- No end-to-end camera, sensor, actuator, or deployment workflow is verified here.
- The MySQL migration is provided for review; it must be applied deliberately to the intended database.
- The RAG example code is not exposed as a FastAPI analysis route and has not been validated as a cultivation recommendation system.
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
| Camera storage | Local adapter and optional S3-compatible adapter |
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

In a separate terminal, serve the static files over HTTP:

```powershell
cd frontend
python -m http.server 5500 --bind 127.0.0.1
```

Open `http://127.0.0.1:5500`. Set `CORS_ORIGINS` to that exact browser origin. The dashboard reads its non-secret API base URL from the `api-base-url` meta tag in `frontend/index.html`; update it if the API is hosted at a different address. The browser uses session cookies and CSRF protection for authenticated requests.

## API routes

The committed FastAPI application defines these routes:

| Method | Path | Access summary |
|---|---|---|
| `GET` | `/health` | Minimal health response |
| `GET` | `/auth/csrf` | CSRF token for the browser login flow |
| `POST` | `/auth/login` | Dashboard login |
| `GET` | `/auth/session` | Current session status |
| `POST` | `/auth/logout` | End dashboard session |
| `GET` | `/`, `/sensors`, `/status` | Dashboard-authenticated data |
| `GET` | `/history/sensors`, `/history/devices`, `/history/commands` | Dashboard-authenticated history |
| `POST` | `/commands` | Authenticated admin plus explicit device-command configuration |
| `POST` | `/camera/upload` | Separate camera-upload token |
| `GET` | `/camera/latest`, `/camera/history`, `/camera/images/{filename}` | Dashboard-authenticated image access |

Camera upload authentication does not grant access to dashboard routes. Device commands remain disabled unless `ENABLE_DEVICE_COMMANDS` is explicitly enabled and the required authorization and service configuration are satisfied. Scheduler startup is separately controlled and remains disabled by default.

## Optional RAG examples

The RAG dependencies are separate from the normal backend requirements. From `backend/`, install them only when working on those examples:

```powershell
python -m pip install -r requirements-rag.txt
```

The example scripts use `MODEL_API_KEY` and `META_BASE_URL` from local environment configuration; those optional variables are not included in the backend template. Never put model credentials in frontend code or firmware. `ingest_knowledge.py` builds a local ChromaDB index (default path: `backend/data/chroma_db`); the committed ignore rules do not explicitly exclude that directory, so review generated files before committing. The Muse example scripts can make external model API requests when run; they are not offline tests, and their behavior has not been validated for cultivation guidance.

## Offline tests

From `backend/`, the documented offline test command is:

```powershell
python -m unittest test_config test_api test_schema test_camera_storage test_auth
```

This README update did not run the tests. A test run does not establish MQTT, MySQL, cloud storage, camera firmware, or physical-device behavior.

## Security and deployment notes

- Never commit `.env`, service credentials, camera tokens, or model API keys.
- Use a unique high-entropy camera-upload token; firmware-embedded tokens may be extracted and must be revocable.
- Keep the object-storage bucket private. Image retrieval is served through the authenticated backend.
- Before public hosting, configure HTTPS and verify the camera firmware validates the backend certificate. Firmware is not present here, so its TLS behavior cannot be assessed from this repository.
- The migration at `backend/migrations/001_initial_history_schema.sql` has not been applied. Review it and confirm the target database before using it.
- Device commands and scheduler startup are not enabled by default. Do not enable them until hardware behavior has been reviewed and tested separately.
- Review [`backend/CLOUD_DEPLOYMENT.md`](backend/CLOUD_DEPLOYMENT.md) for the remaining cloud-hosting requirements.

## Contributing

Changes are welcome. Keep credentials out of source control, preserve the safety gates around device control, and document which tests or hardware workflows were actually run.

## License

No license file is included in this repository. No license has been specified.
