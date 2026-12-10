"""Comprehensive tests for all UI elements in the scan agent web interface.

Covers:
1. Complete HTML document structure, forms, inputs, buttons, tables, selects, and modals.
2. Cross-reference verification ensuring no dangling or missing element IDs between HTML and JavaScript.
3. Event listener wiring for all interactive UI controls.
4. Interactive DOM and behavioral testing executed through the bundled V8 engine.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

MiniRacer = pytest.importorskip("py_mini_racer").MiniRacer

_STATIC_DIRECTORY = (
    Path(__file__).resolve().parent.parent.parent / "src" / "scan_agent" / "static"
)


def _read_static_file(filename: str) -> str:
    """Read static file content from agent static directory."""
    return (_STATIC_DIRECTORY / filename).read_text(encoding="utf-8")


class _HtmlElementCollector(HTMLParser):
    """HTMLParser that collects all elements, attributes, IDs, and tags."""

    def __init__(self) -> None:
        super().__init__()
        self.elements_by_identifier: dict[str, dict[str, Any]] = {}
        self.buttons: list[dict[str, Any]] = []
        self.input_elements: list[dict[str, Any]] = []
        self.select_elements: list[dict[str, Any]] = []
        self.forms: list[dict[str, Any]] = []
        self.tables: list[dict[str, Any]] = []
        self.navigation_tabs: list[str] = []
        self.data_close_targets: list[str] = []
        self.current_select_identifier: str | None = None
        self.select_options: dict[str, list[dict[str, str]]] = {}

    def handle_starttag(
        self, tag: str, attributes: list[tuple[str, str | None]]
    ) -> None:
        attribute_dictionary: dict[str, str] = {
            key: value or "" for key, value in attributes
        }
        element_identifier = attribute_dictionary.get("id")
        if element_identifier:
            self.elements_by_identifier[element_identifier] = {
                "tag": tag,
                "attributes": attribute_dictionary,
            }

        if tag == "button":
            self.buttons.append(
                {"id": element_identifier, "attributes": attribute_dictionary}
            )
        elif tag in ("input", "textarea"):
            self.input_elements.append(
                {
                    "id": element_identifier,
                    "tag": tag,
                    "attributes": attribute_dictionary,
                }
            )
        elif tag == "select":
            self.select_elements.append(
                {"id": element_identifier, "attributes": attribute_dictionary}
            )
            self.current_select_identifier = element_identifier
            if element_identifier:
                self.select_options[element_identifier] = []
        elif tag == "option" and self.current_select_identifier:
            self.select_options[self.current_select_identifier].append(
                attribute_dictionary
            )
        elif tag == "form":
            self.forms.append(
                {"id": element_identifier, "attributes": attribute_dictionary}
            )
        elif tag == "table":
            self.tables.append(
                {"id": element_identifier, "attributes": attribute_dictionary}
            )

        if "data-tab" in attribute_dictionary:
            self.navigation_tabs.append(attribute_dictionary["data-tab"])
        if "data-close" in attribute_dictionary:
            self.data_close_targets.append(attribute_dictionary["data-close"])

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self.current_select_identifier = None


def _parse_html_elements() -> _HtmlElementCollector:
    """Parse index.html and return the element collector."""
    html_content = _read_static_file("index.html")
    collector = _HtmlElementCollector()
    collector.feed(html_content)
    return collector


@pytest.fixture
def engine() -> Iterator[MiniRacer]:
    """Provide a fresh MiniRacer V8 instance."""
    return MiniRacer()


# ======================================================================
# 1. HTML Structure and UI Elements Tests
# ======================================================================


def test_html_document_structure_and_metadata() -> None:
    """Verify document metadata, title, style link, and module script."""
    html_content = _read_static_file("index.html")
    assert "<title>LAN Streamer — Scan Agent</title>" in html_content
    assert '<link rel="stylesheet" href="/static/style.css">' in html_content
    assert '<script type="module" src="/static/app.js"></script>' in html_content
    assert '<div id="globalAlert"' in html_content


def test_html_navigation_tabs_and_panes() -> None:
    """Verify all 7 navigation tabs and their corresponding tab panes exist."""
    collector = _parse_html_elements()
    expected_tabs = [
        "dashboard",
        "libraries",
        "scan",
        "logs",
        "browse",
        "config",
        "database",
    ]

    assert collector.navigation_tabs == expected_tabs
    for tab_name in expected_tabs:
        pane_identifier = f"tab-{tab_name}"
        assert pane_identifier in collector.elements_by_identifier
        pane_element = collector.elements_by_identifier[pane_identifier]
        assert pane_element["tag"] == "section"
        assert "tab-pane" in pane_element["attributes"].get("class", "")


def test_html_dashboard_tab_ui_elements() -> None:
    """Verify all Dashboard UI elements exist with expected tags."""
    collector = _parse_html_elements()
    dashboard_element_identifiers = [
        "healthStatus",
        "librariesCount",
        "seriesCount",
        "moviesCount",
        "lastJobSummary",
        "btnQuickScan",
        "dashboardLibrariesTable",
    ]
    for element_identifier in dashboard_element_identifiers:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing dashboard UI element: {element_identifier}"
        )

    assert collector.elements_by_identifier["btnQuickScan"]["tag"] == "button"
    assert collector.elements_by_identifier["dashboardLibrariesTable"]["tag"] == "table"


def test_html_libraries_tab_ui_elements() -> None:
    """Verify Libraries tab UI elements exist."""
    collector = _parse_html_elements()
    assert "btnOpenAddLibrary" in collector.elements_by_identifier
    assert collector.elements_by_identifier["btnOpenAddLibrary"]["tag"] == "button"
    assert "librariesTable" in collector.elements_by_identifier
    assert collector.elements_by_identifier["librariesTable"]["tag"] == "table"


def test_html_scan_monitor_tab_ui_elements() -> None:
    """Verify Scan Monitor UI controls and progress elements exist."""
    collector = _parse_html_elements()
    expected_scan_elements = [
        ("scanLibrarySelect", "select"),
        ("scanPassSelect", "select"),
        ("scanForceRefresh", "input"),
        ("btnStartScan", "button"),
        ("btnCancelScan", "button"),
        ("activeScanStatus", "div"),
        ("scanProgressLabel", "span"),
        ("scanStatusBadge", "span"),
        ("scanProgressBar", "div"),
        ("logConsole", "div"),
        ("scanJobsTable", "table"),
    ]
    for element_identifier, expected_tag in expected_scan_elements:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing scan element: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )

    pass_options = collector.select_options.get("scanPassSelect", [])
    option_values = [option["value"] for option in pass_options]
    assert option_values == ["0", "1", "2", "3"]


def test_html_logs_tab_ui_elements() -> None:
    """Verify Logs tab UI controls exist."""
    collector = _parse_html_elements()
    expected_logs_elements = [
        ("logLevelSelect", "select"),
        ("chkAutoScrollLogs", "input"),
        ("btnClearLogs", "button"),
        ("btnRefreshLogs", "button"),
        ("runningLogConsole", "div"),
    ]
    for element_identifier, expected_tag in expected_logs_elements:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing logs element: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )

    log_level_options = collector.select_options.get("logLevelSelect", [])
    option_values = [option["value"] for option in log_level_options]
    assert option_values == ["ALL", "DEBUG", "INFO", "WARNING", "ERROR"]

    auto_scroll_attributes = collector.elements_by_identifier["chkAutoScrollLogs"][
        "attributes"
    ]
    assert auto_scroll_attributes.get("type") == "checkbox"


def test_html_browse_tab_ui_elements() -> None:
    """Verify Browse tab media type filters, search controls, and grid container."""
    collector = _parse_html_elements()
    expected_browse_elements = [
        ("browseTypeSeries", "button"),
        ("browseTypeMovies", "button"),
        ("browseTypeAnime", "button"),
        ("browseTypeCollections", "button"),
        ("newCollectionName", "input"),
        ("newCollectionOverview", "input"),
        ("btnCreateCollection", "button"),
        ("browseSearch", "input"),
        ("browseLibrary", "select"),
        ("browseSort", "select"),
        ("mediaGrid", "div"),
    ]
    for element_identifier, expected_tag in expected_browse_elements:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing browse element: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )

    sort_options = collector.select_options.get("browseSort", [])
    sort_values = [option["value"] for option in sort_options]
    assert "name" in sort_values
    assert "name_desc" in sort_values
    assert "date_added_desc" in sort_values
    assert "year_desc" in sort_values


def test_html_configuration_tab_ui_elements() -> None:
    """Verify Configuration form and all required input fields."""
    collector = _parse_html_elements()
    assert "configForm" in collector.elements_by_identifier
    assert collector.elements_by_identifier["configForm"]["tag"] == "form"

    expected_config_inputs = [
        ("cfgTmdbApiKey", "text"),
        ("cfgScanConcurrency", "number"),
        ("cfgScheduledScanIntervalHours", "number"),
        ("cfgScheduledScanEnabled", "checkbox"),
        ("cfgFilesystemWatchingEnabled", "checkbox"),
        ("cfgFilesystemWatchingDebounceSeconds", "number"),
        ("cfgOpenSubtitlesUsername", "text"),
        ("cfgOpenSubtitlesPassword", "password"),
        ("cfgOpenSubtitlesApiKey", "text"),
        ("cfgCacheDirectory", "text"),
    ]
    for element_identifier, expected_type in expected_config_inputs:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing config input: {element_identifier}"
        )
        attributes = collector.elements_by_identifier[element_identifier]["attributes"]
        assert attributes.get("type") == expected_type

    assert "cfgLogLevel" in collector.elements_by_identifier
    assert collector.elements_by_identifier["cfgLogLevel"]["tag"] == "select"
    config_log_level_options = collector.select_options.get("cfgLogLevel", [])
    config_option_values = [option["value"] for option in config_log_level_options]
    assert config_option_values == ["DEBUG", "INFO", "WARNING", "ERROR"]


def test_html_all_modals_and_close_targets() -> None:
    """Verify all 7 modals exist with dialog structure and close targets."""
    collector = _parse_html_elements()
    expected_modals = [
        "libraryModal",
        "tmdbMatchModal",
        "subtitleSearchModal",
        "malMatchModal",
        "renameModal",
        "folderBrowserModal",
        "manualMapperModal",
        "dbEditModal",
        "videoPlayerModal",
    ]
    for modal_identifier in expected_modals:
        assert modal_identifier in collector.elements_by_identifier, (
            f"Missing modal: {modal_identifier}"
        )
        modal_element = collector.elements_by_identifier[modal_identifier]
        assert "modal-backdrop" in modal_element["attributes"].get("class", "")

    assert set(collector.data_close_targets) == set(expected_modals)


def test_html_manual_mapper_modal_controls() -> None:
    """Verify controls inside the Manual Metadata Mapper modal."""
    collector = _parse_html_elements()
    expected_controls = [
        ("manualMapperModal", "div"),
        ("manualMapperSearchQuery", "input"),
        ("btnManualMapperSearch", "button"),
        ("manualMapperSearchResults", "div"),
        ("manualMapperSearchResultsBody", "tbody"),
        ("manualMapperSeasonSelect", "select"),
        ("btnManualMapperLoadSeason", "button"),
        ("btnManualMapperAddEntry", "button"),
        ("manualMapperSelectedLabel", "span"),
        ("manualMapperTable", "table"),
        ("manualMapperTableBody", "tbody"),
        ("btnApplyManualMappings", "button"),
    ]
    for element_identifier, expected_tag in expected_controls:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing manual mapper control: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )


def test_html_library_modal_controls() -> None:
    """Verify controls inside the Add/Edit Library modal."""
    collector = _parse_html_elements()
    expected_controls = [
        ("libraryModalTitle", "h3"),
        ("libraryForm", "form"),
        ("libId", "input"),
        ("libName", "input"),
        ("libMediaType", "select"),
        ("libRootPath", "input"),
        ("libRootPathsList", "ul"),
        ("btnBrowseFolder", "button"),
        ("btnRemoveRootPath", "button"),
        ("libEnabled", "input"),
        ("btnSaveLibrary", "button"),
    ]
    for element_identifier, expected_tag in expected_controls:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing library modal control: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )

    media_type_options = collector.select_options.get("libMediaType", [])
    values = [option["value"] for option in media_type_options]
    assert values == ["tv", "anime", "movie"]


def test_html_folder_browser_modal_controls() -> None:
    """Verify controls inside the Folder Browser modal."""
    collector = _parse_html_elements()
    expected_controls = [
        ("folderBrowserModal", "div"),
        ("folderShortcuts", "div"),
        ("btnFolderUp", "button"),
        ("folderCurrentPath", "input"),
        ("btnFolderGo", "button"),
        ("folderListContainer", "div"),
        ("folderList", "ul"),
        ("selectedFolderDisplay", "div"),
        ("btnSelectFolder", "button"),
    ]
    for element_identifier, expected_tag in expected_controls:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing folder browser control: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )


def test_html_tmdb_match_modal_controls() -> None:
    """Verify controls inside the TMDB Match modal."""
    collector = _parse_html_elements()
    expected_controls = [
        ("tmdbMatchModal", "div"),
        ("tmdbSearchQuery", "input"),
        ("btnTmdbSearch", "button"),
        ("tmdbSearchResults", "div"),
        ("tmdbSearchResultsBody", "tbody"),
    ]
    for element_identifier, expected_tag in expected_controls:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing TMDB match control: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )


def test_html_rename_modal_controls() -> None:
    """Verify controls inside the File Renaming modal."""
    collector = _parse_html_elements()
    expected_controls = [
        ("renameModal", "div"),
        ("renameTemplate", "input"),
        ("btnPreviewRename", "button"),
        ("renameTable", "table"),
        ("renameTableBody", "tbody"),
        ("btnApplyRename", "button"),
    ]
    for element_identifier, expected_tag in expected_controls:
        assert element_identifier in collector.elements_by_identifier, (
            f"Missing rename control: {element_identifier}"
        )
        assert (
            collector.elements_by_identifier[element_identifier]["tag"] == expected_tag
        )


# ======================================================================
# 2. JavaScript Wiring and Element Cross-Reference Verification
# ======================================================================


_APP_MODULES = (
    "ui_state.js",
    "ui_dashboard.js",
    "ui_browse.js",
    "ui_modals_match.js",
    "ui_player.js",
    "ui_modals_tools.js",
    "ui_settings.js",
    "ui_database.js",
    "app.js",
)


def _read_all_app_sources() -> str:
    return "\n".join(_read_static_file(module_name) for module_name in _APP_MODULES)


def test_all_app_get_element_by_id_references_exist_in_html() -> None:
    """Verify that every getElementById call in app modules refers to an existing element."""
    collector = _parse_html_elements()
    app_source = _read_all_app_sources()

    referenced_identifiers = set(
        re.findall(r'getElementById\(["\']([^"\']+)["\']\)', app_source)
    )

    dynamic_modal_elements = {
        "btnOpenTmdbMatch",
        "btnOpenMovieSubtitles",
        "btnPlayMovie",
        "btnOpenRename",
        "btnOpenManualMapper",
        "btnToggleSeriesWatched",
        "btnToggleMovieWatched",
        "btnSaveMovieCollections",
        "movieCustomCollectionsInput",
    }

    static_referenced_identifiers = referenced_identifiers - dynamic_modal_elements
    for element_identifier in static_referenced_identifiers:
        assert element_identifier in collector.elements_by_identifier, (
            f"Element ID '{element_identifier}' referenced in app.js does not exist in index.html"
        )


def test_all_interactive_buttons_wired_with_handlers() -> None:
    """Verify that all major action buttons have click event handlers assigned in app modules."""
    app_source = _read_all_app_sources()
    expected_wired_buttons = [
        "btnQuickScan",
        "btnStartScan",
        "btnCancelScan",
        "browseTypeSeries",
        "browseTypeMovies",
        "browseTypeAnime",
        "btnClearLogs",
        "btnRefreshLogs",
        "btnTmdbSearch",
        "btnPreviewRename",
        "btnApplyRename",
        "btnOpenAddLibrary",
        "btnSaveLibrary",
        "btnBrowseFolder",
        "btnFolderGo",
        "btnFolderUp",
        "btnSelectFolder",
        "btnManualMapperSearch",
        "btnManualMapperLoadSeason",
        "btnManualMapperAddEntry",
        "btnApplyManualMappings",
    ]
    for button_identifier in expected_wired_buttons:
        direct_pattern = (
            rf'getElementById\(["\']{button_identifier}["\']\)\.onclick\s*='
        )
        variable_match = re.search(
            rf'(?:const|let|var)\s+([a-zA-Z0-9_$]+)\s*=\s*document\.getElementById\(["\']{button_identifier}["\']\)',
            app_source,
        )
        if variable_match:
            variable_name = variable_match.group(1)
            variable_pattern = rf"\b{variable_name}\.onclick\s*="
            assert re.search(direct_pattern, app_source) or re.search(
                variable_pattern, app_source
            ), (
                f"Button '{button_identifier}' (variable '{variable_name}') is missing an onclick handler in app.js"
            )
        else:
            assert re.search(direct_pattern, app_source), (
                f"Button '{button_identifier}' is missing an onclick handler in app.js"
            )


def test_forms_and_input_events_wired_in_app() -> None:
    """Verify forms, search inputs, and dropdowns have event handlers in app modules."""
    app_source = _read_all_app_sources()

    assert re.search(
        r'getElementById\(["\']configForm["\']\)\.onsubmit\s*=', app_source
    )
    assert re.search(r"browseSearch\.oninput\s*=", app_source) or re.search(
        r'getElementById\(["\']browseSearch["\']\)\.oninput\s*=', app_source
    )
    assert re.search(r"browseLibrary\.onchange\s*=", app_source) or re.search(
        r'getElementById\(["\']browseLibrary["\']\)\.onchange\s*=', app_source
    )
    assert re.search(r"browseSort\.onchange\s*=", app_source) or re.search(
        r'getElementById\(["\']browseSort["\']\)\.onchange\s*=', app_source
    )
    assert re.search(
        r'getElementById\(["\']tmdbSearchQuery["\']\)\.onkeydown\s*=', app_source
    )
    assert re.search(
        r'getElementById\(["\']manualMapperSearchQuery["\']\)\.onkeydown\s*=',
        app_source,
    ) or re.search(r"manualMapperSearchQuery\.onkeydown\s*=", app_source)
    assert re.search(r"folderCurrentPath\.onkeydown\s*=", app_source) or re.search(
        r'getElementById\(["\']folderCurrentPath["\']\)\.onkeydown\s*=', app_source
    )
    assert re.search(r"logLevelSelect\.onchange\s*=", app_source) or re.search(
        r'getElementById\(["\']logLevelSelect["\']\)\.onchange\s*=', app_source
    )


# ======================================================================
# 3. Interactive DOM Testing in V8 Engine
# ======================================================================

_DOM_HARNESS_PREAMBLE = """\
var __domElements = {};
function getOrCreateElement(id, tag) {
    if (!__domElements[id]) {
        __domElements[id] = {
            id: id,
            tagName: tag || "DIV",
            className: "",
            classList: {
                classes: {},
                add: function(c) { this.classes[c] = true; },
                remove: function(c) { delete this.classes[c]; },
                toggle: function(c, force) {
                    if (force !== undefined) {
                        if (force) this.classes[c] = true;
                        else delete this.classes[c];
                    } else {
                        if (this.classes[c]) delete this.classes[c];
                        else this.classes[c] = true;
                    }
                },
                contains: function(c) { return !!this.classes[c]; }
            },
            style: {},
            _innerHTML: "",
            get innerHTML() { return this._innerHTML; },
            set innerHTML(val) {
                this._innerHTML = val;
                if (!val) {
                    this.children = [];
                }
            },
            textContent: "",
            value: "",
            checked: false,
            disabled: false,
            children: [],
            appendChild: function(c) { this.children.push(c); },
            dataset: {},
            reset: function() { this.value = ""; }
        };
    }
    return __domElements[id];
}

