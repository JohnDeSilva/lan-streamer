/**
 * Dashboard, Libraries, Scan Monitor, SSE, and Running Logs UI.
 */
import { api } from "./api.js";
import { escapeHtml, parseScanProgressStep, resolveLogLevel, isLogLevelVisible } from "./logic.js";
import { appState, showAlert } from "./ui_state.js";

// -------------------------------------------------------------
// 1. Dashboard
// -------------------------------------------------------------
export async function loadDashboard() {
    try {
        const [health, libraries, seriesList, moviesList, jobs] = await Promise.all([
            api.getHealth(),
            api.getLibraries(),
            api.listSeries(),
            api.listMovies(),
            api.getScanJobs(1),
        ]);

        const healthEl = document.getElementById("healthStatus");
        healthEl.textContent = health.status === "ok" ? "Online" : "Degraded";
        healthEl.style.color = health.status === "ok" ? "var(--accent-green)" : "var(--accent-red)";

        const versionEl = document.getElementById("agentVersion");
        const dashboardVersionEl = document.getElementById("dashboardVersion");
        const formattedVersion = health.version
            ? (String(health.version).startsWith("v") ? String(health.version) : `v${health.version}`)
            : "";
        if (versionEl) {
            if (formattedVersion) {
                versionEl.textContent = formattedVersion;
                versionEl.style.display = "inline-block";
            } else {
                versionEl.textContent = "";
                versionEl.style.display = "none";
            }
        }
        if (dashboardVersionEl) {
            dashboardVersionEl.textContent = formattedVersion || "—";
        }

        document.getElementById("librariesCount").textContent = libraries.length;
        document.getElementById("seriesCount").textContent = seriesList.length;
        document.getElementById("moviesCount").textContent = moviesList.length;

        // Latest job
        const lastJobSummary = document.getElementById("lastJobSummary");
        if (jobs && jobs.length > 0) {
            const job = jobs[0];
            const stats = job.stats || {};
            lastJobSummary.innerHTML = `
                <div><strong>Status:</strong> <span class="status-tag status-${job.status}">${job.status}</span> &nbsp;|&nbsp;
                <strong>Pass:</strong> ${job.pass_number} &nbsp;|&nbsp;
                <strong>Finished:</strong> ${job.finished_at || "In progress"}</div>
                <div style="margin-top: 0.5rem; font-size: 0.85rem;">
                    Series: ${stats.series || 0}, Seasons: ${stats.seasons || 0}, Episodes: ${stats.episodes || 0}, Movies: ${stats.movies || 0}
                </div>
            `;
        } else {
            lastJobSummary.textContent = "No previous scan jobs found.";
        }

        // Table
        const tbody = document.querySelector("#dashboardLibrariesTable tbody");
        tbody.innerHTML = "";
        libraries.forEach((libraryItem) => {
            const counts = libraryItem.counts || {};
            const rootPaths = (libraryItem.root_paths && libraryItem.root_paths.length)
                ? libraryItem.root_paths
                : [libraryItem.root_path || ""];
            const rootsHtml = rootPaths.map((pathItem) => `<code>${escapeHtml(pathItem)}</code>`).join("<br>");
            const row = document.createElement("tr");
            row.innerHTML = `
                <td><strong>${escapeHtml(libraryItem.name)}</strong></td>
                <td><span class="status-tag status-${libraryItem.media_type === "movie" ? "done" : "running"}">${libraryItem.media_type.toUpperCase()}</span></td>
                <td>${rootsHtml}</td>
                <td>${libraryItem.media_type === "movie" ? (counts.movies || 0) : (counts.series || 0)}</td>
                <td>${libraryItem.media_type === "movie" ? (counts.media_files || 0) : (counts.episodes || 0)}</td>
            `;
            tbody.appendChild(row);
        });
    } catch (error) {
        showAlert(`Failed loading dashboard: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// 2. Libraries Management
// -------------------------------------------------------------
export async function loadLibraries() {
    try {
        const libraries = await api.getLibraries();
        const tbody = document.querySelector("#librariesTable tbody");
        tbody.innerHTML = "";

        libraries.forEach((libraryItem) => {
            const rootPaths = (libraryItem.root_paths && libraryItem.root_paths.length)
                ? libraryItem.root_paths
                : [libraryItem.root_path || ""];
            const rootsHtml = rootPaths.map((pathItem) => `<code>${escapeHtml(pathItem)}</code>`).join("<br>");
            const row = document.createElement("tr");
            row.innerHTML = `
                <td>${libraryItem.id}</td>
                <td><strong>${escapeHtml(libraryItem.name)}</strong></td>
                <td>${libraryItem.media_type.toUpperCase()}</td>
                <td>${rootsHtml}</td>
                <td>${libraryItem.enabled ? "✅" : "❌"}</td>
                <td>
                    <button class="btn btn-secondary btn-sm" data-action="scan" data-id="${libraryItem.id}">Scan</button>
                    <button class="btn btn-secondary btn-sm" data-action="edit" data-id="${libraryItem.id}">Edit</button>
                    <button class="btn btn-danger btn-sm" data-action="delete" data-id="${libraryItem.id}">Delete</button>
                </td>
            `;
            tbody.appendChild(row);
        });
    } catch (error) {
        showAlert(`Failed loading libraries: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// 3. Scan Monitor & SSE
// -------------------------------------------------------------
export async function loadScanMonitor() {
    try {
        const [libraries, status, jobs] = await Promise.all([
            api.getLibraries(),
            api.getScanStatus(),
            api.getScanJobs(15),
        ]);

        const select = document.getElementById("scanLibrarySelect");
        select.innerHTML = '<option value="">All Media Sources</option>';
        libraries.forEach((libraryItem) => {
            const option = document.createElement("option");
            option.value = libraryItem.id;
            option.textContent = `${libraryItem.name} (${libraryItem.media_type})`;
            select.appendChild(option);
        });

        renderScanStatus(status);
        renderScanJobs(jobs);
        initSSE();
    } catch (error) {
        showAlert(`Failed loading scan monitor: ${error.message}`, "error");
    }
}

export function renderScanStatus(status) {
    const isRunning = status.running !== null;
    const btnStart = document.getElementById("btnStartScan");
    const btnCancel = document.getElementById("btnCancelScan");
    const activeDiv = document.getElementById("activeScanStatus");
    const progressLabel = document.getElementById("scanProgressLabel");
    const progressBar = document.getElementById("scanProgressBar");

    btnStart.disabled = isRunning;
    btnCancel.disabled = !isRunning;
    activeDiv.style.display = isRunning ? "block" : "none";

    if (isRunning) {
        progressLabel.textContent = `Job #${status.running} in progress...`;
        progressBar.style.width = "60%";
    }
}

export function renderScanJobs(jobs) {
    const tbody = document.querySelector("#scanJobsTable tbody");
    tbody.innerHTML = "";
    jobs.forEach((job) => {
        const row = document.createElement("tr");
        const stats = job.stats ? JSON.stringify(job.stats) : "-";
        row.innerHTML = `
            <td>#${job.id}</td>
            <td>${job.library_id ? escapeHtml(String(job.library_id)) : "All"}</td>
            <td>Pass ${job.pass_number}</td>
            <td><span class="status-tag status-${job.status}">${job.status}</span></td>
            <td>${job.started_at ? new Date(job.started_at).toLocaleTimeString() : "-"}</td>
            <td>${job.finished_at ? new Date(job.finished_at).toLocaleTimeString() : "-"}</td>
            <td style="font-size: 0.8rem;"><code>${escapeHtml(stats)}</code></td>
        `;
        tbody.appendChild(row);
    });
}

export function renderRunningLogs() {
    const runningConsole = document.getElementById("runningLogConsole");
    if (!runningConsole) {
        return;
    }
    runningConsole.innerHTML = "";
    const logLevelSelect = document.getElementById("logLevelSelect");
    const selectedLogLevel = logLevelSelect ? logLevelSelect.value : "ALL";
    const visibleLogs = appState.recordedLogs.filter((logEntry) =>
        isLogLevelVisible(logEntry.level, selectedLogLevel)
    );
    if (visibleLogs.length === 0) {
        runningConsole.textContent = appState.recordedLogs.length === 0 ? "No logs recorded yet." : "No logs match the selected filter.";
        return;
    }
    visibleLogs.forEach((logEntry) => {
        const lineElement = document.createElement("div");
        lineElement.textContent = logEntry.text;
        runningConsole.appendChild(lineElement);
    });
    const autoScrollCheckbox = document.getElementById("chkAutoScrollLogs");
    if (!autoScrollCheckbox || autoScrollCheckbox.checked) {
        runningConsole.scrollTop = runningConsole.scrollHeight;
    }
}

export function appendLogLine(text, level = null) {
    const entryLogLevel = level || resolveLogLevel(text);
    appState.recordedLogs.push({ text: text, level: entryLogLevel });
    if (appState.recordedLogs.length > 500) {
        appState.recordedLogs.shift();
    }

    const logConsole = document.getElementById("logConsole");
    if (logConsole) {
        const line = document.createElement("div");
        line.textContent = text;
        logConsole.appendChild(line);
        logConsole.scrollTop = logConsole.scrollHeight;
    }
    const runningConsole = document.getElementById("runningLogConsole");
    if (runningConsole) {
        const logLevelSelect = document.getElementById("logLevelSelect");
        const selectedLogLevel = logLevelSelect ? logLevelSelect.value : "ALL";
        if (isLogLevelVisible(entryLogLevel, selectedLogLevel)) {
            if (
                runningConsole.textContent === "Waiting for logs..." ||
                runningConsole.textContent === "No logs recorded yet." ||
                runningConsole.textContent === "No logs match the selected filter."
            ) {
                runningConsole.textContent = "";
            }
            const line = document.createElement("div");
            line.textContent = text;
            runningConsole.appendChild(line);
            const autoScrollCheckbox = document.getElementById("chkAutoScrollLogs");
            if (!autoScrollCheckbox || autoScrollCheckbox.checked) {
                runningConsole.scrollTop = runningConsole.scrollHeight;
            }
        }
    }
}

export function initSSE() {
    if (appState.activeEventSource) {
        return;
    }
    appState.activeEventSource = new EventSource("/api/v1/events");

    appState.activeEventSource.addEventListener("scan.progress", (event) => {
        try {
            const progressLabel = document.getElementById("scanProgressLabel");
            const progressBar = document.getElementById("scanProgressBar");
            const step = parseScanProgressStep(event.data);
            if (step) {
                if (step.label !== null) {
                    progressLabel.textContent = step.label;
                }
                if (step.widthPercent !== null) {
                    progressBar.style.width = `${step.widthPercent}%`;
                }
            }
        } catch {
            // Ignore parse errors
        }
    });

    appState.activeEventSource.addEventListener("scan.log", (event) => {
        try {
            const payload = JSON.parse(event.data);
            const text = payload.line || payload.message || "";
            const level = payload.level || null;
            if (text) {
                appendLogLine(text, level);
            }
        } catch {
            // Ignore parse errors
        }
    });

    appState.activeEventSource.addEventListener("scan.finished", () => {
        renderScanStatus({ running: null });
        api.getScanJobs(15).then(renderScanJobs);
        if (appState.currentTab === "dashboard") {
            loadDashboard();
        }
        showAlert("Scan job finished successfully!", "success");
    });

    appState.activeEventSource.onerror = () => {
        // SSE disconnected, will retry automatically
    };
}

// -------------------------------------------------------------
// 4. Running Logs
// -------------------------------------------------------------
export async function loadLogs() {
    initSSE();
    try {
        const logs = await api.getLogs(300);
        appState.recordedLogs = [];
        logs.forEach((item) => {
            const text = item.line || item.message || "";
            if (text) {
                const entryLogLevel = item.level ? String(item.level).toUpperCase() : resolveLogLevel(text);
                appState.recordedLogs.push({ text: text, level: entryLogLevel });
            }
        });
        renderRunningLogs();
    } catch (error) {
        showAlert(`Failed loading logs: ${error.message}`, "error");
    }
}
