import unittest
from pathlib import Path

from cloudflare.src.task_repository import D1TaskRepository


ROOT = Path(__file__).resolve().parents[2]


class FakeQueueDatabase:
    def __init__(self, row=None):
        self.row = row
        self.calls = []

    async def fetch_one(self, sql, params=()):
        self.calls.append((sql, params))
        return self.row


class IdleCronAndVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_queue_is_detected_with_one_sql_only_query(self):
        database = FakeQueueDatabase()
        repository = D1TaskRepository(database)

        self.assertFalse(await repository.has_runnable_task())

        self.assertEqual(len(database.calls), 1)
        sql, params = database.calls[0]
        self.assertIn("INNER JOIN task_inputs", sql)
        self.assertIn("NOT EXISTS", sql)
        self.assertEqual(params[:3], ("queued", "planning", "running"))
        self.assertEqual(len(params), 4)

    async def test_genuine_encrypted_task_is_detected(self):
        database = FakeQueueDatabase({"available": 1})
        repository = D1TaskRepository(database)

        self.assertTrue(await repository.has_runnable_task())

    async def test_cron_queue_preflight_precedes_ai_binding_and_runner(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        scheduled = source[source.index("async def scheduled"):]

        preflight = scheduled.index("repository.has_runnable_task()")
        ai_binding = scheduled.index('getattr(runtime_env, "AI", None)')
        runner = scheduled.index("D1TaskRunner(")
        self.assertLess(preflight, ai_binding)
        self.assertLess(ai_binding, runner)
        self.assertIn("no runnable queued task", scheduled)

    async def test_voice_mode_uses_browser_speech_apis_without_audio_api_route(self):
        html = (ROOT / "cloudflare/public/index.html").read_text()
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn('id="voice-overlay"', html)
        self.assertIn("window.SpeechRecognition || window.webkitSpeechRecognition", script)
        self.assertIn("window.speechSynthesis.speak(utterance)", script)
        self.assertIn("stripMarkdownForSpeech", script)
        self.assertIn("if (voiceActive) speakVoiceReply(answer)", script)
        self.assertNotIn("MediaRecorder", script)


if __name__ == "__main__":
    unittest.main()
