import unittest

from cloudflare.src.self_improvement import (
    SELF_IMPROVEMENT_CLOUDFLARE_MODEL,
    SELF_IMPROVEMENT_OPENROUTER_MODELS,
    SELF_IMPROVEMENT_POLLINATIONS_MODEL,
    apply_targeted_window_patches,
    build_broad_exception_inventory,
    github_blob_sha,
    build_targeted_line_windows,
)


class AutomaticLargeFileWindowTests(unittest.TestCase):
    def make_source(self):
        lines = [f"value_{index} = {index}\n" for index in range(100)]
        lines[49] = "except Exception:\n"
        return "".join(lines)

    def test_extracts_automatic_bounded_forty_line_context(self):
        source = self.make_source()
        windows = build_targeted_line_windows(source, "Fix the errors mentioned earlier")
        self.assertTrue(windows)
        window = windows[0]
        self.assertEqual(window["start_line"], 10)
        self.assertEqual(window["end_line"], 90)
        self.assertIn("except Exception:", window["content"])
        self.assertLessEqual(len(window["content"].splitlines()), 81)

    def test_patch_runtime_uses_only_large_context_coding_models(self):
        self.assertEqual(
            SELF_IMPROVEMENT_OPENROUTER_MODELS,
            ("z-ai/glm-5.3:free", "nvidia/nemotron-3-ultra-550b-a55b:free"),
        )
        self.assertEqual(
            SELF_IMPROVEMENT_CLOUDFLARE_MODEL,
            "@cf/qwen/qwen2.5-coder-32b-instruct",
        )
        self.assertEqual(SELF_IMPROVEMENT_POLLINATIONS_MODEL, "qwen-coder")

    def test_discovers_patch_engine_symbols_without_manual_ranges(self):
        source = "\n".join(
            [f"value_{index} = {index}" for index in range(50)]
            + ["async def propose_self_improvement_pr():", "    return None"]
            + [f"tail_{index} = {index}" for index in range(50)]
        )
        windows = build_targeted_line_windows(source, "Improve self_improvement.py automatically")
        self.assertTrue(any("propose_self_improvement_pr" in item["content"] for item in windows))

    def test_applies_window_diff_and_preserves_untouched_file_regions(self):
        source = self.make_source()
        windows = build_targeted_line_windows(source, "Fix the errors mentioned earlier")
        start = windows[0]["start_line"]
        local_line = 50 - start + 1
        patch = (
            f"@@ -{local_line},1 +{local_line},1 @@\n"
            "-except Exception:\n"
            "+except ValueError:\n"
        )
        updated = apply_targeted_window_patches(
            source, windows, [{"start_line": start, "patch": patch}]
        )
        self.assertIn("except ValueError:\n", updated)
        self.assertNotIn("except Exception:\n", updated)
        self.assertEqual(updated.splitlines()[0], source.splitlines()[0])
        self.assertEqual(updated.splitlines()[-1], source.splitlines()[-1])

    def test_rejects_patch_for_unknown_window_start(self):
        source = self.make_source()
        windows = build_targeted_line_windows(source, "Fix the errors")
        with self.assertRaises(ValueError):
            apply_targeted_window_patches(
                source, windows, [{"start_line": 999, "patch": "@@ -1,1 +1,1 @@\n-a\n+b\n"}]
            )

    def test_shrinks_oversized_context_around_the_matched_symbol(self):
        source = "x" * 500 + "\n" + "except Exception:\n" + "y" * 500 + "\n"
        windows = build_targeted_line_windows(
            source, "Fix errors", radius=1, max_chars=1000
        )
        self.assertEqual(len(windows), 1)
        self.assertIn("except Exception:", windows[0]["content"])
        self.assertLessEqual(len(windows[0]["content"]), 1000)

    def test_every_window_is_limited_to_120_lines(self):
        lines = [f"line_{i} = {i}\n" for i in range(1500)]
        for i in range(50, len(lines), 100):
            lines[i] = "except Exception:\n"
        windows = build_targeted_line_windows(
            "".join(lines), "Fix broad exception handling", radius=59,
            max_windows=12, max_lines=120, max_chars=12000
        )
        self.assertTrue(windows)
        for window in windows:
            self.assertLessEqual(len(window["content"].splitlines()), 120)
            self.assertLessEqual(len(window["content"]), 12000)
        ordered = sorted(windows, key=lambda item: item["start_line"])
        for left, right in zip(ordered, ordered[1:]):
            self.assertLess(left["end_line"], right["start_line"])

    def test_does_not_emit_an_oversized_single_line(self):
        source = "except Exception: " + ("x" * 15000) + "\n"
        with self.assertRaises(RuntimeError):
            build_targeted_line_windows(source, "Fix errors", radius=1, max_chars=12000)

    def test_provider_failure_progress_is_stage_specific(self):
        source = "except Exception:\n"
        windows = build_targeted_line_windows(source, "Fix broad exception handling")
        self.assertEqual(len(windows), 1)
        self.assertIn("except Exception:", windows[0]["content"])


    def test_github_blob_sha_matches_git_blob_object_format(self):
        content = b"print('verified')\\n"
        self.assertEqual(github_blob_sha(content), "d86c53403aa050b49a6f2726c0e658fc4d770050")

    def test_exception_inventory_uses_ast_line_numbers_and_enclosing_functions(self):
        source = (
            "def first():\\n"
            "    try:\\n"
            "        run()\\n"
            "    except Exception:\\n"
            "        pass\\n"
            "\\n"
            "async def second():\\n"
            "    try:\\n"
            "        await run()\\n"
            "    except (ValueError, BaseException):\\n"
            "        pass\\n"
            "\\n"
            "try:\\n"
            "    run()\\n"
            "except:\\n"
            "    pass\\n"
        )
        findings = build_broad_exception_inventory("sample.py", source)
        self.assertEqual([item["line"] for item in findings], [4, 10, 15])
        self.assertEqual([item["function"] for item in findings], ["first", "second", None])
        self.assertEqual(
            [item["handler"] for item in findings],
            ["Exception", "(ValueError, BaseException)", "bare"],
        )
        self.assertIn("4:     except Exception:", findings[0]["excerpt"])

    def test_exception_inventory_rejects_syntax_invalid_source(self):
        with self.assertRaisesRegex(ValueError, "repository_source_python_syntax_invalid"):
            build_broad_exception_inventory("broken.py", "def broken(:\\n    pass\\n")



if __name__ == "__main__":
    unittest.main()
