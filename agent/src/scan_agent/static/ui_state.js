/**
 * Shared SPA state, modal helpers, alerts, and tab switching.
 */

export const appState = {
    currentTab: "dashboard",
    currentBrowseType: "series",
    activeEventSource: null,
    currentDetailItem: null,
    renameTargetItem: null,
    tmdbTargetItem: null,
    browseLibrariesCache: null,
    recordedLogs: [],
    libraryRootPaths: [],
    selectedLibraryRootPath: "",
    selectedBrowserDirectory: "",
    dbCurrentOffset: 0,
    dbPageLimit: 50,
};

const tabLoaders = {};
let stopVideoPlayerHandler = null;

export function registerTabLoaders(loaders) {
    Object.assign(tabLoaders, loaders);
}

export function registerStopVideoPlayer(handler) {
    stopVideoPlayerHandler = handler;
}

export function showAlert(message, type = "success", duration = 4000) {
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

export function openModal(modalId) {
    const modal = document.getElementById(modalId);
    if (modal) {
        modal.classList.add("open");
    }
}

export function closeModal(modalId) {
    if (modalId === "videoPlayerModal" && typeof stopVideoPlayerHandler === "function") {
        stopVideoPlayerHandler();
    }
    const modal = document.getElementById(modalId);
    if (modal) {
        modal.classList.remove("open");
    }
}

export function switchTab(tabName) {
    appState.currentTab = tabName;
    const activeNavTab = tabName === "media-detail" ? "browse" : tabName;
    document.querySelectorAll(".nav-tab").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.tab === activeNavTab);
    });
    document.querySelectorAll(".tab-pane").forEach((pane) => {
        pane.classList.toggle("active", pane.id === `tab-${tabName}`);
    });

    const loader = tabLoaders[tabName];
    if (typeof loader === "function") {
        loader();
    }
}
