/**
 * MAL Match, TMDB Match, and Subtitle Search modals.
 */
import { api } from "./api.js";
import { escapeHtml, getPosterUrl, filterAndSortMalResults } from "./logic.js";
import { appState, showAlert, openModal, closeModal } from "./ui_state.js";
import { showSeriesDetail, showMovieDetail } from "./ui_browse.js";

// -------------------------------------------------------------
// MyAnimeList Season / Episode Match Modal
// -------------------------------------------------------------
let malMatchTarget = null;
let malMatchSearchResults = [];
let malMatchSortKey = "";
let malMatchSortDirection = "asc";

export function resetMalMatchModalState() {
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

export function updateMalSortIndicators() {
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

export function openMalSeasonMatchModal(seriesItem, seasonItem) {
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

export function openMalEpisodeMatchModal(seriesItem, seasonItem, episodeItem) {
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

export function renderMalMatchResults() {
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

export function toggleMalSort(sortKey) {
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

export async function searchMalForSeason() {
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

export async function applyMalMatch(animeId) {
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

export function applyMalSeasonMatch(animeId) {
    return applyMalMatch(animeId);
}

// -------------------------------------------------------------
// TMDB Match Modal
// -------------------------------------------------------------
export function openTmdbMatchModal(mediaType, mediaId, title) {
    appState.tmdbTargetItem = { mediaType, mediaId };
    document.getElementById("tmdbSearchQuery").value = title || "";
    document.getElementById("tmdbSearchResultsBody").innerHTML = "";
    openModal("tmdbMatchModal");
}

export async function searchTmdb() {
    const query = document.getElementById("tmdbSearchQuery").value.trim();
    if (!query || !appState.tmdbTargetItem) {
        return;
    }
    const tbody = document.getElementById("tmdbSearchResultsBody");
    tbody.innerHTML = '<tr><td colspan="4">Searching TMDB...</td></tr>';
    try {
        const results = await api.searchMetadata(query, appState.tmdbTargetItem.mediaType === "series" ? "series" : "movie");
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

export async function applyTmdbMatch(tmdbId) {
    if (!appState.tmdbTargetItem) {
        return;
    }
    try {
        await api.matchMetadata(appState.tmdbTargetItem.mediaType, appState.tmdbTargetItem.mediaId, tmdbId);
        closeModal("tmdbMatchModal");
        showAlert("Metadata matched and episodes refreshed!", "success");
        if (appState.currentDetailItem) {
            if (appState.currentDetailItem.mediaType === "series") {
                showSeriesDetail(appState.currentDetailItem.id);
            } else {
                showMovieDetail(appState.currentDetailItem.id);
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

export function openSubtitleSearchModal(mediaType, mediaId, defaultQuery) {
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

export async function searchSubtitlesInModal() {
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

export async function downloadSubtitleFromModal(fileId, language, buttonEl) {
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
