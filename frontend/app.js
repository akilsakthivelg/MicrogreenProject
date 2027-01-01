const configuredApiUrl = document.querySelector('meta[name="api-base-url"]')?.content.trim();
const API_BASE_URL = (configuredApiUrl || (window.location.protocol === "file:" ? "http://127.0.0.1:8000" : window.location.origin)).replace(/\/$/, "");
const API_ORIGIN = `${API_BASE_URL}`;
let csrfToken = null;
let refreshTimerIds = [];
let currentSession = null;

async function apiFetch(path, options = {}) {
    const headers = new Headers(options.headers || {});
    const method = (options.method || "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD" && csrfToken) {
        headers.set("X-CSRF-Token", csrfToken);
    }
    const response = await fetch(`${API_ORIGIN}${path}`, {
        ...options,
        method,
        headers,
        credentials: "include",
        cache: "no-store",
    });
    if (response.status === 401 && !path.startsWith("/auth/")) {
        showLogin("Your session has expired. Sign in again.");
    }
    return response;
}

function showLogin(message = "") {
    refreshTimerIds.forEach(timerId => clearInterval(timerId));
    refreshTimerIds = [];
    currentSession = null;
    document.getElementById("dashboard").hidden = true;
    document.getElementById("loginPanel").hidden = false;
    document.getElementById("loginMessage").textContent = message;
    csrfToken = null;
}

function showDashboard(session) {
    currentSession = session;
    document.getElementById("loginPanel").hidden = true;
    document.getElementById("dashboard").hidden = false;
    document.getElementById("aiRunActions").hidden = !session.can_run_ai;
    const buttons = document.querySelectorAll(".device-toggle");
    buttons.forEach(button => { button.disabled = !session.can_control; });
    loadDashboard();
    if (refreshTimerIds.length === 0) {
        refreshTimerIds = [
            setInterval(() => { loadSensors(); loadStatus(); }, 5000),
            setInterval(() => { loadSensorHistory(); loadCommandHistory(); loadCameraGallery(); loadAIInsights(); }, 15000),
        ];
    }
}

async function loadSession() {
    try {
        const response = await apiFetch("/auth/session");
        if (!response.ok) {
            await refreshCsrfToken();
            showLogin();
            return;
        }
        const session = await response.json();
        csrfToken = session.csrf_token;
        showDashboard(session);
    } catch (_) {
        showLogin("The dashboard could not reach its authentication service.");
    }
}

async function refreshCsrfToken() {
    const response = await apiFetch("/auth/csrf");
    if (!response.ok) throw new Error("Could not initialize secure login. Check the dashboard API URL.");
    const data = await response.json();
    csrfToken = data.csrf_token;
}

document.getElementById("loginForm").addEventListener("submit", async event => {
    event.preventDefault();
    const message = document.getElementById("loginMessage");
    const username = document.getElementById("loginUsername").value;
    const passwordInput = document.getElementById("loginPassword");
    const password = passwordInput.value;
    message.textContent = "Signing in...";
    try {
        if (!csrfToken) await refreshCsrfToken();
        const response = await apiFetch("/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, password }),
        });
        passwordInput.value = "";
        if (!response.ok) {
            csrfToken = null;
            const errorBody = await response.json().catch(() => ({}));
            message.textContent = response.status === 429
                ? "Too many attempts. Wait before trying again."
                : response.status === 401
                    ? "Sign in failed. Check your username and password."
                    : response.status === 403
                        ? errorBody.detail || "A sign-in security check rejected the request."
                        : "The sign-in request could not be processed.";
            return;
        }
        const session = await response.json();
        csrfToken = session.csrf_token;
        showDashboard(session);
    } catch (error) {
        passwordInput.value = "";
        message.textContent = error.message || "Sign in failed.";
    }
});

