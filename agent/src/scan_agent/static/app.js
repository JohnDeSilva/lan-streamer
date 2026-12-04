/**
 * Main Single Page Application controller for LAN Streamer Scan Agent.
 */
import { api } from "./api.js";
import { escapeHtml, getPosterUrl, debounce, parseScanProgressStep, buildBrowseParams, filterLibrariesForBrowseType, matchEpisodesSequentially, buildManualMappingPayload, resolveLogLevel, isLogLevelVisible, filterSeriesWithEpisodes, getSeriesWatchedStats, getSeasonWatchedStats, isMediaWatched, filterAndSortMalResults } from "./logic.js";


// State
let currentTab = "dashboard";
let currentBrowseType = "series";
let activeEventSource = null;
let currentDetailItem = null;
let renameTargetItem = null;
let tmdbTargetItem = null;
let browseLibrariesCache = null;
let manualMapperCurrentSeries = null;
let manualMapperLocalFiles = [];
let manualMapperLoadedEntries = [];
let manualMapperSelectedTmdbIdentifier = null;
let manualMapperSelectedTmdbTitle = "";
let recordedLogs = [];


// Helpers
function showAlert(message, type = "success", duration = 4000) {
    const alertBox = document.getElementById("globalAlert");
    alertBox.className = `alert alert-${type}`;
    alertBox.textContent = message;
    alertBox.style.display = "block";
    if (duration > 0) {
        setTimeout(() => {
            alertBox.style.display = "none";
        }, duration);
    }
}

function openModal(modalId) {
    const modal = document.getElementById(modalId);
    if (modal) {
        modal.classList.add("open");
    }
}

function closeModal(modalId) {
    if (modalId === "videoPlayerModal") {
        stopVideoPlayer();
    }
    const modal = document.getElementById(modalId);
    if (modal) {
        modal.classList.remove("open");
    }
}

// Tab Switching
function switchTab(tabName) {
    currentTab = tabName;
    const activeNavTab = tabName === "media-detail" ? "browse" : tabName;
    document.querySelectorAll(".nav-tab").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.tab === activeNavTab);
    });
    document.querySelectorAll(".tab-pane").forEach((pane) => {
        pane.classList.toggle("active", pane.id === `tab-${tabName}`);
    });

    if (tabName === "dashboard") {
        loadDashboard();
    } else if (tabName === "libraries") {
        loadLibraries();
    } else if (tabName === "scan") {
        loadScanMonitor();
    } else if (tabName === "logs") {
        loadLogs();
    } else if (tabName === "browse") {
        loadBrowse();
    } else if (tabName === "config") {
        loadConfig();
    } else if (tabName === "database") {
        loadDatabaseTab();
    }
}

