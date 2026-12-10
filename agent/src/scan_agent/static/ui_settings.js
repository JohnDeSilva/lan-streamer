/**
 * Agent Configuration, Jellyfin API Key, and MyAnimeList OAuth UI.
 */
import { api } from "./api.js";
import { showAlert } from "./ui_state.js";

// -------------------------------------------------------------
// 5. Configuration
// -------------------------------------------------------------
export async function loadConfig() {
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

export async function saveConfig(event) {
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

export function updateJellyfinApiKeyDisplay(hasApiKey) {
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

export async function clearJellyfinApiKey() {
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

export function updateMalSecretDisplay(hasSecret) {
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

export async function clearMalClientSecret() {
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

export function updateMalStatusDisplay(authenticated) {
    const statusText = document.getElementById("malAuthStatusText");
    const disconnectBtn = document.getElementById("btnMalDisconnect");
    if (statusText) {
        statusText.textContent = authenticated ? "Connected to MyAnimeList" : "Not connected";
    }
    if (disconnectBtn) {
        disconnectBtn.classList.toggle("hidden", !authenticated);
    }
}

export async function startMalAuthFlow() {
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

export async function submitMalAuthCode() {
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

export async function disconnectMalAccount() {
    try {
        await api.disconnectMal();
        updateMalStatusDisplay(false);
        showAlert("Disconnected from MyAnimeList.", "success");
    } catch (error) {
        showAlert(`Failed disconnecting MyAnimeList: ${error.message}`, "error");
    }
}
