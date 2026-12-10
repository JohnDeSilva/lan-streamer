/**
 * Main Single Page Application entrypoint for LAN Streamer Scan Agent.
 */
import { api } from "./api.js";
import { debounce } from "./logic.js";
import { appState, showAlert, openModal, closeModal, switchTab, registerTabLoaders } from "./ui_state.js";
import {
    loadDashboard, loadLibraries, loadScanMonitor, renderScanStatus,
    renderRunningLogs, initSSE, loadLogs,
} from "./ui_dashboard.js";
import { loadBrowse, loadCollectionsView } from "./ui_browse.js";
import {
    searchMalForSeason, renderMalMatchResults, toggleMalSort,
    searchTmdb, searchSubtitlesInModal,
} from "./ui_modals_match.js";
import {
    loadRenamePreview, applyRename, searchManualMapperTmdb,
    loadSeasonEpisodesForMapper, applyManualMappingsFromModal,
    parseRootPathsInput, renderLibraryRootPathsList, removeLibraryRootPath,
    appendSelectedFolderToRootPaths, openFolderBrowser, loadDirectory,
} from "./ui_modals_tools.js";
import {
    loadConfig, saveConfig, clearJellyfinApiKey, clearMalClientSecret,
    startMalAuthFlow, submitMalAuthCode, disconnectMalAccount,
} from "./ui_settings.js";
import {
    loadDatabaseTab, loadDatabaseTableRows, openDbEditModal,
    saveDbEditRow, deleteDbRow, runDbSqlQuery, runDbCleanup,
} from "./ui_database.js";

registerTabLoaders({
    dashboard: loadDashboard,
    libraries: loadLibraries,
    scan: loadScanMonitor,
    logs: loadLogs,
    browse: loadBrowse,
    config: loadConfig,
    database: loadDatabaseTab,
});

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
        appState.currentBrowseType = activeType;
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
            appState.recordedLogs = [];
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
        appState.selectedLibraryRootPath = "";
        renderLibraryRootPathsList([]);
        document.getElementById("libraryModalTitle").textContent = "Add Media Source";
        openModal("libraryModal");
    };

    document.getElementById("btnSaveLibrary").onclick = async () => {
        const id = document.getElementById("libId").value;
        const name = document.getElementById("libName").value.trim();
        const mediaType = document.getElementById("libMediaType").value;
        const rootPaths = appState.libraryRootPaths.length > 0
            ? [...appState.libraryRootPaths]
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
            appState.browseLibrariesCache = null;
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
            if (appState.selectedLibraryRootPath) {
                removeLibraryRootPath(appState.selectedLibraryRootPath);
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
                    displaySpan.textContent = `Added: ${appState.selectedBrowserDirectory}`;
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
                appState.selectedLibraryRootPath = "";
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
                    appState.browseLibrariesCache = null;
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
            appState.dbCurrentOffset = 0;
            loadDatabaseTableRows();
        };
    }
    const dbRowSearch = document.getElementById("dbRowSearch");
    if (dbRowSearch) {
        dbRowSearch.oninput = debounce(() => {
            appState.dbCurrentOffset = 0;
            loadDatabaseTableRows();
        }, 300);
    }
    const btnDbRefresh = document.getElementById("btnDbRefresh");
    if (btnDbRefresh) btnDbRefresh.onclick = loadDatabaseTab;
    const btnDbPrevPage = document.getElementById("btnDbPrevPage");
    if (btnDbPrevPage) {
        btnDbPrevPage.onclick = () => {
            appState.dbCurrentOffset = Math.max(0, appState.dbCurrentOffset - appState.dbPageLimit);
            loadDatabaseTableRows();
        };
    }
    const btnDbNextPage = document.getElementById("btnDbNextPage");
    if (btnDbNextPage) {
        btnDbNextPage.onclick = () => {
            appState.dbCurrentOffset += appState.dbPageLimit;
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
