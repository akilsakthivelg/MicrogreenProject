const configuredApiUrl = document.querySelector('meta[name="api-base-url"]')?.content.trim();
const API_BASE_URL = (configuredApiUrl || (window.location.protocol === "file:" ? "http://127.0.0.1:8000" : window.location.origin)).replace(/\/$/, "");
const API_ORIGIN = `${API_BASE_URL}`;
let csrfToken = null;
let cameraObjectUrl = null;
let refreshTimersStarted = false;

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
    document.getElementById("dashboard").hidden = true;
    document.getElementById("loginPanel").hidden = false;
    document.getElementById("loginMessage").textContent = message;
    csrfToken = null;
}

function showDashboard(session) {
    document.getElementById("loginPanel").hidden = true;
    document.getElementById("dashboard").hidden = false;
    const buttons = document.querySelectorAll(".device-toggle");
    buttons.forEach(button => { button.disabled = !session.can_control; });
    loadDashboard();
    if (!refreshTimersStarted) {
        refreshTimersStarted = true;
        setInterval(() => { loadSensors(); loadStatus(); updateCameraImage(); }, 5000);
        setInterval(() => { loadSensorHistory(); loadCommandHistory(); }, 15000);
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
        if (cameraObjectUrl) URL.revokeObjectURL(cameraObjectUrl);
        cameraObjectUrl = null;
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

async function updateCameraImage() {
    try {
        const response = await apiFetch("/camera/latest");
        if (!response.ok) throw new Error("Camera image is unavailable");
        const image = await response.blob();
        const imageElement = document.getElementById("latestCameraImage");
        if (cameraObjectUrl) URL.revokeObjectURL(cameraObjectUrl);
        cameraObjectUrl = URL.createObjectURL(image);
        imageElement.src = cameraObjectUrl;
        document.getElementById("cameraTimestamp").textContent = `Updated ${new Date().toLocaleString()}`;
    } catch (error) { console.error("Camera image error:", error); }
}

async function loadDashboard() {
    await Promise.all([loadSensors(), loadStatus(), loadSensorHistory(), loadCommandHistory(), updateCameraImage()]);
}

loadSession();