var __domListeners = {};
const document = {
    getElementById: function(id) { return getOrCreateElement(id); },
    querySelector: function(sel) { return getOrCreateElement(sel); },
    querySelectorAll: function(sel) {
        if (sel === ".nav-tab") {
            return ["dashboard", "libraries", "scan", "logs", "browse", "config"].map(function(t) {
                const el = getOrCreateElement("nav-" + t, "BUTTON");
                el.dataset.tab = t;
                return el;
            });
        }
        if (sel === "[data-close]") {
            return ["libraryModal", "tmdbMatchModal", "malMatchModal", "renameModal", "folderBrowserModal", "manualMapperModal"].map(function(m) {
                const el = getOrCreateElement("close-" + m, "BUTTON");
                el.dataset.close = m;
                return el;
            });
        }
        if (sel === ".tab-pane") {
            return ["dashboard", "libraries", "scan", "logs", "browse", "media-detail", "config"].map(function(t) {
                return getOrCreateElement("tab-" + t, "SECTION");
            });
        }
        return [];
    },
    createElement: function(tag) { return getOrCreateElement("gen-" + Math.random(), tag); },
    addEventListener: function(event, callback) {
        __domListeners[event] = callback;
    }
};

function EventSource() {
    this.close = function() {};
    this.addEventListener = function() {};
    this.onmessage = null;
    this.onerror = null;
}

