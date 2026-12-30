## v0.72.11 (2026-12-30)

### Fix

- **dependency**: bump cryptography from 50.0.2 to 51.0.1

## v0.72.10 (2026-12-30)

### Fix

- **dev-dependency**: bump commitizen from 4.20.1 to 4.21.0

## v0.72.9 (2026-12-24)

### Fix

- **dev-dependency**: bump mypy from 2.4.1 to 2.5.0

## v0.72.8 (2026-12-24)

### Fix

- **dev-dependency**: bump ruff from 0.17.7 to 0.17.8

## v0.72.7 (2026-12-24)

### Fix

- **dev-dependency**: bump pytest-xdist from 3.8.0 to 3.9.0

## v0.72.6 (2026-12-14)

### Fix

- **dev-dependency**: bump ruff from 0.17.0 to 0.17.7

## v0.72.5 (2026-12-14)

### Fix

- **outbox**: serialize enqueue_watch_sync_events to prevent IntegrityError race
- **agent-db**: preserve watched state when merging duplicate season numbers

## v0.72.5rc0 (2026-12-14)

### Fix

- **outbox**: serialize enqueue_watch_sync_events to prevent IntegrityError race
- **agent-db**: preserve watched state when merging duplicate season numbers

## v0.72.4 (2026-12-13)

### Fix

- **sync**: prevent watch-state reversion from timestamp truncation and hybrid sync races

## v0.72.4rc0 (2026-12-13)

### Fix

- **sync**: prevent watch-state reversion from timestamp truncation and hybrid sync races

## v0.72.3 (2026-12-10)

### Fix

- **outbox**: preserve out-of-order watched toggle after stop checkpoint
- **scanner**: select primary video stream for ffprobe resolution and codec

### Refactor

- **core**: extract shared metadata_map for TMDB enrichment and cast roles
- **core**: extract shared media_rules for season, version, and air-date logic
- **ui-views**: extract shared cast card grid helper
- **ui-settings**: split SettingsDialog into tab mixins
- **ui-controller**: split Controller into domain mixins
- **agent-ui**: split app.js into ES modules and expand UI tests
- **agent-api**: split service routes and deduplicate core route aliases
- **agent-db**: split repository monolith into domain modules

## v0.72.3rc0-1 (2026-12-10)

## v0.72.3rc0 (2026-12-10)

### Fix

- **outbox**: preserve out-of-order watched toggle after stop checkpoint
- **scanner**: select primary video stream for ffprobe resolution and codec

### Refactor

- **core**: extract shared metadata_map for TMDB enrichment and cast roles
- **core**: extract shared media_rules for season, version, and air-date logic
- **ui-views**: extract shared cast card grid helper
- **ui-settings**: split SettingsDialog into tab mixins
- **ui-controller**: split Controller into domain mixins
- **agent-ui**: split app.js into ES modules and expand UI tests
- **agent-api**: split service routes and deduplicate core route aliases
- **agent-db**: split repository monolith into domain modules

## v0.72.2 (2026-12-06)

### Fix

- **dependency**: bump pyside6 from 6.12.0 to 6.12.1

## v0.72.1 (2026-12-06)

### Fix

- **scanner**: re-scan movie directory when existing data lacks local version

## v0.72.1rc0 (2026-12-06)

### Fix

- **scanner**: re-scan movie directory when existing data lacks local version

## v0.72.0 (2026-12-06)

### Feat

- **movies**: support multi-version movies across roots with detail switcher

## v0.72.0rc0 (2026-12-06)

### Feat

- **movies**: support multi-version movies across roots with detail switcher

## v0.71.2 (2026-12-05)

### Fix

- **scanner**: preserve live multi-root episode files over placeholders
- guard QtLogHandler on teardown and drain pending asyncio tasks

## v0.71.2rc0 (2026-12-05)

### Fix

- **scanner**: preserve live multi-root episode files over placeholders
- guard QtLogHandler on teardown and drain pending asyncio tasks

## v0.71.1 (2026-12-05)

### Fix

- Promote surviving version paths and preserve _has_new_files across multi-root merges
- Improve scanner and metadata logging with directory and file paths

## v0.71.1rc0 (2026-12-05)

### Fix

- Promote surviving version paths and preserve _has_new_files across multi-root merges
- Improve scanner and metadata logging with directory and file paths

## v0.71.0 (2026-12-04)

### Feat

- **agent**: Add Direct Play and ffmpeg HLS video player to remote scan agent UI
- **ui**: Add OpenSubtitles search and download modal to remote scan agent web UIA

### Fix

- **subtitles**: Route desktop subtitle search through remote scan agent with clear error reporting
- **player**: Harden VLC playback initialization and vout loss recovery

## v0.71.0rc0 (2026-12-04)

### Feat

- **agent**: Add Direct Play and ffmpeg HLS video player to remote scan agent UI
- **ui**: Add OpenSubtitles search and download modal to remote scan agent web UIA

### Fix

- **subtitles**: Route desktop subtitle search through remote scan agent with clear error reporting
- **player**: Harden VLC playback initialization and vout loss recovery

## v0.70.0 (2026-12-03)

### Feat

- **agent-ui**: display existing collections and add custom collection management
- **metadata**: refresh cast on match and trigger remote agent refresh
- **movie-detail**: display collection names and multiple collections
- **cast**: persist and sync people and media_cast in scan agent and desktop
- **collections**: allow setting custom posters for opened collections

### Fix

- **agent**: resolve mypy type errors in repository
- **agent**: guard missing credits methods on TMDB clients during metadata match
- **movie-details**: make custom collections read-only and manage via dialog

## v0.70.0rc0-1 (2026-12-03)

### Fix

- **agent**: Resolve mypy type errors in repository
- **agent**: Guard missing credits methods on TMDB clients during metadata match

## v0.70.0rc0 (2026-12-03)

### Feat

- **agent-ui**: display existing collections and add custom collection management
- **metadata**: refresh cast on match and trigger remote agent refresh
- **movie-detail**: display collection names and multiple collections
- **cast**: persist and sync people and media_cast in scan agent and desktop
- **collections**: allow setting custom posters for opened collections

### Fix

- **movie-details**: make custom collections read-only and manage via dialog

## v0.69.1 (2026-12-03)

### Fix

- **dev-dependency**: bump commitizen from 4.20.0 to 4.20.1

## v0.69.0 (2026-12-03)

### Feat

- Add extended TMDB movie metadata, agent persistence, and MovieDetailView display
- **collections**: add many-to-many custom collections and Movie Details UI
- **movies**: redesign movie detail view and add TMDB collection support
- **agent**: add episode-level MAL mapping and sortable search results
- **agent**: add Jellyfin configuration inputs to agent web UI and control dialog
- **updater**: automate macOS .app bundle replacement and ensure clean exit

### Fix

- Persist remote cast credits in media_cast and support multi-library CastDetailView navigation
- **ui**: Replace Movie Collections tab with inline Group Collections toggle on movie tabs
- **ui**: Remove Pull/Push Watch History buttons from library tabs
- **ui**: clear stale series episodes and show loading placeholder on switch

## v0.69.0rc0 (2026-12-03)

### Feat

- Add extended TMDB movie metadata, agent persistence, and MovieDetailView display
- **collections**: add many-to-many custom collections and Movie Details UI
- **movies**: redesign movie detail view and add TMDB collection support
- **agent**: add episode-level MAL mapping and sortable search results
- **agent**: add Jellyfin configuration inputs to agent web UI and control dialog
- **updater**: automate macOS .app bundle replacement and ensure clean exit

### Fix

- Persist remote cast credits in media_cast and support multi-library CastDetailView navigation
- **ui**: Replace Movie Collections tab with inline Group Collections toggle on movie tabs
- **ui**: Remove Pull/Push Watch History buttons from library tabs
- **ui**: clear stale series episodes and show loading placeholder on switch

## v0.68.0 (2026-12-03)

### Feat

- **agent**: push watch history updates to Jellyfin from remote agent

### Fix

- **mal**: preserve MAL mappings on agent scans and add watch-sync logging and tests
- **search**: include remote library memory cache in media search

## v0.68.0rc0 (2026-12-03)

### Feat

- **agent**: push watch history updates to Jellyfin from remote agent

### Fix

- **mal**: preserve MAL mappings on agent scans and add watch-sync logging and tests
- **search**: include remote library memory cache in media search

## v0.67.1 (2026-11-30)

### Fix

- **dev-dependency**: bump commitizen from 4.19.2 to 4.20.0

## v0.67.0 (2026-11-30)

### Feat

- **desktop**: proxy TMDB, MAL, and OpenSubtitles search/mapping/download via scan agent
- **agent**: add MyAnimeList season matching endpoint and web UI
- **agent-ui**: open series and movie details as full page instead of modal

### Fix

- **ci**: pass cz bump flags via quoted array expansion for shellcheck
- **ci**: store fix commit regex in variable for shellcheck
- **agent**: cast SQLAlchemy execute results to CursorResult for mypy
- **myanimelist**: add client secret clearing UI, 401 diagnostics, and auth logging

## v0.67.0rc0 (2026-11-30)

### Feat

- **desktop**: proxy TMDB, MAL, and OpenSubtitles search/mapping/download via scan agent
- **agent**: add MyAnimeList season matching endpoint and web UI
- **agent-ui**: open series and movie details as full page instead of modal

### Fix

- **ci**: pass cz bump flags via quoted array expansion for shellcheck
- **ci**: store fix commit regex in variable for shellcheck
- **agent**: cast SQLAlchemy execute results to CursorResult for mypy
- **myanimelist**: add client secret clearing UI, 401 diagnostics, and auth logging

## v0.66.0 (2026-11-30)

### Feat

- **agent**: sync library delete/rename with DB and add Database Explorer tab

### Fix

- **agent-ui**: wire Database tab in single DOMContentLoaded and update UI tests
- **outbox**: coalesce duplicate watch-sync targets within the same batch

## v0.66.0rc0 (2026-11-30)

### Feat

- **agent**: sync library delete/rename with DB and add Database Explorer tab

### Fix

- **agent-ui**: wire Database tab in single DOMContentLoaded and update UI tests
- **outbox**: coalesce duplicate watch-sync targets within the same batch

## v0.65.1 (2026-11-30)

### Fix

- **scanner**: use file mtime for date_added and add watch/date_added logging

## v0.65.1rc0-1 (2026-11-30)

## v0.65.1rc0 (2026-11-30)

### Fix

- **scanner**: use file mtime for date_added and add watch/date_added logging

## v0.65.0 (2026-11-29)

### Feat

- **sync**: add persistent SQLite outbox queue for remote watch sync

### Fix

- **ui**: preserve series with version-only episodes and merge duplicate folder names
- **controller**: route watch updates through outbox and prevent sync overwrites
- **agent**: publish watch SSE events post-commit and report unmatched paths

### Refactor