document.getElementById("logoutButton").addEventListener("click", async () => {
    try {
        await apiFetch("/auth/logout", { method: "POST" });
    } catch (error) {
        console.error("Sign out failed:", error);
    } finally {
        document.getElementById("latestCameraImage").removeAttribute("src");
        document.getElementById("cameraGallery").replaceChildren();
        showLogin("You have signed out.");
        try { await refreshCsrfToken(); } catch (_) { /* Login will retry on submit. */ }
    }
});

document.querySelectorAll(".device-toggle").forEach(button => {
    button.addEventListener("click", () => toggleDevice(button.dataset.device));
});

async function loadSensors() {
    try {
        const response = await apiFetch("/sensors");
        if (!response.ok) throw new Error("Sensor data is unavailable");
        const data = await response.json();
        document.getElementById("temperature").textContent = data.temperature !== null ? `${data.temperature} °C` : "-- °C";
        document.getElementById("humidity").textContent = data.humidity !== null ? `${data.humidity} %` : "-- %";
        document.getElementById("moisture").textContent = data.moisture !== null ? `${data.moisture} %` : "-- %";
    } catch (error) { console.error("Sensor error:", error); }
}

async function loadStatus() {
    try {
        const response = await apiFetch("/status");
        if (!response.ok) throw new Error("Device status is unavailable");
        const data = await response.json();
        const connection = document.getElementById("connectionStatus");
        connection.textContent = data.online === true ? "● ONLINE" : "● OFFLINE";
        connection.className = data.online === true ? "status online" : "status offline";
        for (const device of ["fan", "ventilation_fan", "peltier", "pump", "humidifier", "grow_light"]) {
            updateDeviceStatus(device, data[device]);
        }
    } catch (error) { console.error("Status error:", error); }
}

function updateDeviceStatus(device, isOn) {
    const element = document.getElementById(`${device}Status`);
    if (!element) return;
    element.textContent = isOn ? "ON" : "OFF";
    element.className = isOn ? "device-status on" : "device-status off";
}

async function toggleDevice(device) {
    try {
        const statusResponse = await apiFetch("/status");
        if (!statusResponse.ok) throw new Error("Status request failed");
        const status = await statusResponse.json();
        const response = await apiFetch("/commands", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ device, action: status[device] ? "OFF" : "ON" }),
        });
        if (!response.ok) throw new Error("Device control is disabled or not authorized");
        setTimeout(loadStatus, 500);
    } catch (error) {
        console.error("Command error:", error);
        alert(`Failed to control ${device}. ${error.message}`);
    }
}

function renderHistory(tableId, rows, columns, emptyText) {
    const table = document.getElementById(tableId);
    table.replaceChildren();
    if (!rows.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = columns.length;
        td.textContent = emptyText;
        tr.appendChild(td);
        table.appendChild(tr);
        return;
    }
    rows.forEach(row => {
        const tr = document.createElement("tr");
        columns.forEach(({ key, format }) => {
            const td = document.createElement("td");
            td.textContent = format ? format(row[key]) : String(row[key] ?? "-");
            tr.appendChild(td);
        });
        table.appendChild(tr);
    });
}

function formatTimestamp(timestamp) {
    return timestamp ? new Date(timestamp).toLocaleString() : "-";
}

async function loadSensorHistory() {
    try {
        const response = await apiFetch("/history/sensors?limit=10");
        if (!response.ok) throw new Error("Sensor history is unavailable");
        renderHistory("sensorHistory", await response.json(), [
            { key: "timestamp", format: formatTimestamp }, { key: "temperature", format: value => `${value ?? "-"} °C` },
            { key: "humidity", format: value => `${value ?? "-"} %` }, { key: "moisture", format: value => `${value ?? "-"} %` },
        ], "No sensor history available");
    } catch (error) { console.error("Sensor history error:", error); }
}

async function loadCommandHistory() {
    try {
        const response = await apiFetch("/history/commands?limit=10");
        if (!response.ok) throw new Error("Command history is unavailable");
        renderHistory("commandHistory", await response.json(), [
            { key: "timestamp", format: formatTimestamp }, { key: "device" }, { key: "action" },
            { key: "duration" }, { key: "source" },
        ], "No command history available");
    } catch (error) { console.error("Command history error:", error); }
}