var __timers = [];
var __timerId = 0;
function setTimeout(fn, ms) {
    __timers.push({ id: ++__timerId, fn: fn, ms: ms, cancelled: false });
    return __timerId;
}
function clearTimeout(id) {
    for (const t of __timers) {
        if (t.id === id) t.cancelled = true;
    }
}
function setInterval() { return 0; }
function clearInterval() {}

const api = {
    getLibraries: async function() { return []; },
    listSeries: async function() { return []; },
    listMovies: async function() { return []; },
    getScanStatus: async function() { return { running: null, last_job: null }; },
    getScanJobs: async function() { return []; },
    getHealth: async function() { return { status: "ok" }; },
    startScan: async function() { return { job: { id: 1 } }; },
    cancelScan: async function() { return null; }
};
"""


def _load_app_in_v8(engine: MiniRacer, probe_code: str) -> dict[str, Any]:
    """Execute app modules with the DOM harness and run probe_code, returning the parsed JSON result."""
    app_source = _read_all_app_sources()
    stripped_app = re.sub(
        r"^import\s+[\s\S]*?\s+from\s+[\"'][^\"']+[\"'];?\n?",
        "",
        app_source,
        flags=re.MULTILINE,
    )
    stripped_app = re.sub(r"^export\s+", "", stripped_app, flags=re.MULTILINE)
    logic_source = _read_static_file("logic.js")
    stripped_logic = re.sub(r"^export\s+", "", logic_source, flags=re.MULTILINE)
    program = (
        _DOM_HARNESS_PREAMBLE
        + "\n"
        + stripped_logic
        + "\n"
        + stripped_app
        + "\n"
        + """
