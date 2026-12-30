from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cloudflare" / "src"))

from project_repository import D1ProjectRepository


class FakeD1:
    def __init__(self):
        self.executed = []
        self.rows = []
        self.one = None

    async def execute(self, sql, params=()):
        self.executed.append((sql, params))
        return {"meta": {"changes": 1}}

    async def fetch_all(self, sql, params=()):
        self.rows.append((sql, params))
        return [{"project_id": "project_12345678", "title": "AETHER", "description": "Personal app", "status": "building", "version": 1}]

    async def fetch_one(self, sql, params=()):
        self.one = (sql, params)
        return {"project_id": params[-1], "title": "AETHER", "description": "Personal app", "status": "planning", "version": 1}


class ProjectRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_list_is_owner_scoped(self):
        db = FakeD1()
        await D1ProjectRepository(db).list_for_owner("owner-a")
        self.assertIn("WHERE owner_id = ?", db.rows[0][0])
        self.assertEqual(db.rows[0][1], ("owner-a",))

    async def test_create_persists_owner_and_validated_fields(self):
        db = FakeD1()
        result = await D1ProjectRepository(db).create("owner-a", "AETHER", "Personal app")
        self.assertEqual(result["title"], "AETHER")
        self.assertEqual(db.executed[0][1][1:4], ("owner-a", "AETHER", "Personal app"))

    async def test_update_uses_owner_and_optimistic_version(self):
        db = FakeD1()
        await D1ProjectRepository(db).update("owner-a", "project_12345678", "AETHER", "Updated", "building", 3)
        sql, params = db.executed[0]
        self.assertIn("owner_id = ? AND project_id = ? AND version = ?", sql)
        self.assertEqual(params[-3:], ("owner-a", "project_12345678", 3))

    async def test_delete_is_owner_scoped(self):
        db = FakeD1()
        self.assertTrue(await D1ProjectRepository(db).delete("owner-a", "project_12345678"))
        sql, params = db.executed[0]
        self.assertIn("owner_id = ? AND project_id = ?", sql)
        self.assertEqual(params, ("owner-a", "project_12345678"))

    async def test_invalid_fields_are_rejected(self):
        db = FakeD1()
        with self.assertRaises(ValueError):
            await D1ProjectRepository(db).create("owner-a", " ", "bad")


class ProjectWorkspaceContractTests(unittest.TestCase):
    def test_migration_and_owner_scoped_routes_exist(self):
        migration = (ROOT / "cloudflare/migrations/0019_creator_projects.sql").read_text()
        main = (ROOT / "cloudflare/src/main.py").read_text()
        app = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("creator_projects", migration)
        self.assertIn("REFERENCES access_identities(owner_id)", migration)
        for route in ('@app.get("/v1/projects")', '@app.post("/v1/projects")', '@app.put("/v1/projects/{project_id}")', '@app.delete("/v1/projects/{project_id}")'):
            self.assertIn(route, main)
        self.assertIn('api("/v1/projects"', app)
        self.assertIn('api("/v1/goals"', app)
        self.assertIn("My Apps & Projects", app)
        self.assertIn("expected_version", app)


if __name__ == "__main__":
    unittest.main()
