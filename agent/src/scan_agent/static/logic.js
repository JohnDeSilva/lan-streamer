/**
 * Pure, DOM-free client logic for the LAN Streamer Scan Agent SPA.
 *
 * These helpers intentionally avoid browser globals (document, fetch,
 * EventSource) so they can be unit-tested in isolation through the bundled V8
 * engine (see agent/tests/test_javascript.py).
 */

export function getPosterUrl(posterPath) {
    if (!posterPath) return "";
    if (posterPath.startsWith("http://") || posterPath.startsWith("https://")) {
        return posterPath;
    }
    if (posterPath.startsWith("/") && !posterPath.includes("/", 1)) {
        return `https://image.tmdb.org/t/p/w500${posterPath}`;
    }
    return `/api/v1/images/poster?path=${encodeURIComponent(posterPath)}`;
}

export function escapeHtml(str) {
    if (!str) return "";
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

export function debounce(func, wait) {
    let timeout;
    return function (...args) {
        clearTimeout(timeout);
        timeout = setTimeout(() => func.apply(this, args), wait);
    };
}

/**
 * Construct query parameters for browsing media.
 *
 * Maps UI browse type ("series", "anime", "movie") to API parameters.
 * "series" maps to { library_type: "tv" }, while "anime" maps to { library_type: "anime" }.
 */
export function buildBrowseParams(browseType, query = "", libraryIdentifier = "", sort = "", watchStatus = "") {
    const parameters = {};
    if (browseType === "series") {
        parameters.library_type = "tv";
    } else if (browseType === "anime") {
        parameters.library_type = "anime";
    }
    if (sort) {
        parameters.sort = sort;
    }
    if (query) {
        parameters.query = query;
    }
    if (libraryIdentifier) {
        parameters.library_id = libraryIdentifier;
    }
    if (watchStatus) {
        parameters.watch_status = watchStatus;
    }
    return parameters;
}

/**
 * Filter a list of series objects to only those that contain at least one episode.
 *
 * Folders with zero seasons or zero episodes are omitted.
 */
export function filterSeriesWithEpisodes(seriesList) {
    if (!Array.isArray(seriesList)) {
        return [];
    }
    return seriesList.filter((item) => {
        if (!item || !Array.isArray(item.seasons) || item.seasons.length === 0) {
            return false;
        }
        return item.seasons.some((season) => Array.isArray(season.episodes) && season.episodes.length > 0);
    });
}


/**
 * Map an SSE "scan.progress" payload to a UI update step.
 *
 * Returns `{ label, widthPercent }` where `label` is the text to show and
 * `widthPercent` is the progress-bar width (or `null` to leave it unchanged),
 * or `null` when the event type is not handled.
 */
export function progressStepForEvent(payload) {
    if (!payload) {
        return null;
    }
    const pass = payload.pass;
    if (payload.type === "library_start") {
        return { label: `Scanning library: ${payload.library}...`, widthPercent: 10 };
    }
    if (payload.type === "start_offline_scan" || (payload.type === "pass_start" && pass === 1)) {
        return { label: "Pass 1: Discovering files...", widthPercent: 30 };
    }
    if (payload.type === "start_metadata_resolution" || (payload.type === "pass_start" && pass === 2)) {
        return { label: "Pass 2: Resolving metadata...", widthPercent: 60 };
    }
    if (payload.type === "start_technical_probe" || (payload.type === "pass_start" && pass === 3)) {
        return { label: "Pass 3: Probing technical properties (ffprobe)...", widthPercent: 85 };
    }
    if (payload.type === "season_finished") {
        return { label: `Scanned ${payload.series} - ${payload.season}`, widthPercent: null };
    }
    if (payload.type === "movie_finished") {
        return { label: `Scanned ${payload.movie}`, widthPercent: null };
    }
    if (payload.type === "library_finished") {
        return { label: `Finished library: ${payload.library}`, widthPercent: 100 };
    }
    return null;
}

/**
 * Parse a raw SSE "scan.progress" event payload into a UI update step,
 * returning `null` for unparseable or unhandled payloads.
 */
export function parseScanProgressStep(rawData) {
    let payload;
    try {
        payload = JSON.parse(rawData);
    } catch {
        return null;
    }
    return progressStepForEvent(payload);
}

/**
 * Filter an array of library definitions by the active browse type.
 *
 * "series" matches libraries with media_type "tv", "anime" matches "anime",
 * and "movie" matches "movie".
 */
export function filterLibrariesForBrowseType(libraries, browseType) {
    if (!Array.isArray(libraries)) {
        return [];
    }
    const targetMediaType = browseType === "series" ? "tv" : browseType;
    return libraries.filter((library) => library && library.media_type === targetMediaType);
}

/**
 * Auto-match TMDB episodes with local series files.
 *
 * Checks first whether a local file has a matching TMDB episode identifier,
 * otherwise defaults sequentially by list index.
 */
export function matchEpisodesSequentially(tmdbEpisodes, localFiles) {
    if (!Array.isArray(tmdbEpisodes)) {
        return [];
    }
    const safeLocalFiles = Array.isArray(localFiles) ? localFiles : [];
    return tmdbEpisodes.map((tmdbEpisode, index) => {
        let matchedPath = null;
        if (tmdbEpisode && tmdbEpisode.id) {
            const matchingFile = safeLocalFiles.find(
                (file) => file && String(file.tmdb_episode_identifier) === String(tmdbEpisode.id)
            );
            if (matchingFile && matchingFile.path) {
                matchedPath = matchingFile.path;
            }
        }
        if (!matchedPath && safeLocalFiles[index] && safeLocalFiles[index].path) {
            matchedPath = safeLocalFiles[index].path;
        }
        return {
            tmdbEpisode: tmdbEpisode,
            mappedPath: matchedPath,
        };
    });
}

/**
 * Build request payload for manual metadata mapping from UI table rows.
 */
export function buildManualMappingPayload(mappingRows) {
    if (!Array.isArray(mappingRows)) {
        return { episode_mappings: [] };
    }
    const episodeMappings = [];
    for (const row of mappingRows) {
        if (!row || !row.path) {
            continue;
        }
        episodeMappings.push({
            path: row.path,
            tmdb_identifier: row.tmdbIdentifier ? String(row.tmdbIdentifier) : null,
            tmdb_episode_identifier: row.tmdbEpisodeIdentifier ? String(row.tmdbEpisodeIdentifier) : null,
            name: row.name || null,
            episode_number: row.episodeNumber !== undefined && row.episodeNumber !== null ? Number(row.episodeNumber) : null,
            season_number: row.seasonNumber !== undefined && row.seasonNumber !== null ? Number(row.seasonNumber) : null,
            air_date: row.airDate || null,
            overview: row.overview || null,
            runtime_seconds: row.runtimeSeconds !== undefined && row.runtimeSeconds !== null ? Number(row.runtimeSeconds) : null,
        });
    }
    return { episode_mappings: episodeMappings };
}

export const LOG_LEVEL_PRIORITIES = {
    ALL: 0,
    DEBUG: 10,
    INFO: 20,
    WARNING: 30,
    ERROR: 40,
    CRITICAL: 50,
};

/**
 * Resolve log level string from a log line or log item.
 */
export function resolveLogLevel(item) {
    if (!item) {
        return "INFO";
    }
    if (typeof item === "object" && item.level) {
        return String(item.level).toUpperCase();
    }
    const message = typeof item === "object" ? (item.message || item.line || "") : String(item);
    const upperMessage = message.toUpperCase();
    if (upperMessage.includes("ERROR:") || upperMessage.includes(" ERROR ")) {
        return "ERROR";
    }
    if (upperMessage.includes("WARNING:") || upperMessage.includes(" WARNING ")) {
        return "WARNING";
    }
    if (
        upperMessage.includes("DEBUG:") ||
        upperMessage.includes(" DEBUG ") ||
        upperMessage.startsWith("[DEBUG]") ||
        upperMessage.startsWith("DEBUG ")
    ) {
        return "DEBUG";
    }
    return "INFO";
}

/**
 * Check if a log entry's level meets or exceeds the selected filter level.
 */
export function isLogLevelVisible(entryLogLevel, selectedFilterLogLevel) {
    const filterLevelNormalized = String(selectedFilterLogLevel || "ALL").toUpperCase();
    const filterThreshold = LOG_LEVEL_PRIORITIES[filterLevelNormalized] !== undefined
        ? LOG_LEVEL_PRIORITIES[filterLevelNormalized]
        : 0;
    const entryLevelNormalized = String(entryLogLevel || "INFO").toUpperCase();
    const entryThreshold = LOG_LEVEL_PRIORITIES[entryLevelNormalized] !== undefined
        ? LOG_LEVEL_PRIORITIES[entryLevelNormalized]
        : 20;
    return entryThreshold >= filterThreshold;
}

/**
 * Return true when an episode has an explicit future air date (unaired).
 */
export function isEpisodeUnaired(episode, todayIso = new Date().toISOString().slice(0, 10)) {
    if (!episode || !episode.air_date) {
        return false;
    }
    const airDate = String(episode.air_date).trim();
    return Boolean(airDate && airDate > todayIso);
}

/**
 * Calculate watched episode statistics and status for a season.
 */
export function getSeasonWatchedStats(season) {
    if (!season) {
        return { totalEpisodes: 0, watchedEpisodes: 0, isWatched: false };
    }
    const rawEpisodes = Array.isArray(season.episodes) ? season.episodes : [];
    const todayIso = new Date().toISOString().slice(0, 10);
    const episodes = rawEpisodes.filter((episode) => !isEpisodeUnaired(episode, todayIso));
    const totalEpisodes = episodes.length > 0
        ? episodes.length
        : (rawEpisodes.length > 0 ? 0 : Number(season.episode_count || 0));
    const watchedEpisodes = episodes.length > 0
        ? episodes.filter((episode) => Boolean(episode && episode.watched)).length
        : (rawEpisodes.length > 0 ? 0 : Number(season.watched_episode_count || 0));
    const isWatched = totalEpisodes > 0 && watchedEpisodes >= totalEpisodes;
    return {
        totalEpisodes: totalEpisodes,
        watchedEpisodes: watchedEpisodes,
        isWatched: isWatched,
    };
}

/**
 * Calculate watched episode statistics and status across all seasons of a series.
 */
export function getSeriesWatchedStats(series) {
    if (!series) {
        return { totalEpisodes: 0, watchedEpisodes: 0, isWatched: false };
    }
    const seasons = Array.isArray(series.seasons) ? series.seasons : [];
    let totalEpisodes = 0;
    let watchedEpisodes = 0;

    if (seasons.length > 0) {
        for (const season of seasons) {
            const stats = getSeasonWatchedStats(season);
            totalEpisodes += stats.totalEpisodes;
            watchedEpisodes += stats.watchedEpisodes;
        }
    } else {
        totalEpisodes = Number(series.watched_count || 0);
        watchedEpisodes = Number(series.watched_count || 0);
    }

    const isWatched = totalEpisodes > 0 && watchedEpisodes >= totalEpisodes;
    return {
        totalEpisodes: totalEpisodes,
        watchedEpisodes: watchedEpisodes,
        isWatched: isWatched,
    };
}

/**
 * Determine if a media item (series, season, episode, movie) is watched.
 */
export function isMediaWatched(item, mediaType = "episode") {
    if (!item) {
        return false;
    }
    if (mediaType === "movie" || mediaType === "episode") {
        return Boolean(item.watched);
    }
    if (mediaType === "season") {
        return getSeasonWatchedStats(item).isWatched;
    }
    if (mediaType === "series") {
        return getSeriesWatchedStats(item).isWatched;
    }
    return false;
}

/**
 * Filter and sort MyAnimeList search results by media type and column key.
 */
export function filterAndSortMalResults(
    results,
    mediaTypeFilter = "",
    sortKey = "",
    sortDirection = "asc"
) {
    if (!Array.isArray(results)) {
        return [];
    }
    const normalizedFilter = String(mediaTypeFilter || "").trim().toLowerCase();
    const filtered = normalizedFilter
        ? results.filter(
            (entry) => String(entry?.media_type || "").trim().toLowerCase() === normalizedFilter
        )
        : results.slice();

    if (!sortKey) {
        return filtered;
    }

    const directionMultiplier = sortDirection === "desc" ? -1 : 1;
    const numericKeys = new Set(["id", "num_episodes", "mean"]);

    return filtered.sort((left, right) => {
        if (numericKeys.has(sortKey)) {
            const leftNum = Number(left?.[sortKey] ?? 0);
            const rightNum = Number(right?.[sortKey] ?? 0);
            if (leftNum !== rightNum) {
                return (leftNum - rightNum) * directionMultiplier;
            }
            return (Number(left?.id ?? 0) - Number(right?.id ?? 0)) * directionMultiplier;
        }
        const leftValue = String(left?.[sortKey] || "").toLowerCase();
        const rightValue = String(right?.[sortKey] || "").toLowerCase();
        const comparison = leftValue.localeCompare(rightValue);
        if (comparison !== 0) {
            return comparison * directionMultiplier;
        }
        return (Number(left?.id ?? 0) - Number(right?.id ?? 0)) * directionMultiplier;
    });
}