async function loadAIInsights() {
    const container = document.getElementById("aiInsights");
    try {
        const response = await apiFetch("/ai/insights?limit=10");
        if (!response.ok) throw new Error("AI insights are unavailable");
        const rows = await response.json();
        container.replaceChildren();
        if (!rows.length) {
            const empty = document.createElement("p");
            empty.textContent = "No AI analysis yet. Scheduled analyses appear here after they run.";
            container.appendChild(empty);
            return;
        }
        rows.forEach(row => {
            const article = document.createElement("article");
            article.className = "ai-insight";
            const heading = document.createElement("h3");
            heading.textContent = `${row.analysis_type === "image" ? "Image analysis" : "Sensor analysis"} · ${formatTimestamp(row.created_at)}`;
            const result = document.createElement("p");
            result.className = "ai-insight-result";
            result.textContent = row.result || "No analysis text returned.";
            const sources = document.createElement("p");
            sources.className = "ai-insight-sources";
            sources.textContent = `Knowledge sources: ${(row.source_files || []).join(", ") || "none"}`;
            article.append(heading, result, sources);
            if (Array.isArray(row.recommendations)) {
                row.recommendations.forEach((recommendation, index) => {
                    if (!recommendation || typeof recommendation !== "object") return;
                    const proposal = document.createElement("div");
                    proposal.className = "ai-action-proposal";
                    const details = document.createElement("p");
                    const duration = recommendation.action === "ON"
                        ? ` for ${Number(recommendation.duration_seconds)} seconds`
                        : "";
                    details.textContent = `Proposed: ${recommendation.device} ${recommendation.action}${duration}. ${recommendation.rationale || ""} Confidence: ${Math.round(Number(recommendation.confidence || 0) * 100)}%.`;
                    proposal.appendChild(details);
                    if (currentSession?.can_approve_ai) {
                        const approve = document.createElement("button");
                        approve.type = "button";
                        approve.textContent = "Review and send command";
                        approve.addEventListener("click", () => approveAIRecommendation(row.id, index, recommendation, approve));
                        proposal.appendChild(approve);
                    } else {
                        const note = document.createElement("small");
                        note.textContent = "Proposal only; authenticated admin approval and the AI command gate are required to send it.";
                        proposal.appendChild(note);
                    }
                    article.appendChild(proposal);
                });
            }
            container.appendChild(article);
        });
    } catch (_) {
        container.textContent = "AI insights are temporarily unavailable.";
    }
}

async function approveAIRecommendation(insightId, index, recommendation, button) {
    const duration = recommendation.action === "ON" ? ` for ${recommendation.duration_seconds} seconds` : "";
    if (!window.confirm(`Send approved command: ${recommendation.device} ${recommendation.action}${duration}?\n\n${recommendation.rationale || "Review the current readings and plant first."}`)) return;
    button.disabled = true;
    try {
        const path = `/ai/insights/${encodeURIComponent(insightId)}/recommendations/${index}/approve`;
        const response = await apiFetch(path, { method: "POST" });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.detail || "The command was not sent.");
        button.textContent = "Command sent";
        await Promise.all([loadStatus(), loadCommandHistory()]);
    } catch (error) {
        button.disabled = false;
        alert(error.message || "The command was not sent.");
    }
}

async function runAIAnalysis(analysisType, button) {
    const status = document.getElementById("aiRunStatus");
    button.disabled = true;
    status.textContent = analysisType === "image"
        ? "Requesting a camera image, then analyzing it..."
        : "Analyzing recent sensor history...";
    try {
        const response = await apiFetch(`/ai/analyze/${analysisType}`, { method: "POST" });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.detail || "AI analysis could not be completed.");
        status.textContent = "Analysis completed.";
        await loadAIInsights();
    } catch (error) {
        status.textContent = error.message || "AI analysis could not be completed.";
    } finally {
        button.disabled = false;
    }
}