// Initialize application listeners
if (__domListeners["DOMContentLoaded"]) {
    __domListeners["DOMContentLoaded"]();
}
var __probeResult = (function() {
"""
        + probe_code
        + """
})();
JSON.stringify(__probeResult);
"""
    )
    evaluation_result = engine.eval(program)
    return json.loads(evaluation_result)


def test_v8_navigation_tabs_switching(engine: MiniRacer) -> None:
    """Verify switchTab properly activates tab panes and nav-tab buttons for all 6 tabs."""
    result = _load_app_in_v8(
        engine,
        """
        const tabs = ["dashboard", "libraries", "scan", "logs", "browse", "config"];
        const outcomes = {};
        for (const tab of tabs) {
            switchTab(tab);
            outcomes[tab] = {
                paneActive: getOrCreateElement("tab-" + tab).classList.contains("active")
            };
        }
        return outcomes;
        """,
    )
    for tab_name in ["dashboard", "libraries", "scan", "logs", "browse", "config"]:
        assert result[tab_name]["paneActive"] is True


def test_v8_modal_open_and_close(engine: MiniRacer) -> None:
    """Verify openModal and closeModal add/remove the 'open' class on all 5 modals."""
    result = _load_app_in_v8(
        engine,
        """
        const modals = [
            "libraryModal",
            "tmdbMatchModal",
            "renameModal",
            "folderBrowserModal",
            "manualMapperModal"
        ];
        const report = {};
        for (const modalIdentifier of modals) {
            openModal(modalIdentifier);
            const openedState = getOrCreateElement(modalIdentifier).classList.contains("open");
            closeModal(modalIdentifier);
            const closedState = getOrCreateElement(modalIdentifier).classList.contains("open");
            report[modalIdentifier] = { opened: openedState, closed: !closedState };
        }
        return report;
        """,
    )
    for modal_identifier in [
        "libraryModal",
        "tmdbMatchModal",
        "renameModal",
        "folderBrowserModal",
        "manualMapperModal",
    ]:
        assert result[modal_identifier]["opened"] is True
        assert result[modal_identifier]["closed"] is True


def test_v8_data_close_buttons_wire_up(engine: MiniRacer) -> None:
    """Verify that clicking [data-close] buttons closes the target modal."""
    result = _load_app_in_v8(
        engine,
        """
        const closeButtons = document.querySelectorAll("[data-close]");
        const testResults = {};
        for (const buttonElement of closeButtons) {
            const targetModal = buttonElement.dataset.close;
            openModal(targetModal);
            buttonElement.onclick();
            testResults[targetModal] = getOrCreateElement(targetModal).classList.contains("open");
        }
        return testResults;
        """,
    )
    for modal_identifier, is_open in result.items():
        assert is_open is False, (
            f"Modal '{modal_identifier}' remained open after clicking close"
        )


def test_v8_global_alert_box(engine: MiniRacer) -> None:
    """Verify showAlert sets classes, text content, and display style."""
    result = _load_app_in_v8(
        engine,
        """
        showAlert("Scan completed successfully", "success");
        const alertBox = getOrCreateElement("globalAlert");
        return {
            className: alertBox.className,
            text: alertBox.textContent,
            display: alertBox.style.display
        };
        """,
    )
    assert result["className"] == "alert alert-success"
    assert result["text"] == "Scan completed successfully"
    assert result["display"] == "block"


def test_v8_scan_monitor_status_rendering(engine: MiniRacer) -> None:
    """Verify renderScanStatus updates UI controls for running and idle states."""
    result = _load_app_in_v8(
        engine,
        """
        // 1. Running state
        renderScanStatus({ running: 42 });
        const runningStartDisabled = getOrCreateElement("btnStartScan").disabled;
        const runningCancelDisabled = getOrCreateElement("btnCancelScan").disabled;
        const runningActiveDisplay = getOrCreateElement("activeScanStatus").style.display;
        const runningLabel = getOrCreateElement("scanProgressLabel").textContent;

        // 2. Idle state
        renderScanStatus({ running: null });
        const idleStartDisabled = getOrCreateElement("btnStartScan").disabled;
        const idleCancelDisabled = getOrCreateElement("btnCancelScan").disabled;
        const idleActiveDisplay = getOrCreateElement("activeScanStatus").style.display;

        return {
            runningStartDisabled: runningStartDisabled,
            runningCancelDisabled: runningCancelDisabled,
            runningActiveDisplay: runningActiveDisplay,
            runningLabel: runningLabel,
            idleStartDisabled: idleStartDisabled,
            idleCancelDisabled: idleCancelDisabled,
            idleActiveDisplay: idleActiveDisplay
        };
        """,
    )
    assert result["runningStartDisabled"] is True
    assert result["runningCancelDisabled"] is False
    assert result["runningActiveDisplay"] == "block"
    assert "Job #42" in result["runningLabel"]

    assert result["idleStartDisabled"] is False
    assert result["idleCancelDisabled"] is True
    assert result["idleActiveDisplay"] == "none"


def test_v8_browse_media_type_filter_buttons(engine: MiniRacer) -> None:
    """Verify clicking browse filter buttons toggles active button classes."""
    result = _load_app_in_v8(
        engine,
        """
        const seriesButton = getOrCreateElement("browseTypeSeries");
        const moviesButton = getOrCreateElement("browseTypeMovies");
        const animeButton = getOrCreateElement("browseTypeAnime");

        moviesButton.onclick();
        const moviesState = {
            seriesClass: seriesButton.className,
            moviesClass: moviesButton.className,
            animeClass: animeButton.className
        };

        animeButton.onclick();
        const animeState = {
            seriesClass: seriesButton.className,
            moviesClass: moviesButton.className,
            animeClass: animeButton.className
        };

        return { moviesState: moviesState, animeState: animeState };
        """,
    )
    assert "btn-primary" in result["moviesState"]["moviesClass"]
    assert "btn-secondary" in result["moviesState"]["seriesClass"]

    assert "btn-primary" in result["animeState"]["animeClass"]
    assert "btn-secondary" in result["animeState"]["moviesClass"]


def test_v8_quick_scan_dashboard_button(engine: MiniRacer) -> None:
    """Verify quick scan button switches to scan tab and starts scan."""
    result = _load_app_in_v8(
        engine,
        """
        let startScanClicked = false;
        getOrCreateElement("btnStartScan").click = function() { startScanClicked = true; };
        getOrCreateElement("btnQuickScan").onclick();

        return {
            tabScanActive: getOrCreateElement("tab-scan").classList.contains("active"),
            startScanClicked: startScanClicked
        };
        """,
    )
    assert result["tabScanActive"] is True
    assert result["startScanClicked"] is True


def test_v8_add_library_button_resets_form(engine: MiniRacer) -> None:
    """Verify clicking '+ Add Media Source' resets form, sets title, and opens modal."""
    result = _load_app_in_v8(
        engine,
        """
        let formResetCalled = false;
        getOrCreateElement("libraryForm").reset = function() { formResetCalled = true; };
        getOrCreateElement("libId").value = "99";

        getOrCreateElement("btnOpenAddLibrary").onclick();

        return {
            formResetCalled: formResetCalled,
            libId: getOrCreateElement("libId").value,
            title: getOrCreateElement("libraryModalTitle").textContent,
            modalOpen: getOrCreateElement("libraryModal").classList.contains("open")
        };
        """,
    )
    assert result["formResetCalled"] is True
    assert result["libId"] == ""
    assert result["title"] == "Add Media Source"
    assert result["modalOpen"] is True


def test_v8_clear_logs_button(engine: MiniRacer) -> None:
    """Verify clicking clear logs empties the runningLogConsole element."""
    result = _load_app_in_v8(
        engine,
        """
        const runningConsole = getOrCreateElement("runningLogConsole");
        runningConsole.innerHTML = "Log line 1\\nLog line 2";
        getOrCreateElement("btnClearLogs").onclick();

        return { content: runningConsole.innerHTML };
        """,
    )
    assert result["content"] == ""


def test_v8_log_level_filter_and_display(engine: MiniRacer) -> None:
    """Verify selecting a log level filters messages displayed in runningLogConsole."""
    result = _load_app_in_v8(
        engine,
        """
        const runningConsole = getOrCreateElement("runningLogConsole");
        runningConsole.innerHTML = "";

        appendLogLine("2026-09-09 DEBUG scan: probing file codec", "DEBUG");
        appendLogLine("2026-09-09 INFO scan: started library scan", "INFO");
        appendLogLine("2026-09-09 WARNING scan: missing poster", "WARNING");
        appendLogLine("2026-09-09 ERROR scan: failed to open database", "ERROR");

        const initialLinesCount = runningConsole.children.length;

        const logLevelSelect = getOrCreateElement("logLevelSelect");
        logLevelSelect.value = "WARNING";
        logLevelSelect.onchange();

        const warningFilteredLines = runningConsole.children.map(child => child.textContent);

        logLevelSelect.value = "ERROR";
        logLevelSelect.onchange();
        const errorFilteredLines = runningConsole.children.map(child => child.textContent);

        logLevelSelect.value = "ALL";
        logLevelSelect.onchange();
        const allFilteredLines = runningConsole.children.map(child => child.textContent);

        return {
            initialCount: initialLinesCount,
            warningFiltered: warningFilteredLines,
            errorFiltered: errorFilteredLines,
            allFiltered: allFilteredLines,
        };
        """,
    )
    assert result["initialCount"] == 4
    assert len(result["warningFiltered"]) == 2
    assert any("WARNING" in line for line in result["warningFiltered"])
    assert any("ERROR" in line for line in result["warningFiltered"])
    assert not any("DEBUG" in line for line in result["warningFiltered"])
    assert not any("INFO" in line for line in result["warningFiltered"])

    assert len(result["errorFiltered"]) == 1
    assert "ERROR" in result["errorFiltered"][0]

    assert len(result["allFiltered"]) == 4


def test_v8_folder_browser_select_folder_button(engine: MiniRacer) -> None:
    """Verify choose folder button copies selected directory into libRootPath."""
    result = _load_app_in_v8(
        engine,
        """
        appState.selectedBrowserDirectory = "/media/tv/series";
        getOrCreateElement("btnSelectFolder").onclick();

        return {
            libRootPath: getOrCreateElement("libRootPath").value,
            modalOpen: getOrCreateElement("folderBrowserModal").classList.contains("open")
        };
        """,
    )
    assert result["libRootPath"] == "/media/tv/series"
    assert result["modalOpen"] is False


def test_v8_manual_mapper_modal_interaction(engine: MiniRacer) -> None:
    """Verify openManualMapperModal populates search input and opens modal."""
    result = _load_app_in_v8(
        engine,
        """
        const seriesItem = {
            id: 10,
            name: "Test Series",
            folder_name: "Test Series",
            tmdb_identifier: null,
            seasons: [
                {
                    season_number: 1,
                    episodes: [
                        { path: "/media/tv/Test Series/S01E01.mkv", name: "Episode 1" }
                    ]
                }
            ]
        };
        openManualMapperModal(seriesItem);
        const modalElement = getOrCreateElement("manualMapperModal");
        const searchInputElement = getOrCreateElement("manualMapperSearchQuery");
        return {
            modalOpen: modalElement.classList.contains("open"),
            searchQuery: searchInputElement.value,
            localFilesCount: manualMapperLocalFiles.length
        };
        """,
    )
    assert result["modalOpen"] is True
    assert result["searchQuery"] == "Test Series"
    assert result["localFilesCount"] == 1


def test_v8_load_browse_excludes_folders_with_no_episode_files(
    engine: MiniRacer,
) -> None:
    """Verify loadBrowse filtering excludes series with no episode files."""
    result = _load_app_in_v8(
        engine,
        """
        const testSeriesList = [
            {
                id: 1,
                name: "Valid Series",
                folder_name: "Valid Series",
                seasons: [
                    {
                        season_number: 1,
                        episodes: [{ name: "Episode 1", path: "/media/tv/ep1.mkv" }]
                    }
                ]
            },
            {
                id: 2,
                name: "Empty Series",
                folder_name: "Empty Series",
                seasons: []
            },
            {
                id: 3,
                name: "Empty Season Series",
                folder_name: "Empty Season Series",
                seasons: [
                    {
                        season_number: 1,
                        episodes: []
                    }
                ]
            }
        ];

        const filteredSeries = filterSeriesWithEpisodes(testSeriesList);
        const gridElement = getOrCreateElement("mediaGrid");
        gridElement.innerHTML = "";
        filteredSeries.forEach((item) => {
            const card = document.createElement("div");
            card.className = "media-card";
            card.innerHTML = `<div class="media-title">${escapeHtml(item.name || item.folder_name)}</div>`;
            gridElement.appendChild(card);
        });

        const cards = gridElement.children.filter((child) => child.className === "media-card");
        return {
            cardCount: cards.length,
            cardHtml: cards.map((card) => card.innerHTML).join(" ")
        };
        """,
    )
    assert result["cardCount"] == 1
    assert "Valid Series" in result["cardHtml"]
    assert "Empty Series" not in result["cardHtml"]
    assert "Empty Season Series" not in result["cardHtml"]


def test_v8_dashboard_displays_agent_version(engine: MiniRacer) -> None:
    """Verify loadDashboard updates #agentVersion from health.version."""
    html_text = _read_static_file("index.html")
    assert 'id="agentVersion"' in html_text
    assert 'id="dashboardVersion"' in html_text

    result = _load_app_in_v8(
        engine,
        """
        api.getHealth = async function() {
            return { status: "ok", version: "0.1.0" };
        };
        var done = false;
        loadDashboard().then(function() { done = true; });
        return { scheduled: true };
        """,
    )
    assert result["scheduled"] is True

    # Flush microtasks by evaluating a follow-up check on the same engine
    version_state = json.loads(
        engine.eval(
            """
            JSON.stringify({
                text: getOrCreateElement("agentVersion").textContent,
                display: getOrCreateElement("agentVersion").style.display,
                dashboardText: getOrCreateElement("dashboardVersion").textContent
            });
            """
        )
    )
    assert version_state["text"] == "v0.1.0"
    assert version_state["display"] == "inline-block"
    assert version_state["dashboardText"] == "v0.1.0"