- **sync**: dispatch single outbox event via record_watch_event

## v0.64.2 (2026-11-29)

### Fix

- Add watch status filter to agent browse page and API
- Prevent episode_number unique constraint collisions during agent upsert
- remote watch-state reversion and duplicate TMDB series folders

## v0.64.1 (2026-11-28)

### Fix

- **agent**: skip unaired episodes when marking season or series watched
- **agent**: prevent browser caching of static SPA assets
- **agent**: preserve and display episode files in series detail popup

### Perf

- **desktop**: cache and reuse remote agent posters across syncs

## v0.64.0 (2026-11-28)

### Feat

- **scanner**: fall back to date_added for missing air_date and backfill existing records

### Fix

- **scanner**: replace stand-in air_date when TMDB air_date becomes available
- **playback**: make VLC deinterlace, scaling, and loop-filter settings configurable
- **dev-dependency**: bump mypy from 2.4.0 to 2.4.1

## v0.63.1 (2026-11-26)

### Fix

- **ui**: handle None metadata fields when building library grid

## v0.63.0 (2026-11-26)

### Feat

- **ui**: support remote folder browsing and multi-folder media sources

### Fix

- clean up remote folder browser workers and satisfy lint checks
- **agent**: bake version into Docker image and disable static asset caching
- **agent**: define .hidden CSS and fix MyAnimeList auth link and popup navigation

## v0.65.0rc0-1 (2026-11-29)

### Feat

- **sync**: Add persistent SQLite outbox queue for remote watch sync

### Fix

- **ui**: Preserve series with version-only episodes and merge duplicate folder names
- **controller**: Route watch updates through outbox and prevent sync overwrites
- **agent**: Publish watch SSE events post-commit and report unmatched paths

### Refactor

- **sync**: Dispatch single outbox event via record_watch_event

## v0.65.0rc0 (2026-11-29)

### Feat

- **sync**: add persistent SQLite outbox queue for remote watch sync

### Fix

- **ui**: preserve series with version-only episodes and merge duplicate folder names
- **controller**: route watch updates through outbox and prevent sync overwrites
- **agent**: publish watch SSE events post-commit and report unmatched paths

### Refactor

- **sync**: dispatch single outbox event via record_watch_event

## v0.64.2 (2026-11-29)

### Fix

- Add watch status filter to agent browse page and API
- Prevent episode_number unique constraint collisions during agent upsert
- remote watch-state reversion and duplicate TMDB series folders

## v0.64.2rc0 (2026-11-29)

### Fix

- Add watch status filter to agent browse page and API
- Prevent episode_number unique constraint collisions during agent upsert
- remote watch-state reversion and duplicate TMDB series folders

## v0.64.1 (2026-11-28)

### Fix

- **agent**: skip unaired episodes when marking season or series watched
- **agent**: prevent browser caching of static SPA assets
- **agent**: preserve and display episode files in series detail popup

### Perf

- **desktop**: cache and reuse remote agent posters across syncs

## v0.64.1rc0 (2026-11-28)

### Fix

- **agent**: skip unaired episodes when marking season or series watched
- **agent**: prevent browser caching of static SPA assets
- **agent**: preserve and display episode files in series detail popup

### Perf

- **desktop**: cache and reuse remote agent posters across syncs

## v0.64.0 (2026-11-28)

### Feat

- **scanner**: fall back to date_added for missing air_date and backfill existing records

### Fix

- **scanner**: replace stand-in air_date when TMDB air_date becomes available
- **playback**: make VLC deinterlace, scaling, and loop-filter settings configurable

## v0.63.2rc0-1 (2026-11-28)

### Feat

- **scanner**: Fall back to date_added for missing air_date and backfill existing records

### Fix

- **scanner**: Replace stand-in air_date when TMDB air_date becomes available

## v0.63.2rc0 (2026-11-28)

### Fix

- **playback**: make VLC deinterlace, scaling, and loop-filter settings configurable
- **dev-dependency**: bump mypy from 2.4.0 to 2.4.1

## v0.63.1 (2026-11-26)

### Fix

- **ui**: handle None metadata fields when building library grid

## v0.63.1rc0 (2026-11-26)

### Fix

- **ui**: handle None metadata fields when building library grid

## v0.63.0 (2026-11-26)

### Feat

- **ui**: support remote folder browsing and multi-folder media sources

### Fix

- clean up remote folder browser workers and satisfy lint checks
- **agent**: bake version into Docker image and disable static asset caching
- **agent**: define .hidden CSS and fix MyAnimeList auth link and popup navigation

## v0.63.0rc0-1 (2026-11-26)

### Fix

- Clean up remote folder browser workers and satisfy lint checks

## v0.63.0rc0 (2026-11-26)

### Feat

- **ui**: support remote folder browsing and multi-folder media sources

### Fix

- **agent**: bake version into Docker image and disable static asset caching
- **agent**: define .hidden CSS and fix MyAnimeList auth link and popup navigation

## v0.62.0 (2026-11-26)

### Feat

- **agent**: show live added root paths list in folder browser

### Fix

- **ui**: upgrade in-flight remote sync emit_signal on tab selection
- **agent**: derive scan_agent.__version__ from lan_streamer.__version__

## v0.62.0rc0 (2026-11-26)

### Feat

- **agent**: show live added root paths list in folder browser

### Fix

- **ui**: upgrade in-flight remote sync emit_signal on tab selection
- **agent**: derive scan_agent.__version__ from lan_streamer.__version__

## v0.61.0 (2026-11-26)

### Feat

- **playback**: add SDR BT.709 video re-encode option in file details

## v0.61.0rc0 (2026-11-26)

### Feat

- **playback**: add SDR BT.709 video re-encode option in file details
- **agent**: display agent version card on dashboard

### Fix

- **agent**: support multi-checkbox folder selection and in-memory root paths

## v0.60.2 (2026-11-26)

### Fix

- **updater**: close windows and cancel background tasks promptly on update
- improve multi-root path UI, mount auto-detect feedback, and remote library display

## v0.60.2rc0-1 (2026-11-26)

### Fix

- **updater**: Close windows and cancel background tasks promptly on update

## v0.60.2rc0 (2026-11-26)

### Fix

- improve multi-root path UI, mount auto-detect feedback, and remote library display

## v0.60.1 (2026-11-26)

### Fix

- **agent**: include media_files count and refresh dashboard on scan finish
- **scanner**: consolidate split series across roots by TMDB ID
- **ui**: allow adding remote libraries directly in settings
- **ui**: display all auto-detected mount paths for remote sources
- **agent**: support selecting multiple root folders in folder browser
- **agent**: open MAL login popup synchronously on click
- **agent**: display version in scan agent UI

## v0.60.1rc0-1 (2026-11-26)

### Fix

- **agent**: Include media_files count and refresh dashboard on scan finish

## v0.60.1rc0 (2026-11-25)

### Fix

- **scanner**: consolidate split series across roots by TMDB ID
- **ui**: allow adding remote libraries directly in settings
- **ui**: display all auto-detected mount paths for remote sources
- **agent**: support selecting multiple root folders in folder browser
- **agent**: open MAL login popup synchronously on click
- **agent**: display version in scan agent UI

## v0.60.0 (2026-11-25)

### Feat

- **agent**: support multi-root libraries in scan agent API, scanner, watcher, and web UI
- **agent**: add MyAnimeList auth, metadata proxy, and watch sync to scan agent
- **agent**: serve remote libraries live and auto-detect local network mounts

### Fix

- **agent**: publish scan.finished before clearing running job state
- **dev-dependency**: bump pre-commit from 4.6.2 to 4.7.0
- **dev-dependency**: bump commitizen from 4.19.0 to 4.19.2
- **dependency**: bump pyside6 from 6.11.2 to 6.12.0
- **dev-dependency**: bump types-requests
- **dev-dependency**: bump ruff from 0.16.10 to 0.17.0
- **settings**: keep manual library composition instead of auto-mirroring agent tabs
- **agent**: coalesce MAL watch syncs and reconcile live remote cache
- **playback**: resolve next episode and resume position from live remote cache

### Perf

- **ui**: move MAL mapper and mount config saves off the Qt UI thread
- **agent**: make mount discovery lazy and skip already-mapped roots

## v0.60.0rc5-2 (2026-11-25)

### Fix

- **agent**: Publish scan.finished before clearing running job state

## v0.60.0rc5-1 (2026-11-25)

## v0.60.0rc5 (2026-11-25)

## v0.60.0rc4 (2026-11-25)

### Fix

- **dev-dependency**: bump pre-commit from 4.6.2 to 4.7.0

## v0.60.0rc3 (2026-11-25)

### Fix

- **dev-dependency**: bump commitizen from 4.19.0 to 4.19.2
- **dependency**: bump pyside6 from 6.11.2 to 6.12.0

## v0.60.0rc2 (2026-11-25)

### Fix

- **dev-dependency**: bump types-requests

## v0.60.0rc1 (2026-11-25)

### Fix

- **dev-dependency**: bump ruff from 0.16.10 to 0.17.0

## v0.60.0rc0 (2026-11-25)

### Feat

- **agent**: support multi-root libraries in scan agent API, scanner, watcher, and web UI
- **agent**: add MyAnimeList auth, metadata proxy, and watch sync to scan agent
- **agent**: serve remote libraries live and auto-detect local network mounts

### Fix

- **settings**: keep manual library composition instead of auto-mirroring agent tabs
- **agent**: coalesce MAL watch syncs and reconcile live remote cache
- **playback**: resolve next episode and resume position from live remote cache

### Perf

- **ui**: move MAL mapper and mount config saves off the Qt UI thread
- **agent**: make mount discovery lazy and skip already-mapped roots

## v0.59.0 (2026-10-22)

### Feat

- **agent**: add watch toggle support for series, seasons, episodes, and movies in web interface
- **ui**: add watched status feature parity across movies and tv/anime
- **ui**: eliminate UI hangs by adding targeted scans and async watcher updates

### Fix

- **ui**: prevent worker thread crash and double-free on dialog teardown

## v0.59.0rc0-1 (2026-10-22)

### Fix

- **ui**: Prevent worker thread crash and double-free on dialog teardown

## v0.59.0rc0 (2026-10-22)

### Feat

- **agent**: add watch toggle support for series, seasons, episodes, and movies in web interface
- **ui**: add watched status feature parity across movies and tv/anime
- **ui**: eliminate UI hangs by adding targeted scans and async watcher updates

## v0.58.1 (2026-10-20)

### Fix

- **ui**: prevent empty series view caused by duplicate series records and unhandled exceptions

## v0.58.1rc0 (2026-10-20)

### Fix

- **ui**: prevent empty series view caused by duplicate series records and unhandled exceptions

## v0.58.0 (2026-10-20)

### Feat

- **scanner**: deduplicate series and movies across remote locations within libraries

### Fix

