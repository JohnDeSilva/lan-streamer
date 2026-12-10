"""Type-checking base for SettingsDialog tab mixins."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from lan_streamer.ui_views.dialogs.agent_probe_worker import AgentProbeWorker


class SettingsMixinBase:
    """Base class providing type-checking support for SettingsDialog mixins."""

    if TYPE_CHECKING:
        _agent_probe_worker: AgentProbeWorker | None
        staged_libraries: dict[str, dict[str, Any]]

        def __getattr__(self, name: str) -> Any: ...
        def _settings_module(self) -> Any: ...