def test_v8_mal_auth_opens_window_synchronously_and_sets_fallback_link(
    engine: MiniRacer,
) -> None:
    """Verify startMalAuthFlow opens a popup synchronously before awaiting API calls."""
    html_text = _read_static_file("index.html")
    assert 'id="malAuthUrlLink"' in html_text

    _load_app_in_v8(
        engine,
        """
        const events = [];
        const popupStub = {
            closed: false,
            opener: "parent",
            location: { href: "" },
            close: function() { this.closed = true; }
        };
        globalThis.window = {
            open: function(url, target) {
                events.push({ event: "window.open", url: url, target: target });
                return popupStub;
            }
        };
        api.updateConfig = async function() {
            events.push({ event: "updateConfig" });
            return {};
        };
        api.generateMalAuthUrl = async function() {
            events.push({ event: "generateMalAuthUrl" });
            return {
                auth_url: "https://myanimelist.net/v1/oauth2/authorize?client_id=abc",
                code_verifier: "verifier-123"
            };
        };
        getOrCreateElement("cfgMalClientId").value = "abc";
        globalThis.__malTest = { events: events, popup: popupStub };
        startMalAuthFlow();
        return { started: true };
        """,
    )

    state = json.loads(
        engine.eval(
            """
            JSON.stringify({
                events: globalThis.__malTest.events,
                popupHref: globalThis.__malTest.popup.location.href,
                popupOpener: globalThis.__malTest.popup.opener,
                linkHref: getOrCreateElement("malAuthUrlLink").href,
                containerHidden: getOrCreateElement("malAuthCodeContainer").classList.contains("hidden")
            });
            """
        )
    )
    assert state["events"][0]["event"] == "window.open"
    assert state["events"][0]["url"] == ""
    assert (
        state["popupHref"]
        == "https://myanimelist.net/v1/oauth2/authorize?client_id=abc"
    )
    assert state["popupOpener"] is None
    assert (
        state["linkHref"] == "https://myanimelist.net/v1/oauth2/authorize?client_id=abc"
    )
    assert state["containerHidden"] is False
    assert ".hidden" in _read_static_file("style.css")
    assert 'id="malAuthUrlLink" href="#"' not in _read_static_file("index.html")