- **dev-dependency**: bump ruff from 0.16.9 to 0.16.10
- **dependency**: bump cryptography from 50.0.1 to 50.0.2
- **dependency**: bump aiohttp from 3.14.3 to 3.14.5
- **dev-dependency**: bump mypy from 2.3.1 to 2.4.0
- **agent**: prune deleted series and movies from agent libraries and sync desktop view state
- remove deleted remote items during library synchronization from agent

### Refactor

- **ui**: attach remote sources only to existing libraries and remove auto-creation checkboxes
- **agent**: clarify separation between desktop libraries and agent media sources

## v0.58.0rc5 (2026-10-20)

### Fix

- **dev-dependency**: bump ruff from 0.16.9 to 0.16.10

## v0.58.0rc4 (2026-10-20)

### Fix

- **dependency**: bump cryptography from 50.0.1 to 50.0.2

## v0.58.0rc3 (2026-10-20)

### Fix

- **dependency**: bump aiohttp from 3.14.3 to 3.14.5

## v0.58.0rc2 (2026-10-20)

### Fix

- **dev-dependency**: bump mypy from 2.3.1 to 2.4.0

## v0.58.0rc1 (2026-10-20)

## v0.58.0rc0 (2026-10-20)

### Feat

- **scanner**: deduplicate series and movies across remote locations within libraries

### Fix

- **agent**: prune deleted series and movies from agent libraries and sync desktop view state
- remove deleted remote items during library synchronization from agent

### Refactor

- **ui**: attach remote sources only to existing libraries and remove auto-creation checkboxes
- **agent**: clarify separation between desktop libraries and agent media sources

## v0.57.0 (2026-10-20)

### Feat

- **sync**: implement tab and combined view freshness checks with smart row cache synchronization
- **metadata**: implement remote agent authoritative metadata matching from desktop
- **playback**: implement authoritative watch state mutations and playback checkpoints
- **agent**: implement real-time SSE event bridge between agent and desktop
- add keyboard shortcut and toggle functionality for subtitles

### Fix

- **playback**: persist playback position asynchronously off UI thread
- **controller**: batch remote watch events and resync after SSE gaps
- **agent**: detect SSE history gaps and sequence rollbacks
- **controller**: harden remote watch sync, metadata matching, and freshness
- **backend**: resume SSE streams and harden async worker lifecycle
- **agent**: scope scan events and support resumable live SSE
- **db**: reset resume state on unwatch and dedupe MAL pushes
- **playback**: respect modifiers and explicit choices in subtitle shortcut

## v0.57.0rc0 (2026-10-20)

### Feat

- **sync**: implement tab and combined view freshness checks with smart row cache synchronization
- **metadata**: implement remote agent authoritative metadata matching from desktop
- **playback**: implement authoritative watch state mutations and playback checkpoints
- **agent**: implement real-time SSE event bridge between agent and desktop
- add keyboard shortcut and toggle functionality for subtitles

### Fix

- **playback**: persist playback position asynchronously off UI thread
- **controller**: batch remote watch events and resync after SSE gaps
- **agent**: detect SSE history gaps and sequence rollbacks
- **controller**: harden remote watch sync, metadata matching, and freshness
- **backend**: resume SSE streams and harden async worker lifecycle
- **agent**: scope scan events and support resumable live SSE
- **db**: reset resume state on unwatch and dedupe MAL pushes
- **playback**: respect modifiers and explicit choices in subtitle shortcut

## v0.56.0 (2026-10-03)

### Feat

- **sync**: sync in-progress playback positions and movie watch events to agent
- **ui**: allow selecting, updating, and deleting libraries in settings
- **sync**: automatically sync episode watched status and metadata maps with remote agent
- **desktop**: support multi-source libraries aggregating local folders and remote agent sources
- **agent**: rename agent libraries to media sources with backward compatibility

### Fix

- **dev-dependency**: bump commitizen from 4.18.1 to 4.19.0
- **agent**: align frontend tests with media source renaming and upgrade mini-racer
- **sync**: resolve path mapping mismatches, agent broadcasting, and watch progress overwrites
- **db**: prevent invalid delete on unpersisted MediaFile instances during sync
- **dev-dependency**: bump ruff from 0.16.7 to 0.16.9

### Refactor

- **ui**: rename settings tabs to Libraries and Remote Sources

### Perf

- **sync**: avoid redundant agent back-sync by calculating watch and metadata deltas

## v0.56.0rc1 (2026-10-03)

### Feat

- **sync**: sync in-progress playback positions and movie watch events to agent
- **ui**: allow selecting, updating, and deleting libraries in settings
- **sync**: automatically sync episode watched status and metadata maps with remote agent
- **desktop**: support multi-source libraries aggregating local folders and remote agent sources
- **agent**: rename agent libraries to media sources with backward compatibility

### Fix

- **dev-dependency**: bump commitizen from 4.18.1 to 4.19.0
- **agent**: align frontend tests with media source renaming and upgrade mini-racer
- **sync**: resolve path mapping mismatches, agent broadcasting, and watch progress overwrites
- **db**: prevent invalid delete on unpersisted MediaFile instances during sync

### Refactor

- **ui**: rename settings tabs to Libraries and Remote Sources

### Perf

- **sync**: avoid redundant agent back-sync by calculating watch and metadata deltas

## v0.55.0 (2026-09-30)

### Feat

- **db**: decouple libraries into relational junction tables and enable multi-root deduplication

### Fix

- **db**: resolve multi-library playback, cleanup boundaries, and query performance

## v0.56.0rc0 (2026-10-03)

### Feat

- **sync**: sync in-progress playback positions and movie watch events to agent
- **ui**: allow selecting, updating, and deleting libraries in settings
- **sync**: automatically sync episode watched status and metadata maps with remote agent
- **desktop**: support multi-source libraries aggregating local folders and remote agent sources
- **agent**: rename agent libraries to media sources with backward compatibility

### Fix

- **agent**: align frontend tests with media source renaming and upgrade mini-racer
- **sync**: resolve path mapping mismatches, agent broadcasting, and watch progress overwrites
- **db**: prevent invalid delete on unpersisted MediaFile instances during sync

### Refactor

- **ui**: rename settings tabs to Libraries and Remote Sources

### Perf

- **sync**: avoid redundant agent back-sync by calculating watch and metadata deltas

## v0.55.0 (2026-09-30)

### Feat

- **db**: decouple libraries into relational junction tables and enable multi-root deduplication

### Fix

- **db**: resolve multi-library playback, cleanup boundaries, and query performance

## v0.55.0rc0 (2026-09-30)

### Feat

- **db**: decouple libraries into relational junction tables and enable multi-root deduplication

### Fix

- **db**: resolve multi-library playback, cleanup boundaries, and query performance

## v0.54.0 (2026-09-30)

### Feat

- **ui**: add live status polling timer and guard remote sync against running scans
- **ui**: add remote agent configuration and control dialog
- **agent**: add filesystem watching and configurable scheduled scans

### Fix

- **dev-dependency**: bump ruff from 0.16.6 to 0.16.7
- **dev-dependency**: bump pyinstaller from 6.22.2 to 6.22.3
- **dev-dependency**: bump commitizen from 4.18.0 to 4.18.1
- **dev-dependency**: bump types-requests
- **dependency**: bump alembic from 1.19.2 to 1.20.0
- **ui**: off-thread status polling, reliable dialog dismissal lifecycle, and scheduler skip handling
- **agent**: guard active write settling check against clock drift and cap pending paths
- **ui**: trigger remote sync after scan, auto-refresh tree, and support clearing password
- **agent**: handle in-progress file writes, inotify backoff, and busy retries

## v0.54.0rc6 (2026-09-29)

## v0.54.0rc5 (2026-09-29)

### Fix

- **dev-dependency**: bump ruff from 0.16.6 to 0.16.7
- **dev-dependency**: bump pyinstaller from 6.22.2 to 6.22.3

## v0.54.0rc4-1 (2026-09-29)

### Fix

- **dev-dependency**: Bump ruff from 0.16.6 to 0.16.7
- **dev-dependency**: Bump pyinstaller from 6.22.2 to 6.22.3

## v0.54.0rc4 (2026-09-29)

### Fix

- **dev-dependency**: bump commitizen from 4.18.0 to 4.18.1

## v0.54.0rc3 (2026-09-29)

### Fix

- **dev-dependency**: bump types-requests

## v0.54.0rc2 (2026-09-29)

### Fix

- **dependency**: bump alembic from 1.19.2 to 1.20.0

## v0.54.0rc1 (2026-09-29)

## v0.54.0rc0 (2026-09-29)

### Feat

- **ui**: add live status polling timer and guard remote sync against running scans
- **ui**: add remote agent configuration and control dialog
- **agent**: add filesystem watching and configurable scheduled scans

### Fix

- **ui**: off-thread status polling, reliable dialog dismissal lifecycle, and scheduler skip handling
- **agent**: guard active write settling check against clock drift and cap pending paths
- **ui**: trigger remote sync after scan, auto-refresh tree, and support clearing password
- **agent**: handle in-progress file writes, inotify backoff, and busy retries

## v0.53.0 (2026-09-09)

### Feat

- **agent**: add HTTP access logging middleware and desktop sync request logging
- **agent**: allow selecting log level in agent UI and backend
- add episode matching and manual mapping functionalities
- **agent**: implement library identifier resolution and filtering in browse routes

### Fix

- **agent**: omit series folders with no episode files from scan and browse
- **agent**: refresh episode names and lock metadata on series tmdb match
- **agent**: wire anime filter button to series library type filter in web UI

## v0.53.0rc0 (2026-09-09)

### Feat

- **agent**: add HTTP access logging middleware and desktop sync request logging
- **agent**: allow selecting log level in agent UI and backend
- add episode matching and manual mapping functionalities
- **agent**: implement library identifier resolution and filtering in browse routes

### Fix

- **agent**: omit series folders with no episode files from scan and browse
- **agent**: refresh episode names and lock metadata on series tmdb match
- **agent**: wire anime filter button to series library type filter in web UI

## v0.52.0 (2026-09-09)

### Feat

- **agent**: add running log page and anime episode browsing filter

### Fix

- **agent**: support live source mounting and compose teardown on interrupt
- enhance media file handling and error resilience in library scans

### Refactor

- **agent**: rename anime episodes selector to anime in scanner UI and logic

## v0.52.0rc0 (2026-09-09)

### Feat

- **agent**: add running log page and anime episode browsing filter

### Fix

- **agent**: support live source mounting and compose teardown on interrupt
- enhance media file handling and error resilience in library scans

### Refactor

- **agent**: rename anime episodes selector to anime in scanner UI and logic

## v0.51.0 (2026-09-08)

### Feat