// -------------------------------------------------------------
// 1. Dashboard
// -------------------------------------------------------------
async function loadDashboard() {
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
async function loadLibraries() {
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
async function loadScanMonitor() {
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

function renderScanStatus(status) {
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

function renderScanJobs(jobs) {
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

function renderRunningLogs() {
    const runningConsole = document.getElementById("runningLogConsole");
    if (!runningConsole) {
        return;
    }
    runningConsole.innerHTML = "";
    const logLevelSelect = document.getElementById("logLevelSelect");
    const selectedLogLevel = logLevelSelect ? logLevelSelect.value : "ALL";
    const visibleLogs = recordedLogs.filter((logEntry) =>
        isLogLevelVisible(logEntry.level, selectedLogLevel)
    );
    if (visibleLogs.length === 0) {
        runningConsole.textContent = recordedLogs.length === 0 ? "No logs recorded yet." : "No logs match the selected filter.";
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

function appendLogLine(text, level = null) {
    const entryLogLevel = level || resolveLogLevel(text);
    recordedLogs.push({ text: text, level: entryLogLevel });
    if (recordedLogs.length > 500) {
        recordedLogs.shift();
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

function initSSE() {
    if (activeEventSource) {
        return;
    }
    activeEventSource = new EventSource("/api/v1/events");

    activeEventSource.addEventListener("scan.progress", (event) => {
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

    activeEventSource.addEventListener("scan.log", (event) => {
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

    activeEventSource.addEventListener("scan.finished", () => {
        renderScanStatus({ running: null });
        api.getScanJobs(15).then(renderScanJobs);
        if (currentTab === "dashboard") {
            loadDashboard();
        }
        showAlert("Scan job finished successfully!", "success");
    });

    activeEventSource.onerror = () => {
        // SSE disconnected, will retry automatically
    };
}

// -------------------------------------------------------------
// 4. Running Logs
// -------------------------------------------------------------
async function loadLogs() {
    initSSE();
    try {
        const logs = await api.getLogs(300);
        recordedLogs = [];
        logs.forEach((item) => {
            const text = item.line || item.message || "";
            if (text) {
                const entryLogLevel = item.level ? String(item.level).toUpperCase() : resolveLogLevel(text);
                recordedLogs.push({ text: text, level: entryLogLevel });
            }
        });
        renderRunningLogs();
    } catch (error) {
        showAlert(`Failed loading logs: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// 5. Browse (Series, Movies & Anime)
// -------------------------------------------------------------
async function populateBrowseLibraries() {
    const selectElement = document.getElementById("browseLibrary");
    if (!selectElement) return;
    try {
        if (browseLibrariesCache === null) {
            browseLibrariesCache = await api.getLibraries();
        }
        const previousSelectedValue = selectElement.value;
        const matchingLibraries = filterLibrariesForBrowseType(browseLibrariesCache, currentBrowseType);
        selectElement.innerHTML = '<option value="">All Libraries</option>';
        let preservedSelection = false;
        matchingLibraries.forEach((libraryItem) => {
            const optionElement = document.createElement("option");
            optionElement.value = String(libraryItem.id);
            optionElement.textContent = `${libraryItem.name} (${libraryItem.media_type})`;
            if (String(libraryItem.id) === previousSelectedValue) {
                optionElement.selected = true;
                preservedSelection = true;
            }
            selectElement.appendChild(optionElement);
        });
        if (!preservedSelection && previousSelectedValue) {
            selectElement.value = "";
        }
    } catch {
        // Ignore failure to load libraries
    }
}

async function loadBrowse() {
    await populateBrowseLibraries();
    try {
        const query = document.getElementById("browseSearch").value.trim();
        const librarySelect = document.getElementById("browseLibrary");
        const libraryIdentifier = librarySelect ? librarySelect.value : "";
        const watchStatusSelect = document.getElementById("browseWatchStatus");
        const watchStatus = watchStatusSelect ? watchStatusSelect.value : "";
        const sort = document.getElementById("browseSort").value;
        const grid = document.getElementById("mediaGrid");
        const collectionsPanel = document.getElementById("collectionsPanel");
        const filtersRow = document.getElementById("browseFiltersRow");

        if (currentBrowseType === "collections") {
            if (filtersRow) filtersRow.style.display = "none";
            if (grid) grid.style.display = "none";
            if (collectionsPanel) collectionsPanel.style.display = "block";
            await loadCollectionsView();
            return;
        }

        if (filtersRow) filtersRow.style.display = "";
        if (grid) grid.style.display = "";
        if (collectionsPanel) collectionsPanel.style.display = "none";

        grid.innerHTML = '<div style="color: var(--text-secondary); padding: 1rem;">Loading media...</div>';

        if (currentBrowseType === "series" || currentBrowseType === "anime") {
            const parameters = buildBrowseParams(currentBrowseType, query, libraryIdentifier, sort, watchStatus);
            const items = await api.listSeries(parameters);
            grid.innerHTML = "";
            const filteredItems = filterSeriesWithEpisodes(items);
            if (filteredItems.length === 0) {
                const label = currentBrowseType === "anime" ? "anime" : "TV series";
                grid.innerHTML = `<div style="color: var(--text-secondary); padding: 1rem;">No ${label} found. Run a library scan!</div>`;
                return;
            }
            filteredItems.forEach((item) => {
                const card = document.createElement("div");
                card.className = "media-card";
                const posterUrl = getPosterUrl(item.poster_path);
                const seriesStats = getSeriesWatchedStats(item);
                const badgeHtml = seriesStats.isWatched
                    ? '<span class="badge badge-success poster-badge">Watched</span>'
                    : (seriesStats.watchedEpisodes > 0
                        ? `<span class="badge badge-info poster-badge">${seriesStats.watchedEpisodes}/${seriesStats.totalEpisodes}</span>`
                        : "");
                card.innerHTML = `
                    <div class="media-poster">
                        ${posterUrl ? `<img src="${posterUrl}" style="width: 100%; height: 100%; object-fit: cover;" alt="poster">` : "No Poster"}
                        ${badgeHtml}
                    </div>
                    <div class="media-info">
                        <div class="media-title">${escapeHtml(item.name || item.folder_name)}</div>
                        <div class="media-sub">${item.year ? item.year : ""} • ${item.seasons ? item.seasons.length : 0} Seasons</div>
                    </div>
                `;
                card.onclick = () => showSeriesDetail(item.id);
                grid.appendChild(card);
            });
        } else if (currentBrowseType === "movie") {
            const parameters = buildBrowseParams(currentBrowseType, query, libraryIdentifier, sort, watchStatus);
            const items = await api.listMovies(parameters);
            grid.innerHTML = "";
            if (items.length === 0) {
                grid.innerHTML = '<div style="color: var(--text-secondary); padding: 1rem;">No movies found. Run a library scan!</div>';
                return;
            }
            items.forEach((item) => {
                const card = document.createElement("div");
                card.className = "media-card";
                const posterUrl = getPosterUrl(item.poster_path);
                const badgeHtml = item.watched
                    ? '<span class="badge badge-success poster-badge">Watched</span>'
                    : "";
                card.innerHTML = `
                    <div class="media-poster">
                        ${posterUrl ? `<img src="${posterUrl}" style="width: 100%; height: 100%; object-fit: cover;" alt="poster">` : "No Poster"}
                        ${badgeHtml}
                    </div>
                    <div class="media-info">
                        <div class="media-title">${escapeHtml(item.name || item.folder_name)}</div>
                        <div class="media-sub">${item.year ? item.year : ""} ${item.runtime_seconds ? `• ${Math.round(item.runtime_seconds / 60)}m` : ""}</div>
                    </div>
                `;
                card.onclick = () => showMovieDetail(item.id);
                grid.appendChild(card);
            });
        }
    } catch (error) {
        showAlert(`Failed loading browse items: ${error.message}`, "error");
    }
}

async function loadCollectionsView() {
    const container = document.getElementById("collectionsList");
    if (!container) return;
    container.innerHTML = '<div style="color: var(--text-secondary); padding: 1rem;">Loading collections...</div>';
    try {
        const [collectionsResp, movies] = await Promise.all([
            api.listCollections(),
            api.listMovies({ sort: "name" }),
        ]);
        const customCollections = Array.isArray(collectionsResp?.collections)
            ? collectionsResp.collections
            : [];
        const movieList = Array.isArray(movies) ? movies : [];

        const moviesByName = new Map();
        const tmdbCollectionsMap = new Map();
        movieList.forEach((movie) => {
            const title = (movie.name || movie.folder_name || "").trim();
            if (title) moviesByName.set(title.toLowerCase(), movie);
            const tmdbCollection = (movie.collection_name || "").trim();
            if (tmdbCollection) {
                const key = tmdbCollection.toLowerCase();
                if (!tmdbCollectionsMap.has(key)) {
                    tmdbCollectionsMap.set(key, { name: tmdbCollection, movies: [] });
                }
                tmdbCollectionsMap.get(key).movies.push(movie);
            }
        });

        let html = "";

        html += '<h3 style="margin: 0 0 0.75rem 0;">Custom Collections</h3>';
        if (customCollections.length === 0) {
            html += '<div style="color: var(--text-secondary); margin-bottom: 1.5rem;">No custom collections yet. Create one above!</div>';
        } else {
            html += '<div style="display: grid; gap: 0.75rem; margin-bottom: 1.5rem;">';
            customCollections.forEach((collection) => {
                const memberNames = Array.isArray(collection.movie_names) ? collection.movie_names : [];
                const memberChips = memberNames.length > 0
                    ? memberNames.map((name) => {
                        const matchedMovie = moviesByName.get(String(name).toLowerCase());
                        return matchedMovie
                            ? `<button type="button" class="btn btn-secondary btn-xs btn-collection-movie" data-movie-id="${matchedMovie.id}">${escapeHtml(name)}</button>`
                            : `<span class="badge">${escapeHtml(name)}</span>`;
                    }).join(" ")
                    : '<span style="color: var(--text-muted); font-size: 0.85rem;">No movies assigned</span>';
                html += `
                    <div class="card" style="padding: 0.9rem 1rem; margin: 0;">
                        <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 0.75rem; flex-wrap: wrap;">
                            <div>
                                <strong>${escapeHtml(collection.name)}</strong>
                                <span class="badge badge-info" style="margin-left: 0.5rem;">${memberNames.length} movie${memberNames.length === 1 ? "" : "s"}</span>
                                ${collection.overview ? `<div style="color: var(--text-secondary); font-size: 0.85rem; margin-top: 0.25rem;">${escapeHtml(collection.overview)}</div>` : ""}
                            </div>
                            <button type="button" class="btn btn-danger btn-xs btn-delete-collection" data-collection-id="${collection.id}" data-collection-name="${escapeHtml(collection.name)}">Delete</button>
                        </div>
                        <div style="margin-top: 0.65rem; display: flex; gap: 0.4rem; flex-wrap: wrap;">${memberChips}</div>
                    </div>
                `;
            });
            html += "</div>";
        }

        const tmdbCollections = Array.from(tmdbCollectionsMap.values()).sort((a, b) =>
            a.name.localeCompare(b.name)
        );
        html += '<h3 style="margin: 0 0 0.75rem 0;">TMDB Collections</h3>';
        if (tmdbCollections.length === 0) {
            html += '<div style="color: var(--text-secondary);">No TMDB movie collections found.</div>';
        } else {
            html += '<div style="display: grid; gap: 0.75rem;">';
            tmdbCollections.forEach((collection) => {
                const memberChips = collection.movies.map((movie) =>
                    `<button type="button" class="btn btn-secondary btn-xs btn-collection-movie" data-movie-id="${movie.id}">${escapeHtml(movie.name || movie.folder_name)}</button>`
                ).join(" ");
                html += `
                    <div class="card" style="padding: 0.9rem 1rem; margin: 0;">
                        <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;">
                            <strong>${escapeHtml(collection.name)}</strong>
                            <span class="badge badge-info">${collection.movies.length} movie${collection.movies.length === 1 ? "" : "s"}</span>
                        </div>
                        <div style="margin-top: 0.65rem; display: flex; gap: 0.4rem; flex-wrap: wrap;">${memberChips}</div>
                    </div>
                `;
            });
            html += "</div>";
        }

        container.innerHTML = html;

        container.querySelectorAll(".btn-collection-movie").forEach((btn) => {
            btn.onclick = () => {
                const movieId = Number(btn.getAttribute("data-movie-id"));
                if (movieId) showMovieDetail(movieId);
            };
        });

        container.querySelectorAll(".btn-delete-collection").forEach((btn) => {
            btn.onclick = async () => {
                const collectionId = Number(btn.getAttribute("data-collection-id"));
                const collectionName = btn.getAttribute("data-collection-name") || "collection";
                if (!collectionId) return;
                try {
                    await api.deleteCollection(collectionId);
                    showAlert(`Deleted custom collection '${collectionName}'`);
                    await loadCollectionsView();
                } catch (error) {
                    showAlert(`Failed deleting collection: ${error.message}`, "error");
                }
            };
        });
    } catch (error) {
        container.innerHTML = `<div style="color: var(--danger); padding: 1rem;">Failed loading collections: ${escapeHtml(error.message)}</div>`;
    }
}

async function showSeriesDetail(seriesId) {
    try {
        const item = await api.getSeriesDetail(seriesId);
        currentDetailItem = { ...item, mediaType: "series" };
        document.getElementById("detailTitle").textContent = item.name || item.folder_name;

        const seriesStats = getSeriesWatchedStats(item);

        let seasonsHtml = "";
        (item.seasons || []).forEach((season) => {
            const seasonStats = getSeasonWatchedStats(season);
            let episodesRows = "";
            (season.episodes || []).forEach((episode) => {
                const versionEntries = Array.isArray(episode.versions) ? episode.versions : [];
                const versions = versionEntries.length > 0
                    ? versionEntries
                        .map((v) => `${escapeHtml(v.resolution || "")} ${escapeHtml(v.codec || "")} (${escapeHtml(v.path || "")})`.trim())
                        .join("<br>")
                    : (episode.path ? escapeHtml(episode.path) : "");
                episodesRows += `
                    <tr>
                        <td>E${episode.episode_number}</td>
                        <td><strong>${escapeHtml(episode.name || "")}</strong></td>
                        <td>${episode.air_date || "-"}</td>
                        <td>${episode.runtime_seconds ? Math.round(episode.runtime_seconds / 60) + "m" : "-"}</td>
                        <td>
                            <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;">
                                <span>${episode.watched ? "✅ Watched" : "Unwatched"}</span>
                                ${episode.myanimelist_anime_id ? `<span class="badge badge-info">MAL: ${episode.myanimelist_anime_id}${episode.myanimelist_episode_number ? ` #${episode.myanimelist_episode_number}` : ""}</span>` : ""}
                                <button class="btn btn-primary btn-xs btn-play-episode" data-season-id="${season.id}" data-episode-id="${episode.id}">▶ Play</button>
                                <button class="btn btn-secondary btn-xs btn-match-episode-mal" data-season-id="${season.id}" data-episode-id="${episode.id}">Match MAL</button>
                                <button class="btn btn-secondary btn-xs btn-search-episode-subtitles" data-season-id="${season.id}" data-episode-id="${episode.id}">Subtitles</button>
                                <button class="btn btn-secondary btn-xs btn-toggle-episode-watched" data-episode-id="${episode.id}" data-watched="${episode.watched ? 'true' : 'false'}">
                                    ${episode.watched ? "Mark Unwatched" : "Mark Watched"}
                                </button>
                            </div>
                        </td>
                        <td style="font-size: 0.8rem;">${versions || "<em>No files</em>"}</td>
                    </tr>
                `;
            });

            seasonsHtml += `
                <div style="margin-top: 1.5rem;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 0.5rem; flex-wrap: wrap; gap: 0.5rem;">
                        <h4 style="margin: 0;">${escapeHtml(season.name || "Season " + season.season_number)}</h4>
                        <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;">
                            ${season.myanimelist_id ? `<span class="badge badge-info">MAL: ${season.myanimelist_id}</span>` : ""}
                            <span class="badge ${seasonStats.isWatched ? 'badge-success' : (seasonStats.watchedEpisodes > 0 ? 'badge-info' : '')}">${seasonStats.watchedEpisodes}/${seasonStats.totalEpisodes} Watched</span>
                            <button class="btn btn-secondary btn-xs btn-match-season-mal" data-season-id="${season.id}">Match MAL</button>
                            <button class="btn btn-secondary btn-xs btn-toggle-season-watched" data-season-id="${season.id}" data-watched="${seasonStats.isWatched ? 'true' : 'false'}">
                                ${seasonStats.isWatched ? "Mark Season as Unwatched" : "Mark Season as Watched"}
                            </button>
                        </div>
                    </div>
                    <div class="table-container" style="margin-top: 0.5rem;">
                        <table>
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Title</th>
                                    <th>Air Date</th>
                                    <th>Runtime</th>
                                    <th>State</th>
                                    <th>Files / Versions</th>
                                </tr>
                            </thead>
                            <tbody>${episodesRows || '<tr><td colspan="6">No episodes</td></tr>'}</tbody>
                        </table>
                    </div>
                </div>
            `;
        });

        document.getElementById("detailContent").innerHTML = `
            <div style="display: flex; gap: 1.5rem; margin-bottom: 1.5rem;">
                <div style="width: 140px; height: 210px; background: var(--bg-tertiary); flex-shrink: 0; border-radius: var(--radius-md); overflow: hidden;">
                    ${item.poster_path ? `<img src="${getPosterUrl(item.poster_path)}" style="width: 100%; height: 100%; object-fit: cover;" alt="poster">` : ""}
                </div>
                <div>
                    <h3>${escapeHtml(item.name || item.folder_name)}</h3>
                    <p style="color: var(--text-secondary); margin: 0.5rem 0;">${escapeHtml(item.overview || "No overview available.")}</p>
                    <div style="font-size: 0.85rem; color: var(--text-muted);">
                        TMDB ID: <code>${item.tmdb_identifier || "Unmatched"}</code> • Path: <code>${item.path || ""}</code> • State: <strong>${seriesStats.isWatched ? "Watched" : `${seriesStats.watchedEpisodes}/${seriesStats.totalEpisodes} Watched`}</strong>
                    </div>
                    <div style="margin-top: 1rem; display: flex; gap: 0.75rem; flex-wrap: wrap;">
                        <button id="btnToggleSeriesWatched" class="btn btn-secondary btn-sm">${seriesStats.isWatched ? "Mark Series as Unwatched" : "Mark Series as Watched"}</button>
                        <button id="btnOpenTmdbMatch" class="btn btn-secondary btn-sm">Match TMDB</button>
                        <button id="btnOpenRename" class="btn btn-secondary btn-sm">Rename Files</button>
                        <button id="btnOpenManualMapper" class="btn btn-secondary btn-sm">Manual Map</button>
                    </div>
                </div>
            </div>
            ${seasonsHtml}
        `;

        document.getElementById("btnToggleSeriesWatched").onclick = async () => {
            try {
                await api.markWatched("series", item.id, !seriesStats.isWatched);
                showAlert(`Series marked as ${!seriesStats.isWatched ? "watched" : "unwatched"}`);
                await showSeriesDetail(item.id);
            } catch (error) {
                showAlert(`Failed to update series watch status: ${error.message}`, "error");
            }
        };

        document.querySelectorAll(".btn-toggle-season-watched").forEach((button) => {
            button.onclick = async () => {
                const seasonId = button.getAttribute("data-season-id");
                const currentWatched = button.getAttribute("data-watched") === "true";
                try {
                    await api.markWatched("season", seasonId, !currentWatched);
                    showAlert(`Season marked as ${!currentWatched ? "watched" : "unwatched"}`);
                    await showSeriesDetail(item.id);
                } catch (error) {
                    showAlert(`Failed to update season watch status: ${error.message}`, "error");
                }
            };
        });

        document.querySelectorAll(".btn-toggle-episode-watched").forEach((button) => {
            button.onclick = async () => {
                const episodeId = button.getAttribute("data-episode-id");
                const currentWatched = button.getAttribute("data-watched") === "true";
                try {
                    await api.markWatched("episode", episodeId, !currentWatched);
                    showAlert(`Episode marked as ${!currentWatched ? "watched" : "unwatched"}`);
                    await showSeriesDetail(item.id);
                } catch (error) {
                    showAlert(`Failed to update episode watch status: ${error.message}`, "error");
                }
            };
        });

        document.querySelectorAll(".btn-match-season-mal").forEach((button) => {
            button.onclick = () => {
                const seasonId = parseInt(button.getAttribute("data-season-id"), 10);
                const season = (item.seasons || []).find((entry) => entry.id === seasonId);
                if (season) {
                    openMalSeasonMatchModal(item, season);
                }
            };
        });

        document.querySelectorAll(".btn-play-episode").forEach((button) => {
            button.onclick = () => {
                const seasonId = parseInt(button.getAttribute("data-season-id"), 10);
                const episodeId = parseInt(button.getAttribute("data-episode-id"), 10);
                const season = (item.seasons || []).find((entry) => entry.id === seasonId);
                const episode = season
                    ? (season.episodes || []).find((entry) => entry.id === episodeId)
                    : null;
                if (season && episode) {
                    const seasonPad = String(season.season_number ?? 1).padStart(2, "0");
                    const episodePad = String(episode.episode_number ?? 1).padStart(2, "0");
                    const title = `${item.name || item.folder_name || ""} - S${seasonPad}E${episodePad}${episode.name ? ` - ${episode.name}` : ""}`;
                    openVideoPlayer("episode", episode.id, title);
                }
            };
        });

        document.querySelectorAll(".btn-match-episode-mal").forEach((button) => {
            button.onclick = () => {
                const seasonId = parseInt(button.getAttribute("data-season-id"), 10);
                const episodeId = parseInt(button.getAttribute("data-episode-id"), 10);
                const season = (item.seasons || []).find((entry) => entry.id === seasonId);
                const episode = season
                    ? (season.episodes || []).find((entry) => entry.id === episodeId)
                    : null;
                if (season && episode) {
                    openMalEpisodeMatchModal(item, season, episode);
                }
            };
        });

        document.querySelectorAll(".btn-search-episode-subtitles").forEach((button) => {
            button.onclick = () => {
                const seasonId = parseInt(button.getAttribute("data-season-id"), 10);
                const episodeId = parseInt(button.getAttribute("data-episode-id"), 10);
                const season = (item.seasons || []).find((entry) => entry.id === seasonId);
                const episode = season
                    ? (season.episodes || []).find((entry) => entry.id === episodeId)
                    : null;
                if (season && episode) {
                    const seasonPad = String(season.season_number ?? 1).padStart(2, "0");
                    const episodePad = String(episode.episode_number ?? 1).padStart(2, "0");
                    const defaultQuery = `${item.name || item.folder_name || ""} S${seasonPad}E${episodePad}`.trim();
                    openSubtitleSearchModal("episode", episode.id, defaultQuery);
                }
            };
        });

        document.getElementById("btnOpenTmdbMatch").onclick = () => openTmdbMatchModal("series", item.id, item.name || item.folder_name);
        document.getElementById("btnOpenRename").onclick = () => openRenameModal("series", item.id);
        document.getElementById("btnOpenManualMapper").onclick = () => openManualMapperModal(item);
        switchTab("media-detail");
        if (typeof window !== "undefined" && typeof window.scrollTo === "function") {
            window.scrollTo(0, 0);
        }
    } catch (error) {
        showAlert(`Failed loading series details: ${error.message}`, "error");
    }
}

async function showMovieDetail(movieId) {
    try {
        const item = await api.getMovieDetail(movieId);
        currentDetailItem = { ...item, mediaType: "movie" };
        document.getElementById("detailTitle").textContent = item.name || item.folder_name;

        const versionsRows = (item.versions || []).map((v) => `
            <tr>
                <td><code>${escapeHtml(v.path)}</code></td>
                <td>${v.resolution || "-"}</td>
                <td>${v.codec || "-"}</td>
                <td>${v.container || "-"}</td>
            </tr>
        `).join("");

        const customCollectionNames = (item.custom_collections || [])
            .map((entry) => (typeof entry === "object" && entry ? entry.name : ""))
            .filter(Boolean);
        const tmdbCollectionBadge = item.collection_name
            ? `<span class="badge badge-info">TMDB: ${escapeHtml(item.collection_name)}</span>`
            : "";
        const customCollectionBadges = customCollectionNames
            .map((name) => `<span class="badge badge-success">${escapeHtml(name)}</span>`)
            .join(" ");

        document.getElementById("detailContent").innerHTML = `
            <div style="display: flex; gap: 1.5rem; margin-bottom: 1.5rem;">
                <div style="width: 140px; height: 210px; background: var(--bg-tertiary); flex-shrink: 0; border-radius: var(--radius-md); overflow: hidden;">
                    ${item.poster_path ? `<img src="${getPosterUrl(item.poster_path)}" style="width: 100%; height: 100%; object-fit: cover;" alt="poster">` : ""}
                </div>
                <div style="flex: 1;">
                    <h3>${escapeHtml(item.name || item.folder_name)}</h3>
                    <p style="color: var(--text-secondary); margin: 0.5rem 0;">${escapeHtml(item.overview || "No overview available.")}</p>
                    <div style="font-size: 0.85rem; color: var(--text-muted);">
                        TMDB ID: <code>${item.tmdb_identifier || "Unmatched"}</code> • Runtime: ${item.runtime_seconds ? Math.round(item.runtime_seconds / 60) + "m" : "-"} • State: <strong>${item.watched ? "Watched" : "Unwatched"}</strong>
                    </div>
                    ${(tmdbCollectionBadge || customCollectionBadges) ? `<div style="margin-top: 0.65rem; display: flex; gap: 0.4rem; flex-wrap: wrap;">${tmdbCollectionBadge} ${customCollectionBadges}</div>` : ""}
                    <div style="margin-top: 1rem; display: flex; gap: 0.75rem; flex-wrap: wrap;">
                        <button id="btnPlayMovie" class="btn btn-primary btn-sm">▶ Play</button>
                        <button id="btnToggleMovieWatched" class="btn btn-secondary btn-sm">${item.watched ? "Mark as Unwatched" : "Mark as Watched"}</button>
                        <button id="btnOpenTmdbMatch" class="btn btn-secondary btn-sm">Match TMDB</button>
                        <button id="btnOpenMovieSubtitles" class="btn btn-secondary btn-sm">Subtitles</button>
                    </div>
                    <div style="margin-top: 0.85rem; display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap;">
                        <input type="text" id="movieCustomCollectionsInput" class="form-control" style="max-width: 320px;" placeholder="Custom collections (comma-separated)..." value="${escapeHtml(customCollectionNames.join(", "))}">
                        <button type="button" id="btnSaveMovieCollections" class="btn btn-secondary btn-sm">Save Collections</button>
                    </div>
                </div>
            </div>
            <h4>Media Files (Versions)</h4>
            <div class="table-container" style="margin-top: 0.5rem;">
                <table>
                    <thead>
                        <tr>
                            <th>Path</th>
                            <th>Resolution</th>
                            <th>Codec</th>
                            <th>Container</th>
                        </tr>
                    </thead>
                    <tbody>${versionsRows || '<tr><td colspan="4">No media files</td></tr>'}</tbody>
                </table>
            </div>
        `;

        const btnPlayMovie = document.getElementById("btnPlayMovie");
        if (btnPlayMovie) {
            btnPlayMovie.onclick = () => openVideoPlayer("movie", item.id, item.name || item.folder_name || "Movie");
        }
        document.getElementById("btnToggleMovieWatched").onclick = async () => {
            try {
                await api.markWatched("movie", item.id, !item.watched);
                showAlert(`Movie marked as ${!item.watched ? "watched" : "unwatched"}`);
                await showMovieDetail(item.id);
            } catch (error) {
                showAlert(`Failed to update movie watch status: ${error.message}`, "error");
            }
        };

        document.getElementById("btnOpenTmdbMatch").onclick = () => openTmdbMatchModal("movie", item.id, item.name || item.folder_name);
        const btnOpenMovieSubtitles = document.getElementById("btnOpenMovieSubtitles");
        if (btnOpenMovieSubtitles) {
            btnOpenMovieSubtitles.onclick = () => {
                const defaultQuery = item.name || item.folder_name || "";
                openSubtitleSearchModal("movie", item.id, defaultQuery);
            };
        }
        const btnSaveMovieCollections = document.getElementById("btnSaveMovieCollections");
        if (btnSaveMovieCollections) {
            btnSaveMovieCollections.onclick = async () => {
                const input = document.getElementById("movieCustomCollectionsInput");
                const raw = input ? input.value : "";
                const collectionNames = raw.split(",").map((s) => s.trim()).filter(Boolean);
                try {
                    await api.setMovieCollections({ movie_id: item.id, collection_names: collectionNames });
                    showAlert("Updated movie collections");
                    await showMovieDetail(item.id);
                } catch (error) {
                    showAlert(`Failed updating collections: ${error.message}`, "error");
                }
            };
        }
        switchTab("media-detail");
        if (typeof window !== "undefined" && typeof window.scrollTo === "function") {
            window.scrollTo(0, 0);
        }
    } catch (error) {
        showAlert(`Failed loading movie details: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// MyAnimeList Season / Episode Match Modal
// -------------------------------------------------------------
let malMatchTarget = null;
let malMatchSearchResults = [];
let malMatchSortKey = "";
let malMatchSortDirection = "asc";

function resetMalMatchModalState() {
    malMatchSearchResults = [];
    malMatchSortKey = "";
    malMatchSortDirection = "asc";
    const typeFilter = document.getElementById("malMatchMediaTypeFilter");
    if (typeFilter) {
        typeFilter.value = "";
    }
    updateMalSortIndicators();
    const tbody = document.getElementById("malMatchResultsBody");
    if (tbody) {
        tbody.innerHTML = "";
    }
}

function updateMalSortIndicators() {
    document.querySelectorAll(".mal-sortable-header").forEach((header) => {
        const indicator = header.querySelector(".mal-sort-indicator");
        if (!indicator) {
            return;
        }
        const headerKey = header.getAttribute("data-sort-key");
        if (headerKey === malMatchSortKey) {
            indicator.textContent = malMatchSortDirection === "desc" ? "▼" : "▲";
        } else {
            indicator.textContent = "";
        }
    });
}

function openMalSeasonMatchModal(seriesItem, seasonItem) {
    malMatchTarget = {
        mode: "season",
        seriesId: seriesItem.id,
        seasonId: seasonItem.id,
        seasonNumber: seasonItem.season_number,
        seasonName: seasonItem.name || `Season ${seasonItem.season_number}`,
    };
    const seriesTitle = seriesItem.name || seriesItem.folder_name || "";
    const modalTitle = document.getElementById("malMatchModalTitle");
    const queryInput = document.getElementById("malMatchSearchQuery");
    const startInput = document.getElementById("malMatchStartEpisode");
    const episodeLabel = document.getElementById("malMatchEpisodeLabel");
    const targetLabel = document.getElementById("malMatchTargetLabel");
    if (modalTitle) {
        modalTitle.textContent = "Match Season to MyAnimeList";
    }
    if (episodeLabel) {
        episodeLabel.textContent = "Start Ep #";
    }
    if (queryInput) {
        queryInput.value = seasonItem.season_number > 1
            ? `${seriesTitle} Season ${seasonItem.season_number}`
            : seriesTitle;
    }
    if (startInput) {
        startInput.value = "1";
    }
    if (targetLabel) {
        targetLabel.textContent = `${seriesTitle} — ${malMatchTarget.seasonName}${seasonItem.myanimelist_id ? ` (Current MAL ID: ${seasonItem.myanimelist_id})` : ""}`;
    }
    resetMalMatchModalState();
    openModal("malMatchModal");
}

function openMalEpisodeMatchModal(seriesItem, seasonItem, episodeItem) {
    const seasonName = seasonItem.name || `Season ${seasonItem.season_number}`;
    const episodeTitle = episodeItem.name || `Episode ${episodeItem.episode_number}`;
    malMatchTarget = {
        mode: "episode",
        seriesId: seriesItem.id,
        seasonId: seasonItem.id,
        episodeId: episodeItem.id,
        episodeNumber: episodeItem.episode_number,
        episodeName: episodeTitle,
    };
    const seriesTitle = seriesItem.name || seriesItem.folder_name || "";
    const modalTitle = document.getElementById("malMatchModalTitle");
    const queryInput = document.getElementById("malMatchSearchQuery");
    const startInput = document.getElementById("malMatchStartEpisode");
    const episodeLabel = document.getElementById("malMatchEpisodeLabel");
    const targetLabel = document.getElementById("malMatchTargetLabel");
    if (modalTitle) {
        modalTitle.textContent = "Match Episode / Movie / OVA to MyAnimeList";
    }
    if (episodeLabel) {
        episodeLabel.textContent = "MAL Ep #";
    }
    if (queryInput) {
        queryInput.value = seriesTitle;
    }
    if (startInput) {
        startInput.value = String(episodeItem.myanimelist_episode_number || 1);
    }
    if (targetLabel) {
        const currentMapping = episodeItem.myanimelist_anime_id
            ? ` (Current MAL: ${episodeItem.myanimelist_anime_id} #${episodeItem.myanimelist_episode_number || 1})`
            : "";
        targetLabel.textContent = `${seriesTitle} — ${seasonName} — E${episodeItem.episode_number}: ${episodeTitle}${currentMapping}`;
    }
    resetMalMatchModalState();
    openModal("malMatchModal");
}

function renderMalMatchResults() {
    const tbody = document.getElementById("malMatchResultsBody");
    if (!tbody) {
        return;
    }
    const typeFilter = document.getElementById("malMatchMediaTypeFilter");
    const mediaTypeFilter = typeFilter ? typeFilter.value : "";
    const displayedResults = filterAndSortMalResults(
        malMatchSearchResults,
        mediaTypeFilter,
        malMatchSortKey,
        malMatchSortDirection
    );
    tbody.innerHTML = "";
    if (displayedResults.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6">No MyAnimeList entries found</td></tr>';
        return;
    }
    displayedResults.forEach((entry) => {
        const row = document.createElement("tr");
        const titleText = entry.english_title && entry.english_title !== entry.title
            ? `${escapeHtml(entry.title)} (${escapeHtml(entry.english_title)})`
            : escapeHtml(entry.title || "");
        row.innerHTML = `
            <td>${entry.id}</td>
            <td><strong>${titleText}</strong></td>
            <td>${escapeHtml(entry.media_type || "-")}</td>
            <td>${entry.num_episodes || "-"}</td>
            <td>${escapeHtml(entry.start_date || "-")}</td>
            <td><button type="button" class="btn btn-primary btn-sm" data-mal-id="${entry.id}">Match</button></td>
        `;
        row.querySelector("button").onclick = () => applyMalMatch(entry.id);
        tbody.appendChild(row);
    });
}

function toggleMalSort(sortKey) {
    if (!sortKey) {
        return;
    }
    if (malMatchSortKey === sortKey) {
        malMatchSortDirection = malMatchSortDirection === "asc" ? "desc" : "asc";
    } else {
        malMatchSortKey = sortKey;
        malMatchSortDirection = "asc";
    }
    updateMalSortIndicators();
    renderMalMatchResults();
}

async function searchMalForSeason() {
    const queryInput = document.getElementById("malMatchSearchQuery");
    const query = queryInput ? queryInput.value.trim() : "";
    if (!query || !malMatchTarget) {
        return;
    }
    const tbody = document.getElementById("malMatchResultsBody");
    if (tbody) {
        tbody.innerHTML = '<tr><td colspan="6">Searching MyAnimeList...</td></tr>';
    }
    try {
        const response = await api.searchMalAnime(query);
        malMatchSearchResults = response && Array.isArray(response.results) ? response.results : [];
        renderMalMatchResults();
    } catch (error) {
        if (tbody) {
            tbody.innerHTML = `<tr><td colspan="6" style="color: var(--accent-red);">${escapeHtml(error.message)}</td></tr>`;
        }
    }
}

async function applyMalMatch(animeId) {
    if (!malMatchTarget) {
        return;
    }
    const startInput = document.getElementById("malMatchStartEpisode");
    const episodeNumber = startInput ? Math.max(1, parseInt(startInput.value, 10) || 1) : 1;
    try {
        if (malMatchTarget.mode === "episode") {
            await api.matchMalEpisode(malMatchTarget.episodeId, animeId, episodeNumber);
            closeModal("malMatchModal");
            showAlert(`Episode matched to MyAnimeList ID ${animeId} (#${episodeNumber})!`, "success");
        } else {
            await api.matchMalSeason(malMatchTarget.seasonId, animeId, episodeNumber);
            closeModal("malMatchModal");
            showAlert(`Season matched to MyAnimeList ID ${animeId}!`, "success");
        }
        await showSeriesDetail(malMatchTarget.seriesId);
    } catch (error) {
        showAlert(`Failed matching to MyAnimeList: ${error.message}`, "error");
    }
}

function applyMalSeasonMatch(animeId) {
    return applyMalMatch(animeId);
}

// -------------------------------------------------------------
// TMDB Match Modal
// -------------------------------------------------------------
function openTmdbMatchModal(mediaType, mediaId, title) {
    tmdbTargetItem = { mediaType, mediaId };
    document.getElementById("tmdbSearchQuery").value = title || "";
    document.getElementById("tmdbSearchResultsBody").innerHTML = "";
    openModal("tmdbMatchModal");
}

async function searchTmdb() {
    const query = document.getElementById("tmdbSearchQuery").value.trim();
    if (!query || !tmdbTargetItem) {
        return;
    }
    const tbody = document.getElementById("tmdbSearchResultsBody");
    tbody.innerHTML = '<tr><td colspan="4">Searching TMDB...</td></tr>';
    try {
        const results = await api.searchMetadata(query, tmdbTargetItem.mediaType === "series" ? "series" : "movie");
        tbody.innerHTML = "";
        const matches = results && results.matches ? results.matches : (Array.isArray(results) ? results : []);
        if (matches.length === 0) {
            tbody.innerHTML = '<tr><td colspan="4">No matches found</td></tr>';
            return;
        }
        matches.forEach((match) => {
            const row = document.createElement("tr");
            row.innerHTML = `
                <td>${match.id}</td>
                <td><strong>${escapeHtml(match.name || match.title)}</strong></td>
                <td>${match.first_air_date || match.release_date || "-"}</td>
                <td><button class="btn btn-primary btn-sm" data-tmdb-id="${match.id}">Match</button></td>
            `;
            row.querySelector("button").onclick = () => applyTmdbMatch(match.id);
            tbody.appendChild(row);
        });
    } catch (error) {
        tbody.innerHTML = `<tr><td colspan="4" style="color: var(--accent-red);">${escapeHtml(error.message)}</td></tr>`;
    }
}

async function applyTmdbMatch(tmdbId) {
    if (!tmdbTargetItem) {
        return;
    }
    try {
        await api.matchMetadata(tmdbTargetItem.mediaType, tmdbTargetItem.mediaId, tmdbId);
        closeModal("tmdbMatchModal");
        showAlert("Metadata matched and episodes refreshed!", "success");
        if (currentDetailItem) {
            if (currentDetailItem.mediaType === "series") {
                showSeriesDetail(currentDetailItem.id);
            } else {
                showMovieDetail(currentDetailItem.id);
            }
        }
    } catch (error) {
        showAlert(`Failed matching metadata: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// OpenSubtitles Search & Download Modal
// -------------------------------------------------------------
let subtitleTargetItem = null;

function openSubtitleSearchModal(mediaType, mediaId, defaultQuery) {
    subtitleTargetItem = {
        mediaType,
        mediaId,
        defaultQuery: (defaultQuery || "").trim(),
    };
    const titleEl = document.getElementById("subtitleSearchModalTitle");
    if (titleEl) {
        titleEl.textContent = defaultQuery ? `Search Subtitles: ${defaultQuery}` : "Search Subtitles";
    }
    const queryInput = document.getElementById("subtitleSearchQuery");
    if (queryInput) {
        queryInput.value = subtitleTargetItem.defaultQuery;
    }
    const langInput = document.getElementById("subtitleSearchLanguage");
    if (langInput && !langInput.value.trim()) {
        langInput.value = "en";
    }
    const statusEl = document.getElementById("subtitleSearchStatus");
    if (statusEl) {
        statusEl.style.display = "none";
        statusEl.textContent = "";
    }
    const tbody = document.getElementById("subtitleSearchResultsBody");
    if (tbody) {
        tbody.innerHTML = "";
    }
    openModal("subtitleSearchModal");
}

async function searchSubtitlesInModal() {
    if (!subtitleTargetItem) {
        return;
    }
    const queryInput = document.getElementById("subtitleSearchQuery");
    const langInput = document.getElementById("subtitleSearchLanguage");
    const statusEl = document.getElementById("subtitleSearchStatus");
    const tbody = document.getElementById("subtitleSearchResultsBody");
    if (!tbody) {
        return;
    }

    const query = queryInput ? queryInput.value.trim() : "";
    const language = (langInput ? langInput.value.trim() : "") || "en";
    const useManualQuery = Boolean(query && query !== subtitleTargetItem.defaultQuery);

    if (statusEl) {
        statusEl.style.display = "none";
        statusEl.textContent = "";
    }
    tbody.innerHTML = '<tr><td colspan="5">Searching OpenSubtitles...</td></tr>';

    try {
        const options = { language };
        if (useManualQuery) {
            options.query = query;
        }
        const results = await api.searchSubtitles(
            subtitleTargetItem.mediaType,
            subtitleTargetItem.mediaId,
            options
        );
        tbody.innerHTML = "";
        if (!Array.isArray(results) || results.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5">No subtitles found.</td></tr>';
            return;
        }
        results.forEach((result) => {
            const attributes = result.attributes || {};
            const files = Array.isArray(attributes.files) ? attributes.files : [];
            const fileId = files.length > 0 ? files[0].file_id : null;
            const resultLang = attributes.language || language;
            const releaseName = attributes.release || "-";
            const ratings = attributes.ratings !== undefined ? attributes.ratings : 0;
            const downloadCount = attributes.download_count !== undefined ? attributes.download_count : 0;

            const row = document.createElement("tr");
            row.innerHTML = `
                <td>${escapeHtml(resultLang)}</td>
                <td>${escapeHtml(releaseName)}</td>
                <td>${escapeHtml(String(ratings))}</td>
                <td>${escapeHtml(String(downloadCount))}</td>
                <td>${fileId ? '<button class="btn btn-primary btn-xs btn-download-subtitle">Download</button>' : '<span style="color: var(--text-muted);">No file</span>'}</td>
            `;
            const downloadBtn = row.querySelector(".btn-download-subtitle");
            if (downloadBtn && fileId) {
                downloadBtn.onclick = () => downloadSubtitleFromModal(fileId, resultLang, downloadBtn);
            }
            tbody.appendChild(row);
        });
    } catch (error) {
        tbody.innerHTML = "";
        if (statusEl) {
            statusEl.style.display = "block";
            statusEl.style.color = "var(--accent-red)";
            statusEl.textContent = error.message || "Failed searching subtitles.";
        } else {
            tbody.innerHTML = `<tr><td colspan="5" style="color: var(--accent-red);">${escapeHtml(error.message)}</td></tr>`;
        }
    }
}

async function downloadSubtitleFromModal(fileId, language, buttonEl) {
    if (!subtitleTargetItem) {
        return;
    }
    const originalText = buttonEl ? buttonEl.textContent : "Download";
    if (buttonEl) {
        buttonEl.disabled = true;
        buttonEl.textContent = "Downloading...";
    }
    try {
        const saved = await api.downloadSubtitle(fileId, {
            media_type: subtitleTargetItem.mediaType,
            media_id: subtitleTargetItem.mediaId,
            language: language || "en",
            forced: false,
        });
        showAlert(`Subtitle saved to: ${saved.path || "media folder"}`, "success");
        closeModal("subtitleSearchModal");
    } catch (error) {
        showAlert(`Failed downloading subtitle: ${error.message}`, "error");
        if (buttonEl) {
            buttonEl.disabled = false;
            buttonEl.textContent = originalText;
        }
    }
}

// -------------------------------------------------------------
// Web Video Player (Direct Play + HLS Remux)
// -------------------------------------------------------------
let activeVideoPlayerState = null;

function stopVideoPlayer() {
    const state = activeVideoPlayerState;
    activeVideoPlayerState = null;
    if (state) {
        if (state.checkpointTimer) {
            clearInterval(state.checkpointTimer);
        }
        if (state.hlsInstance) {
            try {
                state.hlsInstance.destroy();
            } catch (_error) {
                // Ignore teardown errors
            }
        }
        const videoEl = document.getElementById("agentVideoPlayer");
        if (videoEl) {
            const positionSeconds = Math.floor((state.hlsOffsetSeconds || 0) + (videoEl.currentTime || 0));
            const durationSeconds = state.durationSeconds || videoEl.duration || 0;
            if (state.mediaPath && positionSeconds > 5) {
                const isCompleted = durationSeconds > 0 && (positionSeconds / durationSeconds) >= 0.9;
                api.recordWatchEvent({
                    media_type: state.mediaType,
                    media_id: state.mediaId,
                    path: state.mediaPath,
                    event: isCompleted ? "complete" : "pause",
                    watched: isCompleted,
                    position_seconds: isCompleted ? 0 : positionSeconds,
                }).catch(() => {});
            }
            videoEl.pause();
            videoEl.removeAttribute("src");
            videoEl.innerHTML = "";
            videoEl.load();
        }
        if (state.hlsSessionId) {
            api.stopHlsStream(state.hlsSessionId).catch(() => {});
        }
    }
}

async function openVideoPlayer(mediaType, mediaId, title) {
    stopVideoPlayer();
    const titleEl = document.getElementById("videoPlayerModalTitle");
    const badgeEl = document.getElementById("videoPlayerModeBadge");
    const statusEl = document.getElementById("videoPlayerStatusText");
    const videoEl = document.getElementById("agentVideoPlayer");
    const forceHlsBtn = document.getElementById("btnVideoPlayerForceHls");

    if (!videoEl) {
        return;
    }
    if (titleEl) titleEl.textContent = title || "Video Player";
    if (badgeEl) badgeEl.textContent = "Probing...";
    if (statusEl) statusEl.textContent = "";
    if (forceHlsBtn) forceHlsBtn.style.display = "none";

    openModal("videoPlayerModal");

    try {
        const info = await api.getStreamInfo(mediaType, mediaId);
        const state = {
            mediaType,
            mediaId,
            mediaPath: info.path,
            durationSeconds: info.duration_seconds || 0,
            hlsSessionId: null,
            hlsInstance: null,
            hlsOffsetSeconds: 0,
            checkpointTimer: null,
        };
        activeVideoPlayerState = state;

        // Attach WebVTT subtitle tracks
        videoEl.innerHTML = "";
        (info.subtitles || []).forEach((sub, idx) => {
            const track = document.createElement("track");
            track.kind = "subtitles";
            track.label = sub.label || sub.language || "Subtitles";
            track.srclang = sub.language || "en";
            track.src = sub.url;
            if (idx === 0) track.default = true;
            videoEl.appendChild(track);
        });

        const startPosition = info.last_played_position > 60 && !info.watched
            ? Math.floor(info.last_played_position)
            : 0;

        async function startHlsPlayback(seekSeconds) {
            if (state.hlsSessionId) {
                api.stopHlsStream(state.hlsSessionId).catch(() => {});
                state.hlsSessionId = null;
            }
            if (state.hlsInstance) {
                state.hlsInstance.destroy();
                state.hlsInstance = null;
            }
            if (badgeEl) badgeEl.textContent = "HLS Remux (ffmpeg)";
            if (statusEl) statusEl.textContent = "Starting ffmpeg stream...";
            if (forceHlsBtn) forceHlsBtn.style.display = "none";

            const hlsInfo = await api.startHlsStream(mediaType, mediaId, seekSeconds);
            if (activeVideoPlayerState !== state) {
                api.stopHlsStream(hlsInfo.session_id).catch(() => {});
                return;
            }
            state.hlsSessionId = hlsInfo.session_id;
            state.hlsOffsetSeconds = seekSeconds;
            if (statusEl) statusEl.textContent = info.codec ? `Source codec: ${info.codec}` : "";

            if (typeof window !== "undefined" && window.Hls && window.Hls.isSupported()) {
                const hls = new window.Hls();
                state.hlsInstance = hls;
                hls.loadSource(hlsInfo.playlist_url);
                hls.attachMedia(videoEl);
                hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
                    videoEl.play().catch(() => {});
                });
            } else if (videoEl.canPlayType("application/vnd.apple.mpegurl")) {
                videoEl.src = hlsInfo.playlist_url;
                videoEl.play().catch(() => {});
            } else {
                if (statusEl) statusEl.textContent = "HLS playback is not supported in this browser.";
            }
        }

        if (info.mode === "direct") {
            if (badgeEl) badgeEl.textContent = "Direct Play";
            if (statusEl) {
                statusEl.textContent = [info.container, info.codec, info.resolution].filter(Boolean).join(" • ");
            }
            if (forceHlsBtn) {
                forceHlsBtn.style.display = "inline-block";
                forceHlsBtn.onclick = () => startHlsPlayback(Math.floor(videoEl.currentTime || 0));
            }
            videoEl.src = info.direct_url;
            videoEl.onloadedmetadata = () => {
                if (startPosition > 0 && videoEl.duration > startPosition) {
                    videoEl.currentTime = startPosition;
                }
                videoEl.play().catch(() => {});
            };
            videoEl.onerror = () => {
                if (activeVideoPlayerState === state) {
                    startHlsPlayback(startPosition).catch((err) => {
                        if (statusEl) statusEl.textContent = `Playback failed: ${err.message}`;
                    });
                }
            };
        } else {
            await startHlsPlayback(startPosition);
        }

        state.checkpointTimer = setInterval(() => {
            if (activeVideoPlayerState !== state || videoEl.paused) {
                return;
            }
            const pos = Math.floor((state.hlsOffsetSeconds || 0) + (videoEl.currentTime || 0));
            if (pos > 60) {
                api.recordWatchEvent({
                    media_type: mediaType,
                    media_id: mediaId,
                    path: info.path,
                    event: "progress",
                    watched: false,
                    position_seconds: pos,
                }).catch(() => {});
            }
        }, 30000);
    } catch (error) {
        if (badgeEl) badgeEl.textContent = "Error";
        if (statusEl) statusEl.textContent = error.message || "Failed to start playback.";
    }
}

// -------------------------------------------------------------
// Rename Modal
// -------------------------------------------------------------
async function openRenameModal(mediaType, mediaId) {
    renameTargetItem = { mediaType, mediaId };
    openModal("renameModal");
    loadRenamePreview();
}

async function loadRenamePreview() {
    if (!renameTargetItem) {
        return;
    }
    const template = document.getElementById("renameTemplate").value.trim();
    const tbody = document.getElementById("renameTableBody");
    tbody.innerHTML = '<tr><td colspan="2">Calculating preview...</td></tr>';
    try {
        const preview = await api.previewRename({
            media_type: renameTargetItem.mediaType,
            media_id: renameTargetItem.mediaId,
            template,
        });
        tbody.innerHTML = "";
        if (!preview || preview.length === 0) {
            tbody.innerHTML = '<tr><td colspan="2">No renames needed</td></tr>';
            return;
        }
        preview.forEach((item) => {
            const row = document.createElement("tr");
            row.innerHTML = `
                <td><code>${escapeHtml(item.old_path)}</code></td>
                <td><strong style="color: var(--accent-green);">${escapeHtml(item.new_name || item.new_path)}</strong></td>
            `;
            tbody.appendChild(row);
        });
    } catch (error) {
        tbody.innerHTML = `<tr><td colspan="2" style="color: var(--accent-red);">${escapeHtml(error.message)}</td></tr>`;
    }
}

async function applyRename() {
    if (!renameTargetItem) {
        return;
    }
    const template = document.getElementById("renameTemplate").value.trim();
    try {
        const result = await api.applyRename({
            media_type: renameTargetItem.mediaType,
            media_id: renameTargetItem.mediaId,
            template,
            dry_run: false,
        });
        closeModal("renameModal");
        showAlert(`Renamed ${result.renamed_count || 0} files on disk!`, "success");
        if (currentDetailItem) {
            showSeriesDetail(currentDetailItem.id);
        }
    } catch (error) {
        showAlert(`Failed applying rename: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// Manual Metadata Mapper Modal
// -------------------------------------------------------------
async function openManualMapperModal(seriesItem) {
    manualMapperCurrentSeries = seriesItem;
    const localFiles = [];
    (seriesItem.seasons || []).forEach((seasonItem) => {
        (seasonItem.episodes || []).forEach((episodeItem) => {
            if (episodeItem.path) {
                localFiles.push(episodeItem);
            }
        });
    });
    localFiles.sort((firstFile, secondFile) => {
        const firstName = (firstFile.path || "").split("/").pop() || "";
        const secondName = (secondFile.path || "").split("/").pop() || "";
        return firstName.localeCompare(secondName, undefined, { numeric: true, sensitivity: "base" });
    });
    manualMapperLocalFiles = localFiles;
    manualMapperLoadedEntries = [];

    const searchInput = document.getElementById("manualMapperSearchQuery");
    searchInput.value = seriesItem.name || seriesItem.folder_name || "";
    document.getElementById("manualMapperSearchResults").style.display = "none";
    document.getElementById("manualMapperSearchResultsBody").innerHTML = "";

    const seasonSelect = document.getElementById("manualMapperSeasonSelect");
    seasonSelect.innerHTML = "";

    const tableBody = document.getElementById("manualMapperTableBody");
    tableBody.innerHTML = '<tr><td colspan="4" style="text-align: center; color: var(--text-muted);">No TMDB episode data loaded.</td></tr>';
    document.getElementById("manualMapperSelectedLabel").textContent = "No TMDB entries loaded";

    openModal("manualMapperModal");

    if (seriesItem.tmdb_identifier) {
        await loadTmdbSeriesForMapper(seriesItem.tmdb_identifier, seriesItem.name || seriesItem.folder_name);
    }
}

async function loadTmdbSeriesForMapper(tmdbIdentifier, seriesTitle) {
    manualMapperSelectedTmdbIdentifier = String(tmdbIdentifier);
    manualMapperSelectedTmdbTitle = seriesTitle || "";
    try {
        const seasonsResponse = await api.getTmdbSeriesSeasons(tmdbIdentifier);
        const seasonSelect = document.getElementById("manualMapperSeasonSelect");
        seasonSelect.innerHTML = "";
        const seasonsList = seasonsResponse && seasonsResponse.seasons ? seasonsResponse.seasons : [];
        seasonsList.forEach((seasonItem) => {
            const seasonOption = document.createElement("option");
            seasonOption.value = seasonItem.season_number;
            seasonOption.textContent = `Season ${seasonItem.season_number} (${seasonItem.episode_count || 0} episodes)`;
            seasonSelect.appendChild(seasonOption);
        });
        if (seasonsList.length > 0) {
            const defaultSeason = seasonsList.find((seasonItem) => seasonItem.season_number === 1) || seasonsList[0];
            seasonSelect.value = defaultSeason.season_number;
            await loadSeasonEpisodesForMapper(defaultSeason.season_number, false);
        }
    } catch (error) {
        showAlert(`Failed loading TMDB seasons: ${error.message}`, "error");
    }
}

async function loadSeasonEpisodesForMapper(seasonNumber, appendToExisting = false) {
    if (!manualMapperSelectedTmdbIdentifier) {
        showAlert("Please search and select a TMDB series first", "error");
        return;
    }
    try {
        const episodesResponse = await api.getTmdbSeasonEpisodes(manualMapperSelectedTmdbIdentifier, seasonNumber);
        const episodeList = episodesResponse && episodesResponse.episodes ? episodesResponse.episodes : [];
        populateMapperEpisodes(
            episodeList,
            manualMapperSelectedTmdbIdentifier,
            manualMapperSelectedTmdbTitle,
            seasonNumber,
            appendToExisting
        );
    } catch (error) {
        showAlert(`Failed loading TMDB episodes: ${error.message}`, "error");
    }
}

async function searchManualMapperTmdb() {
    const query = document.getElementById("manualMapperSearchQuery").value.trim();
    if (!query) return;
    const resultsContainer = document.getElementById("manualMapperSearchResults");
    const resultsTableBody = document.getElementById("manualMapperSearchResultsBody");
    resultsTableBody.innerHTML = '<tr><td colspan="4">Searching TMDB...</td></tr>';
    resultsContainer.style.display = "block";
    try {
        const searchResponse = await api.searchMetadata(query, "series");
        resultsTableBody.innerHTML = "";
        const candidateMatches = searchResponse && searchResponse.matches
            ? searchResponse.matches
            : (Array.isArray(searchResponse) ? searchResponse : []);
        if (candidateMatches.length === 0) {
            resultsTableBody.innerHTML = '<tr><td colspan="4">No matches found</td></tr>';
            return;
        }
        candidateMatches.forEach((matchItem) => {
            const candidateRow = document.createElement("tr");
            candidateRow.innerHTML = `
                <td>${matchItem.id}</td>
                <td><strong>${escapeHtml(matchItem.name || matchItem.title)}</strong></td>
                <td>${matchItem.first_air_date || "-"}</td>
                <td><button class="btn btn-primary btn-sm">Select</button></td>
            `;
            candidateRow.querySelector("button").onclick = () => {
                resultsContainer.style.display = "none";
                loadTmdbSeriesForMapper(matchItem.id, matchItem.name || matchItem.title);
            };
            resultsTableBody.appendChild(candidateRow);
        });
    } catch (error) {
        resultsTableBody.innerHTML = `<tr><td colspan="4" style="color: var(--accent-red);">${escapeHtml(error.message)}</td></tr>`;
    }
}

function populateMapperEpisodes(episodesList, tmdbIdentifier, seriesTitle, seasonNumber, appendToExisting = false) {
    const tableBody = document.getElementById("manualMapperTableBody");
    if (!appendToExisting) {
        tableBody.innerHTML = "";
        manualMapperLoadedEntries = [];
    }
    manualMapperLoadedEntries.push({
        tmdbIdentifier: tmdbIdentifier,
        seriesTitle: seriesTitle,
        seasonNumber: seasonNumber,
        count: episodesList.length,
    });
    document.getElementById("manualMapperSelectedLabel").textContent = `${manualMapperLoadedEntries.length} TMDB entry/entries loaded`;

    const usedFilePaths = new Set();
    tableBody.querySelectorAll("select").forEach((existingSelect) => {
        if (existingSelect.value) {
            usedFilePaths.add(existingSelect.value);
        }
    });

    const sequentialMatches = matchEpisodesSequentially(episodesList, manualMapperLocalFiles);

    sequentialMatches.forEach((matchItem, episodeIndex) => {
        const episodeData = matchItem.tmdbEpisode;
        const episodeNumber = episodeData.episode_number || (episodeIndex + 1);
        const episodeTitle = episodeData.name || "TBA";
        const episodeAirDate = episodeData.air_date || "";
        const episodeOverview = episodeData.overview || "";
        const episodeRuntime = episodeData.runtime ? Number(episodeData.runtime) * 60 : null;

        let selectedPath = "";
        if (!appendToExisting && matchItem.mappedPath) {
            selectedPath = matchItem.mappedPath;
        } else if (appendToExisting) {
            const candidateFile = manualMapperLocalFiles.find((fileItem) => !usedFilePaths.has(fileItem.path));
            if (candidateFile) {
                selectedPath = candidateFile.path;
                usedFilePaths.add(selectedPath);
            }
        }

        const tableRow = document.createElement("tr");
        tableRow.dataset.tmdbIdentifier = String(tmdbIdentifier);
        tableRow.dataset.tmdbEpisodeIdentifier = String(episodeData.id || "");
        tableRow.dataset.name = episodeTitle;
        tableRow.dataset.episodeNumber = String(episodeNumber);
        tableRow.dataset.seasonNumber = String(seasonNumber);
        tableRow.dataset.airDate = episodeAirDate;
        tableRow.dataset.overview = episodeOverview;
        if (episodeRuntime !== null) {
            tableRow.dataset.runtimeSeconds = String(episodeRuntime);
        }

        let optionsMarkup = '<option value="">Unmapped / None</option>';
        manualMapperLocalFiles.forEach((fileItem) => {
            const filename = (fileItem.path || "").split("/").pop() || fileItem.path;
            const isSelected = fileItem.path === selectedPath ? "selected" : "";
            optionsMarkup += `<option value="${escapeHtml(fileItem.path)}" ${isSelected}>${escapeHtml(filename)}</option>`;
        });

        const statusDot = selectedPath
            ? '<span style="color: var(--accent-green);">●</span>'
            : '<span style="color: var(--text-muted);">○</span>';

        tableRow.innerHTML = `
            <td style="text-align: center;" class="manual-mapper-status-cell">${statusDot}</td>
            <td>${escapeHtml(seriesTitle)} (S${seasonNumber})</td>
            <td><strong>S${String(seasonNumber).padStart(2, "0")}E${String(episodeNumber).padStart(2, "0")}</strong> - ${escapeHtml(episodeTitle)}</td>
            <td><select class="form-control manual-mapper-file-select" style="font-size: 0.85rem;">${optionsMarkup}</select></td>
        `;

        const selectElement = tableRow.querySelector("select");
        selectElement.onchange = () => {
            const statusCell = tableRow.querySelector(".manual-mapper-status-cell");
            if (selectElement.value) {
                statusCell.innerHTML = '<span style="color: var(--accent-green);">●</span>';
            } else {
                statusCell.innerHTML = '<span style="color: var(--text-muted);">○</span>';
            }
        };

        tableBody.appendChild(tableRow);
    });
}

async function applyManualMappingsFromModal() {
    if (!manualMapperCurrentSeries) return;
    const tableRows = document.getElementById("manualMapperTableBody").querySelectorAll("tr");
    const mappingRows = [];
    tableRows.forEach((tableRow) => {
        const selectElement = tableRow.querySelector("select");
        if (!selectElement) return;
        const mappedPath = selectElement.value;
        if (!mappedPath) return;
        mappingRows.push({
            path: mappedPath,
            tmdbIdentifier: tableRow.dataset.tmdbIdentifier,
            tmdbEpisodeIdentifier: tableRow.dataset.tmdbEpisodeIdentifier,
            name: tableRow.dataset.name,
            episodeNumber: tableRow.dataset.episodeNumber ? Number(tableRow.dataset.episodeNumber) : null,
            seasonNumber: tableRow.dataset.seasonNumber ? Number(tableRow.dataset.seasonNumber) : null,
            airDate: tableRow.dataset.airDate,
            overview: tableRow.dataset.overview,
            runtimeSeconds: tableRow.dataset.runtimeSeconds ? Number(tableRow.dataset.runtimeSeconds) : null,
        });
    });

    const mappingPayload = buildManualMappingPayload(mappingRows);
    if (mappingPayload.episode_mappings.length === 0) {
        showAlert("No local files are mapped to TMDB episodes.", "warning");
        return;
    }

    const submitButtonElement = document.getElementById("btnApplyManualMappings");
    submitButtonElement.disabled = true;
    submitButtonElement.textContent = "Applying Mappings...";
    try {
        await api.applyManualMetadataMappings(manualMapperCurrentSeries.id, mappingPayload.episode_mappings);
        showAlert(`Successfully mapped ${mappingPayload.episode_mappings.length} episode file(s).`, "success");
        closeModal("manualMapperModal");
        await showSeriesDetail(manualMapperCurrentSeries.id);
    } catch (error) {
        showAlert(`Failed to apply manual mappings: ${error.message}`, "error");
    } finally {
        submitButtonElement.disabled = false;
        submitButtonElement.textContent = "Apply Manual Mappings";
    }
}

// -------------------------------------------------------------
// Folder Finder / Browser Modal
// -------------------------------------------------------------
let currentBrowserDirectory = "";
let selectedBrowserDirectory = "";
let selectedBrowserDirectories = new Set();
let libraryRootPaths = [];
let selectedLibraryRootPath = "";

function parseRootPathsInput(rawValue) {
    const seen = new Set();
    const result = [];
    for (const part of String(rawValue || "").split(/[\n,]+/)) {
        const trimmed = part.trim();
        if (trimmed && !seen.has(trimmed)) {
            seen.add(trimmed);
            result.push(trimmed);
        }
    }
    return result;
}

function renderLibraryRootPathsList(pathsOverride = null) {
    const input = document.getElementById("libRootPath");
    const listEl = document.getElementById("libRootPathsList");
    const browserListEl = document.getElementById("browserAddedPathsList");
    const removeBtn = document.getElementById("btnRemoveRootPath");
    if (pathsOverride !== null) {
        libraryRootPaths = parseRootPathsInput(
            Array.isArray(pathsOverride) ? pathsOverride.join("\n") : pathsOverride
        );
    } else if (libraryRootPaths.length === 0 && input && input.value) {
        libraryRootPaths = parseRootPathsInput(input.value);
    }
    const paths = [...libraryRootPaths];
    if (input) {
        input.value = paths.join("\n");
    }
    if (!paths.includes(selectedLibraryRootPath)) {
        selectedLibraryRootPath = "";
    }
    if (removeBtn) {
        removeBtn.disabled = !selectedLibraryRootPath;
    }
    if (listEl) {
        _populateRootPathsListElement(listEl, paths, true);
    }
    if (browserListEl) {
        _populateRootPathsListElement(browserListEl, paths, false);
    }
}

function _populateRootPathsListElement(listEl, paths, allowSelect) {
    listEl.innerHTML = "";
    if (paths.length === 0) {
        const emptyItem = document.createElement("li");
        emptyItem.style.padding = "0.6rem 0.75rem";
        emptyItem.style.color = "var(--text-muted)";
        emptyItem.style.fontSize = "0.85rem";
        emptyItem.textContent = "No folders added yet.";
        listEl.appendChild(emptyItem);
        return;
    }
    paths.forEach((pathValue) => {
        const row = document.createElement("li");
        row.style.display = "flex";
        row.style.alignItems = "center";
        row.style.justifyContent = "space-between";
        row.style.gap = "8px";
        row.style.padding = "0.45rem 0.75rem";
        row.style.borderBottom = "1px solid var(--border-color)";
        row.style.color = "var(--text-primary)";
        if (allowSelect) {
            row.style.cursor = "pointer";
            if (selectedLibraryRootPath === pathValue) {
                row.style.backgroundColor = "rgba(59, 130, 246, 0.2)";
            }
        }

        const pathLabel = document.createElement("span");
        pathLabel.style.fontFamily = "monospace";
        pathLabel.style.fontSize = "0.85rem";
        pathLabel.style.color = "var(--text-primary)";
        pathLabel.style.wordBreak = "break-all";
        pathLabel.textContent = pathValue;

        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "btn btn-secondary btn-sm";
        deleteBtn.style.padding = "0.15rem 0.45rem";
        deleteBtn.textContent = "×";
        deleteBtn.title = "Remove path";
        deleteBtn.onclick = (event) => {
            if (event && typeof event.stopPropagation === "function") {
                event.stopPropagation();
            }
            removeLibraryRootPath(pathValue);
        };

        if (allowSelect) {
            row.onclick = () => {
                selectedLibraryRootPath = pathValue;
                renderLibraryRootPathsList(paths);
            };
        }

        row.appendChild(pathLabel);
        row.appendChild(deleteBtn);
        listEl.appendChild(row);
    });
}

function removeLibraryRootPath(pathToRemove) {
    const updated = libraryRootPaths.filter((p) => p !== pathToRemove);
    if (selectedLibraryRootPath === pathToRemove) {
        selectedLibraryRootPath = "";
    }
    renderLibraryRootPathsList(updated);
}

function appendSelectedFolderToRootPaths() {
    const candidates = selectedBrowserDirectories.size > 0
        ? Array.from(selectedBrowserDirectories)
        : (selectedBrowserDirectory ? [selectedBrowserDirectory] : []);
    if (candidates.length === 0) {
        return false;
    }
    const existing = [...libraryRootPaths];
    for (const candidate of candidates) {
        if (candidate && !existing.includes(candidate)) {
            existing.push(candidate);
        }
    }
    selectedBrowserDirectories.clear();
    renderLibraryRootPathsList(existing);
    return true;
}

async function openFolderBrowser(initialPath) {
    const existingRoots = [...libraryRootPaths];
    const parsedInitial = initialPath ? parseRootPathsInput(initialPath)[0] : "";
    currentBrowserDirectory = parsedInitial || existingRoots[0] || "";
    selectedBrowserDirectory = currentBrowserDirectory;
    selectedBrowserDirectories.clear();
    renderLibraryRootPathsList();
    openModal("folderBrowserModal");
    await loadDirectory(currentBrowserDirectory);
}

async function loadDirectory(directoryPath) {
    const listContainer = document.getElementById("folderList");
    const pathInput = document.getElementById("folderCurrentPath");
    const displaySpan = document.getElementById("selectedFolderDisplay");
    const shortcutsContainer = document.getElementById("folderShortcuts");

    listContainer.innerHTML = '<li style="padding: 1rem; color: var(--text-muted); text-align: center;">Loading folders...</li>';
    try {
        const data = await api.browseFilesystem(directoryPath);
        currentBrowserDirectory = data.current_path;
        selectedBrowserDirectory = data.current_path;
        pathInput.value = data.current_path;
        displaySpan.textContent = `Selected: ${data.current_path}`;

        // Render shortcuts
        if (data.shortcuts && data.shortcuts.length > 0) {
            shortcutsContainer.innerHTML = "";
            data.shortcuts.forEach((shortcut) => {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "btn btn-secondary btn-sm";
                button.style.fontSize = "0.75rem";
                button.style.padding = "0.2rem 0.5rem";
                button.textContent = shortcut;
                button.onclick = () => loadDirectory(shortcut);
                shortcutsContainer.appendChild(button);
            });
        }

        // Configure Up button
        const upButton = document.getElementById("btnFolderUp");
        if (data.parent_path) {
            upButton.disabled = false;
            upButton.onclick = () => loadDirectory(data.parent_path);
        } else {
            upButton.disabled = true;
        }

        // Render directories
        listContainer.innerHTML = "";
        if (!data.directories || data.directories.length === 0) {
            listContainer.innerHTML = '<li style="padding: 1.5rem; color: var(--text-muted); text-align: center;"><em>No subfolders in this directory</em></li>';
            return;
        }

        data.directories.forEach((dir) => {
            const item = document.createElement("li");
            item.style.padding = "0.5rem 0.75rem";
            item.style.display = "flex";
            item.style.alignItems = "center";
            item.style.gap = "8px";
            item.style.cursor = "pointer";
            item.style.borderBottom = "1px solid var(--border-color)";
            item.style.transition = "background-color 0.15s ease";

            const checkbox = document.createElement("input");
            checkbox.type = "checkbox";
            checkbox.checked = selectedBrowserDirectories.has(dir.path);
            checkbox.onclick = (event) => {
                if (event && typeof event.stopPropagation === "function") {
                    event.stopPropagation();
                }
                if (checkbox.checked) {
                    selectedBrowserDirectories.add(dir.path);
                } else {
                    selectedBrowserDirectories.delete(dir.path);
                }
                displaySpan.textContent = selectedBrowserDirectories.size > 0
                    ? `Selected (${selectedBrowserDirectories.size}): ${Array.from(selectedBrowserDirectories).join(", ")}`
                    : `Selected: ${selectedBrowserDirectory}`;
            };

            const iconSpan = document.createElement("span");
            iconSpan.textContent = "📁";
            const nameSpan = document.createElement("span");
            nameSpan.style.flex = "1";
            nameSpan.style.fontWeight = "500";
            nameSpan.textContent = dir.name;

            item.appendChild(checkbox);
            item.appendChild(iconSpan);
            item.appendChild(nameSpan);

            item.onmouseover = () => {
                if (selectedBrowserDirectory !== dir.path) {
                    item.style.backgroundColor = "rgba(255, 255, 255, 0.04)";
                }
            };
            item.onmouseout = () => {
                if (selectedBrowserDirectory !== dir.path) {
                    item.style.backgroundColor = "";
                }
            };

            // Single click: select folder
            item.onclick = () => {
                selectedBrowserDirectory = dir.path;
                displaySpan.textContent = `Selected: ${dir.path}`;
                Array.from(listContainer.children).forEach((child) => {
                    child.style.backgroundColor = "";
                });
                item.style.backgroundColor = "rgba(99, 102, 241, 0.18)";
            };

            // Double click: navigate into folder
            item.ondblclick = () => {
                loadDirectory(dir.path);
            };

            listContainer.appendChild(item);
        });
    } catch (error) {
        listContainer.innerHTML = `<li style="padding: 1rem; color: var(--accent-red); text-align: center;">${escapeHtml(error.message)}</li>`;
    }
}

// -------------------------------------------------------------
// 5. Configuration
// -------------------------------------------------------------
async function loadConfig() {
    try {
        const configuration = await api.getConfig();
        document.getElementById("cfgTmdbApiKey").value = configuration.tmdb_api_key || "";
        document.getElementById("cfgScanConcurrency").value = configuration.scan_concurrency || 8;
        const cfgScheduledScanInterval = document.getElementById("cfgScheduledScanIntervalHours");
        if (cfgScheduledScanInterval) {
            cfgScheduledScanInterval.value = configuration.scheduled_scan_interval_hours ?? 4;
        }
        const cfgScheduledScanEnabled = document.getElementById("cfgScheduledScanEnabled");
        if (cfgScheduledScanEnabled) {
            cfgScheduledScanEnabled.checked = configuration.scheduled_scan_enabled ?? true;
        }
        const cfgFilesystemWatchingEnabled = document.getElementById("cfgFilesystemWatchingEnabled");
        if (cfgFilesystemWatchingEnabled) {
            cfgFilesystemWatchingEnabled.checked = configuration.filesystem_watching_enabled ?? true;
        }
        const cfgFilesystemWatchingDebounce = document.getElementById("cfgFilesystemWatchingDebounceSeconds");
        if (cfgFilesystemWatchingDebounce) {
            cfgFilesystemWatchingDebounce.value = configuration.filesystem_watching_debounce_seconds ?? 30;
        }
        document.getElementById("cfgOpenSubtitlesUsername").value = configuration.opensubtitles_username || "";
        document.getElementById("cfgOpenSubtitlesApiKey").value = configuration.opensubtitles_api_key || "";
        const cfgJellyfinUrl = document.getElementById("cfgJellyfinUrl");
        if (cfgJellyfinUrl) {
            cfgJellyfinUrl.value = configuration.jellyfin_url || "";
        }
        updateJellyfinApiKeyDisplay(Boolean(configuration.jellyfin_api_key));
        const cfgMalClientId = document.getElementById("cfgMalClientId");
        if (cfgMalClientId) {
            cfgMalClientId.value = configuration.myanimelist_client_id || "";
        }
        updateMalSecretDisplay(Boolean(configuration.myanimelist_client_secret));
        updateMalStatusDisplay(Boolean(configuration.myanimelist_authenticated));
        document.getElementById("cfgCacheDirectory").value = configuration.cache_directory || "";
        const configurationLogLevel = document.getElementById("cfgLogLevel");
        if (configurationLogLevel) {
            configurationLogLevel.value = configuration.log_level || "INFO";
        }
    } catch (error) {
        showAlert(`Failed loading configuration: ${error.message}`, "error");
    }
}

async function saveConfig(event) {
    event.preventDefault();
    const payload = {
        tmdb_api_key: document.getElementById("cfgTmdbApiKey").value.trim(),
        scan_concurrency: parseInt(document.getElementById("cfgScanConcurrency").value, 10),
        opensubtitles_username: document.getElementById("cfgOpenSubtitlesUsername").value.trim(),
        opensubtitles_api_key: document.getElementById("cfgOpenSubtitlesApiKey").value.trim(),
        cache_directory: document.getElementById("cfgCacheDirectory").value.trim(),
    };
    const cfgScheduledScanInterval = document.getElementById("cfgScheduledScanIntervalHours");
    if (cfgScheduledScanInterval) {
        payload.scheduled_scan_interval_hours = parseInt(cfgScheduledScanInterval.value, 10);
    }
    const cfgScheduledScanEnabled = document.getElementById("cfgScheduledScanEnabled");
    if (cfgScheduledScanEnabled) {
        payload.scheduled_scan_enabled = cfgScheduledScanEnabled.checked;
    }
    const cfgFilesystemWatchingEnabled = document.getElementById("cfgFilesystemWatchingEnabled");
    if (cfgFilesystemWatchingEnabled) {
        payload.filesystem_watching_enabled = cfgFilesystemWatchingEnabled.checked;
    }
    const cfgFilesystemWatchingDebounce = document.getElementById("cfgFilesystemWatchingDebounceSeconds");
    if (cfgFilesystemWatchingDebounce) {
        payload.filesystem_watching_debounce_seconds = parseInt(cfgFilesystemWatchingDebounce.value, 10);
    }
    const configurationLogLevel = document.getElementById("cfgLogLevel");
    if (configurationLogLevel) {
        payload.log_level = configurationLogLevel.value;
    }
    const password = document.getElementById("cfgOpenSubtitlesPassword").value;
    if (password) {
        payload.opensubtitles_password = password;
    }
    const cfgJellyfinUrl = document.getElementById("cfgJellyfinUrl");
    if (cfgJellyfinUrl) {
        payload.jellyfin_url = cfgJellyfinUrl.value.trim();
    }
    const cfgJellyfinApiKey = document.getElementById("cfgJellyfinApiKey");
    if (cfgJellyfinApiKey && cfgJellyfinApiKey.value.trim()) {
        payload.jellyfin_api_key = cfgJellyfinApiKey.value.trim();
    }
    const cfgMalClientId = document.getElementById("cfgMalClientId");
    if (cfgMalClientId) {
        payload.myanimelist_client_id = cfgMalClientId.value.trim();
    }
    const cfgMalClientSecret = document.getElementById("cfgMalClientSecret");
    if (cfgMalClientSecret && cfgMalClientSecret.value.trim()) {
        payload.myanimelist_client_secret = cfgMalClientSecret.value.trim();
    }

    try {
        await api.updateConfig(payload);
        if (payload.jellyfin_api_key && cfgJellyfinApiKey) {
            cfgJellyfinApiKey.value = "";
            updateJellyfinApiKeyDisplay(true);
        }
        if (payload.myanimelist_client_secret && cfgMalClientSecret) {
            cfgMalClientSecret.value = "";
            updateMalSecretDisplay(true);
        }
        showAlert("Configuration saved successfully!", "success");
    } catch (error) {
        showAlert(`Failed saving configuration: ${error.message}`, "error");
    }
}

let pendingMalCodeVerifier = null;

function updateJellyfinApiKeyDisplay(hasApiKey) {
    const cfgJellyfinApiKey = document.getElementById("cfgJellyfinApiKey");
    const clearApiKeyButton = document.getElementById("btnJellyfinClearApiKey");
    if (cfgJellyfinApiKey) {
        cfgJellyfinApiKey.placeholder = hasApiKey
            ? "API key saved (leave blank to keep current)"
            : "Enter Jellyfin API Key";
    }
    if (clearApiKeyButton) {
        clearApiKeyButton.classList.toggle("hidden", !hasApiKey);
    }
}

async function clearJellyfinApiKey() {
    try {
        await api.updateConfig({ clear_jellyfin_api_key: true });
        const cfgJellyfinApiKey = document.getElementById("cfgJellyfinApiKey");
        if (cfgJellyfinApiKey) {
            cfgJellyfinApiKey.value = "";
        }
        updateJellyfinApiKeyDisplay(false);
        showAlert("Saved Jellyfin API Key cleared.", "success");
    } catch (error) {
        showAlert(`Failed clearing Jellyfin API Key: ${error.message}`, "error");
    }
}

function updateMalSecretDisplay(hasSecret) {
    const cfgMalClientSecret = document.getElementById("cfgMalClientSecret");
    const clearSecretBtn = document.getElementById("btnMalClearSecret");
    if (cfgMalClientSecret) {
        cfgMalClientSecret.placeholder = hasSecret
            ? "Secret saved (leave blank to keep current)"
            : "Required for 'Web' apps; leave blank for 'Other' apps";
    }
    if (clearSecretBtn) {
        clearSecretBtn.classList.toggle("hidden", !hasSecret);
    }
}

async function clearMalClientSecret() {
    try {
        await api.updateConfig({ clear_myanimelist_client_secret: true });
        const cfgMalClientSecret = document.getElementById("cfgMalClientSecret");
        if (cfgMalClientSecret) {
            cfgMalClientSecret.value = "";
        }
        updateMalSecretDisplay(false);
        showAlert("Saved MyAnimeList Client Secret cleared.", "success");
    } catch (error) {
        showAlert(`Failed clearing MyAnimeList Client Secret: ${error.message}`, "error");
    }
}

function updateMalStatusDisplay(authenticated) {
    const statusText = document.getElementById("malAuthStatusText");
    const disconnectBtn = document.getElementById("btnMalDisconnect");
    if (statusText) {
        statusText.textContent = authenticated ? "Connected to MyAnimeList" : "Not connected";
    }
    if (disconnectBtn) {
        disconnectBtn.classList.toggle("hidden", !authenticated);
    }
}

async function startMalAuthFlow() {
    const cfgMalClientId = document.getElementById("cfgMalClientId");
    const cfgMalClientSecret = document.getElementById("cfgMalClientSecret");
    const clientId = cfgMalClientId ? cfgMalClientId.value.trim() : "";
    if (!clientId) {
        showAlert("Please enter a MyAnimeList Client ID first.", "error");
        return;
    }
    // Open the popup synchronously within the user-click gesture so browsers
    // do not block it after async config/auth API requests resolve.
    const authWindow =
        typeof window !== "undefined" && typeof window.open === "function"
            ? window.open("", "_blank")
            : null;
    const configPayload = { myanimelist_client_id: clientId };
    if (cfgMalClientSecret && cfgMalClientSecret.value.trim()) {
        configPayload.myanimelist_client_secret = cfgMalClientSecret.value.trim();
    }
    try {
        await api.updateConfig(configPayload);
        if (configPayload.myanimelist_client_secret && cfgMalClientSecret) {
            cfgMalClientSecret.value = "";
            updateMalSecretDisplay(true);
        }
        const authResult = await api.generateMalAuthUrl();
        pendingMalCodeVerifier = authResult.code_verifier || null;
        const codeContainer = document.getElementById("malAuthCodeContainer");
        if (codeContainer) {
            codeContainer.classList.remove("hidden");
        }
        const authUrlLink = document.getElementById("malAuthUrlLink");
        const authLinkContainer = document.getElementById("malAuthLinkContainer");
        if (authResult && authResult.auth_url) {
            if (authUrlLink) {
                authUrlLink.href = authResult.auth_url;
            }
            if (authLinkContainer) {
                authLinkContainer.classList.remove("hidden");
            }
            if (authWindow && !authWindow.closed) {
                authWindow.location.href = authResult.auth_url;
                try {
                    authWindow.opener = null;
                } catch (_err) {
                    // Ignore cross-origin opener assignment errors.
                }
            } else {
                showAlert(
                    "Popup blocked by browser. Click 'Open MyAnimeList Login' below to sign in.",
                    "info",
                    8000,
                );
            }
        } else {
            if (authWindow && !authWindow.closed) {
                authWindow.close();
            }
            showAlert("Failed generating MyAnimeList login URL.", "error");
        }
    } catch (error) {
        if (authWindow && !authWindow.closed) {
            authWindow.close();
        }
        showAlert(`Failed starting MyAnimeList login: ${error.message}`, "error");
    }
}

async function submitMalAuthCode() {
    const codeInput = document.getElementById("cfgMalAuthCode");
    const rawCode = codeInput ? codeInput.value.trim() : "";
    if (!rawCode) {
        showAlert("Please paste the redirect URL or authorization code.", "error");
        return;
    }
    try {
        await api.exchangeMalAuthCode(rawCode, pendingMalCodeVerifier);
        pendingMalCodeVerifier = null;
        if (codeInput) {
            codeInput.value = "";
        }
        const codeContainer = document.getElementById("malAuthCodeContainer");
        if (codeContainer) {
            codeContainer.classList.add("hidden");
        }
        updateMalStatusDisplay(true);
        showAlert("Connected to MyAnimeList!", "success");
    } catch (error) {
        showAlert(`MyAnimeList login failed: ${error.message}`, "error");
    }
}

async function disconnectMalAccount() {
    try {
        await api.disconnectMal();
        updateMalStatusDisplay(false);
        showAlert("Disconnected from MyAnimeList.", "success");
    } catch (error) {
        showAlert(`Failed disconnecting MyAnimeList: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// Initialization & Global Event Listeners
// -------------------------------------------------------------
document.addEventListener("DOMContentLoaded", () => {
    const btnMalConnect = document.getElementById("btnMalConnect");
    if (btnMalConnect && typeof btnMalConnect.addEventListener === "function") {
        btnMalConnect.addEventListener("click", startMalAuthFlow);
    }
    const btnMalSubmitCode = document.getElementById("btnMalSubmitCode");
    if (btnMalSubmitCode && typeof btnMalSubmitCode.addEventListener === "function") {
        btnMalSubmitCode.addEventListener("click", submitMalAuthCode);
    }
    const btnMalDisconnect = document.getElementById("btnMalDisconnect");
    if (btnMalDisconnect && typeof btnMalDisconnect.addEventListener === "function") {
        btnMalDisconnect.addEventListener("click", disconnectMalAccount);
    }
    const btnJellyfinClearApiKey = document.getElementById("btnJellyfinClearApiKey");
    if (btnJellyfinClearApiKey && typeof btnJellyfinClearApiKey.addEventListener === "function") {
        btnJellyfinClearApiKey.addEventListener("click", clearJellyfinApiKey);
    }
    const btnMalClearSecret = document.getElementById("btnMalClearSecret");
    if (btnMalClearSecret && typeof btnMalClearSecret.addEventListener === "function") {
        btnMalClearSecret.addEventListener("click", clearMalClientSecret);
    }
    // Navigation
    document.querySelectorAll(".nav-tab").forEach((btn) => {
        btn.onclick = () => switchTab(btn.dataset.tab);
    });
    const btnBackToBrowse = document.getElementById("btnBackToBrowse");
    if (btnBackToBrowse) {
        btnBackToBrowse.onclick = () => switchTab("browse");
    }

    // Close Modals
    document.querySelectorAll("[data-close]").forEach((btn) => {
        btn.onclick = () => closeModal(btn.dataset.close);
    });

    // Dashboard
    document.getElementById("btnQuickScan").onclick = () => {
        switchTab("scan");
        document.getElementById("btnStartScan").click();
    };

    // Scan Monitor
    document.getElementById("btnStartScan").onclick = async () => {
        const libraryId = document.getElementById("scanLibrarySelect").value || null;
        const passNumber = parseInt(document.getElementById("scanPassSelect").value, 10);
        const forceRefresh = document.getElementById("scanForceRefresh").checked;
        try {
            await api.startScan({ library_id: libraryId, pass_number: passNumber, force_refresh: forceRefresh });
            renderScanStatus({ running: "new" });
            showAlert("Scan job queued and started", "success");
        } catch (error) {
            showAlert(`Could not start scan: ${error.message}`, "error");
        }
    };

    document.getElementById("btnCancelScan").onclick = async () => {
        try {
            await api.cancelScan();
            showAlert("Cancel request sent", "success");
        } catch (error) {
            showAlert(`Could not cancel scan: ${error.message}`, "error");
        }
    };

    // Browse filters
    const btnTypeSeries = document.getElementById("browseTypeSeries");
    const btnTypeMovies = document.getElementById("browseTypeMovies");
    const btnTypeAnime = document.getElementById("browseTypeAnime");
    const btnTypeCollections = document.getElementById("browseTypeCollections");

    function updateBrowseTypeButtons(activeType) {
        currentBrowseType = activeType;
        if (btnTypeSeries) btnTypeSeries.className = activeType === "series" ? "btn btn-primary" : "btn btn-secondary";
        if (btnTypeMovies) btnTypeMovies.className = activeType === "movie" ? "btn btn-primary" : "btn btn-secondary";
        if (btnTypeAnime) btnTypeAnime.className = activeType === "anime" ? "btn btn-primary" : "btn btn-secondary";
        if (btnTypeCollections) btnTypeCollections.className = activeType === "collections" ? "btn btn-primary" : "btn btn-secondary";
        const librarySelect = document.getElementById("browseLibrary");
        if (librarySelect) librarySelect.value = "";
        loadBrowse();
    }

    if (btnTypeSeries) {
        btnTypeSeries.onclick = () => updateBrowseTypeButtons("series");
    }
    if (btnTypeMovies) {
        btnTypeMovies.onclick = () => updateBrowseTypeButtons("movie");
    }
    if (btnTypeAnime) {
        btnTypeAnime.onclick = () => updateBrowseTypeButtons("anime");
    }
    if (btnTypeCollections) {
        btnTypeCollections.onclick = () => updateBrowseTypeButtons("collections");
    }

    const btnCreateCollection = document.getElementById("btnCreateCollection");
    const newCollectionNameInput = document.getElementById("newCollectionName");
    const newCollectionOverviewInput = document.getElementById("newCollectionOverview");
    async function handleCreateCollection() {
        if (!newCollectionNameInput) return;
        const name = newCollectionNameInput.value.trim();
        const overview = newCollectionOverviewInput ? newCollectionOverviewInput.value.trim() : "";
        if (!name) {
            showAlert("Collection name is required", "error");
            return;
        }
        try {
            await api.createCollection({ name, overview });
            newCollectionNameInput.value = "";
            if (newCollectionOverviewInput) newCollectionOverviewInput.value = "";
            showAlert(`Created custom collection '${name}'`);
            await loadCollectionsView();
        } catch (error) {
            showAlert(`Failed creating collection: ${error.message}`, "error");
        }
    }
    if (btnCreateCollection) {
        btnCreateCollection.onclick = handleCreateCollection;
    }
    if (newCollectionNameInput) {
        newCollectionNameInput.onkeydown = (e) => {
            if (e.key === "Enter") {
                e.preventDefault();
                handleCreateCollection();
            }
        };
    }

    const browseSearch = document.getElementById("browseSearch");
    if (browseSearch) {
        browseSearch.oninput = debounce(loadBrowse, 300);
    }
    const browseSort = document.getElementById("browseSort");
    if (browseSort) {
        browseSort.onchange = loadBrowse;
    }
    const browseLibrary = document.getElementById("browseLibrary");
    if (browseLibrary) {
        browseLibrary.onchange = loadBrowse;
    }
    const browseWatchStatus = document.getElementById("browseWatchStatus");
    if (browseWatchStatus) {
        browseWatchStatus.onchange = loadBrowse;
    }

    // Logs controls
    const logLevelSelect = document.getElementById("logLevelSelect");
    if (logLevelSelect) {
        logLevelSelect.onchange = () => renderRunningLogs();
    }
    const btnClearLogs = document.getElementById("btnClearLogs");
    if (btnClearLogs) {
        btnClearLogs.onclick = () => {
            recordedLogs = [];
            const runningConsole = document.getElementById("runningLogConsole");
            if (runningConsole) runningConsole.innerHTML = "";
        };
    }
    const btnRefreshLogs = document.getElementById("btnRefreshLogs");
    if (btnRefreshLogs) {
        btnRefreshLogs.onclick = () => loadLogs();
    }

    // TMDB Match modal
    document.getElementById("btnTmdbSearch").onclick = searchTmdb;
    document.getElementById("tmdbSearchQuery").onkeydown = (e) => {
        if (e.key === "Enter") searchTmdb();
    };

    // OpenSubtitles Search modal
    const btnSubtitleSearch = document.getElementById("btnSubtitleSearch");
    if (btnSubtitleSearch) {
        btnSubtitleSearch.onclick = searchSubtitlesInModal;
    }
    const subtitleSearchQuery = document.getElementById("subtitleSearchQuery");
    if (subtitleSearchQuery) {
        subtitleSearchQuery.onkeydown = (e) => {
            if (e.key === "Enter") searchSubtitlesInModal();
        };
    }
    const subtitleSearchLanguage = document.getElementById("subtitleSearchLanguage");
    if (subtitleSearchLanguage) {
        subtitleSearchLanguage.onkeydown = (e) => {
            if (e.key === "Enter") searchSubtitlesInModal();
        };
    }

    // MAL Season / Episode Match modal
    const btnMalMatchSearch = document.getElementById("btnMalMatchSearch");
    if (btnMalMatchSearch) {
        btnMalMatchSearch.onclick = searchMalForSeason;
    }
    const malMatchSearchQuery = document.getElementById("malMatchSearchQuery");
    if (malMatchSearchQuery) {
        malMatchSearchQuery.onkeydown = (e) => {
            if (e.key === "Enter") searchMalForSeason();
        };
    }
    const malMatchMediaTypeFilter = document.getElementById("malMatchMediaTypeFilter");
    if (malMatchMediaTypeFilter) {
        malMatchMediaTypeFilter.onchange = renderMalMatchResults;
    }
    document.querySelectorAll(".mal-sortable-header").forEach((header) => {
        header.onclick = () => toggleMalSort(header.getAttribute("data-sort-key"));
    });

    // Rename modal
    document.getElementById("btnPreviewRename").onclick = loadRenamePreview;
    document.getElementById("btnApplyRename").onclick = applyRename;

    // Config form
    document.getElementById("configForm").onsubmit = saveConfig;

    // Library / Source CRUD
    document.getElementById("btnOpenAddLibrary").onclick = () => {
        document.getElementById("libraryForm").reset();
        document.getElementById("libId").value = "";
        document.getElementById("libRootPath").value = "";
        selectedLibraryRootPath = "";
        renderLibraryRootPathsList([]);
        document.getElementById("libraryModalTitle").textContent = "Add Media Source";
        openModal("libraryModal");
    };

    document.getElementById("btnSaveLibrary").onclick = async () => {
        const id = document.getElementById("libId").value;
        const name = document.getElementById("libName").value.trim();
        const mediaType = document.getElementById("libMediaType").value;
        const rootPaths = libraryRootPaths.length > 0
            ? [...libraryRootPaths]
            : parseRootPathsInput(document.getElementById("libRootPath").value);
        const enabled = document.getElementById("libEnabled").checked;

        if (!name || rootPaths.length === 0) {
            showAlert("Name and at least one root path are required", "error");
            return;
        }

        try {
            if (id) {
                await api.updateLibrary(id, {
                    name,
                    root_path: rootPaths[0],
                    root_paths: rootPaths,
                    enabled,
                });
            } else {
                await api.createLibrary({
                    name,
                    media_type: mediaType,
                    root_path: rootPaths[0],
                    root_paths: rootPaths,
                    enabled,
                });
            }
            browseLibrariesCache = null;
            closeModal("libraryModal");
            loadLibraries();
            showAlert("Media source saved successfully", "success");
        } catch (error) {
            showAlert(`Failed saving media source: ${error.message}`, "error");
        }
    };

    // Folder Finder / Browser
    const btnBrowseFolder = document.getElementById("btnBrowseFolder");
    if (btnBrowseFolder) {
        btnBrowseFolder.onclick = () => openFolderBrowser();
    }
    const btnRemoveRootPath = document.getElementById("btnRemoveRootPath");
    if (btnRemoveRootPath) {
        btnRemoveRootPath.onclick = () => {
            if (selectedLibraryRootPath) {
                removeLibraryRootPath(selectedLibraryRootPath);
            }
        };
    }
    const btnFolderGo = document.getElementById("btnFolderGo");
    if (btnFolderGo) {
        btnFolderGo.onclick = () => {
            const enteredPath = document.getElementById("folderCurrentPath").value.trim();
            if (enteredPath) {
                loadDirectory(enteredPath);
            }
        };
    }
    const folderCurrentPath = document.getElementById("folderCurrentPath");
    if (folderCurrentPath) {
        folderCurrentPath.onkeydown = (event) => {
            if (event.key === "Enter") {
                const enteredPath = folderCurrentPath.value.trim();
                if (enteredPath) {
                    loadDirectory(enteredPath);
                }
            }
        };
    }
    const btnAddFolder = document.getElementById("btnAddFolder");
    if (btnAddFolder) {
        btnAddFolder.onclick = () => {
            if (appendSelectedFolderToRootPaths()) {
                const displaySpan = document.getElementById("selectedFolderDisplay");
                if (displaySpan) {
                    displaySpan.textContent = `Added: ${selectedBrowserDirectory}`;
                }
            }
        };
    }
    const btnSelectFolder = document.getElementById("btnSelectFolder");
    if (btnSelectFolder) {
        btnSelectFolder.onclick = () => {
            appendSelectedFolderToRootPaths();
            closeModal("folderBrowserModal");
        };
    }

    // Manual Metadata Mapper Modal
    // Manual Metadata Mapper Modal
    document.getElementById("btnManualMapperSearch").onclick = searchManualMapperTmdb;
    const manualMapperSearchQuery = document.getElementById("manualMapperSearchQuery");
    if (manualMapperSearchQuery) {
        manualMapperSearchQuery.onkeydown = (event) => {
            if (event.key === "Enter") {
                event.preventDefault();
                searchManualMapperTmdb();
            }
        };
    }
    document.getElementById("btnManualMapperLoadSeason").onclick = () => {
        const seasonSelect = document.getElementById("manualMapperSeasonSelect");
        const seasonNumber = Number(seasonSelect ? seasonSelect.value || 1 : 1);
        loadSeasonEpisodesForMapper(seasonNumber, false);
    };
    document.getElementById("btnManualMapperAddEntry").onclick = () => {
        const seasonSelect = document.getElementById("manualMapperSeasonSelect");
        const seasonNumber = Number(seasonSelect ? seasonSelect.value || 1 : 1);
        loadSeasonEpisodesForMapper(seasonNumber, true);
    };
    document.getElementById("btnApplyManualMappings").onclick = applyManualMappingsFromModal;


    document.querySelector("#librariesTable tbody").onclick = async (event) => {
        const button = event.target.closest("button");
        if (!button) return;
        const action = button.dataset.action;
        const id = button.dataset.id;

        if (action === "scan") {
            switchTab("scan");
            document.getElementById("scanLibrarySelect").value = id;
            document.getElementById("btnStartScan").click();
        } else if (action === "edit") {
            try {
                const libraries = await api.getLibraries();
                const libraryItem = libraries.find((item) => item.id === id);
                if (!libraryItem) return;
                document.getElementById("libId").value = libraryItem.id;
                document.getElementById("libName").value = libraryItem.name;
                document.getElementById("libMediaType").value = libraryItem.media_type;
                const rootPaths = (libraryItem.root_paths && libraryItem.root_paths.length)
                    ? libraryItem.root_paths
                    : [libraryItem.root_path || ""];
                selectedLibraryRootPath = "";
                renderLibraryRootPathsList(rootPaths.filter(Boolean));
                document.getElementById("libEnabled").checked = libraryItem.enabled !== false;
                document.getElementById("libraryModalTitle").textContent = "Edit Media Source";
                openModal("libraryModal");
            } catch (error) {
                showAlert(`Failed loading media source for edit: ${error.message}`, "error");
            }
        } else if (action === "delete") {
            if (confirm(`Are you sure you want to delete media source "${id}"?`)) {
                try {
                    await api.deleteLibrary(id);
                    browseLibrariesCache = null;
                    loadLibraries();
                    showAlert("Media source deleted", "success");
                } catch (error) {
                    showAlert(`Could not delete media source: ${error.message}`, "error");
                }
            }
        }
    };

    // Database Explorer & SQL Console bindings
    const dbTableSelect = document.getElementById("dbTableSelect");
    if (dbTableSelect) {
        dbTableSelect.onchange = () => {
            dbCurrentOffset = 0;
            loadDatabaseTableRows();
        };
    }
    const dbRowSearch = document.getElementById("dbRowSearch");
    if (dbRowSearch) {
        dbRowSearch.oninput = debounce(() => {
            dbCurrentOffset = 0;
            loadDatabaseTableRows();
        }, 300);
    }
    const btnDbRefresh = document.getElementById("btnDbRefresh");
    if (btnDbRefresh) btnDbRefresh.onclick = loadDatabaseTab;
    const btnDbPrevPage = document.getElementById("btnDbPrevPage");
    if (btnDbPrevPage) {
        btnDbPrevPage.onclick = () => {
            dbCurrentOffset = Math.max(0, dbCurrentOffset - dbPageLimit);
            loadDatabaseTableRows();
        };
    }
    const btnDbNextPage = document.getElementById("btnDbNextPage");
    if (btnDbNextPage) {
        btnDbNextPage.onclick = () => {
            dbCurrentOffset += dbPageLimit;
            loadDatabaseTableRows();
        };
    }
    const dbRowsBody = document.getElementById("dbRowsBody");
    if (dbRowsBody) {
        dbRowsBody.onclick = (event) => {
            const button = event.target.closest("button[data-db-action]");
            if (!button) return;
            const rowIndex = Number.parseInt(button.dataset.rowIndex, 10);
            if (button.dataset.dbAction === "edit") {
                openDbEditModal(rowIndex);
            } else if (button.dataset.dbAction === "delete") {
                deleteDbRow(rowIndex);
            }
        };
    }
    const btnSaveDbRow = document.getElementById("btnSaveDbRow");
    if (btnSaveDbRow) btnSaveDbRow.onclick = saveDbEditRow;
    const btnDbRunQuery = document.getElementById("btnDbRunQuery");
    if (btnDbRunQuery) btnDbRunQuery.onclick = runDbSqlQuery;
    const btnCleanupDatabase = document.getElementById("btnCleanupDatabase");
    if (btnCleanupDatabase) btnCleanupDatabase.onclick = runDbCleanup;
    document.querySelectorAll(".db-sql-preset").forEach((presetBtn) => {
        presetBtn.onclick = () => {
            const sqlInput = document.getElementById("dbSqlInput");
            if (sqlInput) {
                sqlInput.value = presetBtn.dataset.sql || "";
            }
        };
    });

    // Initial load
    initSSE();
    loadDashboard();
});

// -------------------------------------------------------------
// 7. Database Explorer & SQL Console
// -------------------------------------------------------------
let dbCurrentTable = "";
let dbCurrentOffset = 0;
const dbPageLimit = 50;
let dbTotalRows = 0;
let dbCurrentColumns = [];
let dbCurrentPrimaryKeyColumns = [];
let dbCurrentRows = [];
let dbEditingRowContext = null;

function formatDbCellValue(value) {
    if (value === null || value === undefined) {
        return '<span style="color: var(--text-muted);">NULL</span>';
    }
    const text = String(value);
    const truncated = text.length > 80 ? `${text.slice(0, 77)}...` : text;
    return escapeHtml(truncated);
}

async function loadDatabaseTab() {
    try {
        const tables = await api.getDatabaseTables();
        const select = document.getElementById("dbTableSelect");
        if (!select) return;
        const previousTable = dbCurrentTable || select.value;
        select.innerHTML = "";
        tables.forEach((tableInfo) => {
            const option = document.createElement("option");
            option.value = tableInfo.name;
            option.textContent = `${tableInfo.name} (${tableInfo.row_count} rows)`;
            select.appendChild(option);
        });
        if (tables.length > 0) {
            const hasPrevious = tables.some((tableInfo) => tableInfo.name === previousTable);
            dbCurrentTable = hasPrevious ? previousTable : tables[0].name;
            select.value = dbCurrentTable;
            await loadDatabaseTableRows();
        }
    } catch (error) {
        showAlert(`Failed loading database tables: ${error.message}`, "error");
    }
}

async function loadDatabaseTableRows() {
    const select = document.getElementById("dbTableSelect");
    const tableName = select ? select.value : dbCurrentTable;
    if (!tableName) return;
    dbCurrentTable = tableName;
    const searchInput = document.getElementById("dbRowSearch");
    const search = searchInput ? searchInput.value.trim() : "";

    try {
        const params = { limit: dbPageLimit, offset: dbCurrentOffset };
        if (search) params.search = search;
        const payload = await api.getDatabaseTableRows(tableName, params);
        dbCurrentColumns = payload.columns || [];
        dbCurrentPrimaryKeyColumns = payload.primary_key || [];
        dbCurrentRows = payload.rows || [];
        dbTotalRows = payload.total || 0;

        const thead = document.getElementById("dbRowsHead");
        const tbody = document.getElementById("dbRowsBody");
        const pageInfo = document.getElementById("dbPageInfo");
        const hasPrimaryKey = dbCurrentPrimaryKeyColumns.length > 0;

        thead.innerHTML = `<tr>${dbCurrentColumns.map((col) => `<th>${escapeHtml(col.name)}</th>`).join("")}${hasPrimaryKey ? "<th>Actions</th>" : ""}</tr>`;

        if (dbCurrentRows.length === 0) {
            const colspan = dbCurrentColumns.length + (hasPrimaryKey ? 1 : 0);
            tbody.innerHTML = `<tr><td colspan="${Math.max(colspan, 1)}" style="color: var(--text-muted); text-align: center;">No rows found.</td></tr>`;
        } else {
            tbody.innerHTML = dbCurrentRows.map((row, rowIndex) => {
                const cells = dbCurrentColumns.map((col) => `<td title="${escapeHtml(row[col.name] ?? "")}">${formatDbCellValue(row[col.name])}</td>`).join("");
                const actions = hasPrimaryKey
                    ? `<td style="white-space: nowrap;">
                        <button class="btn btn-secondary btn-sm" data-db-action="edit" data-row-index="${rowIndex}">Edit</button>
                        <button class="btn btn-danger btn-sm" data-db-action="delete" data-row-index="${rowIndex}">Delete</button>
                    </td>`
                    : "";
                return `<tr>${cells}${actions}</tr>`;
            }).join("");
        }

        const startRow = dbTotalRows === 0 ? 0 : dbCurrentOffset + 1;
        const endRow = Math.min(dbCurrentOffset + dbCurrentRows.length, dbTotalRows);
        pageInfo.textContent = `Showing ${startRow}-${endRow} of ${dbTotalRows} rows`;
        document.getElementById("btnDbPrevPage").disabled = dbCurrentOffset <= 0;
        document.getElementById("btnDbNextPage").disabled = dbCurrentOffset + dbPageLimit >= dbTotalRows;
    } catch (error) {
        showAlert(`Failed loading table rows: ${error.message}`, "error");
    }
}

function buildRowPrimaryKey(row) {
    const primaryKey = {};
    dbCurrentPrimaryKeyColumns.forEach((columnName) => {
        primaryKey[columnName] = row[columnName];
    });
    return primaryKey;
}

function openDbEditModal(rowIndex) {
    const row = dbCurrentRows[rowIndex];
    if (!row) return;
    dbEditingRowContext = {
        tableName: dbCurrentTable,
        primaryKey: buildRowPrimaryKey(row),
        originalRow: row,
    };
    document.getElementById("dbEditModalTitle").textContent = `Edit ${dbCurrentTable} Row`;
    const fieldsContainer = document.getElementById("dbEditFields");
    fieldsContainer.innerHTML = "";

    dbCurrentColumns.forEach((col) => {
        const isPrimaryKey = dbCurrentPrimaryKeyColumns.includes(col.name);
        const value = row[col.name];
        const group = document.createElement("div");
        group.className = "form-group";
        const label = document.createElement("label");
        label.textContent = `${col.name} (${col.type})${isPrimaryKey ? " [PK]" : ""}`;
        group.appendChild(label);

        const input = document.createElement("input");
        input.type = "text";
        input.className = "form-control";
        input.dataset.colName = col.name;
        input.dataset.colType = col.type;
        input.dataset.isNull = value === null || value === undefined ? "true" : "false";
        input.value = value === null || value === undefined ? "" : String(value);
        if (value === null || value === undefined) {
            input.placeholder = "NULL";
        }
        if (isPrimaryKey) {
            input.disabled = true;
        }
        group.appendChild(input);
        fieldsContainer.appendChild(group);
    });
    openModal("dbEditModal");
}

function coerceDbInputValue(rawValue, colType, originalValue) {
    if (rawValue === "" && originalValue === null) {
        return null;
    }
    const upperType = String(colType || "").toUpperCase();
    if (upperType.includes("BOOL")) {
        if (rawValue === "") return null;
        return rawValue.toLowerCase() === "true" || rawValue === "1";
    }
    if (upperType.includes("INT")) {
        if (rawValue === "") return null;
        const parsed = Number.parseInt(rawValue, 10);
        return Number.isNaN(parsed) ? rawValue : parsed;
    }
    if (upperType.includes("FLOAT") || upperType.includes("REAL") || upperType.includes("NUMERIC")) {
        if (rawValue === "") return null;
        const parsed = Number.parseFloat(rawValue);
        return Number.isNaN(parsed) ? rawValue : parsed;
    }
    return rawValue;
}

async function saveDbEditRow() {
    if (!dbEditingRowContext) return;
    const inputs = document.querySelectorAll("#dbEditFields input[data-col-name]");
    const updates = {};
    inputs.forEach((input) => {
        if (input.disabled) return;
        const colName = input.dataset.colName;
        const originalValue = dbEditingRowContext.originalRow[colName];
        const nextValue = coerceDbInputValue(input.value, input.dataset.colType, originalValue);
        if (nextValue !== originalValue) {
            updates[colName] = nextValue;
        }
    });

    if (Object.keys(updates).length === 0) {
        closeModal("dbEditModal");
        return;
    }

    try {
        await api.updateDatabaseRow(dbEditingRowContext.tableName, dbEditingRowContext.primaryKey, updates);
        closeModal("dbEditModal");
        showAlert("Database row updated", "success");
        await loadDatabaseTab();
    } catch (error) {
        showAlert(`Failed updating row: ${error.message}`, "error");
    }
}

async function deleteDbRow(rowIndex) {
    const row = dbCurrentRows[rowIndex];
    if (!row) return;
    const primaryKey = buildRowPrimaryKey(row);
    const label = JSON.stringify(primaryKey);
    if (!confirm(`Delete row ${label} from "${dbCurrentTable}"?`)) return;

    try {
        await api.deleteDatabaseRow(dbCurrentTable, primaryKey);
        showAlert("Database row deleted", "success");
        await loadDatabaseTab();
    } catch (error) {
        showAlert(`Failed deleting row: ${error.message}`, "error");
    }
}

async function runDbSqlQuery() {
    const sqlInput = document.getElementById("dbSqlInput");
    const sql = sqlInput ? sqlInput.value.trim() : "";
    if (!sql) {
        showAlert("Enter a SQL query first", "error");
        return;
    }
    const meta = document.getElementById("dbQueryResultMeta");
    const container = document.getElementById("dbQueryResultContainer");
    const thead = document.getElementById("dbQueryResultHead");
    const tbody = document.getElementById("dbQueryResultBody");

    try {
        const result = await api.executeDatabaseQuery(sql);
        if (result.columns && result.columns.length > 0) {
            meta.textContent = `${result.row_count} row(s) returned`;
            thead.innerHTML = `<tr>${result.columns.map((col) => `<th>${escapeHtml(col)}</th>`).join("")}</tr>`;
            tbody.innerHTML = (result.rows || []).map((row) =>
                `<tr>${result.columns.map((col) => `<td>${formatDbCellValue(row[col])}</td>`).join("")}</tr>`
            ).join("");
            container.style.display = "block";
        } else {
            meta.textContent = `Query executed (${result.affected_rows ?? 0} row(s) affected)`;
            thead.innerHTML = "";
            tbody.innerHTML = "";
            container.style.display = "none";
            await loadDatabaseTab();
        }
    } catch (error) {
        meta.textContent = "";
        container.style.display = "none";
        showAlert(`SQL error: ${error.message}`, "error");
    }
}

async function runDbCleanup() {
    if (!confirm("Remove orphaned libraries, empty series/movies, and dangling media files?")) return;
    try {
        const summary = await api.cleanupDatabase();
        showAlert(
            `Cleanup complete: ${summary.deleted_libraries} libraries, ${summary.deleted_series} series, ${summary.deleted_movies} movies, ${summary.deleted_media_files} media files removed.`,
            "success"
        );
        await loadDatabaseTab();
    } catch (error) {
        showAlert(`Cleanup failed: ${error.message}`, "error");
    }
}
