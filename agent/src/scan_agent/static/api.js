/**
 * API client wrapper for LAN Streamer Scan Agent REST endpoints.
 */
const API_BASE = "/api/v1";

export async function request(endpoint, options = {}) {
    const url = `${API_BASE}${endpoint}`;
    const headers = {
        "Content-Type": "application/json",
        ...(options.headers || {}),
    };

    const config = {
        ...options,
        headers,
    };

    if (config.body && typeof config.body === "object") {
        config.body = JSON.stringify(config.body);
    }

    const response = await fetch(url, config);
    if (!response.ok) {
        let errorDetail = response.statusText;
        try {
            const data = await response.json();
            if (data && data.detail) {
                errorDetail = data.detail;
            }
        } catch {
            // Ignore json parse error on non-json error responses
        }
        throw new Error(errorDetail || `HTTP ${response.status}`);
    }

    if (response.status === 204) {
        return null;
    }
    return await response.json();
}

export const api = {
    // Health & System
    getHealth: () => request("/health"),
    getConfig: () => request("/config"),
    updateConfig: (payload) => request("/config", { method: "PUT", body: payload }),

    // Media Sources
    getSources: () => request("/sources"),
    createSource: (payload) => request("/sources", { method: "POST", body: payload }),
    updateSource: (id, payload) => request(`/sources/${id}`, { method: "PATCH", body: payload }),
    deleteSource: (id) => request(`/sources/${id}`, { method: "DELETE" }),

    // Libraries (legacy alias)
    getLibraries: () => request("/sources"),
    createLibrary: (payload) => request("/sources", { method: "POST", body: payload }),
    updateLibrary: (id, payload) => request(`/sources/${id}`, { method: "PATCH", body: payload }),
    deleteLibrary: (id) => request(`/sources/${id}`, { method: "DELETE" }),
    browseFilesystem: (directoryPath) => {
        const search = directoryPath ? `?path=${encodeURIComponent(directoryPath)}` : "";
        return request(`/filesystem/browse${search}`);
    },

    // Scanning
    startScan: (payload) => request("/scan", { method: "POST", body: payload }),
    cancelScan: () => request("/scan/cancel", { method: "POST" }),
    getScanStatus: () => request("/scan/status"),
    getScanJobs: (limit = 20) => request(`/scan/jobs?limit=${limit}`),
    getLogs: (limit = 200, level = null) => {
        const queryParameters = {};
        if (limit) {
            queryParameters.limit = limit;
        }
        if (level) {
            queryParameters.level = level;
        }
        const queryString = new URLSearchParams(queryParameters).toString();
        return request(`/scan/logs${queryString ? "?" + queryString : ""}`);
    },

    // Library Browser
    listSeries: (params = {}) => {
        const search = new URLSearchParams(params).toString();
        return request(`/library/series${search ? "?" + search : ""}`);
    },
    listEpisodes: (params = {}) => {
        const search = new URLSearchParams(params).toString();
        return request(`/library/episodes${search ? "?" + search : ""}`);
    },
    getSeriesDetail: (id) => request(`/library/series/${id}`),
    listMovies: (params = {}) => {
        const search = new URLSearchParams(params).toString();
        return request(`/library/movies${search ? "?" + search : ""}`);
    },
    getMovieDetail: (id) => request(`/library/movies/${id}`),

    // Collections
    listCollections: () => request("/collections"),
    createCollection: (payload) => request("/collections", { method: "POST", body: payload }),
    deleteCollection: (id) => request(`/collections/${id}`, { method: "DELETE" }),
    setMovieCollections: (payload) => request("/collections/movie", { method: "PUT", body: payload }),

    // Metadata Services
    searchMetadata: (query, mediaType) =>
        request(`/services/metadata/search?query=${encodeURIComponent(query)}&type=${mediaType}`),
    matchMetadata: (mediaType, mediaId, tmdbIdentifier) =>
        request(`/services/metadata/${mediaType}/${mediaId}/match`, {
            method: "POST",
            body: { tmdb_identifier: String(tmdbIdentifier) },
        }),

    // Renaming
    previewRename: (params) => {
        const search = new URLSearchParams(params).toString();
        return request(`/services/rename/preview?${search}`);
    },
    applyRename: (payload) => request("/services/rename/apply", { method: "POST", body: payload }),

    // Subtitles
    listSubtitles: (mediaType, mediaId) =>
        request(`/services/subtitles?media_type=${mediaType}&media_id=${mediaId}`),
    searchSubtitles: (mediaType, mediaId, options = {}) => {
        const pairs = [];
        if (mediaType) pairs.push(`media_type=${encodeURIComponent(mediaType)}`);
        if (mediaId !== undefined && mediaId !== null) {
            pairs.push(`media_id=${encodeURIComponent(String(mediaId))}`);
        }
        if (options.query) pairs.push(`query=${encodeURIComponent(options.query)}`);
        if (options.language) pairs.push(`language=${encodeURIComponent(options.language)}`);
        if (options.tmdbId) pairs.push(`tmdb_id=${encodeURIComponent(String(options.tmdbId))}`);
        if (options.seasonNumber !== undefined && options.seasonNumber !== null) {
            pairs.push(`season_number=${encodeURIComponent(String(options.seasonNumber))}`);
        }
        if (options.episodeNumber !== undefined && options.episodeNumber !== null) {
            pairs.push(`episode_number=${encodeURIComponent(String(options.episodeNumber))}`);
        }
        return request(`/services/subtitles/search?${pairs.join("&")}`);
    },
    downloadSubtitle: (fileId, payload) =>
        request(`/services/subtitles/${fileId}/download`, { method: "POST", body: payload }),

    // Manual Metadata Mapping
    getTmdbSeriesSeasons: (tmdbIdentifier) =>
        request(`/services/metadata/tmdb/series/${encodeURIComponent(tmdbIdentifier)}/seasons`),
    getTmdbSeasonEpisodes: (tmdbIdentifier, seasonNumber = 1) =>
        request(`/services/metadata/tmdb/series/${encodeURIComponent(tmdbIdentifier)}/episodes?season_number=${encodeURIComponent(seasonNumber)}`),
    applyManualMetadataMappings: (seriesIdentifier, episodeMappings) =>
        request(`/services/metadata/series/${encodeURIComponent(seriesIdentifier)}/manual-map`, {
            method: "POST",
            body: { episode_mappings: episodeMappings },
        }),

    // Playback Watch State
    getWatchState: (mediaType, mediaIdentifier) =>
        request(`/watch/${encodeURIComponent(mediaType)}/${encodeURIComponent(mediaIdentifier)}/state`),
    recordWatchEvent: (payload) =>
        request("/watch/events", { method: "POST", body: payload }),
    markWatched: (mediaType, mediaIdentifier, watched = true) =>
        request("/watch/events", {
            method: "POST",
            body: {
                media_type: mediaType,
                media_id: mediaIdentifier,
                event: watched ? "complete" : "unwatched",
                watched: Boolean(watched),
            },
        }),

    // Video Streaming
    getStreamInfo: (mediaType, mediaIdentifier) =>
        request(`/stream/${encodeURIComponent(mediaType)}/${encodeURIComponent(String(mediaIdentifier))}/info`),
    startHlsStream: (mediaType, mediaIdentifier, startSeconds = 0) =>
        request(
            `/stream/${encodeURIComponent(mediaType)}/${encodeURIComponent(String(mediaIdentifier))}/hls?start_seconds=${encodeURIComponent(String(startSeconds))}`,
            { method: "POST" }
        ),
    stopHlsStream: (sessionIdentifier) =>
        request(`/stream/hls/${encodeURIComponent(sessionIdentifier)}`, { method: "DELETE" }),

    // MyAnimeList
    getMalStatus: () => request("/services/myanimelist/status"),
    generateMalAuthUrl: () =>
        request("/services/myanimelist/auth/url", { method: "POST" }),
    exchangeMalAuthCode: (code, codeVerifier = null) =>
        request("/services/myanimelist/auth/exchange", {
            method: "POST",
            body: { code, code_verifier: codeVerifier },
        }),
    disconnectMal: () =>
        request("/services/myanimelist/auth/disconnect", { method: "POST" }),
    searchMalAnime: (query) =>
        request(`/services/myanimelist/search?query=${encodeURIComponent(query)}`),
    getMalAnimeDetails: (animeId) =>
        request(`/services/myanimelist/anime/${encodeURIComponent(animeId)}`),
    matchMalSeason: (seasonId, animeId, startingEpisodeNumber = 1) =>
        request(`/services/myanimelist/seasons/${encodeURIComponent(seasonId)}/match`, {
            method: "POST",
            body: {
                anime_id: animeId,
                starting_episode_number: startingEpisodeNumber,
            },
        }),
    matchMalEpisode: (episodeId, animeId, malEpisodeNumber = 1) =>
        request(`/services/myanimelist/episodes/${encodeURIComponent(episodeId)}/match`, {
            method: "POST",
            body: {
                anime_id: animeId,
                mal_episode_number: malEpisodeNumber,
            },
        }),

    // Database Explorer
    getDatabaseTables: () => request("/database/tables"),
    getDatabaseTableRows: (tableName, params = {}) => {
        const search = new URLSearchParams(params).toString();
        return request(`/database/tables/${encodeURIComponent(tableName)}/rows${search ? "?" + search : ""}`);
    },
    executeDatabaseQuery: (sql) =>
        request("/database/query", { method: "POST", body: { sql } }),
    updateDatabaseRow: (tableName, primaryKey, updates) =>
        request(`/database/tables/${encodeURIComponent(tableName)}/rows`, {
            method: "PATCH",
            body: { primary_key: primaryKey, updates },
        }),
    deleteDatabaseRow: (tableName, primaryKey) =>
        request(`/database/tables/${encodeURIComponent(tableName)}/rows`, {
            method: "DELETE",
            body: { primary_key: primaryKey },
        }),
    cleanupDatabase: () =>
        request("/database/cleanup", { method: "POST" }),
};