document.getElementById("runSensorAnalysis").addEventListener("click", event => {
    runAIAnalysis("sensor", event.currentTarget);
});
document.getElementById("runImageAnalysis").addEventListener("click", event => {
    runAIAnalysis("image", event.currentTarget);
});

async function loadCameraGallery() {
    const imageElement = document.getElementById("latestCameraImage");
    const gallery = document.getElementById("cameraGallery");
    const timestamp = document.getElementById("cameraTimestamp");
    try {
        const response = await apiFetch("/camera/history?limit=12");
        if (!response.ok) throw new Error("Camera gallery is unavailable");
        const data = await response.json();
        const captures = Array.isArray(data.images) ? data.images : [];
        gallery.replaceChildren();
        if (captures.length === 0) {
            imageElement.removeAttribute("src");
            timestamp.textContent = "Waiting for camera image...";
            const empty = document.createElement("p");
            empty.textContent = "No captures yet.";
            gallery.appendChild(empty);
            return;
        }

        const apiOrigin = new URL(API_ORIGIN).origin;
        captures.forEach((capture, index) => {
            if (typeof capture.url !== "string" || !capture.url.startsWith("/camera/images/")) return;
            const imageUrl = new URL(capture.url, API_ORIGIN);
            if (imageUrl.origin !== apiOrigin) return;
            const capturedAt = formatTimestamp(capture.captured_at);
            if (index === 0) {
                imageElement.src = imageUrl.toString();
                timestamp.textContent = `Captured ${capturedAt}`;
            }
            const figure = document.createElement("figure");
            const thumbnail = document.createElement("img");
            thumbnail.src = imageUrl.toString();
            thumbnail.alt = `Microgreen camera capture from ${capturedAt}`;
            const caption = document.createElement("figcaption");
            caption.textContent = capturedAt;
            figure.append(thumbnail, caption);
            gallery.appendChild(figure);
        });
    } catch (error) {
        timestamp.textContent = "Camera gallery is temporarily unavailable.";
        console.error("Camera gallery request failed.");
    }
}

async function pollCameraCapture(requestId, timeoutSeconds) {
    const deadline = Date.now() + timeoutSeconds * 1000 + 5000;
    while (Date.now() < deadline) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        const response = await apiFetch(`/camera/captures/${encodeURIComponent(requestId)}`);
        if (!response.ok) throw new Error("Could not check the camera request status.");
        const capture = await response.json();
        if (capture.status === "capturing") {
            document.getElementById("cameraCaptureStatus").textContent = "Camera is capturing the image...";
        } else if (capture.status === "uploaded") {
            document.getElementById("cameraCaptureStatus").textContent = "Image uploaded successfully.";
            await loadCameraGallery();
            return;
        } else if (capture.status === "failed") {
            throw new Error(capture.error || "The camera capture failed.");
        }
    }
    throw new Error("The camera did not confirm an image upload before the timeout.");
}

document.getElementById("cameraCaptureButton").addEventListener("click", async () => {
    const button = document.getElementById("cameraCaptureButton");
    const status = document.getElementById("cameraCaptureStatus");
    button.disabled = true;
    status.textContent = "Sending camera request...";
    try {
        const response = await apiFetch("/camera/capture", { method: "POST" });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.detail || "Camera capture could not be requested.");
        status.textContent = "Capture request is pending; waiting for the image upload...";
        await pollCameraCapture(payload.request_id, payload.timeout_seconds || 120);
    } catch (error) {
        status.textContent = error.message || "Camera capture failed.";
    } finally {
        button.disabled = false;
    }
});

async function loadDashboard() {
    await Promise.all([loadSensors(), loadStatus(), loadSensorHistory(), loadCommandHistory(), loadCameraGallery(), loadAIInsights()]);
}

loadSession();