- **remote**: sync remote libraries off the UI thread
- **tabs**: support multi-library tabs, series consolidation, and settings-only per-library scanning
- **config**: split multi-root libraries and enforce single root directory
- **ui**: integrate remote library setup, agent path mapping, and poster sync
- **scanner**: enhance pass 3 probing, local poster discovery, and scan logging
- **agent**: support single root path, remote image serving, and live scan logging
- **desktop**: add local vs remote library management type and scan agent connection
- **agent**: colocate configs, databases, and caches in data directory and add filesystem finder for libraries

### Fix

- **dev-dependency**: bump ruff from 0.16.3 to 0.16.6
- **dev-dependency**: bump commitizen from 4.17.0 to 4.18.0
- **dependency**: bump alembic from 1.19.1 to 1.19.2
- **agent**: preserve watched state, media versions, and bound SSE events
- **config**: reassign split-library records off the UI thread
- **remote**: ensure remote libraries sync and display on library tabs

### Refactor

- adhere to variable naming standards and update setup documentation
- **scanner**: rename merge_series_data for multi-root series

## v0.51.0rc3-1 (2026-09-08)

## v0.51.0rc3 (2026-09-08)

## v0.51.0rc2 (2026-09-08)

### Fix

- **dev-dependency**: bump ruff from 0.16.3 to 0.16.6
- **dev-dependency**: bump commitizen from 4.17.0 to 4.18.0

## v0.51.0rc1 (2026-09-08)

### Fix

- **dependency**: bump alembic from 1.19.1 to 1.19.2

## v0.51.0rc0 (2026-09-08)

### Feat

- **remote**: sync remote libraries off the UI thread
- **tabs**: support multi-library tabs, series consolidation, and settings-only per-library scanning
- **config**: split multi-root libraries and enforce single root directory
- **ui**: integrate remote library setup, agent path mapping, and poster sync
- **scanner**: enhance pass 3 probing, local poster discovery, and scan logging
- **agent**: support single root path, remote image serving, and live scan logging
- **desktop**: add local vs remote library management type and scan agent connection
- **agent**: colocate configs, databases, and caches in data directory and add filesystem finder for libraries

### Fix

- **agent**: preserve watched state, media versions, and bound SSE events
- **config**: reassign split-library records off the UI thread
- **remote**: ensure remote libraries sync and display on library tabs

### Refactor

- adhere to variable naming standards and update setup documentation
- **scanner**: rename merge_series_data for multi-root series

## v0.50.0 (2026-09-01)

### Feat

- **ui**: add full scan button and restrict standard and combined scans to active roots
- **playback**: add video aspect ratio, zoom fill-screen, and crop controls
- **ui**: add scanner concurrency warning note in settings
- **scanner**: add per-root active and archive scan modes

### Fix

- **dependency**: bump cryptography from 50.0.0 to 50.0.1
- **ui**: resolve mypy typecheck errors in progress tree and rename preview dialog
- **dev-dependency**: bump pyinstaller from 6.22.0 to 6.22.2
- **dependency**: bump pyside6 from 6.11.1 to 6.11.2

### Perf

- **scanner**: optimize network IO with mtime fast-bypass and concurrency throttling

## v0.50.0rc3 (2026-09-01)

### Fix

- **dependency**: bump cryptography from 50.0.0 to 50.0.1
- **ui**: resolve mypy typecheck errors in progress tree and rename preview dialog

## v0.50.0rc2-1 (2026-09-01)

### Fix

- **ui**: Resolve mypy typecheck errors in progress tree and rename preview dialog

## v0.50.0rc2 (2026-08-31)

### Fix

- **dev-dependency**: bump pyinstaller from 6.22.0 to 6.22.2

## v0.50.0rc1 (2026-08-31)

### Fix

- **dependency**: bump pyside6 from 6.11.1 to 6.11.2

## v0.50.0rc0 (2026-08-31)

### Feat

- **ui**: add full scan button and restrict standard and combined scans to active roots
- **playback**: add video aspect ratio, zoom fill-screen, and crop controls
- **ui**: add scanner concurrency warning note in settings
- **scanner**: add per-root active and archive scan modes

### Perf

- **scanner**: optimize network IO with mtime fast-bypass and concurrency throttling

## v0.49.2 (2026-08-19)

### Fix

- **dev-dependency**: bump mypy from 2.3.0 to 2.3.1
- **dev-dependency**: bump pyinstaller from 6.21.0 to 6.22.0
- **dependency**: bump alembic from 1.18.5 to 1.19.1
- **dependency**: update sqlalchemy[asyncio] requirement
- **dev-dependency**: bump ruff from 0.16.1 to 0.16.3
- **dev-dependency**: bump pre-commit from 4.6.1 to 4.6.2
- **dependency**: bump cryptography from 49.0.0 to 50.0.0
- uncomments windows executables build

## v0.49.2rc3 (2026-08-18)

### Fix

- **dev-dependency**: bump mypy from 2.3.0 to 2.3.1
- **dev-dependency**: bump pyinstaller from 6.21.0 to 6.22.0
- **dependency**: bump alembic from 1.18.5 to 1.19.1
- **dependency**: update sqlalchemy[asyncio] requirement
- **dev-dependency**: bump ruff from 0.16.1 to 0.16.3

## v0.49.2rc2 (2026-08-18)

### Fix

- **dev-dependency**: bump pre-commit from 4.6.1 to 4.6.2

## v0.49.2rc1 (2026-08-18)

### Fix

- **dependency**: bump cryptography from 49.0.0 to 50.0.0

## v0.49.2rc0 (2026-08-18)

### Fix

- uncomments windows executables build

## v0.49.1 (2026-08-09)

### Fix

- **dev-dependency**: bump commitizen from 4.16.5 to 4.17.0
- **metadata**: refresh existing episode metadata on new file addition

## v0.49.1rc3 (2026-08-09)

### Fix

- **dev-dependency**: bump commitizen from 4.16.5 to 4.17.0

## v0.49.1rc2 (2026-08-09)

## v0.49.1rc1 (2026-08-09)

## v0.49.1rc0 (2026-08-09)

### Fix

- **metadata**: refresh existing episode metadata on new file addition

## v0.49.0 (2026-08-05)

### Feat

- **playback**: add configurable subtitle position (bottom/top)

### Fix

- **dev-dependency**: bump ruff from 0.16.0 to 0.16.1

## v0.49.0rc0 (2026-08-05)

### Feat

- **playback**: add configurable subtitle position (bottom/top)

## v0.48.3rc0 (2026-08-04)

### Fix

- **dev-dependency**: bump ruff from 0.16.0 to 0.16.1

## v0.48.2 (2026-08-03)

### Fix

- **lint**: add select rules for ruff linter
- **dev-dependency**: bump pre-commit from 4.6.0 to 4.6.1
- **dependency**: bump aiohttp from 3.14.1 to 3.14.3
- **dev-dependency**: bump ruff from 0.15.22 to 0.16.0
- **db**: add unicode-aware case-insensitive search and name matching

## v0.48.2rc3-3 (2026-08-02)

## v0.48.2rc3-2 (2026-08-01)

## v0.48.2rc3-1 (2026-07-31)

### Fix

- **lint**: Add select rules for ruff linter

## v0.48.2rc3 (2026-07-31)

## v0.48.2rc2 (2026-07-31)

### Fix

- **dev-dependency**: bump pre-commit from 4.6.0 to 4.6.1

## v0.48.2rc1 (2026-07-31)

### Fix

- **dependency**: bump aiohttp from 3.14.1 to 3.14.3
- **dev-dependency**: bump ruff from 0.15.22 to 0.16.0

## v0.48.2rc0 (2026-07-31)

### Fix

- **db**: add unicode-aware case-insensitive search and name matching

## v0.48.1 (2026-07-21)

### Fix

- **dev-dependency**: bump ruff from 0.15.20 to 0.15.22
- **dev-dependency**: bump types-requests
- **dev-dependency**: bump mypy from 2.1.0 to 2.3.0
- **dev-dependency**: bump commitizen from 4.16.4 to 4.16.5
- **db**: stop stale MediaFile records from surviving scan and cleanup
- **cleanup**: remove stale ScannedDirectory entries and preserve valid media files
- **db**: preserve valid media_files in cleanup when default_path file is missing

## v0.48.1rc5 (2026-07-21)

### Fix

- **dev-dependency**: bump ruff from 0.15.20 to 0.15.22

## v0.48.1rc4 (2026-07-21)

### Fix

- **dev-dependency**: bump types-requests

## v0.48.1rc3 (2026-07-21)

### Fix

- **dev-dependency**: bump mypy from 2.1.0 to 2.3.0

## v0.48.1rc2 (2026-07-21)

### Fix

- **dev-dependency**: bump commitizen from 4.16.4 to 4.16.5

## v0.48.1rc1 (2026-07-21)

### Fix

- **db**: stop stale MediaFile records from surviving scan and cleanup
- **cleanup**: remove stale ScannedDirectory entries and preserve valid media files

## v0.48.1rc0 (2026-07-20)

### Fix

- **db**: preserve valid media_files in cleanup when default_path file is missing

## v0.48.0 (2026-07-17)

### Feat

- **ui**: add mapping status indicators to TMDB and MAL mapper tabs

## v0.48.0rc0 (2026-07-17)

### Feat

- **ui**: add mapping status indicators to TMDB and MAL mapper tabs

## v0.47.0 (2026-07-11)

### Feat

- **ui**: replace TMDB QComboBox with dialog, skip auto-restore for non-numeric seasons
- **ui**: replace MAL QComboBox with dialog, support multiple entries per season

### Fix

- handle os.getlogin OSError in containers and fix backup freq test

### Perf

- **ui**: eager load cast and debounce details loading on rapid scrolling
- **ui**: optimize details view loading and cache checks on macOS

## v0.47.0rc1 (2026-07-11)

### Perf

- **ui**: eager load cast and debounce details loading on rapid scrolling
- **ui**: optimize details view loading and cache checks on macOS

## v0.47.0rc0 (2026-07-11)

### Feat

- **ui**: replace TMDB QComboBox with dialog, skip auto-restore for non-numeric seasons
- **ui**: replace MAL QComboBox with dialog, support multiple entries per season

### Fix

- handle os.getlogin OSError in containers and fix backup freq test

## v0.46.0 (2026-07-10)

### Perf

- **ci**: prevent duplicate test image builds by checking image existence and repo clean status

## v0.46.0rc1-1 (2026-07-10)

### Perf

- **ci**: Prevent duplicate test image builds by checking image existence and repo clean status

## v0.46.0rc1 (2026-07-10)

### Feat

- **ui**: enhance poster tooltips with unwatched episode count
- **ui**: add dark-themed QToolTip styling for consistent appearance and macOS compatibility

### Fix

- **metadata**: fixed movie metadata match bug
- **ui**: open MetadataMatchDialog for movie TMDB search instead of EpisodeMatchDialog

### Refactor

