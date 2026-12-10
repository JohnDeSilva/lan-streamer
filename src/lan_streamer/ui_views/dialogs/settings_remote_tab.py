"""Remote Scan Agents & Remote Libraries tab for SettingsDialog."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lan_streamer.ui_views.dialogs.agent_probe_worker import (
    AgentProbeWorker,
    AutoDetectMountsWorker,
)

if TYPE_CHECKING:
    from lan_streamer.ui_views.dialogs.settings_types import SettingsMixinBase as _Base
else:
    _Base = object

logger = logging.getLogger(__name__)


class SettingsRemoteTabMixin(_Base):
    """Mixin for Remote Libraries & Scan Agents settings tab."""

    def _build_remote_libraries_tab(self) -> QWidget:
        """Builds the dedicated Remote Sources tab."""
        remote_tab: QWidget = QWidget()
        remote_main_layout: QVBoxLayout = QVBoxLayout(remote_tab)
        remote_main_layout.setSpacing(12)
        remote_main_layout.setContentsMargins(10, 10, 10, 10)

        # Instructions banner
        instructions_label = QLabel(
            "Connect to a remote Scan Agent running on your network (e.g. Docker / NAS server).\n"
            "Discovered media sources are displayed below. To attach a remote source to an existing library, open the 'Libraries' tab and click 'Add Remote Source...'."
        )
        instructions_label.setStyleSheet("color: #9ca3af; font-size: 11px;")
        instructions_label.setWordWrap(True)
        remote_main_layout.addWidget(instructions_label)

        # Connection Header
        connection_group = QGroupBox("Scan Agent Connection")
        connection_layout = QHBoxLayout(connection_group)
        connection_layout.addWidget(QLabel("Agent URL:"))
        self.remote_agent_url_input.setPlaceholderText("e.g. http://192.168.1.100:8800")
        self.remote_agent_url_input.returnPressed.connect(self.connect_to_agent)
        connection_layout.addWidget(self.remote_agent_url_input, 1)

        self.connect_agent_button.setText("Connect to Agent")
        self.connect_agent_button.clicked.connect(self.connect_to_agent)
        connection_layout.addWidget(self.connect_agent_button)
        remote_main_layout.addWidget(connection_group)

        # Tree Widget Section
        tree_group = QGroupBox("Scan Agents & Tracked Media Sources")
        tree_layout = QVBoxLayout(tree_group)
        tree_layout.setSpacing(8)

        self.remote_agents_tree_widget.setHeaderLabels(
            ["Remote Media Source", "Status / Mount Point"]
        )
        self.remote_agents_tree_widget.setColumnCount(2)
        if self.remote_agents_tree_widget.header() is not None:
            self.remote_agents_tree_widget.header().setStretchLastSection(True)
        self.remote_agents_tree_widget.setColumnWidth(0, 380)
        self.remote_agents_tree_widget.itemDoubleClicked.connect(
            self._on_remote_tree_item_double_clicked
        )
        tree_layout.addWidget(self.remote_agents_tree_widget, 1)

        # Tree Action Buttons
        actions_layout = QHBoxLayout()
        self.map_local_mount_button.setText("Map Local Mount...")
        self.map_local_mount_button.setToolTip(
            "Select the local SMB/NFS directory mount point for the selected remote directory."
        )
        self.map_local_mount_button.clicked.connect(
            self.map_local_mount_for_selected_item
        )
        actions_layout.addWidget(self.map_local_mount_button)

        self.auto_detect_mounts_button.setText("Auto-Detect Mounts")
        self.auto_detect_mounts_button.setToolTip(
            "Automatically match remote root directories to mounted local network shares."
        )
        self.auto_detect_mounts_button.clicked.connect(
            self.auto_detect_all_agent_mounts
        )
        actions_layout.addWidget(self.auto_detect_mounts_button)
        actions_layout.addWidget(QLabel("Depth:"))
        actions_layout.addWidget(self.mount_discovery_max_depth_input)

        self.manage_remote_agent_button.setText("Manage Agent...")
        self.manage_remote_agent_button.setToolTip(
            "Configure agent settings (scheduled scans, file watching, TMDB, OpenSubtitles) and control scan actions."
        )
        self.manage_remote_agent_button.clicked.connect(
            self.open_selected_agent_management_dialog
        )
        actions_layout.addWidget(self.manage_remote_agent_button)

        self.remove_remote_agent_button.setText("Remove Agent")
        self.remove_remote_agent_button.setToolTip(
            "Remove the selected scan agent and its remote sources."
        )
        self.remove_remote_agent_button.clicked.connect(
            self.remove_selected_remote_agent
        )
        actions_layout.addWidget(self.remove_remote_agent_button)

        self.refresh_remote_agents_button.setText("Refresh Status")
        self.refresh_remote_agents_button.setToolTip(
            "Re-check reachability and fetch source updates for all configured agents."
        )
        self.refresh_remote_agents_button.clicked.connect(self.refresh_remote_agents)
        actions_layout.addWidget(self.refresh_remote_agents_button)

        self.remote_library_scan_button.setText("Sync / Scan Remote Source")
        self.remote_library_scan_button.setToolTip(
            "Trigger synchronization and scanning for the selected remote media source."
        )
        self.remote_library_scan_button.clicked.connect(
            self.scan_selected_remote_library
        )
        actions_layout.addWidget(self.remote_library_scan_button)

        actions_layout.addStretch()
        tree_layout.addLayout(actions_layout)

        mount_status_layout = QHBoxLayout()
        mount_status_layout.addWidget(self.scan_agent_status_label)
        mount_status_layout.addWidget(self.mount_detect_progress_bar, 1)
        tree_layout.addLayout(mount_status_layout)

        remote_main_layout.addWidget(tree_group, 1)
        return remote_tab

    @Slot()
    def scan_selected_remote_library(self) -> None:
        selected_item = self.remote_agents_tree_widget.currentItem()
        if not selected_item or self.controller is None:
            self._settings_module().QMessageBox.information(
                self,
                "Select Media Source",
                "Please select a media source from the tree to sync or scan.",
            )
            return
        item_data = selected_item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(item_data, dict):
            return

        attached_libraries: list[str] = list(item_data.get("attached_libraries", []))
        parent_item = selected_item.parent()
        if not attached_libraries and parent_item is not None:
            parent_data = parent_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(parent_data, dict):
                attached_libraries = list(parent_data.get("attached_libraries", []))

        if not attached_libraries:
            self._settings_module().QMessageBox.information(
                self,
                "Unattached Media Source",
                "This media source is not attached to any desktop library.\n"
                "To scan it, open the 'Libraries' tab and attach it to a library using 'Add Remote Source...'.",
            )
            return

        self._show_scan_progress_widgets()
        for library_name in attached_libraries:
            if library_name in self.staged_libraries:
                self.controller._config.libraries[library_name] = dict(
                    self.staged_libraries[library_name]
                )
                self.controller.trigger_scan(
                    force_refresh=False,
                    library_name=library_name,
                    run_pass1=True,
                    run_pass2=True,
                    chain_pass3=True,
                    chain_cleanup=True,
                )

    def _apply_staged_remote_agent_libraries(self) -> None:
        """Apply staged scan agent and mount discovery depth settings to self._settings_module().config."""
        self._settings_module().config.scan_agents = self.staged_scan_agents
        self._settings_module().config.mount_discovery_max_depth = (
            self.mount_discovery_max_depth_input.value()
        )

    def _collect_available_remote_sources(
        self,
    ) -> list[tuple[str, str, dict[str, Any]]]:
        """Collect discovered media sources across all staged scan agents."""
        available_sources: list[tuple[str, str, dict[str, Any]]] = []
        for agent_url, agent_data in self.staged_scan_agents.items():
            agent_name = agent_data.get("name") or agent_url
            discovered = agent_data.get("discovered_libraries", [])
            for source_info in discovered:
                if not isinstance(source_info, dict):
                    continue
                source_name = source_info.get("name") or "Unnamed Source"
                source_type = (
                    source_info.get("media_type") or source_info.get("type") or "tv"
                )
                display_label = f"{agent_name} : {source_name} [{source_type.upper()}] ({agent_url})"
                available_sources.append((display_label, agent_url, source_info))
        return available_sources

    def _build_agent_source_entry(
        self, agent_url: str, source_info: dict[str, Any]
    ) -> dict[str, Any]:
        """Build a normalized agent source config dict from discovered metadata."""
        source_identifier = str(source_info.get("id") or source_info.get("name") or "")
        source_name = str(source_info.get("name") or "Remote Source")
        root_paths: list[str] = []
        if source_info.get("root_paths"):
            root_paths = [str(path) for path in source_info["root_paths"] if path]
        elif source_info.get("root_path"):
            root_paths = [str(source_info["root_path"])]

        agent_mount_mappings: dict[str, str] = dict(
            self.staged_scan_agents.get(agent_url, {}).get("mount_mappings", {})
        )
        mount_mappings: dict[str, str] = {
            root: agent_mount_mappings[root]
            for root in root_paths
            if root in agent_mount_mappings
        }
        return {
            "type": "agent",
            "agent_url": agent_url,
            "source_identifier": source_identifier,
            "source_id": source_identifier,
            "name": source_name,
            "remote_root_paths": root_paths,
            "mount_mappings": mount_mappings,
        }

    @Slot()
    def add_staged_remote_library(self) -> None:
        """Directly create a new remote library from a discovered scan agent source."""
        available_sources = self._collect_available_remote_sources()
        if not available_sources:
            self._settings_module().QMessageBox.information(
                self,
                "No Remote Libraries",
                "No media sources discovered from configured scan agents.\n"
                "Please connect to a scan agent in the Remote Sources tab first.",
            )
            return

        items = [source_tuple[0] for source_tuple in available_sources]
        chosen_label, confirmed = self._settings_module().QInputDialog.getItem(
            self,
            "Add Remote Library",
            "Select a remote library to add:",
            items,
            0,
            False,
        )
        if not confirmed or not chosen_label:
            return

        selected_tuple = next(
            (
                source_tuple
                for source_tuple in available_sources
                if source_tuple[0] == chosen_label
            ),
            None,
        )
        if selected_tuple is None:
            return

        _, chosen_agent_url, chosen_source_info = selected_tuple
        source_name = str(chosen_source_info.get("name") or "Remote Library")
        raw_type = str(
            chosen_source_info.get("media_type")
            or chosen_source_info.get("type")
            or "tv"
        ).lower()
        library_type = raw_type if raw_type in ("tv", "movie", "anime") else "tv"

        library_name = source_name
        if library_name in self.staged_libraries:
            agent_name = str(
                self.staged_scan_agents.get(chosen_agent_url, {}).get("name")
                or chosen_agent_url
            )
            custom_name, name_ok = self._settings_module().QInputDialog.getText(
                self,
                "Library Name Already Exists",
                f"A library named '{library_name}' already exists.\n"
                "Enter a unique name for this remote library:",
                text=f"{source_name} ({agent_name})",
            )
            if not name_ok or not custom_name.strip():
                return
            library_name = custom_name.strip()
            if library_name in self.staged_libraries:
                self._settings_module().QMessageBox.warning(
                    self,
                    "Duplicate Library",
                    f"Library '{library_name}' already exists.",
                )
                return

        from lan_streamer.system.config import normalize_library_configuration

        new_source_entry = self._build_agent_source_entry(
            chosen_agent_url, chosen_source_info
        )
        mount_mappings: dict[str, str] = dict(new_source_entry["mount_mappings"])
        library_configuration: dict[str, Any] = {
            "type": library_type,
            "management_type": "remote",
            "paths": list(dict.fromkeys(mount_mappings.values())),
            "archive_paths": [],
            "show_future_episodes": True,
            "group_collections_inline": False,
            "mount_mappings": mount_mappings,
            "sources": [new_source_entry],
        }
        library_configuration.update(
            normalize_library_configuration(library_configuration)
        )
        self.staged_libraries[library_name] = library_configuration
        self._refresh_library_selector()
        self.library_selector.setCurrentText(library_name)
        self._populate_remote_agents_tree()
        self._refresh_directory_list()
        logger.info(
            "Added remote library '%s' (type: %s) from agent %s",
            library_name,
            library_type,
            chosen_agent_url,
        )

    @Slot()
    def add_staged_remote_source(self) -> None:
        """Add a discovered media source from a configured scan agent to the selected library."""
        selected_library: str = self.library_selector.currentText()
        if not selected_library or selected_library not in self.staged_libraries:
            self._settings_module().QMessageBox.information(
                self,
                "Select Library",
                "Please select a library first before adding a media source.",
            )
            return

        available_sources = self._collect_available_remote_sources()
        if not available_sources:
            self._settings_module().QMessageBox.information(
                self,
                "No Remote Sources",
                "No media sources discovered from configured scan agents.\n"
                "Please connect to a scan agent in the Media Sources tab first.",
            )
            return

        items = [source_tuple[0] for source_tuple in available_sources]
        chosen_label, confirmed = self._settings_module().QInputDialog.getItem(
            self,
            "Add Remote Media Source",
            "Select a media source to attach to this library:",
            items,
            0,
            False,
        )
        if not confirmed or not chosen_label:
            return

        selected_tuple = next(
            (
                source_tuple
                for source_tuple in available_sources
                if source_tuple[0] == chosen_label
            ),
            None,
        )
        if selected_tuple is None:
            return

        _, chosen_agent_url, chosen_source_info = selected_tuple
        source_identifier = (
            chosen_source_info.get("id") or chosen_source_info.get("name") or ""
        )
        source_name = chosen_source_info.get("name") or "Remote Source"

        from lan_streamer.system.config import (
            get_library_sources,
            normalize_library_configuration,
        )

        library_configuration = self.staged_libraries[selected_library]
        current_sources = get_library_sources(library_configuration)

        already_present = any(
            source_entry.get("type") == "agent"
            and source_entry.get("agent_url") == chosen_agent_url
            and (
                source_entry.get("source_identifier") == source_identifier
                or source_entry.get("source_id") == source_identifier
                or source_entry.get("name") == source_name
            )
            for source_entry in current_sources
        )
        if already_present:
            self._settings_module().QMessageBox.warning(
                self,
                "Source Already Attached",
                f"Media source '{source_name}' is already attached to '{selected_library}'.",
            )
            return

        new_source_entry = self._build_agent_source_entry(
            chosen_agent_url, chosen_source_info
        )
        mount_mappings: dict[str, str] = dict(new_source_entry["mount_mappings"])
        current_sources.append(new_source_entry)
        library_configuration["sources"] = current_sources
        if mount_mappings:
            lib_mounts = library_configuration.setdefault("mount_mappings", {})
            lib_mounts.update(mount_mappings)
            lib_paths = library_configuration.setdefault("paths", [])
            for local_path in mount_mappings.values():
                if local_path not in lib_paths:
                    lib_paths.append(local_path)

        library_configuration.update(
            normalize_library_configuration(library_configuration)
        )
        self._refresh_directory_list()
        self._populate_remote_agents_tree()
        logger.info(
            "Attached agent source '%s' from %s to library '%s'",
            source_name,
            chosen_agent_url,
            selected_library,
        )

    @Slot()
    def connect_to_agent(self) -> None:
        """Connect to a remote scan agent via URL, verify reachability, and fetch its libraries."""
        raw_agent_url: str = self.remote_agent_url_input.text().strip()
        if not raw_agent_url:
            self._settings_module().QMessageBox.warning(
                self, "Invalid URL", "Please enter an Agent URL."
            )
            return

        from lan_streamer.services.scan_agent_client import normalize_agent_url

        try:
            normalized_agent_url = normalize_agent_url(raw_agent_url)
        except ValueError as validation_error:
            self._settings_module().QMessageBox.warning(
                self, "Invalid URL", str(validation_error)
            )
            return

        self.remote_agent_url_input.setEnabled(False)
        self.remote_agent_url_input.clear()
        self.scan_agent_status_label.setText(
            f"Status: Connecting to {normalized_agent_url}..."
        )
        probe_worker = AgentProbeWorker(normalized_agent_url)
        self._probe_worker: AgentProbeWorker | None = probe_worker
        probe_worker.probe_finished.connect(
            lambda agent_url, result: self._on_agent_probe_finished(
                agent_url, result, from_connect=True
            )
        )
        probe_worker.finished.connect(probe_worker.deleteLater)
        probe_worker.start()

    def _on_agent_probe_finished(
        self, agent_url: str, result: dict[str, Any], from_connect: bool = False
    ) -> None:
        """Apply a finished scan-agent probe to the staged configuration."""
        self.remote_agent_url_input.setEnabled(True)
        self.scan_agent_status_label.setText("Status: Ready")

        health_data = result.get("health")
        discovered_library_dict = result.get("libraries", {})
        discovered_libraries: list[dict[str, Any]] = list(
            discovered_library_dict.values()
        )

        is_reachable = health_data is not None
        agent_name = f"Scan Agent ({agent_url})"
        if health_data is not None:
            service_name = health_data.get("service")
            if service_name:
                agent_name = service_name

        if not is_reachable:
            logger.warning(
                "Could not connect to scan agent at %s during probe.", agent_url
            )

        existing_agent_data = self.staged_scan_agents.get(agent_url, {})
        merged_libraries = list(discovered_libraries)
        if not merged_libraries and existing_agent_data.get("discovered_libraries"):
            merged_libraries = existing_agent_data["discovered_libraries"]

        self.staged_scan_agents[agent_url] = {
            "name": agent_name,
            "url": agent_url,
            "api_key": existing_agent_data.get("api_key", ""),
            "reachable": is_reachable,
            "discovered_libraries": merged_libraries,
            "mount_mappings": dict(existing_agent_data.get("mount_mappings", {})),
        }

        if is_reachable and merged_libraries:
            self._auto_detect_mounts_for_agent(agent_url, merged_libraries)

        self._populate_remote_agents_tree()
        self._refresh_scan_agent_selectors()

        if from_connect:
            if not is_reachable:
                self._settings_module().QMessageBox.warning(
                    self,
                    "Scan Agent Unreachable",
                    f"Could not connect to Scan Agent at:\n{agent_url}\n\n"
                    "The agent has been added, but is currently marked unreachable.",
                )
            else:
                logger.info(
                    "Successfully connected to scan agent '%s' at %s with %d libraries",
                    agent_name,
                    agent_url,
                    len(discovered_libraries),
                )
        else:
            logger.info(
                "Refreshed scan agent '%s' at %s: reachable=%s, %d libraries",
                agent_name,
                agent_url,
                is_reachable,
                len(discovered_libraries),
            )

    @Slot()
    def auto_detect_all_agent_mounts(self) -> None:
        """Trigger background auto-detection of local mounts for all configured agents."""
        if not self.staged_scan_agents:
            self._settings_module().QMessageBox.information(
                self,
                "No Scan Agents",
                "Please connect to a scan agent first before detecting mounts.",
            )
            return
        self._mount_detect_found_count = 0
        self.scan_agent_status_label.setText(
            "Status: Auto-detecting local network mounts..."
        )
        self.mount_detect_progress_bar.setRange(0, 0)
        self.mount_detect_progress_bar.setVisible(True)
        self.auto_detect_mounts_button.setEnabled(False)
        launched = False
        for agent_url, agent_data in self.staged_scan_agents.items():
            libraries = list(agent_data.get("discovered_libraries", []))
            if libraries:
                launched = True
                self._auto_detect_mounts_for_agent(agent_url, libraries)
        if not launched:
            self.mount_detect_progress_bar.setVisible(False)
            self.auto_detect_mounts_button.setEnabled(True)
            self.scan_agent_status_label.setText(
                "Status: No discovered remote libraries to check."
            )

    def _on_mount_detect_worker_finished(self, worker: AutoDetectMountsWorker) -> None:
        """Clean up a finished mount-detection worker and update UI state."""
        if worker in self._mount_detect_workers:
            self._mount_detect_workers.remove(worker)
        if not self._mount_detect_workers:
            self.mount_detect_progress_bar.setVisible(False)
            self.auto_detect_mounts_button.setEnabled(True)
            if self._mount_detect_found_count > 0:
                self.scan_agent_status_label.setText(
                    f"Status: Auto-detected {self._mount_detect_found_count} mount point(s)."
                )
            else:
                self.scan_agent_status_label.setText(
                    "Status: Auto-detection complete (no new mounts found)."
                )

    def _auto_detect_mounts_for_agent(
        self, agent_url: str, libraries: list[dict[str, Any]]
    ) -> None:
        """Launch a background worker to auto-detect local mounts for *agent_url*."""
        existing_mappings: dict[str, str] = dict(
            self.staged_scan_agents.get(agent_url, {}).get("mount_mappings", {})
        )
        from lan_streamer.system.config import get_library_sources

        for library_config in self.staged_libraries.values():
            for source in get_library_sources(library_config):
                if (
                    source.get("type") == "agent"
                    and source.get("agent_url") == agent_url
                ):
                    for remote_root, local_mount in (
                        source.get("mount_mappings") or {}
                    ).items():
                        if local_mount and remote_root not in existing_mappings:
                            existing_mappings[remote_root] = local_mount

        self.mount_detect_progress_bar.setRange(0, 0)
        self.mount_detect_progress_bar.setVisible(True)
        self.auto_detect_mounts_button.setEnabled(False)
        self.scan_agent_status_label.setText(
            "Status: Auto-detecting local network mounts..."
        )

        worker = AutoDetectMountsWorker(
            agent_url,
            libraries,
            max_depth=self.mount_discovery_max_depth_input.value(),
            existing_mappings=existing_mappings,
        )
        self._mount_detect_workers.append(worker)
        worker.mounts_detected.connect(self._on_mounts_auto_detected)
        worker.finished.connect(
            lambda w=worker: self._on_mount_detect_worker_finished(w)
        )
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_mounts_auto_detected(
        self, agent_url: str, detected_mounts: dict[str, str]
    ) -> None:
        """Apply auto-detected local mount mappings to staged agents and libraries."""
        if not detected_mounts:
            return

        self._mount_detect_found_count += len(detected_mounts)

        from lan_streamer.system.config import get_library_sources

        if agent_url in self.staged_scan_agents:
            agent_mounts = self.staged_scan_agents[agent_url].setdefault(
                "mount_mappings", {}
            )
            for remote_root, local_mount in detected_mounts.items():
                existing_local = agent_mounts.get(remote_root, "")
                if (
                    not existing_local
                    or not self._settings_module().Path(existing_local).is_dir()
                ):
                    agent_mounts[remote_root] = local_mount

        for _library_name, library_config in self.staged_libraries.items():
            sources = get_library_sources(library_config)
            matched = False
            for source in sources:
                if (
                    source.get("type") == "agent"
                    and source.get("agent_url") == agent_url
                ):
                    source_mounts = source.setdefault("mount_mappings", {})
                    for remote_root, local_mount in detected_mounts.items():
                        existing_local = source_mounts.get(remote_root, "")
                        if (
                            not existing_local
                            or not self._settings_module().Path(existing_local).is_dir()
                        ):
                            source_mounts[remote_root] = local_mount
                            matched = True
            if matched:
                library_config["sources"] = sources
                lib_mounts = library_config.setdefault("mount_mappings", {})
                lib_paths = library_config.setdefault("paths", [])
                for remote_root, local_mount in detected_mounts.items():
                    existing_local = lib_mounts.get(remote_root, "")
                    if (
                        not existing_local
                        or not self._settings_module().Path(existing_local).is_dir()
                    ):
                        lib_mounts[remote_root] = local_mount
                    if local_mount not in lib_paths:
                        lib_paths.append(local_mount)

        self._populate_remote_agents_tree()
        self._refresh_directory_list()
        logger.info(
            "Applied %d auto-detected mount mapping(s) for agent %s",
            len(detected_mounts),
            agent_url,
        )

    def _populate_remote_agents_tree(self) -> None:
        """Populates the tree widget with configured agents, their media sources, and root directory mappings."""
        self.remote_agents_tree_widget.blockSignals(True)
        self.remote_agents_tree_widget.clear()

        from lan_streamer.system.config import get_library_sources

        for agent_url, agent_data in sorted(self.staged_scan_agents.items()):
            agent_name = agent_data.get("name") or "Scan Agent"
            is_reachable = bool(agent_data.get("reachable", True))
            status_icon = "🟢" if is_reachable else "🔴"
            status_text = "Reachable" if is_reachable else "Unreachable"

            agent_item = QTreeWidgetItem(self.remote_agents_tree_widget)
            agent_item.setText(0, f"{status_icon}  {agent_name} ({agent_url})")
            agent_item.setText(1, f"Status: {status_text}")
            agent_item.setData(
                0,
                Qt.ItemDataRole.UserRole,
                {"item_type": "agent", "agent_url": agent_url},
            )
            agent_item.setExpanded(True)

            discovered_sources: list[dict[str, Any]] = list(
                agent_data.get("discovered_libraries", [])
            )
            agent_mount_mappings: dict[str, str] = dict(
                agent_data.get("mount_mappings", {})
            )

            for source_info in discovered_sources:
                if not isinstance(source_info, dict):
                    continue
                source_name = source_info.get("name") or "Unnamed Source"
                source_type = (
                    source_info.get("media_type") or source_info.get("type") or "tv"
                )
                source_identifier = str(source_info.get("id") or "")

                # Check which existing desktop libraries have this agent source attached
                attached_libraries: list[str] = [
                    library_name
                    for library_name, library_config in self.staged_libraries.items()
                    if any(
                        source_entry.get("type") == "agent"
                        and source_entry.get("agent_url") == agent_url
                        and (
                            str(source_entry.get("source_identifier") or "")
                            == source_identifier
                            or str(source_entry.get("source_id") or "")
                            == source_identifier
                            or str(source_entry.get("name") or "") == source_name
                        )
                        for source_entry in get_library_sources(library_config)
                    )
                ]

                root_paths: list[str] = []
                if source_info.get("root_paths"):
                    root_paths = [
                        str(path) for path in source_info["root_paths"] if path
                    ]
                elif source_info.get("root_path"):
                    root_paths = [str(source_info["root_path"])]

                source_item = QTreeWidgetItem(agent_item)
                source_item.setText(0, f"{source_name} [{source_type.upper()}]")
                if attached_libraries:
                    source_item.setText(
                        1, f"Attached to: {', '.join(attached_libraries)}"
                    )
                else:
                    source_item.setText(1, "Unattached")

                source_item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                )
                source_item.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "item_type": "source",
                        "agent_url": agent_url,
                        "source_id": source_identifier,
                        "source_identifier": source_identifier,
                        "source_name": source_name,
                        "source_type": source_type,
                        "root_paths": root_paths,
                        "attached_libraries": attached_libraries,
                    },
                )
                source_item.setExpanded(True)

                for remote_root in root_paths:
                    if not remote_root:
                        continue
                    root_item = QTreeWidgetItem(source_item)
                    root_item.setText(0, f"📁 {remote_root}")

                    local_mount = agent_mount_mappings.get(remote_root, "")
                    if not local_mount:
                        for attached_lib_name in attached_libraries:
                            lib_mounts = self.staged_libraries.get(
                                attached_lib_name, {}
                            ).get("mount_mappings", {})
                            if remote_root in lib_mounts:
                                local_mount = lib_mounts[remote_root]
                                break

                    root_item.setText(
                        1,
                        local_mount or "[Not Mapped - Select to Map]",
                    )
                    root_item.setData(
                        0,
                        Qt.ItemDataRole.UserRole,
                        {
                            "item_type": "root_directory",
                            "agent_url": agent_url,
                            "source_name": source_name,
                            "source_identifier": source_identifier,
                            "remote_root": remote_root,
                            "attached_libraries": attached_libraries,
                        },
                    )

        self.remote_agents_tree_widget.blockSignals(False)

    @Slot(QTreeWidgetItem, int)
    def _on_remote_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """Deprecated: remote sources are attached to libraries via the Libraries tab."""
        return

    def map_local_mount_for_item(
        self, item: QTreeWidgetItem, local_mount_directory: str
    ) -> None:
        """Assigns a local directory mount point to a remote root directory item."""
        item_data = item.data(0, Qt.ItemDataRole.UserRole)
        if (
            not isinstance(item_data, dict)
            or item_data.get("item_type") != "root_directory"
        ):
            return
        remote_root: str = item_data.get("remote_root", "")
        agent_url: str = item_data.get("agent_url", "")
        source_name: str = item_data.get("source_name", "")
        source_identifier: str = item_data.get("source_identifier", "")

        item.setText(1, local_mount_directory)
        logger.info(
            "Mapped remote root '%s' for agent source '%s' to local mount '%s'",
            remote_root,
            source_name,
            local_mount_directory,
        )

        if agent_url in self.staged_scan_agents:
            self.staged_scan_agents[agent_url].setdefault("mount_mappings", {})[
                remote_root
            ] = local_mount_directory

        from lan_streamer.system.config import get_library_sources

        for _library_name, library_config in self.staged_libraries.items():
            sources = get_library_sources(library_config)
            matched = False
            for source in sources:
                if (
                    source.get("type") == "agent"
                    and source.get("agent_url") == agent_url
                    and (
                        str(source.get("source_identifier") or "") == source_identifier
                        or str(source.get("source_id") or "") == source_identifier
                        or str(source.get("name") or "") == source_name
                    )
                ):
                    source.setdefault("mount_mappings", {})[remote_root] = (
                        local_mount_directory
                    )
                    matched = True
            if matched:
                library_config["sources"] = sources
                library_config.setdefault("mount_mappings", {})[remote_root] = (
                    local_mount_directory
                )
                paths = library_config.setdefault("paths", [])
                if local_mount_directory not in paths:
                    paths.append(local_mount_directory)

    @Slot()
    def map_local_mount_for_selected_item(self) -> None:
        """Opens directory browser to assign a local mount point to the selected remote root."""
        current_item = self.remote_agents_tree_widget.currentItem()
        if not current_item:
            self._settings_module().QMessageBox.information(
                self,
                "Select Directory",
                "Please select a remote root directory under a library to map its local mount point.",
            )
            return
        item_data = current_item.data(0, Qt.ItemDataRole.UserRole)
        if (
            not isinstance(item_data, dict)
            or item_data.get("item_type") != "root_directory"
        ):
            self._settings_module().QMessageBox.information(
                self,
                "Select Directory",
                "Please select a remote root directory under a library to map its local mount point.",
            )
            return

        remote_root = item_data.get("remote_root", "")
        local_directory = self._settings_module().QFileDialog.getExistingDirectory(
            self, f"Select Local Mount Point for '{remote_root}'"
        )
        if local_directory:
            self.map_local_mount_for_item(current_item, local_directory)

    @Slot(QTreeWidgetItem, int)
    def _on_remote_tree_item_double_clicked(
        self, item: QTreeWidgetItem, column: int
    ) -> None:
        """Double clicking a root directory item opens the local mount directory picker."""
        item_data = item.data(0, Qt.ItemDataRole.UserRole)
        if (
            isinstance(item_data, dict)
            and item_data.get("item_type") == "root_directory"
        ):
            remote_root = item_data.get("remote_root", "")
            local_directory = self._settings_module().QFileDialog.getExistingDirectory(
                self, f"Select Local Mount Point for '{remote_root}'"
            )
            if local_directory:
                self.map_local_mount_for_item(item, local_directory)
        elif isinstance(item_data, dict) and item_data.get("item_type") == "agent":
            agent_url = str(item_data.get("agent_url") or "")
            if agent_url:
                self.open_agent_management_dialog(agent_url)

    @Slot()
    def open_selected_agent_management_dialog(self) -> None:
        """Open the AgentControlDialog for the currently selected agent in the tree."""
        current_item = self.remote_agents_tree_widget.currentItem()
        if not current_item:
            self._settings_module().QMessageBox.information(
                self,
                "Select Agent",
                "Please select an agent from the tree widget to manage its settings and actions.",
            )
            return

        target_item: QTreeWidgetItem | None = current_item
        agent_url: str = ""
        while target_item is not None:
            item_data = target_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(item_data, dict) and "agent_url" in item_data:
                agent_url = str(item_data["agent_url"])
                break
            target_item = target_item.parent()

        if not agent_url:
            self._settings_module().QMessageBox.information(
                self,
                "Select Agent",
                "Please select an agent from the tree widget to manage its settings and actions.",
            )
            return

        self.open_agent_management_dialog(agent_url)

    def open_agent_management_dialog(self, agent_url: str) -> None:
        """Instantiate and execute the AgentControlDialog for the given agent URL."""
        from lan_streamer.ui_views.dialogs.agent_control_dialog import (
            AgentControlDialog,
        )

        dialog = AgentControlDialog(
            agent_url=agent_url,
            controller=self.controller,
            parent=cast("QWidget", self),
        )
        dialog.exec()
        self.refresh_remote_agents()

    @Slot()
    def remove_selected_remote_agent(self) -> None:
        """Removes the selected scan agent and its remote libraries."""
        current_item = self.remote_agents_tree_widget.currentItem()
        if not current_item:
            return

        target_item: QTreeWidgetItem | None = current_item
        agent_url: str = ""
        while target_item is not None:
            item_data = target_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(item_data, dict) and "agent_url" in item_data:
                agent_url = item_data["agent_url"]
                break
            target_item = target_item.parent()

        if not agent_url or agent_url not in self.staged_scan_agents:
            return

        del self.staged_scan_agents[agent_url]
        logger.info("Removed scan agent %s", agent_url)

        from lan_streamer.system.config import (
            get_library_sources,
            normalize_library_configuration,
        )

        libraries_to_remove: list[str] = []
        for library_name, library_config in list(self.staged_libraries.items()):
            sources = get_library_sources(library_config)
            remaining_sources = [
                source_entry
                for source_entry in sources
                if not (
                    source_entry.get("type") == "agent"
                    and source_entry.get("agent_url") == agent_url
                )
            ]
            if len(remaining_sources) != len(sources):
                if remaining_sources:
                    library_config["sources"] = remaining_sources
                    library_config.update(
                        normalize_library_configuration(library_config)
                    )
                elif library_config.get("management_type") == "remote":
                    libraries_to_remove.append(library_name)

        for library_name in libraries_to_remove:
            del self.staged_libraries[library_name]
            logger.info("Removed empty remote library '%s'", library_name)

        self._populate_remote_agents_tree()
        self._refresh_scan_agent_selectors()
        self._refresh_library_order_list()

    @Slot()
    def refresh_remote_agents(self) -> None:
        """Pings all configured scan agents and re-queries their library listings.

        Probes run on background :class:`AgentProbeWorker` threads so the UI
        thread stays responsive.  Tree and selector widgets are refreshed as
        each probe completes.
        """
        logger.info(
            "Refreshing reachability and libraries for all configured scan agents"
        )
        for agent_url, _agent_data in list(self.staged_scan_agents.items()):
            worker = AgentProbeWorker(agent_url)
            worker.probe_finished.connect(
                lambda url, result: self._on_agent_probe_finished(
                    url, result, from_connect=False
                )
            )
            worker.finished.connect(worker.deleteLater)
            self._refresh_agent_workers.append(worker)
            worker.start()

    @Slot()
    def add_staged_scan_agent(self) -> None:
        """Legacy helper / test wrapper to add scan agent."""
        if not self.remote_agent_url_input.text() and hasattr(
            self, "scan_agent_url_input"
        ):
            self.remote_agent_url_input.setText(self.scan_agent_url_input.text())
        self.connect_to_agent()

    @Slot()
    def remove_staged_scan_agent(self) -> None:
        """Legacy helper / test wrapper to remove scan agent."""
        selected_agent = self.scan_agent_selector.currentData()
        if not selected_agent or selected_agent not in self.staged_scan_agents:
            selected_text = self.scan_agent_selector.currentText()
            for url, agent_dict in list(self.staged_scan_agents.items()):
                agent_name = str(agent_dict.get("name") or "")
                if url in selected_text or (agent_name and agent_name in selected_text):
                    selected_agent = url
                    break
        if selected_agent and selected_agent in self.staged_scan_agents:
            del self.staged_scan_agents[selected_agent]
            self._populate_remote_agents_tree()
            self._refresh_scan_agent_selectors()

    @Slot()
    def test_staged_scan_agent_connection(self) -> None:
        """Legacy helper / test wrapper to test connection."""
        self.refresh_remote_agents()

    def _refresh_scan_agent_selectors(self) -> None:
        """Refreshes legacy agent selectors for compatibility."""
        self.scan_agent_selector.blockSignals(True)
        self.scan_agent_selector.clear()
        self.remote_agent_selector.blockSignals(True)
        self.remote_agent_selector.clear()

        for url, agent_dict in sorted(self.staged_scan_agents.items()):
            display_text = f"{agent_dict.get('name', 'Agent')} ({url})"
            self.scan_agent_selector.addItem(display_text, url)
            self.remote_agent_selector.addItem(display_text, url)

        self.scan_agent_selector.blockSignals(False)
        self.remote_agent_selector.blockSignals(False)

    @Slot(str)
    def _on_remote_agent_changed(self, text: str) -> None:
        selected_library: str = self.library_selector.currentText()
        if selected_library in self.staged_libraries:
            agent_url = self.remote_agent_selector.currentData() or text
            self.staged_libraries[selected_library]["agent_url"] = agent_url

    @Slot()
    def fetch_remote_agent_libraries(self) -> None:
        self.refresh_remote_agents()

    @Slot(int)
    def _on_remote_library_selected(self, index: int) -> None:
        pass