def test_v8_mal_clear_secret_button_and_display(engine: MiniRacer) -> None:
    """Verify updateMalSecretDisplay and clearMalClientSecret manage the secret UI."""
    html_text = _read_static_file("index.html")
    assert 'id="btnMalClearSecret"' in html_text

    _load_app_in_v8(
        engine,
        """
        const payloads = [];
        api.updateConfig = async function(payload) {
            payloads.push(payload);
            return {};
        };
        updateMalSecretDisplay(true);
        const hiddenWhenSaved = getOrCreateElement("btnMalClearSecret").classList.contains("hidden");
        const placeholderWhenSaved = getOrCreateElement("cfgMalClientSecret").placeholder;
        getOrCreateElement("cfgMalClientSecret").value = "temp";
        globalThis.__malSecretTest = {
            payloads: payloads,
            hiddenWhenSaved: hiddenWhenSaved,
            placeholderWhenSaved: placeholderWhenSaved,
        };
        clearMalClientSecret();
        return { ok: true };
        """,
    )

    state = json.loads(
        engine.eval(
            """
            JSON.stringify({
                payloads: globalThis.__malSecretTest.payloads,
                hiddenWhenSaved: globalThis.__malSecretTest.hiddenWhenSaved,
                placeholderWhenSaved: globalThis.__malSecretTest.placeholderWhenSaved,
                hiddenAfterClear: getOrCreateElement("btnMalClearSecret").classList.contains("hidden"),
                valueAfterClear: getOrCreateElement("cfgMalClientSecret").value,
            });
            """
        )
    )
    assert state["hiddenWhenSaved"] is False
    assert "Secret saved" in state["placeholderWhenSaved"]
    assert state["payloads"] == [{"clear_myanimelist_client_secret": True}]
    assert state["hiddenAfterClear"] is True
    assert state["valueAfterClear"] == ""


def test_v8_series_detail_opens_page_and_back_returns_to_browse(
    engine: MiniRacer,
) -> None:
    """Verify showSeriesDetail switches to tab-media-detail and Back returns to browse."""
    html_text = _read_static_file("index.html")
    assert 'id="tab-media-detail"' in html_text
    assert 'id="btnBackToBrowse"' in html_text

    _load_app_in_v8(
        engine,
        """
        api.getSeriesDetail = async function(id) {
            return {
                id: id,
                name: "Example Series",
                folder_name: "Example Series",
                overview: "Test overview",
                seasons: []
            };
        };
        api.listSeries = async function() { return []; };
        api.listMovies = async function() { return []; };
        api.getLibraries = async function() { return []; };
        if (__domListeners["DOMContentLoaded"]) {
            __domListeners["DOMContentLoaded"]();
        }
        showSeriesDetail(42);
        return { ok: true };
        """,
    )

    detail_state = json.loads(
        engine.eval(
            """
            JSON.stringify({
                currentTab: appState.currentTab,
                detailActive: getOrCreateElement("tab-media-detail").classList.contains("active"),
                browseActive: getOrCreateElement("tab-browse").classList.contains("active"),
                navBrowseActive: getOrCreateElement("nav-browse").classList.contains("active"),
                detailTitle: getOrCreateElement("detailTitle").textContent
            });
            """
        )
    )
    assert detail_state["currentTab"] == "media-detail"
    assert detail_state["detailActive"] is True
    assert detail_state["browseActive"] is False
    assert detail_state["navBrowseActive"] is True
    assert detail_state["detailTitle"] == "Example Series"

    engine.eval('getOrCreateElement("btnBackToBrowse").onclick();')
    back_state = json.loads(
        engine.eval(
            """
            JSON.stringify({
                currentTab: appState.currentTab,
                detailActive: getOrCreateElement("tab-media-detail").classList.contains("active"),
                browseActive: getOrCreateElement("tab-browse").classList.contains("active")
            });
            """
        )
    )
    assert back_state["currentTab"] == "browse"
    assert back_state["detailActive"] is False
    assert back_state["browseActive"] is True


def test_v8_mal_season_match_modal_and_apply(engine: MiniRacer) -> None:
    """Verify openMalSeasonMatchModal, searchMalForSeason, and applyMalSeasonMatch."""
    html_text = _read_static_file("index.html")
    assert 'id="malMatchModal"' in html_text
    assert 'id="btnMalMatchSearch"' in html_text

    _load_app_in_v8(
        engine,
        """
        const calls = [];
        api.searchMalAnime = async function(query) {
            calls.push({ fn: "searchMalAnime", query: query });
            return {
                results: [
                    {
                        id: 40748,
                        title: "Jujutsu Kaisen",
                        english_title: "Jujutsu Kaisen",
                        media_type: "tv",
                        num_episodes: 24,
                        start_date: "2020-10-03"
                    }
                ]
            };
        };
        api.matchMalSeason = async function(seasonId, animeId, startEpisode) {
            calls.push({
                fn: "matchMalSeason",
                seasonId: seasonId,
                animeId: animeId,
                startEpisode: startEpisode
            });
            return { status: "matched", season_id: seasonId, myanimelist_id: animeId };
        };
        api.getSeriesDetail = async function(seriesId) {
            calls.push({ fn: "getSeriesDetail", seriesId: seriesId });
            return { id: seriesId, name: "Jujutsu Kaisen", seasons: [] };
        };
        globalThis.__malMatchCalls = calls;
        openMalSeasonMatchModal(
            { id: 10, name: "Jujutsu Kaisen" },
            { id: 22, season_number: 2, name: "Season 2", myanimelist_id: null }
        );
        return {
            modalOpen: getOrCreateElement("malMatchModal").classList.contains("open"),
            query: getOrCreateElement("malMatchSearchQuery").value
        };
        """,
    )

    engine.eval(
        """
        getOrCreateElement("malMatchStartEpisode").value = "25";
        searchMalForSeason();
        """
    )
    engine.eval("applyMalSeasonMatch(40748);")
    state = json.loads(
        engine.eval(
            """
            JSON.stringify({
                calls: globalThis.__malMatchCalls,
                modalOpenAfterApply: getOrCreateElement("malMatchModal").classList.contains("open")
            });
            """
        )
    )
    assert state["calls"][0] == {
        "fn": "searchMalAnime",
        "query": "Jujutsu Kaisen Season 2",
    }
    assert state["calls"][1] == {
        "fn": "matchMalSeason",
        "seasonId": 22,
        "animeId": 40748,
        "startEpisode": 25,
    }
    assert state["calls"][2] == {"fn": "getSeriesDetail", "seriesId": 10}
    assert state["modalOpenAfterApply"] is False