- **ui**: simplify tooltip to show Watched/Unwatched without prefix
- **ui**: remove title from poster tooltips

## v0.46.0rc0 (2026-07-10)

### Feat

- **ui**: enhance poster tooltips with unwatched episode count
- **ui**: add dark-themed QToolTip styling for consistent appearance and macOS compatibility

### Refactor

- **ui**: simplify tooltip to show Watched/Unwatched without prefix
- **ui**: remove title from poster tooltips

## v0.45.1rc0 (2026-07-09)

### Fix

- **ui**: sort file dropdowns by filename, not full path
- **ui**: sort file dropdowns by natural path order
- **ui**: sort file dropdowns in TMDB/MAL mapper by season then episode order

## v0.45.0 (2026-07-09)

### Feat

- **season-detail**: redesign season detail page with aligned episode table and display group support

### Fix

- **tests**: update tests after removing mapper tabs from series details dialog
- **ui**: wire season detail details button to controller like series detail
- **scanner**: resolve multi-episode file metadata matching for S02E10-E11 patterns
- **season-detail**: regroup episodes by display group before looking up season
- **ui**: constrain left column width to poster width and stack display group controls

### Refactor

- **ui**: remove Manual Metadata Mapper and MyAnimeList Mapper tabs from series details dialog
- **season-detail**: auto-configure TMDB/MAL mapper tabs from page context

## v0.45.0rc0 (2026-07-09)

### Feat

- **season-detail**: redesign season detail page with aligned episode table and display group support

### Fix

- **tests**: update tests after removing mapper tabs from series details dialog
- **ui**: wire season detail details button to controller like series detail
- **scanner**: resolve multi-episode file metadata matching for S02E10-E11 patterns
- **season-detail**: regroup episodes by display group before looking up season
- **ui**: constrain left column width to poster width and stack display group controls

### Refactor

- **ui**: remove Manual Metadata Mapper and MyAnimeList Mapper tabs from series details dialog
- **season-detail**: auto-configure TMDB/MAL mapper tabs from page context

## v0.44.1 (2026-07-08)

### Fix

- **update_dialog**: clean up environment variables for child processes and ensure reset for new executable
- **ci**: increase timeout for Windows executable validation to 20 seconds
- **db**: skip marking placeholder episodes as watched in season and series updates
- **main**: handle RuntimeError during application shutdown and task completion

## v0.44.1rc1-1 (2026-07-08)

### Fix

- **update_dialog**: Clean up environment variables for child processes and ensure reset for new executable

## v0.44.1rc1 (2026-07-08)

### Fix

- **ci**: increase timeout for Windows executable validation to 20 seconds
- **db**: skip marking placeholder episodes as watched in season and series updates

## v0.44.1rc0 (2026-07-08)

### Fix

- **main**: handle RuntimeError during application shutdown and task completion

## v0.44.0 (2026-07-08)

### Feat

- **system**: Make Config File Configurable Via Command Line Option
- **db**: add readability columns and triggers to playback states and file mappings

### Fix

- **controller**: unlock metadata before scanner pass2 so TMDB episodes are fetched
- **ui**: defer global cleanup step transitions using QTimer
- **system**: support sub-releases in updater version checks
- **updater**: clean PyInstaller environment variables when spawning detached update processes

## v0.44.0rc3 (2026-07-08)

### Fix

- **controller**: unlock metadata before scanner pass2 so TMDB episodes are fetched

## v0.44.0rc2 (2026-07-07)

### Feat

- **system**: Make Config File Configurable Via Command Line Option

## v0.44.0rc1 (2026-07-07)

### Fix

- **ui**: defer global cleanup step transitions using QTimer
- **system**: support sub-releases in updater version checks
- **updater**: clean PyInstaller environment variables when spawning detached update processes

## v0.44.0rc0-2 (2026-07-07)

### Fix

- **system**: Support sub-releases in updater version checks

## v0.44.0rc0-1 (2026-07-07)

### Fix

- **updater**: Clean PyInstaller environment variables when spawning detached update processes

## v0.44.0rc0 (2026-07-07)

### Feat

- **db**: add readability columns and triggers to playback states and file mappings

## v0.43.0 (2026-07-07)

### Feat

- **scanner**: split scan_directories into 3-pass dispatcher with pass-specific files

### Fix

- **scanner**: preserve episode versions through metadata processing
- **scanner**: merge episodes by number across root directories
- **scanner**: merge duplicate episode/movie files into single record
- **scanner**: skip detail_callback for placeholder episodes with None path

### Refactor

- **scanner**: clean up scan wrappers, remove dead code, and fix tests
- **backend**: simplify scan worker stats tracking

## v0.43.0rc0 (2026-07-07)

### Feat

- **scanner**: split scan_directories into 3-pass dispatcher with pass-specific files

### Fix

- **scanner**: preserve episode versions through metadata processing
- **scanner**: merge episodes by number across root directories
- **scanner**: merge duplicate episode/movie files into single record
- **scanner**: skip detail_callback for placeholder episodes with None path

### Refactor

- **scanner**: clean up scan wrappers, remove dead code, and fix tests
- **backend**: simplify scan worker stats tracking

## v0.42.0 (2026-07-06)

### Feat

- **ui**: add progress bar column to episode table in series detail view
- **updater**: add InstallWorker for atomic self-replacement of executable

### Fix

- **updater**: replace Linux frozen executables in place and increase logging
- **scan**: add TMDB-only seasons when no matching local directories exist
- **metadata**: make series refresh independent of file locations
- **updater**: correct version comparison and support subsequent release candidates
- **scan**: fix scan report statistics and database writer mismatch

## v0.42.0rc5-1 (2026-07-06)

### Fix

- **updater**: Replace Linux frozen executables in place and increase logging

## v0.42.0rc5 (2026-07-05)

### Feat

- **ui**: add progress bar column to episode table in series detail view

## v0.42.0rc4 (2026-07-05)

### Fix

- **scan**: add TMDB-only seasons when no matching local directories exist

## v0.42.0rc3 (2026-07-05)

### Fix

- **metadata**: make series refresh independent of file locations

## v0.42.0rc2 (2026-07-05)

### Fix

- **updater**: correct version comparison and support subsequent release candidates

## v0.42.0rc1 (2026-07-04)

### Fix

- **scan**: fix scan report statistics and database writer mismatch

## v0.42.0rc0 (2026-07-04)

### Feat

- **updater**: add InstallWorker for atomic self-replacement of executable

## v0.41.0 (2026-07-04)

### Feat

- **ui**: toggle season mark watched/unwatched button and bulk update watched states
- **scan**: batch TMDB season episode fetches with parallel pre-fetch

### Fix

- **scan**: address BUG-08, BUG-09, BUG-12 from code review
- **scan**: address BUG-07, BUG-10, BUG-12 from code review
- **scan**: prevent double scan when closing settings dialog with auto-scan enabled
- **scan**: resolve all 13 bugs from code review of scan_improvements branch
- **scan**: resolve remaining scanner, task lookup, cache locking, and testing issues
- **scan**: resolve race conditions, thread safety, and batching issues in scan improvements
- **services**: add thread safety lock to SmartRowService rebuild path
- **scan**: catch CancelledError in asyncio.wait completion loops

### Perf

- **db**: process long-running fetch_and_store actions individually
- **scanner**: reuse shared thread pool for TMDB episode pre-fetch
- **scan**: offload post-scan DB save and cache rebuild to background worker
- **scan**: process library scan results as they complete with asyncio.wait
- **backend**: batch database writes in AsyncDatabaseWriter for throughput
- **db**: eliminate N+1 queries in playback state functions with selectinload
- **scanner**: optimize tree discovery with shallow video file check
- **ui**: pass affected libraries to smart row cache rebuild instead of full rebuild
- **scanner**: throttle ffprobe subprocess with threading semaphore

## v0.41.0rc0 (2026-07-04)

### Feat

- **ui**: toggle season mark watched/unwatched button and bulk update watched states
- **scan**: batch TMDB season episode fetches with parallel pre-fetch

### Fix

- **scan**: address BUG-08, BUG-09, BUG-12 from code review
- **scan**: address BUG-07, BUG-10, BUG-12 from code review
- **scan**: prevent double scan when closing settings dialog with auto-scan enabled
- **scan**: resolve all 13 bugs from code review of scan_improvements branch
- **scan**: resolve remaining scanner, task lookup, cache locking, and testing issues
- **scan**: resolve race conditions, thread safety, and batching issues in scan improvements
- **services**: add thread safety lock to SmartRowService rebuild path
- **scan**: catch CancelledError in asyncio.wait completion loops

### Perf

- **db**: process long-running fetch_and_store actions individually
- **scanner**: reuse shared thread pool for TMDB episode pre-fetch
- **scan**: offload post-scan DB save and cache rebuild to background worker
- **scan**: process library scan results as they complete with asyncio.wait
- **backend**: batch database writes in AsyncDatabaseWriter for throughput
- **db**: eliminate N+1 queries in playback state functions with selectinload
- **scanner**: optimize tree discovery with shallow video file check
- **ui**: pass affected libraries to smart row cache rebuild instead of full rebuild
- **scanner**: throttle ffprobe subprocess with threading semaphore

## v0.40.0 (2026-07-02)

### Feat

- **ui**: implement circular cast image masking and back-stack index tracking
- **ui**: add right-click poster selector for series, season, and movie views
- **ui**: add force-refetch checkboxes for file scan and runtime extraction
- **ui**: add cast/crew display, season detail, cast detail, poster selector views
- **tmdb**: add credits and images API integration with scan pipeline
- **db**: add cast, crew, and image database models
- **updater**: add release channel setting for stable/RC updates

### Fix

- **ui**: use KeepAspectRatio for circular cast image masking to preserve framing
- **ui,db**: resolve poster thumbnail thread violation and serialize cast writes during scans
- **metadata**: address must-fix bugs and improve database/UI reliability
- **ui**: correct cast display caching, layout, and add force-refresh option

### Refactor

- **ui**: remove circular photo masking and render cast photos as standard rounded rectangles
- **db,test**: remove redundant commits and clean test temporary directories

## v0.40.0rc0 (2026-07-02)

### Feat

- **ui**: implement circular cast image masking and back-stack index tracking
- **ui**: add right-click poster selector for series, season, and movie views
- **ui**: add force-refetch checkboxes for file scan and runtime extraction
- **ui**: add cast/crew display, season detail, cast detail, poster selector views
- **tmdb**: add credits and images API integration with scan pipeline
- **db**: add cast, crew, and image database models
- **updater**: add release channel setting for stable/RC updates

### Fix

- **ui**: use KeepAspectRatio for circular cast image masking to preserve framing
- **ui,db**: resolve poster thumbnail thread violation and serialize cast writes during scans
- **metadata**: address must-fix bugs and improve database/UI reliability
- **ui**: correct cast display caching, layout, and add force-refresh option

### Refactor

