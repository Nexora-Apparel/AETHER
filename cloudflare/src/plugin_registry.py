"""Safe, explicit plugin registry for AETHER's monolithic Worker.

Plugins are registered by application code; no dynamic imports or arbitrary
remote code execution are permitted. Actions declare their permissions and
whether they require an explicit owner approval before execution.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping


_ID = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
Handler = Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]]


class PluginError(Exception):
    """Base class for safe plugin dispatch failures."""


class PluginNotFound(PluginError):
    pass


class PluginDisabled(PluginError):
    pass


class PluginApprovalRequired(PluginError):
    pass


class PluginInputError(PluginError):
    pass


@dataclass(frozen=True)
class PluginAction:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    permissions: tuple[str, ...] = ()
    requires_approval: bool = False


@dataclass(frozen=True)
class PluginManifest:
    plugin_id: str
    name: str
    description: str
    version: str
    actions: tuple[PluginAction, ...]


@dataclass(frozen=True)
class PluginExecutionContext:
    owner_id: str
    plugin_id: str
    enabled: bool
    granted_permissions: frozenset[str]
    approval_granted: bool = False


class PluginRegistry:
    """In-process allowlist of explicitly registered plugin handlers."""

    def __init__(self) -> None:
        self._plugins: dict[str, PluginManifest] = {}
        self._handlers: dict[tuple[str, str], Handler] = {}

    def register(
        self, manifest: PluginManifest, handlers: Mapping[str, Handler]
    ) -> None:
        if not _ID.fullmatch(manifest.plugin_id):
            raise ValueError("invalid plugin identifier")
        if manifest.plugin_id in self._plugins:
            raise ValueError("plugin is already registered")
        if not manifest.actions:
            raise ValueError("a plugin must expose at least one action")
        action_names = {action.name for action in manifest.actions}
        if len(action_names) != len(manifest.actions):
            raise ValueError("plugin action names must be unique")
        if set(handlers) != action_names:
            raise ValueError("every declared action must have exactly one handler")
        for action in manifest.actions:
            if not _ID.fullmatch(action.name):
                raise ValueError("invalid plugin action identifier")
            if not isinstance(action.input_schema, Mapping):
                raise ValueError("plugin action schema must be an object")
            if not callable(handlers[action.name]):
                raise ValueError("plugin action handler must be callable")
        self._plugins[manifest.plugin_id] = manifest
        for action_name, handler in handlers.items():
            self._handlers[(manifest.plugin_id, action_name)] = handler

    def manifests(self) -> tuple[PluginManifest, ...]:
        return tuple(self._plugins[key] for key in sorted(self._plugins))

    async def execute(
        self,
        plugin_id: str,
        action_name: str,
        arguments: Mapping[str, Any],
        context: PluginExecutionContext,
    ) -> Mapping[str, Any]:
        manifest = self._plugins.get(plugin_id)
        if manifest is None:
            raise PluginNotFound("plugin is not installed in this Worker")
        if context.plugin_id != plugin_id or not context.owner_id:
            raise PluginDisabled("plugin execution context is invalid")
        if not context.enabled:
            raise PluginDisabled("plugin is disabled for this account")
        action = next((item for item in manifest.actions if item.name == action_name), None)
        if action is None:
            raise PluginNotFound("plugin action is not registered")
        if not set(action.permissions).issubset(context.granted_permissions):
            raise PluginDisabled("required plugin permissions have not been granted")
        if action.requires_approval and not context.approval_granted:
            raise PluginApprovalRequired("this action requires owner approval")
        if not isinstance(arguments, Mapping):
            raise PluginInputError("plugin arguments must be an object")
        handler = self._handlers[(plugin_id, action_name)]
        result = await handler(arguments)
        if not isinstance(result, Mapping):
            raise PluginError("plugin returned an invalid result")
        return result
