import contextlib
import copy
import io
import json
import os
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch

from m3u_rehome.cli import main
from m3u_rehome.core import InputError, UnresolvedError, apply, load_plan, plan, read_playlist


class RehomeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.library = self.root / "NewMusic"
        self.library.mkdir()
        self.source = self.root / "old.m3u8"
        self.output = self.root / "fixed.m3u8"
        self.media("Artist/Album/song.wav")
        self.source.write_bytes(
            b"#EXTM3U\r\n#EXTINF:1,Example\r\nC:\\Old\\Artist\\Album\\song.wav\r\nC:\\Old\\Artist\\Album\\song.wav\r\n"
        )

    def media(self, relative, data=b"synthetic-test-bytes"):
        path = self.library / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_end_to_end_preserves_order_duplicate_references_and_comments(self):
        before = self.source.read_bytes()
        data = plan(self.source, self.library)
        self.assertTrue(data["ready"])
        report = apply(data, self.output)
        self.assertEqual(report["local_entries"], 2)
        self.assertEqual(report["unique_files"], 1)
        self.assertEqual(
            self.output.read_bytes(),
            b"#EXTM3U\r\n#EXTINF:1,Example\r\nNewMusic/Artist/Album/song.wav\r\nNewMusic/Artist/Album/song.wav\r\n",
        )
        self.assertEqual(self.source.read_bytes(), before)

    def test_ambiguity_is_blocked_and_no_output_is_created(self):
        self.media("Other/Album/song.wav", b"other-recording")
        self.source.write_text("Old/Album/song.wav\n", encoding="utf-8")
        data = plan(self.source, self.library)
        self.assertFalse(data["ready"])
        self.assertEqual(data["entries"][0]["status"], "ambiguous")
        with self.assertRaises(UnresolvedError):
            apply(data, self.output)
        self.assertFalse(self.output.exists())

    def test_longest_suffix_resolves_same_basename(self):
        self.media("Other/Album/song.wav")
        data = plan(self.source, self.library)
        self.assertTrue(data["ready"])
        self.assertEqual(data["entries"][0]["selected"], "Artist/Album/song.wav")
        self.assertEqual(data["entries"][0]["suffix_components"], 3)

    def test_explicit_best_candidate_mapping(self):
        self.media("Other/Album/song.wav")
        self.source.write_text("Old/Album/song.wav\n", encoding="utf-8")
        data = plan(self.source, self.library, choices={1: "Other/Album/song.wav"})
        self.assertTrue(data["ready"])
        apply(data, self.output)
        self.assertIn(b"Other/Album/song.wav", self.output.read_bytes())
        with self.assertRaises(InputError):
            plan(self.source, self.library, choices={1: "../outside.wav"})
        with self.assertRaises(InputError):
            plan(self.source, self.library, choices={99: "Artist/Album/song.wav"})

    def test_basename_only_matching_requires_explicit_opt_in(self):
        self.source.write_text("song.wav\n", encoding="utf-8")
        self.assertFalse(plan(self.source, self.library)["ready"])
        self.assertTrue(plan(self.source, self.library, min_suffix=1)["ready"])

    def test_case_fold_is_explicit(self):
        self.source.write_text("old/ARTIST/ALBUM/SONG.WAV\n", encoding="utf-8")
        self.assertFalse(plan(self.source, self.library)["ready"])
        self.assertTrue(plan(self.source, self.library, fold_case=True)["ready"])

    def test_unicode_normalization_is_explicit(self):
        self.media("Album/café.wav")
        actual = next((self.library / "Album").iterdir()).name
        alternate = unicodedata.normalize(
            "NFD" if actual == unicodedata.normalize("NFC", actual) else "NFC", actual
        )
        self.source.write_text(f"old/Album/{alternate}\n", encoding="utf-8")
        self.assertFalse(plan(self.source, self.library)["ready"])
        self.assertTrue(plan(self.source, self.library, normalize_unicode=True)["ready"])

    def test_file_uri_decodes_percent_names(self):
        self.media("Album/a #%.wav")
        self.source.write_text("file:///C:/Old/Album/a%20%23%25.wav\n", encoding="utf-8")
        data = plan(self.source, self.library)
        self.assertTrue(data["ready"])
        apply(data, self.output)
        self.assertIn("a #%.wav", self.output.read_text(encoding="utf-8"))

    def test_remote_reference_preserved_without_network_calls(self):
        remote = "https://radio.example.test/stream?token=synthetic"
        self.source.write_text(remote + "\n", encoding="utf-8")
        data = plan(self.source, self.library)
        report = apply(data, self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), remote + "\n")
        self.assertEqual(report["remote_entries"], 1)

    def test_changed_source_fails_before_writing(self):
        data = plan(self.source, self.library)
        self.source.write_bytes(self.source.read_bytes() + b"# changed\n")
        with self.assertRaises(InputError):
            apply(data, self.output)
        self.assertFalse(self.output.exists())

    def test_same_size_media_change_fails_hash(self):
        data = plan(self.source, self.library)
        self.media("Artist/Album/song.wav", b"Synthetic-test-bytes")
        with self.assertRaises(InputError):
            apply(data, self.output)
        self.assertFalse(self.output.exists())

    def test_disappeared_target_is_not_silently_dropped(self):
        data = plan(self.source, self.library)
        (self.library / "Artist/Album/song.wav").unlink()
        with self.assertRaises((InputError, OSError)):
            apply(data, self.output)
        self.assertFalse(self.output.exists())

    def test_existing_output_and_source_cannot_be_overwritten(self):
        data = plan(self.source, self.library)
        self.output.write_bytes(b"keep")
        with self.assertRaises(InputError):
            apply(data, self.output)
        self.assertEqual(self.output.read_bytes(), b"keep")
        with self.assertRaises(InputError):
            apply(data, self.source)

    def test_tampered_plan_omitting_duplicate_entry_is_refused(self):
        data = plan(self.source, self.library)
        data["entries"].pop()
        with self.assertRaises(InputError):
            apply(data, self.output)

    def test_tampered_remote_classification_and_library_escape_are_refused(self):
        data = plan(self.source, self.library)
        tampered = copy.deepcopy(data)
        tampered["entries"][0]["status"] = "remote"
        with self.assertRaises(InputError):
            apply(tampered, self.output)
        data["entries"][0]["selected"] = "../outside.wav"
        with self.assertRaises(InputError):
            apply(data, self.output)

    def test_bom_and_no_final_newline_are_preserved(self):
        self.source.write_bytes(b"\xef\xbb\xbfOld/Album/song.wav")
        apply(plan(self.source, self.library), self.output)
        self.assertEqual(self.output.read_bytes(), b"\xef\xbb\xbfNewMusic/Artist/Album/song.wav")

    def test_missing_entry_blocks_complete_export(self):
        self.source.write_text("Old/Album/missing.wav\n", encoding="utf-8")
        data = plan(self.source, self.library)
        self.assertEqual(data["entries"][0]["status"], "missing")
        with self.assertRaises(UnresolvedError):
            apply(data, self.output)

    def test_hls_invalid_utf8_nul_and_empty_inputs(self):
        for raw in [b"#EXTM3U\n#EXT-X-VERSION:3\na.ts\n", b"\xff", b"path\x00name\n", b"#EXTM3U\n"]:
            with self.subTest(raw=raw):
                self.source.write_bytes(raw)
                with self.assertRaises((InputError, UnicodeError)):
                    read_playlist(self.source)

    def test_source_size_file_count_and_work_limits_fail_loudly(self):
        with patch("m3u_rehome.core.MAX_PLAYLIST", 4), self.assertRaises(InputError):
            plan(self.source, self.library)
        with patch("m3u_rehome.core.MAX_FILES", 0), self.assertRaises(InputError):
            plan(self.source, self.library)
        with patch("m3u_rehome.core.MAX_COMPARISONS", 0), self.assertRaises(InputError):
            plan(self.source, self.library)

    def test_symlink_in_library_refused_where_supported(self):
        try:
            os.symlink(self.library / "Artist/Album/song.wav", self.library / "alias.wav")
        except OSError:
            self.skipTest("symlinks unavailable for this Windows account")
        with self.assertRaises(InputError):
            plan(self.source, self.library)

    def test_plan_schema_roundtrip_and_corruption(self):
        data = plan(self.source, self.library)
        path = self.root / "repair.rehome.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(load_plan(path), data)
        for content in ["{", "[]", json.dumps({**data, "schema": True}), "[" * 2000 + "]" * 2000]:
            with self.subTest(content=content[:40]):
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(InputError):
                    load_plan(path)

    def test_cli_end_to_end_and_no_overwrite(self):
        output = self.root / "repair.rehome.json"
        arguments = [
            "plan",
            str(self.source),
            "--library",
            str(self.library),
            "-o",
            str(output),
            "--json",
        ]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(arguments), 0)
            self.assertEqual(main(arguments), 2)
            self.assertEqual(main(["apply", str(output), "-o", str(self.output), "--json"]), 0)
            self.assertEqual(main(["apply", str(output), "-o", str(self.output), "--json"]), 2)

    def test_cli_unresolved_plan_is_written_with_exit_one(self):
        self.source.write_text("Old/missing.wav\n", encoding="utf-8")
        output = self.root / "repair.rehome.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                main(
                    [
                        "plan",
                        str(self.source),
                        "--library",
                        str(self.library),
                        "-o",
                        str(output),
                        "--json",
                    ]
                ),
                1,
            )
            self.assertEqual(main(["apply", str(output), "-o", str(self.output), "--json"]), 1)
        self.assertTrue(output.is_file())
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