- **ui**: remove circular photo masking and render cast photos as standard rounded rectangles
- **db,test**: remove redundant commits and clean test temporary directories

## v0.39.0 (2026-07-01)

### Feat

- **db**: extend search to include movies, rename search_series_names to search_media_names
- **ui**: add search button to LibraryGridView toolbars
- **ui**: create SearchDialog with debounced autocomplete for series discovery
- **db**: add search_series_names query for series search with library scoping

### Fix

- resolve 5 review issues for search feature
- **ui**: remove duplicate search button

### Refactor

- **ui**: route search through controller instead of direct DB call

## v0.39.0rc0 (2026-07-01)

### Feat

- **db**: extend search to include movies, rename search_series_names to search_media_names
- **ui**: add search button to LibraryGridView toolbars
- **ui**: create SearchDialog with debounced autocomplete for series discovery
- **db**: add search_series_names query for series search with library scoping

### Fix

- resolve 5 review issues for search feature
- **ui**: remove duplicate search button

### Refactor

- **ui**: route search through controller instead of direct DB call

## v0.38.2 (2026-06-30)

### Fix

- **release**: extract exact tag section from changelog without pre-release duplicates
- **main**: skip checking for updates on startup during test runs
- protect _detail_progress_buffer with threading.Lock in AsyncScanWorker
- restore VLC end-of-playback detection and remove dead test mocks
- resolve pre-existing ScanAllLibrariesWorker finished signal bug

### Refactor

- remove orphaned event_manager assignment no longer used
- remove ~1100 lines of dead code and add shared test fixtures

## v0.38.2rc0-1 (2026-06-30)

### Fix

- **release**: Extract exact tag section from changelog without pre-release duplicates

## rc-0.38.0-1 (2026-06-29)

## rc-0.37.0-2 (2026-06-29)

## rc-0.37.0-1 (2026-06-29)

## rc-0.37.0 (2026-06-29)

### Feat

- **ui**: skip cleanup if root directories are unavailable during scanning
- **async**: Stage 6 — concurrency semaphores and async subprocess management
- **async**: Stage 3-5 — async database writer, async scan worker, and filesystem executor
- **providers**: add async HTTP providers with aiohttp
- **ui**: make scan schedule configurable in settings dialog
- **scanner**: Stage 1 — ScheduledScanService with periodic background scanning
- **async**: Stage 0 — async infrastructure, task manager, and qasync wiring
- **async**: Stage 6 — concurrency semaphores and async subprocess management
- **async**: Stage 3-5 — async database writer, async scan worker, and filesystem executor
- **providers**: add async HTTP providers with aiohttp
- **ui**: make scan schedule configurable in settings dialog
- **scanner**: Stage 1 — ScheduledScanService with periodic background scanning
- **async**: Stage 0 — async infrastructure, task manager, and qasync wiring

### Fix

- **main**: setQuitOnLastWindowClosed(False) under qasync to ensure teardown cleanup finishes before Qt terminates loop
- **main**: trigger teardown cleanup loop on main window hide rather than waiting for aboutToQuit event loop stop
- **main**: raise SystemExit to terminate the Python process cleanly on event loop exit
- **main**: await shutdown of all pending asyncio tasks on application close to prevent event loop teardown warnings/crashes
- **system**: address Issue B by implementing robust process termination on CancelledError
- **backend**: address Issue A by migrating library sweep to run_in_executor and FileSystemExecutor
- **test**: detect mocked QApplication to prevent unit tests hanging
- **main**: avoid exec() under qasync and wait on asyncio.Event instead
- **main**: use typing.cast for QApplication instance check to resolve isinstance mock failure
- **main**: safely initialize QApplication instance and update tests
- **main**: setQuitOnLastWindowClosed(False) under qasync to ensure teardown cleanup finishes before Qt terminates loop
- **main**: trigger teardown cleanup loop on main window hide rather than waiting for aboutToQuit event loop stop
- **main**: raise SystemExit to terminate the Python process cleanly on event loop exit
- **main**: await shutdown of all pending asyncio tasks on application close to prevent event loop teardown warnings/crashes
- **system**: address Issue B by implementing robust process termination on CancelledError
- **backend**: address Issue A by migrating library sweep to run_in_executor and FileSystemExecutor
- **test**: detect mocked QApplication to prevent unit tests hanging
- **main**: avoid exec() under qasync and wait on asyncio.Event instead
- **main**: use typing.cast for QApplication instance check to resolve isinstance mock failure
- **main**: safely initialize QApplication instance and update tests

### Refactor

- **backend**: remove legacy ScanWorker and BaseScanWorker
- **backend**: consolidate QThread workers — remove sync run() duplicates, simplify WorkerSlot, clean up dead ScanWorker imports
- **backend**: remove legacy ScanWorker and BaseScanWorker
- **backend**: consolidate QThread workers — remove sync run() duplicates, simplify WorkerSlot, clean up dead ScanWorker imports

## rc-0.38.0 (2026-06-29)

### Feat

- **ui**: wire smart_rows_updated signal and targeted UI updates
- **services**: add SmartRowService to orchestrate cache rebuilds
- **db**: add SmartRowCache model, queries, and migration

### Fix

- **ui**: ensure smart rows update when returning from detail views
- **dev-dependency**: bump ruff from 0.15.18 to 0.15.20
- **dependency**: bump alembic from 1.18.4 to 1.18.5

### Refactor

- **db,services**: optimize cache rebuilds and fix None safety

## v0.38.2rc0 (2026-06-30)

### Fix

- **main**: skip checking for updates on startup during test runs
- protect _detail_progress_buffer with threading.Lock in AsyncScanWorker
- restore VLC end-of-playback detection and remove dead test mocks
- resolve pre-existing ScanAllLibrariesWorker finished signal bug

### Refactor

- remove orphaned event_manager assignment no longer used
- remove ~1100 lines of dead code and add shared test fixtures

## v0.38.1 (2026-06-30)

### Fix

- **main**: resolve macOS and Windows runner hangs with os._exit and cygpath
- **main**: hide window to trigger clean shutdown instead of quitting QApplication directly
- **release**: simplify validation timeout wrapper using single-line subprocess.run
- **release**: use system python3 instead of virtualenv python in makefile validation
- **main**: handle dry run checks synchronously in run_main to prevent Windows shutdown crash
- **main**: prevent duplicate QApplication initialization during dry run
- **main**: resolve event loop hang in frozen executable on startup

## v0.38.1rc0 (2026-06-30)

### Fix

- **main**: resolve macOS and Windows runner hangs with os._exit and cygpath
- **main**: hide window to trigger clean shutdown instead of quitting QApplication directly
- **release**: simplify validation timeout wrapper using single-line subprocess.run
- **release**: use system python3 instead of virtualenv python in makefile validation
- **main**: handle dry run checks synchronously in run_main to prevent Windows shutdown crash
- **main**: prevent duplicate QApplication initialization during dry run
- **main**: resolve event loop hang in frozen executable on startup

## v0.38.0 (2026-06-29)

### Feat

- **ui**: wire smart_rows_updated signal and targeted UI updates
- **services**: add SmartRowService to orchestrate cache rebuilds
- **db**: add SmartRowCache model, queries, and migration

### Fix

- **ui**: ensure smart rows update when returning from detail views
- **dev-dependency**: bump ruff from 0.15.18 to 0.15.20
- **dependency**: bump alembic from 1.18.4 to 1.18.5

### Refactor

- **db,services**: optimize cache rebuilds and fix None safety

## v0.37.0 (2026-06-29)

### Feat

- **ui**: skip cleanup if root directories are unavailable during scanning
- **async**: Stage 6 — concurrency semaphores and async subprocess management
- **async**: Stage 3-5 — async database writer, async scan worker, and filesystem executor
- **providers**: add async HTTP providers with aiohttp
- **ui**: make scan schedule configurable in settings dialog
- **scanner**: Stage 1 — ScheduledScanService with periodic background scanning
- **async**: Stage 0 — async infrastructure, task manager, and qasync wiring
- **async**: Stage 6 — concurrency semaphores and async subprocess management
- **async**: Stage 3-5 — async database writer, async scan worker, and filesystem executor
- **providers**: add async HTTP providers with aiohttp
- **ui**: make scan schedule configurable in settings dialog
- **scanner**: Stage 1 — ScheduledScanService with periodic background scanning
- **async**: Stage 0 — async infrastructure, task manager, and qasync wiring

### Fix

- **main**: setQuitOnLastWindowClosed(False) under qasync to ensure teardown cleanup finishes before Qt terminates loop
- **main**: trigger teardown cleanup loop on main window hide rather than waiting for aboutToQuit event loop stop
- **main**: raise SystemExit to terminate the Python process cleanly on event loop exit
- **main**: await shutdown of all pending asyncio tasks on application close to prevent event loop teardown warnings/crashes
- **system**: address Issue B by implementing robust process termination on CancelledError
- **backend**: address Issue A by migrating library sweep to run_in_executor and FileSystemExecutor
- **test**: detect mocked QApplication to prevent unit tests hanging
- **main**: avoid exec() under qasync and wait on asyncio.Event instead
- **main**: use typing.cast for QApplication instance check to resolve isinstance mock failure
- **main**: safely initialize QApplication instance and update tests
- **main**: setQuitOnLastWindowClosed(False) under qasync to ensure teardown cleanup finishes before Qt terminates loop
- **main**: trigger teardown cleanup loop on main window hide rather than waiting for aboutToQuit event loop stop
- **main**: raise SystemExit to terminate the Python process cleanly on event loop exit
- **main**: await shutdown of all pending asyncio tasks on application close to prevent event loop teardown warnings/crashes
- **system**: address Issue B by implementing robust process termination on CancelledError
- **backend**: address Issue A by migrating library sweep to run_in_executor and FileSystemExecutor
- **test**: detect mocked QApplication to prevent unit tests hanging
- **main**: avoid exec() under qasync and wait on asyncio.Event instead
- **main**: use typing.cast for QApplication instance check to resolve isinstance mock failure
- **main**: safely initialize QApplication instance and update tests

### Refactor

- **backend**: remove legacy ScanWorker and BaseScanWorker
- **backend**: consolidate QThread workers — remove sync run() duplicates, simplify WorkerSlot, clean up dead ScanWorker imports
- **backend**: remove legacy ScanWorker and BaseScanWorker
- **backend**: consolidate QThread workers — remove sync run() duplicates, simplify WorkerSlot, clean up dead ScanWorker imports

## v0.36.0 (2026-06-26)

### Feat

- **db**: adds encryption for secrets in database

## v0.35.1 (2026-06-26)

### Fix

- **dev-dependency**: bump commitizen from 4.16.3 to 4.16.4
- **threading**: resolve deadlock, memory leak, and cancellation data loss issues
- **ui**: isolate scan change flow to callbacks instead of shared controller state
- **backend**: add cooperative cancellation checks to long-running workers
- **system**: track stopping workers to prevent early gc and ensure clean deletion

