/**
 * Browse Grid, Collections, and Series/Movie Detail views.
 */
import { api } from "./api.js";
import {
    escapeHtml, getPosterUrl, buildBrowseParams, filterLibrariesForBrowseType,
    filterSeriesWithEpisodes, getSeriesWatchedStats, getSeasonWatchedStats, isMediaWatched,
} from "./logic.js";
import { appState, showAlert, switchTab } from "./ui_state.js";
import { openMalSeasonMatchModal, openMalEpisodeMatchModal, openTmdbMatchModal, openSubtitleSearchModal } from "./ui_modals_match.js";
import { openRenameModal, openManualMapperModal } from "./ui_modals_tools.js";
import { openVideoPlayer } from "./ui_player.js";

// -------------------------------------------------------------
// 5. Browse (Series, Movies & Anime)
// -------------------------------------------------------------
export async function populateBrowseLibraries() {
    const selectElement = document.getElementById("browseLibrary");
    if (!selectElement) return;
    try {
        if (appState.browseLibrariesCache === null) {
            appState.browseLibrariesCache = await api.getLibraries();
        }
        const previousSelectedValue = selectElement.value;
        const matchingLibraries = filterLibrariesForBrowseType(appState.browseLibrariesCache, appState.currentBrowseType);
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

export async function loadBrowse() {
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

        if (appState.currentBrowseType === "collections") {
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

        if (appState.currentBrowseType === "series" || appState.currentBrowseType === "anime") {
            const parameters = buildBrowseParams(appState.currentBrowseType, query, libraryIdentifier, sort, watchStatus);
            const items = await api.listSeries(parameters);
            grid.innerHTML = "";
            const filteredItems = filterSeriesWithEpisodes(items);
            if (filteredItems.length === 0) {
                const label = appState.currentBrowseType === "anime" ? "anime" : "TV series";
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
        } else if (appState.currentBrowseType === "movie") {
            const parameters = buildBrowseParams(appState.currentBrowseType, query, libraryIdentifier, sort, watchStatus);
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

export async function loadCollectionsView() {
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

export async function showSeriesDetail(seriesId) {
    try {
        const item = await api.getSeriesDetail(seriesId);
        appState.currentDetailItem = { ...item, mediaType: "series" };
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

export async function showMovieDetail(movieId) {
    try {
        const item = await api.getMovieDetail(movieId);
        appState.currentDetailItem = { ...item, mediaType: "movie" };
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
