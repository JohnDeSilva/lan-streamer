/**
 * Video Player modal (HLS & direct stream playback).
 */
import { api } from "./api.js";
import { showAlert, openModal, registerStopVideoPlayer } from "./ui_state.js";

// -------------------------------------------------------------
// Web Video Player (Direct Play + HLS Remux)
// -------------------------------------------------------------
let activeVideoPlayerState = null;

export function stopVideoPlayer() {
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

export async function openVideoPlayer(mediaType, mediaId, title) {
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


registerStopVideoPlayer(stopVideoPlayer);