### Refactor

- **backend**: introduce BaseScanWorker to consolidate duplicate progress and lock behaviors

## v0.35.0 (2026-06-25)

### Feat

- **system**: add WorkerManager for centralized worker lifecycle management
- **scanner**: update fast mtime skipping checks to query scanned_directories
- **db**: decouple last scanned mtime caching into scanned_directories table
- **scanner**: implement fast mtime skip checks and os.scandir optimizations
- **db**: add last scanned mtime caching and migration

### Fix

- **threading**: harden worker shutdown and scan handoff
- **system**: address threading review findings P0/P1
- **system**: prevent deadlock in WorkerSlot by using deferred cleanup
- **tests**: add processEvents to SeriesDetailsDialog tests for QTimer timing
- **lint**: remove duplicate error message from logger.exception calls
- **tests**: patch MetadataApplyWorker.start in controller and e2e tests for synchronous execution
- **backend**: add show_future_episodes and tmdb_client DI to MetadataApplyWorker
- **ui**: safely stop old worker threads before replacement in Controller
- **ui**: move TMDB searches off UI thread in SeriesDetailsDialog (C7)
- **backend**: document and audit thread-safe callback pattern (H8)
- **scanner**: remove redundant filesystem walk on first scan (C3)
- **ui**: MAL try/except, remove per-toggle config write, promote paintEvent colors to class constants
- **lint**: add noqa for backward-compat re-exports in library.py
- **worker**: add _skipped_series_ids guard, event.wait timeout, rename private function, remove Mock import
- **scanner**: add mtime>0 guards, narrow OSError catches, expose disregard_mtimes, convert iterdir to scandir
- **db**: log exception in has_tech_and_metadata instead of silent pass; move Mock import to module level
- **worker**: batch progress signals and fix shutdown in FilePropertyExtractionWorker
- **worker**: hold stat lock during self.stats merge in ScanAllLibrariesWorker
- **scanner**: handle None size_bytes in detect_tv_file_changes
- **db**: re-raise exceptions in save_library/save_movie_library, persist directory mtimes
- **ui**: disconnect controller signals on SettingsDialog close
- **worker**: replace non-functional QTimer with explicit flush calls in ScanWorker
- **db**: route series mtimes to queue, make DB write timeout configurable, and decouple locks
- **providers**: release rate-limit lock before sleeping in TMDBClient
- **db**: add missing session.commit() to save_directory_mtime
- address issues 5, 7, 9 from parallelization_2 code review
- bug fixes and optimizations
- **scan**: resolve 3 critical code review findings

### Refactor

- **ui**: integrate WorkerManager into Controller, fix disconnect() bug

### Perf

- **scanner**: add series-level directory mtime skip
- **scan**: resolve nested thread pool overhead, TMDB rate-limiting, and UI signal congestion
- **scanner**: parallelize folder scanning and pre-scan tree discovery

## v0.34.0 (2026-06-24)

### Feat

- **worker**: implement database write pooling with a single-threaded queue for parallel workers
- **worker**: emit fail_library signal on scan failure, add UI handlers, optimize queries
- **worker**: parallelize Pass 3 (FilePropertyExtraction) by library
- **worker**: parallelize ScanAllLibrariesWorker with ThreadPoolExecutor

### Fix

- **dev-dependency**: bump pytest from 9.1.0 to 9.1.1
- **worker**: mitigate thread-safety gaps in parallel scan and missing state resets
- **ui**: set progress bar to green (Pass 3 = 100%) before hiding on scan completion
- **worker**: initialize failed_libraries before pass1 block, remove double finish_library emit

### Refactor

- **worker**: remove redundant lock segments from sequential merging in ScanAllLibrariesWorker
- **worker**: replace inline stats dicts with create_empty_stats, extract log_db_write_error
- **worker**: consolidate shared scan logic into scan_worker_base
- **worker**: restructure scan report layout with accumulated per-library stats

## v0.33.2 (2026-06-23)

### Fix

- **dev-dependency**: bump pytest from 9.0.3 to 9.1.0
- **dev-dependency**: bump ruff from 0.15.17 to 0.15.18
- **dev-dependency**: bump pyinstaller from 6.20.0 to 6.21.0

## v0.33.1 (2026-06-23)

### Refactor

- Dead code cleanup and reorg

## v0.33.0 (2026-06-23)

### Feat

- **ui**: add trailers button to details views

### Fix

- **ui**: reposition trailers button
- **ui**: hide watched checkbox on combined view page
- **db**: create queries_ui module with eager loading optimizations

### Refactor

- Dead code cleanup and reorg

## v0.32.0 (2026-06-22)

### Feat

- **ui**: add multi-version movie support and rescue technical info for stub scans

### Fix

- **ui**: stop deduplicating SCAN_REPORT lines in scan report display
- **scan**: restore Movies to all three report sections and add section-order validation
- **scanner**: stop double-counting and empty-field false changes
- **db**: normalize movie date_added to int for comparison consistency
- **scanner**: propagate _changed flag from existing season data in metadata_only mode
- **db**: normalize date_added to int before comparison to prevent false updates on every scan
- prevent double-counting of scan stats and enrich scan report details
- **scanner**: update scan reports to track detailed metrics and add validation tests
- **metadata**: clear old placeholders and metadata on manual match

### Refactor

- **scan**: move movie stats from TOTAL to PASS 2 breakdown section
- **scanner**: extract scan_movie into focused sub-functions
- **scanner**: extract scan_series into focused sub-functions

## v0.31.1 (2026-06-22)

### Fix

- **scanner**: resolves issue where new episodes were showing up as unwatched

## v0.31.0 (2026-06-21)

### Feat

- remove auto return on playback finish and next episode popup countdown
- persist next episode popup visible on expiry, return to series/movie detail page on video completion
- implement counter-rotation, dynamic bar thickness, and layout direction adjustments for rotated fullscreen control bar

### Fix

- **dependency**: bump sqlalchemy from 2.0.50 to 2.0.51

## v0.30.5 (2026-06-21)

### Fix

- **scanner**: preserve versions of TV episodes across multi-root library directories

## v0.30.4 (2026-06-21)

### Fix

- **db**: handle counter-suffixed episode names in name-based fallback
- **scanner**: fix dedupe bug
- **scanner**: use TMDB metadata as episode name, not filenames
- **jellyfin**: only push watched episodes to jellyfin
- **logging**: improved Logging depth

### Refactor

- **services**: remove unused media_mapping and mapping_updates modules
- **services**: remove dead code and unused re-exports
- **services**: split metadata_tv.py into metadata_series and metadata_episode
- **services**: split metadata_resolution.py into domain-specific modules
- **wiring**: wire services into callers and remove proxies
- **services**: add file_discovery, metadata_resolution, media_mapping, mapping_updates, and metadata_updates services
- **services**: create services package
- **scanner**: extract versioning to break circular imports
- **db**: extract MAL push side-effect from queries_playback
- **db**: remove empty queries_metadata_matching placeholder
- **db**: rename queries_file_discovery to orm_serialization
- **db**: extract natural_sort_key to db/utils.py
- simplify client constructors and consolidate mock session fixture
- add Protocols, fix hasattr guards, achieve 100% controller coverage
- implement constructor-based dependency injection for providers and controller
- **providers**: apply setdefault to retain headers in injected sessions
- **providers**: implement constructor-based dependency injection for clients
- Add missing __init__.py files
- splits db, scanner, and dialog code into smaller easier to read files

## v0.30.3 (2026-06-16)

### Fix

- **db**: removes episode records without tmdb id or media file path

## v0.30.2 (2026-06-15)

### Fix

- **db**: resolve unique constraint and placeholder delete errors
- **db**: resolve manual metadata remapping issues and uniqueness violations

## v0.30.1 (2026-06-15)

### Fix

- **dev-dependency**: bump ruff from 0.15.16 to 0.15.17
- restore vlc mock in test_playback_init.py to prevent test hang
- **scanner**: fix poster download skip

### Perf

- optimize database queries and filesystem directory scanning

## v0.30.0 (2026-06-15)

### Feat

- **scanner**: Decouple scanning pipeline into Pass 1 (Offline) and Pass 2 (Online Metadata-Only)

### Fix

- **scan**: flush deletes immediatly to minimize unique constraint errors
- improve next up filtering
- **ui**: updaet UI to reflect multipass scan
- **db**: implement Plex/Jellyfin-style "Next Up" continuation and sorting rules
- **db**: cleanup deleted and renamed files

### Refactor

- **db**: couple playback and watch states to creative metadata records
- **db**: decouple physical media files and playback states from metadata

### Perf

- **db**: optimize join performance on large libraries

## v0.29.0 (2026-06-12)

### Feat

- **scan**: implement selective scan passes based on file changes
- implement multi-pass color-coded library scans and settings report UI
- **scanner**: implement progressive database writes, metadata protection, and scan issues reporting

### Refactor

- remove compatibility wrappers and __all__ re-exports, and fix episodes UNIQUE constraint
- split scan/metadata workers, modularize queries, and add detailed logging

## v0.28.0 (2026-06-11)

### Feat

- add runtime metadata support for media files and update related components
- **db**: support UUID primary/foreign keys as strings in application code
- **db**: add alembic migration and tests for multiple media files support
- Add multiple file support

### Fix

- add size_bytes parameter to runtime update functions and related tests
- fix creation or temp records
- enhance error handling and logging in get_detailed_file_info function

## v0.27.2 (2026-06-11)

### Fix

- **config**: Implement database backup before migrations and update backup frequency defaults
- **config**: Enhance configuration handling with new app config methods and default seeding

### Refactor

- **db**: replaces primary key for tables with UUID stored as BLOB

## v0.27.1 (2026-06-10)

### Fix

- Add remove episode and series functionality with confirmation dialogs
- Implement config loading on library actions and add tests for auto-scan functionality
- Add MyAnimeList status labels for seasons in SeriesDetailsDialog

### Refactor

- **config,db**: Refactor configuration handling and migrate settings to database
- Rename settings tab to Series Info and update tab structure in SeriesDetailsDialog

## v0.27.0 (2026-06-09)

### Feat

- Implement automatic updates feature
- add audio output device selection menu and persistent configuration with Linux PulseAudio support

### Fix

- **dev-dependency**: bump ruff from 0.15.15 to 0.15.16

## v0.26.0 (2026-06-08)

### Feat

- implement automatic selection logic for English audio tracks in playback widget
- implement automatic MyAnimeList episode mapping based on season metadata

### Refactor

- add comprehensive logging instrumentation across UI views and dialogs

## v0.25.0 (2026-06-06)

### Feat

- add MyAnimeList integration for metadata mapping and anime library support
- implement database deletion for series and episodes with UI controls and refined scanner cleanup logic

