/**
 * Rename, Manual Metadata Mapper, and Folder Browser modals.
 */
import { api } from "./api.js";
import { escapeHtml, matchEpisodesSequentially, buildManualMappingPayload } from "./logic.js";
import { appState, showAlert, openModal, closeModal } from "./ui_state.js";
import { showSeriesDetail } from "./ui_browse.js";

// -------------------------------------------------------------
// Rename Modal
// -------------------------------------------------------------
export async function openRenameModal(mediaType, mediaId) {
    appState.renameTargetItem = { mediaType, mediaId };
    openModal("renameModal");
    loadRenamePreview();
}

export async function loadRenamePreview() {
    if (!appState.renameTargetItem) {
        return;
    }
    const template = document.getElementById("renameTemplate").value.trim();
    const tbody = document.getElementById("renameTableBody");
    tbody.innerHTML = '<tr><td colspan="2">Calculating preview...</td></tr>';
    try {
        const preview = await api.previewRename({
            media_type: appState.renameTargetItem.mediaType,
            media_id: appState.renameTargetItem.mediaId,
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

export async function applyRename() {
    if (!appState.renameTargetItem) {
        return;
    }
    const template = document.getElementById("renameTemplate").value.trim();
    try {
        const result = await api.applyRename({
            media_type: appState.renameTargetItem.mediaType,
            media_id: appState.renameTargetItem.mediaId,
            template,
            dry_run: false,
        });
        closeModal("renameModal");
        showAlert(`Renamed ${result.renamed_count || 0} files on disk!`, "success");
        if (appState.currentDetailItem) {
            showSeriesDetail(appState.currentDetailItem.id);
        }
    } catch (error) {
        showAlert(`Failed applying rename: ${error.message}`, "error");
    }
}

// -------------------------------------------------------------
// Manual Metadata Mapper Modal
// -------------------------------------------------------------
export async function openManualMapperModal(seriesItem) {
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

export async function loadTmdbSeriesForMapper(tmdbIdentifier, seriesTitle) {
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

export async function loadSeasonEpisodesForMapper(seasonNumber, appendToExisting = false) {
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

export async function searchManualMapperTmdb() {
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

export function populateMapperEpisodes(episodesList, tmdbIdentifier, seriesTitle, seasonNumber, appendToExisting = false) {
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

export async function applyManualMappingsFromModal() {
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
let selectedBrowserDirectories = new Set();

export function parseRootPathsInput(rawValue) {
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

export function renderLibraryRootPathsList(pathsOverride = null) {
    const input = document.getElementById("libRootPath");
    const listEl = document.getElementById("libRootPathsList");
    const browserListEl = document.getElementById("browserAddedPathsList");
    const removeBtn = document.getElementById("btnRemoveRootPath");
    if (pathsOverride !== null) {
        appState.libraryRootPaths = parseRootPathsInput(
            Array.isArray(pathsOverride) ? pathsOverride.join("\n") : pathsOverride
        );
    } else if (appState.libraryRootPaths.length === 0 && input && input.value) {
        appState.libraryRootPaths = parseRootPathsInput(input.value);
    }
    const paths = [...appState.libraryRootPaths];
    if (input) {
        input.value = paths.join("\n");
    }
    if (!paths.includes(appState.selectedLibraryRootPath)) {
        appState.selectedLibraryRootPath = "";
    }
    if (removeBtn) {
        removeBtn.disabled = !appState.selectedLibraryRootPath;
    }
    if (listEl) {
        _populateRootPathsListElement(listEl, paths, true);
    }
    if (browserListEl) {
        _populateRootPathsListElement(browserListEl, paths, false);
    }
}

export function _populateRootPathsListElement(listEl, paths, allowSelect) {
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
            if (appState.selectedLibraryRootPath === pathValue) {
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
                appState.selectedLibraryRootPath = pathValue;
                renderLibraryRootPathsList(paths);
            };
        }

        row.appendChild(pathLabel);
        row.appendChild(deleteBtn);
        listEl.appendChild(row);
    });
}

export function removeLibraryRootPath(pathToRemove) {
    const updated = appState.libraryRootPaths.filter((p) => p !== pathToRemove);
    if (appState.selectedLibraryRootPath === pathToRemove) {
        appState.selectedLibraryRootPath = "";
    }
    renderLibraryRootPathsList(updated);
}

export function appendSelectedFolderToRootPaths() {
    const candidates = selectedBrowserDirectories.size > 0
        ? Array.from(selectedBrowserDirectories)
        : (appState.selectedBrowserDirectory ? [appState.selectedBrowserDirectory] : []);
    if (candidates.length === 0) {
        return false;
    }
    const existing = [...appState.libraryRootPaths];
    for (const candidate of candidates) {
        if (candidate && !existing.includes(candidate)) {
            existing.push(candidate);
        }
    }
    selectedBrowserDirectories.clear();
    renderLibraryRootPathsList(existing);
    return true;
}

export async function openFolderBrowser(initialPath) {
    const existingRoots = [...appState.libraryRootPaths];
    const parsedInitial = initialPath ? parseRootPathsInput(initialPath)[0] : "";
    currentBrowserDirectory = parsedInitial || existingRoots[0] || "";
    appState.selectedBrowserDirectory = currentBrowserDirectory;
    selectedBrowserDirectories.clear();
    renderLibraryRootPathsList();
    openModal("folderBrowserModal");
    await loadDirectory(currentBrowserDirectory);
}

export async function loadDirectory(directoryPath) {
    const listContainer = document.getElementById("folderList");
    const pathInput = document.getElementById("folderCurrentPath");
    const displaySpan = document.getElementById("selectedFolderDisplay");
    const shortcutsContainer = document.getElementById("folderShortcuts");

    listContainer.innerHTML = '<li style="padding: 1rem; color: var(--text-muted); text-align: center;">Loading folders...</li>';
    try {
        const data = await api.browseFilesystem(directoryPath);
        currentBrowserDirectory = data.current_path;
        appState.selectedBrowserDirectory = data.current_path;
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
                    : `Selected: ${appState.selectedBrowserDirectory}`;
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
                if (appState.selectedBrowserDirectory !== dir.path) {
                    item.style.backgroundColor = "rgba(255, 255, 255, 0.04)";
                }
            };
            item.onmouseout = () => {
                if (appState.selectedBrowserDirectory !== dir.path) {
                    item.style.backgroundColor = "";
                }
            };

            // Single click: select folder
            item.onclick = () => {
                appState.selectedBrowserDirectory = dir.path;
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


export function getSelectedBrowserDirectory() { return appState.selectedBrowserDirectory; }