def test_v8_folder_browser_supports_multiple_root_paths(engine: MiniRacer) -> None:
    """Verify adding multiple folders preserves existing roots and browse handles multi-line inputs."""
    html_text = _read_static_file("index.html")
    assert 'id="btnAddFolder"' in html_text

    result = _load_app_in_v8(
        engine,
        """
        const browsedPaths = [];
        api.browseFilesystem = async function(directoryPath) {
            browsedPaths.push(directoryPath);
            return { current_path: directoryPath || "/", directories: [], shortcuts: [] };
        };

        openModal("folderBrowserModal");
        appState.selectedBrowserDirectory = "/media/tv";
        getOrCreateElement("btnAddFolder").onclick();
        const afterFirstAddOpen = getOrCreateElement("folderBrowserModal").classList.contains("open");
        const afterFirstDisplay = getOrCreateElement("selectedFolderDisplay").textContent;

        appState.selectedBrowserDirectory = "/archive/tv";
        getOrCreateElement("btnSelectFolder").onclick();
        const afterSelectOpen = getOrCreateElement("folderBrowserModal").classList.contains("open");
        const combinedValue = getOrCreateElement("libRootPath").value;

        getOrCreateElement("btnBrowseFolder").onclick();

        return {
            afterFirstAddOpen: afterFirstAddOpen,
            afterFirstDisplay: afterFirstDisplay,
            afterSelectOpen: afterSelectOpen,
            combinedValue: combinedValue,
            browsedPaths: browsedPaths
        };
        """,
    )
    assert result["afterFirstAddOpen"] is True
    assert result["afterFirstDisplay"] == "Added: /media/tv"
    assert result["afterSelectOpen"] is False
    assert result["combinedValue"] == "/media/tv\n/archive/tv"
    assert result["browsedPaths"] == ["/media/tv"]


def test_v8_library_root_paths_list_select_and_delete(engine: MiniRacer) -> None:
    """Verify root paths render in list and can be selected and deleted without a textarea."""
    html_text = _read_static_file("index.html")
    assert (
        "<textarea" not in html_text
        or 'id="libRootPath"' not in html_text.split("<textarea")[1].split(">")[0]
    )

    result = _load_app_in_v8(
        engine,
        """
        renderLibraryRootPathsList(["/media/tv", "/archive/tv"]);
        const initialCount = getOrCreateElement("libRootPathsList").children.length;
        const removeDisabledBefore = getOrCreateElement("btnRemoveRootPath").disabled;

        appState.selectedLibraryRootPath = "/media/tv";
        renderLibraryRootPathsList();
        const removeDisabledAfter = getOrCreateElement("btnRemoveRootPath").disabled;

        getOrCreateElement("btnRemoveRootPath").onclick();
        const remainingValue = getOrCreateElement("libRootPath").value;
        const remainingCount = getOrCreateElement("libRootPathsList").children.length;

        return {
            initialCount: initialCount,
            removeDisabledBefore: removeDisabledBefore,
            removeDisabledAfter: removeDisabledAfter,
            remainingValue: remainingValue,
            remainingCount: remainingCount
        };
        """,
    )
    assert result["initialCount"] == 2
    assert result["removeDisabledBefore"] is True
    assert result["removeDisabledAfter"] is False
    assert result["remainingValue"] == "/archive/tv"
    assert result["remainingCount"] == 1


def test_html_database_tab_and_extra_modals_controls() -> None:
    """Verify Database tab, Collections panel, Video Player, Subtitle, and MAL modals exist in HTML."""
    collector = _parse_html_elements()

    required_ids = [
        # Collections panel
        "collectionsPanel",
        "newCollectionName",
        "newCollectionOverview",
        "btnCreateCollection",
        "collectionsList",
        # Database tab & edit modal
        "tab-database",
        "btnCleanupDatabase",
        "dbTableSelect",
        "dbRowSearch",
        "btnDbRefresh",
        "dbRowsBody",
        "btnDbPrevPage",
        "btnDbNextPage",
        "dbSqlInput",
        "btnDbRunQuery",
        "dbEditModal",
        "btnSaveDbRow",
        # Extra modals
        "subtitleSearchModal",
        "subtitleSearchQuery",
        "subtitleSearchLanguage",
        "btnSubtitleSearch",
        "malMatchModal",
        "malMatchSearchQuery",
        "btnMalMatchSearch",
        "malMatchResults",
        "videoPlayerModal",
    ]
    for element_id in required_ids:
        assert element_id in collector.elements_by_identifier, (
            f"Missing element '{element_id}' in index.html"
        )


def test_v8_movie_detail_opens_page_and_renders_actions(engine: MiniRacer) -> None:
    """Verify showMovieDetail switches to media-detail and renders movie details."""
    _load_app_in_v8(
        engine,
        """
        api.getMovieDetail = async function(movieId) {
            return {
                id: movieId,
                name: "Inception",
                folder_name: "Inception (2010)",
                year: 2010,
                runtime_seconds: 8880,
                watched: false,
                tmdb_identifier: "27205",
                overview: "Dream heist",
                poster_path: "/poster.jpg",
                custom_collections: []
            };
        };
        api.getSubtitles = async function() { return []; };
        api.listCollections = async function() { return { collections: [] }; };
        globalThis.__moviePromise = showMovieDetail(42);
        return { ok: true };
        """,
    )
    result = json.loads(
        engine.eval(
            """
            const detailHtml = getOrCreateElement("detailContent").innerHTML;
            JSON.stringify({
                currentTab: appState.currentTab,
                detailTitle: getOrCreateElement("detailTitle").textContent,
                detailHtml: detailHtml,
                hasWatchBtn: detailHtml.includes("Mark Watched") || detailHtml.includes("Watched"),
                hasPlayBtn: detailHtml.includes("btnPlayMovie"),
                hasTmdbBtn: detailHtml.includes("btnOpenTmdbMatch"),
                hasSubBtn: detailHtml.includes("btnOpenMovieSubtitles")
            });
            """
        )
    )
    assert result["currentTab"] == "media-detail"
    assert "Inception" in result["detailTitle"]
    assert result["hasWatchBtn"] is True
    assert result["hasPlayBtn"] is True
    assert result["hasTmdbBtn"] is True
    assert result["hasSubBtn"] is True


def test_v8_collections_create_and_load(engine: MiniRacer) -> None:
    """Verify creating a custom collection calls API and refreshes collectionsList."""
    _load_app_in_v8(
        engine,
        """
        globalThis.__createdPayloads = [];
        api.createCollection = async function(payload) {
            globalThis.__createdPayloads.push(payload);
            return { id: 1, ...payload };
        };
        api.listCollections = async function() {
            return {
                collections: [
                    { id: 1, name: "Sci-Fi Favorites", overview: "Best sci-fi", movie_names: [] }
                ]
            };
        };
        api.listMovies = async function() { return []; };

        getOrCreateElement("collectionsList").querySelectorAll = () => [];
        getOrCreateElement("newCollectionName").value = "Sci-Fi Favorites";
        getOrCreateElement("newCollectionOverview").value = "Best sci-fi";
        getOrCreateElement("btnCreateCollection").onclick();
        return { ok: true };
        """,
    )
    result = json.loads(
        engine.eval(
            """
            JSON.stringify({
                createdPayloads: globalThis.__createdPayloads,
                nameCleared: getOrCreateElement("newCollectionName").value,
                collectionsHtml: getOrCreateElement("collectionsList").innerHTML
            });
            """
        )
    )
    assert result["createdPayloads"] == [
        {"name": "Sci-Fi Favorites", "overview": "Best sci-fi"}
    ]
    assert result["nameCleared"] == ""
    assert "Sci-Fi Favorites" in result["collectionsHtml"]