### Fix

- adds missing sync history on startup toggle to settings dialog

## v0.24.3 (2026-06-05)

### Fix

- add support for Default TV Order episode grouping in manual mapper and scanner
- sanitize dictionary data retrieval with fallback defaults and expand unit test coverage for dialog components.

## v0.24.2 (2026-06-05)

### Fix

- add support for Default TV Order episode grouping in manual mapper and scanner

## v0.24.1 (2026-06-05)

### Refactor

- replace rename preview table with a hierarchical tree view and add support for selective episode renaming

## v0.24.0 (2026-06-05)

### Feat

- add configurable VLC buffer size settings to optimize playback performance

## v0.23.1 (2026-06-04)

### Fix

- **dev-dependency**: bump commitizen from 4.16.2 to 4.16.3
- **dev-dependency**: bump ruff from 0.15.14 to 0.15.15

### Refactor

- rename Scan & Update action to Scan Library throughout the UI and documentation
- remove CleanupAllLibrariesWorker and associated UI functionality

## v0.23.0 (2026-06-03)

### Feat

- add TMDB episode group mapping support with UI dialog and metadata persistence
- adds support for alternate TMDB episode display groups in series detail view as well as handling for series that use absolute ordering

## v0.22.3 (2026-06-02)

### Fix

- fixes Next Up sort bug in combined view, exclude placeholder episodes from library queries, and improve logging

## v0.22.2 (2026-06-02)

### Fix

- add persistent per-series preference to toggle visibility of missing and future episodes

## v0.22.1 (2026-06-02)

### Fix

- update library cleanup to nullify missing episode paths instead of deleting records and implement forced TMDB metadata refresh

## v0.22.0 (2026-06-02)

### Feat

- make future episode placeholders configurable per library and update UI
- show missing/future episodes in season view with robust date validation and a highly-compatible lozenge icon

## v0.21.2 (2026-05-31)

### Fix

- **player**: replace player back button with stop button next to play & fix details cell background

## v0.21.1 (2026-05-31)

### Refactor

- **playback**: update player widget controls and layout

## v0.21.0 (2026-05-31)

### Feat

- **playback**: align controls, toggle next/prev on movies, restore playback speed, and update skip symbols

## v0.20.1 (2026-05-30)

### Fix

- **scanner**: auto-resolve ffprobe path with caching/logging and add tests

## v0.20.0 (2026-05-30)

### Feat

- **ui**: implement library scan order and fix progress bar segment ordering

### Refactor

- Restructure codebase to sub-packages and update absolute imports (Option B)

## v0.19.0 (2026-05-28)

### Feat

- extract and store technical video metadata (codec, audio tracks, subtitles) during video runtime extraction

### Fix

- **dependency**: bump sqlalchemy from 2.0.49 to 2.0.50
- **ui**: prevent view transitions/jumps during or after scans

## v0.18.2 (2026-05-27)

### Fix

- **dependency**: bump idna from 3.13 to 3.15
- **ui**: adds Scan New Files button to combined view
- **logging**: resolves bug where alembic overrode logging config

### Refactor

- **ui**: re-order settings tabs

## v0.18.1 (2026-05-26)

### Fix

- **executables**: fix missed alembic migrations in executables

## v0.18.0 (2026-05-26)

### Feat

- **ui,scanner**: display progress bar on libraray view when scanning library and refreshing metadata
- **ui**: hide sort and order dropdowns in Combined View
- **ui**: add bidirectional sort order with contextual labels
- **ui**: add next up sorting to library grid
- **ui**: add combined library view and settings
- **config**: add combined view and sort direction settings
- **db**: add combined view query functions
- **db**: add last_played_at column to episodes and movies

### Fix

- **dev-dependency**: bump ruff from 0.15.13 to 0.15.14
- **dev-dependency**: bump types-requests
- **player**: make next playing popup window configurable in settings
- **player**: moves next playing popup to bottom right corner and adds countdown/dismissal behavior

### Refactor

- improve efficiency in order selector and combined views

## v0.17.0 (2026-05-22)

### Feat

- implement real-time segmented progress bar and collapsible scan tree dashboard
- implement database metadata locking and manual refresh TMDB optimization
- **settings**: reorganize advanced settings, implement days-based retention, and add validation warning
- **logging**: add export logs to ZIP in home directory
- **entrypoint**: improve environment variable and startup logging
- **ui**: adds a play next video popup when a video being watched hits 95%
- **ui**: adds real time log viewing tab to settings

### Fix

- ignore folders in season folders and log warnings for them
- add debug logging for unindexed files and warnings for deeply nested season files
- log warning when video files are detected outside season or specials/extras folders
- **settings**: group advanced settings into database, log, and config sections
- **logging**: implement comprehensive diagnostic logging across services
- **scanner**: report unavailable root directories during scan

### Perf

- skip empty library folders and optimize TV season metadata TMDB query efficiency

## v0.16.5 (2026-05-20)

### Fix

- **macos**: adds common plugin paths for vlc on mac
- **ui**: displays watched status by text color instead of checkbox
- **dev-dependency**: bump commitizen from 4.16.0 to 4.16.2
- **dependency**: bump requests from 2.34.0 to 2.34.2

### Refactor

- **db**: updates queries to use sqlalchemy 2.0 syntax

## v0.16.4 (2026-05-19)

### Fix

- **build**: generates github release_notes with releases
- **build**: creates a dmg artifact for macos

## v0.16.3 (2026-05-19)

### Fix

- **build**: Fixes executable extension for mac app
- **ui**: handle ui issues found in wayland environments

## v0.16.2 (2026-05-19)

### Fix

- **vlc**: make plugin support for vlc more forgiving
- **linting**: fixes linting errors
- **build**: re-add missing mac app

## v0.16.1 (2026-05-19)

### Fix

- **dependency**: bump pyside6 from 6.11.0 to 6.11.1
- **dev-dependency**: bump ruff from 0.15.12 to 0.15.13
- **release**: updaets release to use v prefix

## v0.16.0 (2026-05-19)

### Fix

- **macos**: updates mac executable to run in windowed mode and have the correct extension

## v0.15.2 (2026-05-19)

### Feat

- **subtitles**: Adds search opensubtitles functionality
- **ui**: Adds season and episode detail view.
- **player**: automatically enables english subtitles
- **library**: adds movie Libraries
- **backup**: adds backup and restore for config and DB
- **ui**: changes UI back to pure PySide6
- **player**: resume video playback
- **ui**: updates UI to use QML
- **renamer**: Adds file renamer
- **player**: adds volume controls
- moved video playback into embedded player rather than launching VLC
- adds library cleanup task to remove references to missing files from DB
- **ui**: splits settings metadata and watch history into multiple dropdowns
- **db**: moves db to sqlalchemy for ORM and Alembic for migrations
- **jellyfin**: adds match to jellyfin optino to sync watch history auto match does not work
- **ui**: adds mark season as watched feature
- **ui**: adds lock metadata checkbox to series view to stop metadata overwrite
- **logging**: update logging to rotate logs daily
- **ui**: display tmdb names for episodes instead of file names
- **ui**: changes Series view from tree to column style
- **tmdb**: use TMDB directly to get metadata and posters instead of jellyfin
- **ui**: makes sort and filter persist across application restarts
- **scanner**: updates application to sync all libraries on startup
- **ui**: uses multithreading to stop application from freezing during library scan
- initial commit

### Fix

- **macos**: handle missing VLC env var
- **dev-dependency**: bump commitizen from 4.15.1 to 4.16.0
- **dev-dependency**: bump types-requests
- **dependency**: bump requests from 2.33.1 to 2.34.0
- **dependency**: bump urllib3 from 2.6.3 to 2.7.0
- **logs**: adds divided logs for opensubtiles,wakelock,ui, and renamer
- **player**: makes cache size configurable
- **player**: fixes bug where controls stayed on screen after pausing
- **scanner**: refresh series metadata after manual match
- **ui,metdata**: adds per episode metadata search
- **ui**: adds makr season/series as watched buttons to series view
- **scanner**: moves runtime calculator into separate process
- **scanner**: updates scanner to calculate runtime for videos
- **UI**: adds runtime and air date to episodes in series view
- **player**: fixes bug where marking a episode as watched would kick you out of the player
- **scanner,jellyfin,tmdb**: removes automaticscanning,syncing,and new file search
- **jellyfin**: splits jellyfin sync from tmdb sync and makes it more clear when a series is not matched on jellyfin
- **logging**: improves logging coverage and makes logging more configurable
- **tmdb**: when metadata for a series is set manually do not overwrite when refreshing library
- **scanner**: fixes bug where series with similar names would be combined
- **ui**: fixed metadata match window
- **player**: handle stuttering
- **player**: fixes embedded vs vlc playback
- **logs**: makes log retention configurable
- **player**: cleanup cached video files and set size limit to video cache
- **player**: handle release exception from wakelock
- **ui**: updates title bar
- **ui**: resize window and buttons to avoid cutoffs
- **ui**: adds missing settings for DB and log location
- **build**: run lint and tests before cutting release
- **ui**: updates UI to open to most recent unwatched season
- **scanner,ui**: adds check for new files button to ui
- **jellyfin**: improves logic around correlating episodes with jellyfin ID's for watch history sync
- **ui**: adds mark series as watched dropdown
- **scanner**: makes file sync non destructive to preserve watch history
- **player**: cleanup and organize fullscreen player controls
- **player**: improvements to quality and adds playback statistics
- **player**: adds on screen controls when in fullscreen
- **player**: adds additional commands to player to fast foward and skip forward and back
- **player**: stops screen from sleeping or dimming while a video is playing
- **player**: improves video quality and allows passing additional arguments via config
- **player**: adds fullscreen
- **player**: return to series page when playback is stopped
- **player**: make playing videos in VLC vs in application a setting
- **player**: handle VLC errors due to architecture mismatch gracefully
- makes db and log location configurable
- **db**: persist watch status when set on lan streamer
- **ui**: fix season sort to be numeric
- **ui**: uses TMDB Series name in the UI
- **scanner,jellyfin**: fixes jellyfin watched sync
- **ui**: cleans up settings drop down
- **db**: update db migration pattern to versioned steps
- **scanner**: fixes merging series sith multiple seasons spread across multiple directories
- **db**: sets DB_VERSION based on application version instead of hardcoding
- **db**: adds database versioning to simplify migration logic
- **db**: adds unique constraints to allow for upsert instead of delete + insert
- **scanner**: improves scan worker lifecycle handling
- **scanner**: ensures that manually matched series are not overwritten on subsequent scans
- **scan**: search improvements and manual series match

### Refactor

- splits larger functions into smaller help function to improve readbility and testability
- **ui,scanner**: improve ui updates during scan
- **jellyfin**: makes batch calls to jellyfin to get metadata instead of individual calls

### Perf

- **db**: db efficeincy updates
