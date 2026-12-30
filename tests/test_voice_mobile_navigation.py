from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class VoiceAndMobileNavigationContractTests(unittest.TestCase):
    def test_voice_output_is_english_only_and_uses_natural_defaults(self):
        app = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("function englishSpeechVoices()", app)
        self.assertIn(".filter(voice => /^en(-|$)/i.test(String(voice.lang || \"\")))", app)
        self.assertIn('utterance.lang = /^en-GB/i.test(voice.lang || "") ? "en-GB" : "en-US";', app)
        self.assertIn("utterance.rate = 0.98;", app)
        self.assertIn("utterance.pitch = 1.05;", app)
        self.assertIn("No English speech voice is available", app)

    def test_voice_waits_five_seconds_after_latest_speech_result(self):
        app = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("recognition.continuous = true;", app)
        self.assertIn("recognition.interimResults = true;", app)
        self.assertIn("voiceFinalTranscript", app)
        self.assertIn("voiceInterimTranscript", app)
        self.assertIn("}, 5000);", app)

    def test_voice_screen_has_only_orb_and_icon_controls(self):
        html = (ROOT / "cloudflare/public/index.html").read_text()
        start = html.index('<section id="voice-overlay"')
        end = html.index("</section>", start)
        voice = html[start:end]
        self.assertIn('id="voice-menu"', voice)
        self.assertIn('id="voice-settings"', voice)
        self.assertIn('class="voice-orb"', voice)
        self.assertIn('id="voice-mute"', voice)
        self.assertIn('id="voice-close"', voice)
        for hidden_copy in ("AETHER Voice Mode", "AETHER is speaking", "Speak naturally", "Pause listening", "End voice mode", "voice-note"):
            self.assertNotIn(hidden_copy, voice)

    def test_sidebar_pages_use_fullscreen_shell_and_back_navigation(self):
        html = (ROOT / "cloudflare/public/index.html").read_text()
        self.assertIn('class="memory-dialog section-page"', html)
        self.assertIn('class="memory-dialog memory-page"', html)
        self.assertIn('aria-label="Back to chat">←', html)
        css = (ROOT / "cloudflare/public/static/style.css").read_text()
        self.assertIn(".section-page,.memory-page", css)
        self.assertIn("width:100vw", css)

    def test_service_worker_cache_is_bumped_and_mirrored(self):
        cloudflare = (ROOT / "cloudflare/public/sw.js").read_text()
        backend = (ROOT / "backend/app/api/static/sw.js").read_text()
        self.assertIn('const CACHE_NAME = "aether-shell-v11"', cloudflare)
        self.assertEqual(cloudflare, backend)


if __name__ == "__main__":
    unittest.main()