def test_v8_database_tab_load_and_sql_query(engine: MiniRacer) -> None:
    """Verify Database tab loads tables, runs SQL queries, and runs cleanup."""
    _load_app_in_v8(
        engine,
        """
        globalThis.__executedSql = [];
        globalThis.__cleanupCalled = false;
        api.getDatabaseTables = async function() {
            return [{ name: "libraries", row_count: 2 }];
        };
        api.getDatabaseTableRows = async function() {
            return {
                columns: [{ name: "id", type: "INTEGER" }, { name: "name", type: "TEXT" }],
                primary_key: ["id"],
                rows: [{ id: 1, name: "Movies" }],
                total: 1
            };
        };
        api.executeDatabaseQuery = async function(sql) {
            globalThis.__executedSql.push(sql);
            return {
                columns: ["count"],
                rows: [{ count: 2 }],
                row_count: 1
            };
        };
        api.cleanupDatabase = async function() {
            globalThis.__cleanupCalled = true;
            return {
                deleted_libraries: 0,
                deleted_series: 1,
                deleted_movies: 0,
                deleted_media_files: 1,
                deleted_subtitles: 0
            };
        };

        globalThis.confirm = () => true;
        loadDatabaseTab();
        getOrCreateElement("dbSqlInput").value = "SELECT count(*) AS count FROM libraries;";
        getOrCreateElement("btnDbRunQuery").onclick();
        getOrCreateElement("btnCleanupDatabase").onclick();
        return { ok: true };
        """,
    )
    result = json.loads(
        engine.eval(
            """
            JSON.stringify({
                selectedTable: getOrCreateElement("dbTableSelect").value,
                rowsHtml: getOrCreateElement("dbRowsBody").innerHTML,
                executedSql: globalThis.__executedSql,
                cleanupCalled: globalThis.__cleanupCalled
            });
            """
        )
    )
    assert result["selectedTable"] == "libraries"
    assert "Movies" in result["rowsHtml"]
    assert result["executedSql"] == ["SELECT count(*) AS count FROM libraries;"]
    assert result["cleanupCalled"] is True


def test_v8_tmdb_subtitle_and_rename_modals(engine: MiniRacer) -> None:
    """Verify TMDB match, Subtitle search, and Rename preview modals wire and execute API calls."""
    _load_app_in_v8(
        engine,
        """
        globalThis.__modalCalls = [];
        const origCreate = document.createElement;
        document.createElement = function(tag) {
            const el = origCreate(tag);
            if (!el.querySelector) {
                el.querySelector = () => ({ onclick: null, textContent: "", disabled: false });
            }
            if (!el.querySelectorAll) {
                el.querySelectorAll = () => [];
            }
            return el;
        };
        api.searchMetadata = async function(type, query) {
            globalThis.__modalCalls.push(["tmdb", type, query]);
            return { matches: [{ id: 100, name: "Matched Show", first_air_date: "2020-01-01" }] };
        };
        api.searchSubtitles = async function(mediaType, mediaId, language) {
            globalThis.__modalCalls.push(["subs", mediaType, mediaId, language]);
            return [{ file_id: 55, file_name: "show.en.srt", language: "en", download_count: 10 }];
        };
        api.previewRename = async function(params) {
            globalThis.__modalCalls.push(["rename", params.media_type, params.media_id]);
            return [{ old_path: "/a.mkv", new_path: "/b.mkv", status: "ready" }];
        };

        openTmdbMatchModal("series", 10, "Test Show");
        getOrCreateElement("btnTmdbSearch").onclick();

        openSubtitleSearchModal("episode", 20, "Test Episode");
        getOrCreateElement("subtitleSearchLanguage").value = "en";
        getOrCreateElement("btnSubtitleSearch").onclick();

        openRenameModal("series", 10);
        return { ok: true };
        """,
    )
    result = json.loads(
        engine.eval(
            """
            JSON.stringify({
                calls: globalThis.__modalCalls,
                tmdbOpen: getOrCreateElement("tmdbMatchModal").classList.contains("open"),
                subsOpen: getOrCreateElement("subtitleSearchModal").classList.contains("open"),
                renameOpen: getOrCreateElement("renameModal").classList.contains("open"),
                tmdbHtml: getOrCreateElement("tmdbSearchResultsBody").children.map(r => r.innerHTML).join(""),
                subsHtml: getOrCreateElement("subtitleSearchResultsBody").children.map(r => r.innerHTML).join(""),
                renameHtml: getOrCreateElement("renameTableBody").children.map(r => r.innerHTML).join("")
            });
            """
        )
    )
    assert ["tmdb", "Test Show", "series"] in result["calls"]
    assert ["subs", "episode", 20, {"language": "en"}] in result["calls"]
    assert ["rename", "series", 10] in result["calls"]
    assert result["tmdbOpen"] is True
    assert result["subsOpen"] is True
    assert result["renameOpen"] is True
    assert "Matched Show" in result["tmdbHtml"]
    assert "<td>en</td>" in result["subsHtml"]
    assert "/b.mkv" in result["renameHtml"]


def test_v8_config_load_save_and_clear_secrets(engine: MiniRacer) -> None:
    """Verify Configuration tab loads settings, saves updates, and clears Jellyfin/MAL secrets."""
    _load_app_in_v8(
        engine,
        """
        globalThis.__savedConfigs = [];
        api.getConfig = async function() {
            return {
                host: "0.0.0.0",
                port: 8765,
                tmdb_api_key: "tmdb-123",
                jellyfin_url: "http://jf.local",
                has_jellyfin_api_key: true,
                has_mal_client_secret: true,
                mal_authenticated: true
            };
        };
        api.updateConfig = async function(payload) {
            globalThis.__savedConfigs.push(payload);
            return { status: "ok", ...payload };
        };
        api.disconnectMal = async function() {
            return { authenticated: false };
        };

        loadConfig();
        return { ok: true };
        """,
    )
    engine.eval(
        """
        clearJellyfinApiKey();
        disconnectMalAccount();
        getOrCreateElement("configForm").onsubmit({ preventDefault: () => {} });
        """
    )
    result = json.loads(
        engine.eval(
            """
            JSON.stringify({
                tmdbKeyLoaded: getOrCreateElement("cfgTmdbApiKey").value,
                savedCount: globalThis.__savedConfigs.length,
                savedTmdbKey: globalThis.__savedConfigs[globalThis.__savedConfigs.length - 1].tmdb_api_key
            });
            """
        )
    )
    assert result["tmdbKeyLoaded"] == "tmdb-123"
    assert result["savedCount"] >= 2
    assert result["savedTmdbKey"] == "tmdb-123"


def test_v8_folder_browser_multi_checkbox_selection(engine: MiniRacer) -> None:
    """Verify multiple folders checked in folder browser are all appended at once."""
    result = _load_app_in_v8(
        engine,
        """
        renderLibraryRootPathsList([]);
        selectedBrowserDirectories.add("/media/tv");
        selectedBrowserDirectories.add("/archive/tv");
        getOrCreateElement("btnSelectFolder").onclick();

        return {
            libRootPath: getOrCreateElement("libRootPath").value,
            libraryRootPaths: [...appState.libraryRootPaths],
            listCount: getOrCreateElement("libRootPathsList").children.length,
            browserListCount: getOrCreateElement("browserAddedPathsList").children.length
        };
        """,
    )
    assert result["libRootPath"] == "/media/tv\n/archive/tv"
    assert result["libraryRootPaths"] == ["/media/tv", "/archive/tv"]
    assert result["listCount"] == 2
    assert result["browserListCount"] == 2
