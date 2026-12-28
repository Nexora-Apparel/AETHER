from __future__ import annotations

import unittest

from cloudflare.src.plugin_registry import (
    PluginAction,
    PluginApprovalRequired,
    PluginDisabled,
    PluginExecutionContext,
    PluginManifest,
    PluginRegistry,
)


class PluginRegistryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.registry = PluginRegistry()
        self.calls = []

        async def read_note(arguments):
            self.calls.append(dict(arguments))
            return {"text": "example"}

        self.handler = read_note
        self.manifest = PluginManifest(
            plugin_id="notes",
            name="Notes",
            description="Read and manage personal notes.",
            version="1.0.0",
            actions=(
                PluginAction(
                    name="read_note",
                    description="Read one note.",
                    input_schema={
                        "type": "object",
                        "properties": {"note_id": {"type": "string", "maxLength": 64}},
                        "required": ["note_id"],
                        "additionalProperties": False,
                    },
                    permissions=("notes.read",),
                ),
                PluginAction(
                    name="delete_note",
                    description="Delete one note.",
                    input_schema={
                        "type": "object",
                        "properties": {"note_id": {"type": "string", "maxLength": 64}},
                        "required": ["note_id"],
                        "additionalProperties": False,
                    },
                    permissions=("notes.write",),
                    requires_approval=True,
                ),
            ),
        )

    async def test_registered_read_action_requires_enablement_and_permission(self):
        self.registry.register(
            self.manifest,
            {"read_note": self.handler, "delete_note": self.handler},
        )
        context = PluginExecutionContext(
            owner_id="owner-1",
            plugin_id="notes",
            enabled=True,
            granted_permissions=frozenset({"notes.read"}),
        )
        result = await self.registry.execute(
            "notes", "read_note", {"note_id": "n-1"}, context
        )
        self.assertEqual(result, {"text": "example"})
        self.assertEqual(self.calls, [{"note_id": "n-1"}])

    async def test_side_effect_action_requires_explicit_approval(self):
        self.registry.register(
            self.manifest,
            {"read_note": self.handler, "delete_note": self.handler},
        )
        context = PluginExecutionContext(
            owner_id="owner-1",
            plugin_id="notes",
            enabled=True,
            granted_permissions=frozenset({"notes.write"}),
            approval_granted=False,
        )
        with self.assertRaises(PluginApprovalRequired):
            await self.registry.execute(
                "notes", "delete_note", {"note_id": "n-1"}, context
            )
        self.assertEqual(self.calls, [])

    async def test_unknown_arguments_are_rejected_before_handler_runs(self):
        from cloudflare.src.plugin_registry import PluginInputError
        self.registry.register(
            self.manifest,
            {"read_note": self.handler, "delete_note": self.handler},
        )
        context = PluginExecutionContext(
            owner_id="owner-1",
            plugin_id="notes",
            enabled=True,
            granted_permissions=frozenset({"notes.read"}),
        )
        with self.assertRaises(PluginInputError):
            await self.registry.execute(
                "notes", "read_note", {"note_id": "n-1", "secret": "exfiltrate"}, context
            )
        self.assertEqual(self.calls, [])

    async def test_disabled_plugin_cannot_execute(self):
        self.registry.register(
            self.manifest,
            {"read_note": self.handler, "delete_note": self.handler},
        )
        context = PluginExecutionContext(
            owner_id="owner-1",
            plugin_id="notes",
            enabled=False,
            granted_permissions=frozenset({"notes.read"}),
        )
        with self.assertRaises(PluginDisabled):
            await self.registry.execute(
                "notes", "read_note", {"note_id": "n-1"}, context
            )

    async def test_duplicate_plugin_registration_is_rejected(self):
        self.registry.register(
            self.manifest,
            {"read_note": self.handler, "delete_note": self.handler},
        )
        with self.assertRaises(ValueError):
            self.registry.register(
                self.manifest,
                {"read_note": self.handler, "delete_note": self.handler},
            )

    async def test_every_declared_action_must_have_a_handler(self):
        with self.assertRaises(ValueError):
            self.registry.register(self.manifest, {"read_note": self.handler})


if __name__ == "__main__":
    unittest.main()
