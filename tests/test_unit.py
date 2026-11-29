"""Unit tests that need no ffmpeg, Node or ffmpeg-skill: python3 -m unittest discover -s tests"""
import argparse
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import _captions  # noqa: E402
import _kinetic  # noqa: E402
import _looks  # noqa: E402
import _common  # noqa: E402
import _sparse  # noqa: E402
import analyze  # noqa: E402
import render  # noqa: E402
from tmp_dirs import tmp_dir  # noqa: E402


def timeline(**over):
    t = {
        "schema": _common.TIMELINE_SCHEMA,
        "source": {"path": "/x/a.mp4", "name": "a.mp4", "duration": 8.0, "fps": 30.0, "width": 1280,
                   "height": 720, "has_video": True, "has_audio": True},
        "scenes": [{"start": 0, "end": 8}], "silences": [[3.0, 5.0]],
        "speech": [[0.0, 3.15], [4.85, 8.0]], "peaks": [], "captions": [],
    }
    t.update(over)
    return t


class BlankArgs(unittest.TestCase):
    """analyze.py --blank (a source-less run): size and rate are the caller's, refused when unusable."""

    def refused(self, fn, *args):
        with self.assertRaises(SystemExit) as cm:
            fn(*args)
        self.assertEqual(cm.exception.code, 2)

    def test_size_and_fps(self):
        self.assertEqual(analyze.parse_size(None), (1920, 1080))
        self.assertEqual(analyze.parse_size("1080x1920"), (1080, 1920))
        self.assertEqual(analyze.parse_fps(None), 30.0)
        self.assertEqual(analyze.parse_fps("30000/1001"), 30000 / 1001)
        self.assertEqual(analyze.parse_fps("29.97"), 30000 / 1001)
        for bad in ("1081x1920", "1080", "0x0", "axb", "9000x1080"):
            self.refused(analyze.parse_size, bad)
        for bad in ("0", "abc", "500"):
            self.refused(analyze.parse_fps, bad)

    def test_flags_that_need_footage_are_refused(self):
        def parse(argv):
            return _common.parse_with_blank(analyze.build_parser(), argv)
        for argv in (["--blank", "5", "in.mp4"], ["--blank", "0"], ["--blank", "5", "--pip", "cam.mp4"],
                     ["--blank", "5", "--conform"], ["--blank", "5", "--highlights", "2"],
                     ["--blank", "5", "--chapters", "source"], ["--music", "a.wav"], ["--size", "640x360", "a.mp4"],
                     []):
            with self.subTest(argv=argv):
                # argparse itself refuses a missing input (no --blank); blank_flags_check the rest
                self.refused(lambda: analyze.blank_flags_check(parse(argv)))
        analyze.blank_flags_check(parse(["--blank", "5", "--size", "640x360", "--music", "a.wav", "--beats"]))
        analyze.blank_flags_check(parse(["a.mp4"]))

    def test_input_stays_one_or_more_in_the_contract(self):
        # a blank run leaves `input` out on the command line or sends the placeholder `-` (an MCP client must send
        # one item: the contract's minItems stays 1)
        for name in ("analyze", "pipeline"):
            mod = __import__(name)
            act = next(x for x in mod.build_parser()._actions if x.dest == "input")
            self.assertEqual(act.nargs, "+")
        for argv, want in ((["--blank", "5"], []), (["-", "--blank", "5"], []), (["a.mp4"], ["a.mp4"])):
            self.assertEqual(_common.parse_with_blank(analyze.build_parser(), argv).input, want)

    def test_blank_timeline_is_valid_and_full_length(self):
        t = timeline(source={"path": None, "name": "blank", "duration": 15.0, "fps": 30.0, "width": 1080,
                             "height": 1920, "has_video": False, "has_audio": False, "blank": True})
        self.assertEqual(_common.validate_timeline(t), [])
        self.assertEqual(_common.expected_frames("PeakPulse", t), 450)


class Kinetic(unittest.TestCase):
    """The KineticType schedule: every unit starts at a measured time (a word's or a beat's), never a made-up one."""
    BEATS = {"times": [i * 0.5 for i in range(20)], "tempo_bpm": 120.0, "confidence": 0.9, "usable": True}

    def test_split_units_keeps_the_text(self):
        self.assertEqual(_kinetic.split_units("Neon  lights\nover"), [("Neon", False), ("lights", True), ("over", True)])
        self.assertEqual(_kinetic.split_units("今日もいい天気、行こう"),
                         [("今", False), ("日", False), ("も", False), ("い", False), ("い", False), ("天", False),
                          ("気、", False), ("行", False), ("こ", False), ("う", False)])
        self.assertEqual(_kinetic.split_units("ラーメン OK!"), [("ラー", False), ("メ", False), ("ン", False), ("OK!", True)])

    def test_every_unit_is_on_a_beat(self):
        caps = [{"start": 0.4, "end": 3.0, "text": "one two three"}, {"start": 3.1, "end": 6.0, "text": "four five"}]
        k = _kinetic.schedule(caps, [], self.BEATS, "beats", 1, 10.0)
        starts = [u["start"] for ln in k["lines"] for u in ln["units"]]
        self.assertEqual(starts, [0.5, 1.0, 1.5, 3.5, 4.0])
        self.assertEqual(k["by"], "beats")
        k2 = _kinetic.schedule(caps, [], self.BEATS, "beats", 2, 10.0)
        self.assertEqual([u["start"] for u in k2["lines"][0]["units"]], [0.5, 1.5, 2.5])
        self.assertEqual(_kinetic.validate(k, 2), [])

    def test_words_mode_uses_the_engine_times(self):
        caps = [{"start": 0.3, "end": 2.0, "text": "Hello there"}]
        words = [{"start": 0.31, "end": 0.8, "text": "Hello"}, {"start": 0.9, "end": 1.6, "text": " there"}]
        k = _kinetic.schedule(caps, words, None, "auto")
        self.assertEqual(k["by"], "words")
        self.assertEqual(k["lines"][0]["units"], [{"text": "Hello", "gap": False, "start": 0.31},
                                                  {"text": "there", "gap": True, "start": 0.9}])

    def test_no_measurement_no_schedule(self):
        caps = [{"start": 0.0, "end": 2.0, "text": "a b"}]
        for beats, timing in ((None, "beats"), ({**self.BEATS, "usable": False}, "auto"), (self.BEATS, "words")):
            with self.subTest(timing=timing):
                with self.assertRaises(_kinetic.KineticError):
                    _kinetic.schedule(caps, [], beats, timing)
        with self.assertRaises(_kinetic.KineticError):
            _kinetic.schedule([], [], self.BEATS, "beats")

    def test_lines_never_overlap(self):
        caps = [{"start": 0.0, "end": 1.0, "text": "a b c d e"}, {"start": 1.0, "end": 4.0, "text": "f"}]
        k = _kinetic.schedule(caps, [], self.BEATS, "beats")
        self.assertLessEqual(k["lines"][0]["end"], k["lines"][1]["start"])
        self.assertTrue(any("past its end" in w for w in k["warnings"]))


class VisualizerLoop(unittest.TestCase):
    """loopBars: whole measured bars, the seam halfway between two beats (src/timeline.ts visualizerRange)."""

    def tl(self, n, step=0.5, usable=True):
        return timeline(beats={"times": [round(0.1 + i * step, 3) for i in range(n)], "tempo_bpm": 120.0,
                               "confidence": 0.9, "usable": usable})

    def test_range(self):
        t = self.tl(14)                       # 14 beats: 3 bars of 4 need 14 (one more on each side)
        self.assertEqual(_common.loop_range(t, {"loopBars": 0}), (_common.sec_to_frames(0.35, 30), 180, 3))
        self.assertEqual(_common.loop_range(t, {"loopBars": 1})[1:], (60, 1))
        self.assertEqual(_common.loop_range(t, {"loopBars": 0, "beatsPerBar": 3})[2], 4)
        self.assertIsNone(_common.loop_range(t, {}))
        self.assertEqual(_common.expected_frames("Visualizer", t, {"loopBars": 2}), 120)
        self.assertEqual(_common.expected_frames("Visualizer", t), 240)

    def test_refused_without_enough_measured_beats(self):
        for t, o in ((self.tl(5), {"loopBars": 0}), (self.tl(14), {"loopBars": 4}), (self.tl(14, usable=False),
                                                                                     {"loopBars": 0})):
            with self.assertRaises(SystemExit):
                _common.loop_range(t, o)

    def test_options(self):
        self.assertEqual(_common.validate_options({"visualizer": "radial", "visualizerBars": 64, "loopBars": None,
                                                   "beatsPerBar": 3}), [])
        for bad in ({"visualizer": "dots"}, {"visualizerBars": 4}, {"loopBars": -1}, {"beatsPerBar": 0}):
            self.assertTrue(_common.validate_options(bad), bad)


class StylesAndLayers(unittest.TestCase):
    def test_styles_are_valid_option_bundles(self):
        self.assertEqual(tuple(_looks.STYLES), _common.STYLE_NAMES)
        for name, opts in _looks.STYLES.items():
            with self.subTest(style=name):
                self.assertEqual(_common.validate_options(opts), [])

    def test_brand_wins_over_the_style_and_options_over_both(self):
        d = tmp_dir(self, "rfs-style-")
        brand = d / "brand.json"
        brand.write_text('{"colors": {"primary": "#123456"}}', encoding="utf-8")
        opts = d / "o.json"
        opts.write_text('{"captionSize": 0.07}', encoding="utf-8")
        a = argparse.Namespace(options=str(opts), style="swiss", brand=str(brand), font_file=None)
        look = _common.load_look(a)
        self.assertEqual(look["accent"], "#123456")                    # brand over style
        self.assertEqual(look["captionSize"], 0.07)                    # options over style
        self.assertEqual(look["background"], _looks.STYLES["swiss"]["background"])   # style where nothing else says

    def test_layer_groups_match_the_compositions(self):
        comps = ROOT / "templates" / "remotion-project" / "src" / "compositions"
        for comp, groups in _looks.LAYER_GROUPS.items():
            src = (comps / f"{comp}.tsx").read_text(encoding="utf-8")
            for g in groups:
                self.assertIn(f'showLayer(props, "{g}")', src, (comp, g))
        t = timeline(captions=[{"start": 0.3, "end": 2.8, "text": "a"}, {"start": 2.8, "end": 4.0, "text": "b"}])
        self.assertEqual(_looks.group_intervals("Captioned", "captions", t), [(9, 120)])
        self.assertEqual(_looks.group_intervals("Titled", "lowerThirds", t,
                                                {"lowerThirds": [{"text": "N", "start": 1, "end": 2}]}), [(30, 60)])
        self.assertEqual(_looks.group_intervals("Titled", "chapters", t), [])


class Captions(unittest.TestCase):
    def test_srt_multiline_and_tags(self):
        cues = _captions.parse_srt_or_vtt(
            "1\n00:00:00,300 --> 00:00:02,800\n<i>Hello</i>\nsecond line\n\n2\n00:00:03,000 --> 00:00:04,000\nnext\n")
        self.assertEqual(cues[0], {"start": 0.3, "end": 2.8, "text": "Hello\nsecond line"})
        self.assertEqual(len(cues), 2)

    def test_vtt_with_header_and_short_timestamps(self):
        cues = _captions.parse_srt_or_vtt("WEBVTT\n\nNOTE skip me\n\n00:01.500 --> 00:03.000 align:center\n<v Host>Hi</v>\n")
        self.assertEqual(cues, [{"start": 1.5, "end": 3.0, "text": "Hi"}])

    def test_text_is_never_rewritten(self):
        text = "長い字幕の文章は書いたとおりに残す、絶対に要約しない。"
        cues = _captions.parse_json_cues('[{"start": 0, "end": 1, "text": "%s"}]' % text)
        self.assertEqual(cues[0]["text"], text)

    def test_bad_cue_rejected(self):
        with self.assertRaises(_captions.CaptionError):
            _captions.parse_srt_or_vtt("1\n00:00:05,000 --> 00:00:04,000\nbackwards\n")
        with self.assertRaises(_captions.CaptionError):
            _captions.parse_json_cues('[{"start": 2, "end": 1, "text": "x"}]')


class Words(unittest.TestCase):
    WHISPER = ('{"segments": [{"words": [{"word": " Hello", "start": 0.0, "end": 0.4}, {"word": " there.", "start": 0.4, '
               '"end": 0.9}]}, {"words": [{"word": " Next", "start": 2.0, "end": 2.3}, {"word": " part", "start": 2.3, "end": 2.7}]}]}')

    def test_whisper_layout_keeps_engine_spacing(self):
        words = _captions.parse_words(self.WHISPER)
        self.assertEqual([w["text"] for w in words], [" Hello", " there.", " Next", " part"])

    def test_plain_list_and_text_key(self):
        words = _captions.parse_words('[{"text": "これは", "start": 1, "end": 1.4}, {"text": "字幕", "start": 1.4, "end": 2}]')
        self.assertEqual("".join(w["text"] for w in words), "これは字幕")

    def test_grouping_is_mechanical_and_lossless(self):
        words = _captions.parse_words(self.WHISPER)
        cues = _captions.cues_from_words(words)
        self.assertEqual([c["text"] for c in cues], ["Hello there.", "Next part"])  # split at the 1.1 s pause
        self.assertEqual("".join(c["text"] for c in cues).replace(" ", ""),
                         "".join(w["text"] for w in words).replace(" ", ""))

    def test_no_words_is_an_error(self):
        with self.assertRaises(_captions.CaptionError):
            _captions.parse_words('{"segments": [{"text": "no word timestamps"}]}')


class Transcript(unittest.TestCase):
    """--words with a transcription-skill transcript (tests/fixtures/transcript.json)."""

    def setUp(self):
        import json
        self.json = json
        self.doc = json.loads((ROOT / "tests" / "fixtures" / "transcript.json").read_text(encoding="utf-8"))

    def test_fixture_is_valid_and_read_as_transcript(self):
        self.assertEqual(_captions.validate_transcript(self.doc), [])
        r = _captions.read_word_timings(ROOT / "tests" / "fixtures" / "transcript.json")
        self.assertIsNotNone(r["cues"])

    def test_times_are_never_invented(self):
        r = _captions.parse_transcript(self.doc)
        given = {(w["start"], w["end"]) for seg in self.doc["segments"] for w in seg["words"] or []}
        self.assertEqual({(w["start"], w["end"]) for w in r["words"]}, given)
        bounds = {t for seg in self.doc["segments"] for t in (seg["start"], seg["end"])} | {t for p in given for t in p}
        for c in r["cues"]:
            self.assertIn(c["start"], bounds)
            self.assertIn(c["end"], bounds)

    def test_japanese_without_spaces_and_english_spacing_from_raw_text(self):
        r = _captions.parse_transcript(self.doc)
        self.assertEqual("".join(w["text"] for w in r["words"][:6]), "本日の講演を始めます。")
        self.assertEqual([w["text"] for w in r["words"][6:8]], [" Welcome", " to"])
        # cues joined back give each segment's text exactly: nothing added, dropped or reworded
        self.assertEqual([c["text"] for c in r["cues"]][:2], [s["text"] for s in self.doc["segments"][:2]])
        self.assertEqual(" ".join(c["text"] for c in r["cues"][2:]), self.doc["segments"][2]["text"])

    def test_segment_without_word_timings_is_one_plain_cue(self):
        r = _captions.parse_transcript(self.doc)
        self.assertIn({"start": 3.2, "end": 4.5, "text": "Inside the silence."}, r["cues"])
        self.assertFalse(any(3.2 <= w["start"] < 4.5 for w in r["words"]))

    def test_words_that_do_not_spell_the_text_are_not_trusted(self):
        self.doc["segments"][0]["words"][2]["text"] = "公園"
        r = _captions.parse_transcript(self.doc)
        self.assertEqual(r["cues"][0], {"start": 0.3, "end": 2.8, "text": "本日の講演を始めます。"})
        self.assertFalse(any(w["start"] < 2.8 for w in r["words"]))
        self.assertTrue(any("do not spell" in w for w in r["warnings"]))

    def test_unknown_versions_are_refused(self):
        for schema in ("transcription-skill/transcript/0.2", "transcription-skill/transcript/1.0",
                       "transcription-skill/speech-event/0.1", "something/else", None):
            with self.subTest(schema=schema):
                with self.assertRaisesRegex(_captions.CaptionError, "unsupported transcript schema"):
                    _captions.parse_transcript(dict(self.doc, schema=schema))

    def test_contract_violations_are_refused(self):
        def broken(fn):
            doc = self.json.loads(self.json.dumps(self.doc))
            fn(doc)
            return doc
        cases = {
            "missing field": lambda d: d.pop("source"),
            "word missing confidence": lambda d: d["segments"][0]["words"][0].pop("confidence"),
            "backwards word": lambda d: d["segments"][0]["words"][1].update(start=0.9, end=0.8),
            "word outside segment": lambda d: d["segments"][0]["words"][-1].update(end=3.0),
            "overlapping segments": lambda d: d["segments"][1].update(start=2.0),
            "segment past the end": lambda d: d["segments"][2].update(end=9.0),
            "NaN time": lambda d: d["segments"][0].update(start=float("nan")),
            "bool time": lambda d: d["segments"][0]["words"][0].update(start=True),
            "confidence > 1": lambda d: d["segments"][0].update(confidence=1.5),
            "bad fingerprint": lambda d: d["source"].update(fingerprint="md5:00"),
            "duration mismatch": lambda d: d["source"].update(media_duration=9.0),
            "other producer": lambda d: d["provenance"].update(skill="another-skill"),
        }
        for name, fn in cases.items():
            with self.subTest(name):
                with self.assertRaises(_captions.CaptionError):
                    _captions.parse_transcript(broken(fn))

    def test_no_segments_is_an_error(self):
        with self.assertRaisesRegex(_captions.CaptionError, "no speech"):
            _captions.parse_transcript(dict(self.doc, segments=[]))

    def test_whisper_json_still_read_as_before(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="rfs-") as d:
            f = Path(d) / "whisper.json"
            f.write_text(Words.WHISPER, encoding="utf-8")
            r = _captions.read_word_timings(f)
        self.assertIsNone(r["cues"])   # grouped later, only without --captions -- as before
        self.assertEqual(r["words"], _captions.parse_words(Words.WHISPER))


class Frames(unittest.TestCase):
    def test_round_half_up_like_javascript(self):
        self.assertEqual(_common.sec_to_frames(3.15, 30), 95)   # 94.5 -> 95 (Python round() would give 94)
        self.assertEqual(_common.sec_to_frames(4.85, 30), 146)  # 145.5 -> 146
        self.assertEqual(_common.sec_to_frames(0, 30), 0)

    def test_expected_frames(self):
        t = timeline()
        self.assertEqual(_common.expected_frames("Captioned", t), 240)
        self.assertEqual(_common.expected_frames("PeakPulse", t), 240)
        self.assertEqual(_common.expected_frames("Jumpcut", t), 95 + (240 - 146))
        self.assertIsNone(_common.expected_frames("MyOwn", t))

    def test_new_compositions(self):
        t = timeline(highlights=[{"start": 1.0, "end": 2.5}, {"start": 5.0, "end": 6.0}])
        self.assertEqual(_common.expected_frames("Titled", t), 240)
        self.assertEqual(_common.expected_frames("BeatMontage", t), 240)
        self.assertEqual(_common.expected_frames("Karaoke", t), 240)
        self.assertEqual(_common.expected_frames("Highlights", t), 45 + 30)
        self.assertEqual(_common.expected_frames("Highlights", timeline()), 240)  # none ranked: whole file

    def test_jumpcut_without_speech_is_whole_file(self):
        self.assertEqual(_common.expected_frames("Jumpcut", timeline(speech=[])), 240)


class Validation(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(_common.validate_timeline(timeline()), [])

    def test_problems(self):
        p = _common.validate_timeline(timeline(schema="x", speech=[[5, 2]]))
        self.assertTrue(any("schema" in s for s in p))
        self.assertTrue(any("speech" in s for s in p))
        bad = timeline()
        bad["source"]["fps"] = 0
        self.assertTrue(any("fps" in s for s in _common.validate_timeline(bad)))


class RemotionErrors(unittest.TestCase):
    def test_extracts_message_and_drops_memory_noise(self):
        log = ("Detected differing memory amounts:\nMemory reported by CGroup: 1 MB\nstack line\n"
               "An error occurred:\n Error  Error: Could not find composition with ID Nope.\n")
        self.assertEqual(_common.remotion_error(log), "Error  Error: Could not find composition with ID Nope.")


class RemotionErrorsWithoutMarker(unittest.TestCase):
    def test_keeps_the_error_line_not_the_stack(self):
        log = ("Error: concurrency is set higher than the amount of CPU cores available. Available CPU cores: 2\n"
               "    at render (/x/render.js:166:40)\n    at cli (/x/index.js:121:39)\n")
        self.assertIn("concurrency is set higher", _common.remotion_error(log))
        self.assertNotIn("render.js", _common.remotion_error(log))


class RenderCommand(unittest.TestCase):
    def ns(self, **kw):
        base = dict(codec="h264", crf=None, frames=None, fast=False, concurrency="100%")
        base.update(kw)
        return argparse.Namespace(**base)

    def test_fast_preview(self):
        cmd = render.remotion_render_cmd(Path("/p"), "Jumpcut", Path("/o.mp4"), Path("/p/.rfs/x.json"), self.ns(fast=True))
        self.assertIn("--scale=0.5", cmd)
        self.assertIn("--crf=28", cmd)
        self.assertEqual(cmd[1:5], ["render", "src/index.ts", "Jumpcut", str(Path("/o.mp4"))])

    def test_prores(self):
        cmd = render.remotion_render_cmd(Path("/p"), "Captioned", Path("/o.mov"), Path("/x.json"), self.ns(codec="prores", crf=10))
        self.assertIn("--prores-profile=hq", cmd)
        self.assertFalse(any(c.startswith("--crf") for c in cmd))


class Verify(unittest.TestCase):
    def probe(self, nb=240, w=1280, h=720, fps=30.0, audio=True, duration=8.02):
        return {"duration": duration, "video": {"width": w, "height": h, "fps": fps, "nb_frames": nb},
                "audio": {"codec": "aac"} if audio else None}

    def test_pass(self):
        ok, rows = render.verify(self.probe(), timeline(), "Captioned", None, False)
        self.assertTrue(ok, rows)

    def test_frame_mismatch_fails(self):
        ok, rows = render.verify(self.probe(nb=239), timeline(), "Captioned", None, False)
        self.assertFalse(ok)
        self.assertEqual([r["check"] for r in rows if r["status"] == "FAIL"], ["frames"])

    def test_fast_is_half_size_and_frame_range(self):
        ok, rows = render.verify(self.probe(nb=90, w=640, h=360), timeline(), "Jumpcut", (0, 89), True)
        self.assertTrue(ok, rows)

    def test_missing_audio_fails(self):
        ok, _ = render.verify(self.probe(audio=False), timeline(), "PeakPulse", None, False)
        self.assertFalse(ok)

    def test_custom_composition_reports_info(self):
        ok, rows = render.verify(self.probe(nb=10), timeline(), "Custom", None, False)
        self.assertTrue(ok)
        self.assertIn("INFO", [r["status"] for r in rows])


class OutputFrame(unittest.TestCase):
    def test_source_shape_is_none(self):
        self.assertIsNone(_common.output_frame(timeline(), None, None, None))
        self.assertIsNone(_common.output_frame(timeline(), "source", None, "contain"))

    def test_portrait_keeps_short_side_and_blurs(self):
        self.assertEqual(_common.output_frame(timeline(), "9:16", None, None),
                         {"width": 720, "height": 1280, "fit": "blur"})

    def test_explicit_width_and_even_sizes(self):
        f = _common.output_frame(timeline(), "4:5", 1081, "cover")
        self.assertEqual((f["width"] % 2, f["height"] % 2), (0, 0))
        self.assertEqual(f["fit"], "cover")
        self.assertEqual(_common.output_frame(timeline(), "1:1", None, None)["width"], 720)

    def test_landscape_from_portrait_source(self):
        t = timeline()
        t["source"].update(width=1080, height=1920)
        self.assertEqual(_common.output_frame(t, "16:9", None, None), {"width": 1920, "height": 1080, "fit": "blur"})

    def test_verify_uses_the_output_frame(self):
        frame = {"width": 720, "height": 1280, "fit": "blur"}
        probe = {"duration": 8.0, "video": {"width": 720, "height": 1280, "fps": 30.0, "nb_frames": 240},
                 "audio": {"codec": "aac"}}
        ok, rows = render.verify(probe, timeline(), "Captioned", None, False, frame)
        self.assertTrue(ok, rows)


class Options(unittest.TestCase):
    def test_valid(self):
        ok = {"accent": "#fff", "captionMargin": None, "lowerThirds": [{"text": "A", "sub": "B", "start": 1, "end": 2}],
              "sceneTitles": ["x"], "driver": "beats", "beatsPerCut": 2, "title": None, "progressBar": False}
        self.assertEqual(_common.validate_options(ok), [])

    def test_typos_and_bad_values_are_refused(self):
        p = _common.validate_options({"acent": "#fff", "driver": "loud", "beatsPerCut": 0, "pulse": True,
                                      "lowerThirds": [{"text": "A", "start": 3, "end": 2}]})
        joined = " | ".join(p)
        for word in ("acent", "driver", "beatsPerCut", "pulse", "lowerThirds[0]"):
            self.assertIn(word, joined)

    def test_matches_typescript_options(self):
        ts = (ROOT / "templates" / "remotion-project" / "src" / "timeline.ts").read_text(encoding="utf-8")
        block = ts.split("export const DEFAULT_OPTIONS: Options = {")[1].split("};")[0]
        keys = {line.split(":")[0].strip() for line in block.splitlines() if ":" in line}
        self.assertEqual(keys, set(_common._OPTION_TYPES))


class Fonts(unittest.TestCase):
    def test_caption_script(self):
        cs = _common.caption_script
        self.assertEqual(cs([{"text": "これは字幕"}]), "ja")
        self.assertEqual(cs([{"text": "자막입니다"}]), "ko")
        self.assertEqual(cs([{"text": "漢字のみ"}]), "ja")
        self.assertIsNone(cs([{"text": "Plain English"}]))
        self.assertIsNone(cs([]))


class TemplateParity(unittest.TestCase):
    """The TypeScript duration rules must stay the same as expected_frames()."""

    def test_typescript_uses_the_same_rules(self):
        ts = (ROOT / "templates" / "remotion-project" / "src" / "timeline.ts").read_text(encoding="utf-8")
        self.assertIn("Math.round(seconds * fps)", ts)
        self.assertIn("Math.max(1, secToFrames(e, fps) - secToFrames(s, fps))", ts)
        root = (ROOT / "templates" / "remotion-project" / "src" / "Root.tsx").read_text(encoding="utf-8")
        for comp in _common.BUILTIN_COMPOSITIONS:
            self.assertIn(f'id="{comp}"', root)


class Brand(unittest.TestCase):
    def setUp(self):
        self.d = tmp_dir(self, "rfs-brand-")
        (self.d / "fonts").mkdir()
        (self.d / "fonts" / "House.ttf").write_bytes(b"\0")

    def write(self, data):
        p = self.d / "brand.json"
        p.write_text(__import__("json").dumps(data), encoding="utf-8")
        return str(p)

    def test_only_what_the_file_states(self):
        opts, ff, notes = _common.brand_look(self.write({
            "colors": {"primary": "E53935", "text": "#f5f5f5"}, "font": "House Sans",
            "font_file": "fonts/House.ttf", "logo": "logo.png",
            "styles": {"caption": {"colour": "0xFFEE00", "size": 30}}}))
        self.assertEqual(opts["accent"], "#E53935")
        self.assertEqual(opts["textColor"], "#FFEE00")  # the caption colour wins over colors.text
        self.assertTrue(opts["fontFamily"].startswith("'House Sans', 'Noto Sans JP'"))
        self.assertEqual(ff, str((self.d / "fonts" / "House.ttf").resolve()))
        self.assertTrue(any("logo" in n for n in notes) and any("size" in n for n in notes))
        self.assertEqual(_common.validate_options(opts), [])
        self.assertEqual(_common.brand_look(self.write({"loudness": {"lufs": -16}}))[0], {})

    def test_options_win_and_font_file_flag_wins(self):
        a = argparse.Namespace(options=None, brand=self.write({"colors": {"primary": "112233"},
                                                                 "font_file": "fonts/House.ttf"}),
                               font_file="/explicit.ttf")
        opt = self.d / "o.json"
        opt.write_text('{"accent": "#000000"}', encoding="utf-8")
        a.options = str(opt)
        self.assertEqual(_common.load_look(a)["accent"], "#000000")
        self.assertEqual(a.font_file, "/explicit.ttf")

    def test_bad_colour_is_refused(self):
        with self.assertRaises(SystemExit):
            _common.brand_look(self.write({"colors": {"primary": "red"}}))

    def test_font_stack_matches_typescript(self):
        ts = (Path(__file__).resolve().parent.parent / "templates/remotion-project/src/timeline.ts").read_text()
        self.assertIn(f'fontFamily: "{_common.DEFAULT_FONT_STACK}",', ts)


class PipOptions(unittest.TestCase):
    def test_valid_and_refused(self):
        self.assertEqual(_common.validate_options({"pipCorner": "top-left", "pipSize": 0.2, "pipShape": "circle",
                                                   "pipAudio": True}), [])
        for bad in ({"pipCorner": "middle"}, {"pipShape": "square"}, {"pipSize": 0.9}, {"pipAudio": "yes"}):
            with self.subTest(bad=bad):
                self.assertTrue(_common.validate_options(bad))

    def test_pip_is_full_length(self):
        t = {"source": {"fps": 30.0, "duration": 10.0}}
        self.assertEqual(_common.expected_frames("Pip", t), 300)

    def test_timeline_pip_shape_is_checked(self):
        base = {"schema": _common.TIMELINE_SCHEMA, "source": {"duration": 1, "fps": 30, "width": 2, "height": 2}}
        self.assertEqual(_common.validate_timeline({**base, "pip": None}), [])
        self.assertTrue(_common.validate_timeline({**base, "pip": {"offset": "x"}}))


class EmphasisWords(unittest.TestCase):
    """analyze.py --emphasis: the caller's words placed on the caption's own timed words."""

    def setUp(self):
        import json
        self.json = json
        doc = json.loads((ROOT / "tests" / "fixtures" / "transcript.json").read_text(encoding="utf-8"))
        r = _captions.parse_transcript(doc)
        self.cues, self.words = r["cues"], r["words"]

    def resolve(self, entries, auto=()):
        return _captions.resolve_emphasis(self.cues, self.words,
                                          _captions.read_emphasis(self.json.dumps(entries)) if entries else [],
                                          list(auto))

    def test_three_words_at_their_word_times(self):
        out, _ = self.resolve(["講演", {"text": "first", "style": "box"}, {"text": "thanks", "at": 7.3, "style": "color"}])
        self.assertEqual([(e["start"], e["end"], e["text"], e["style"], e["cue"], e["span"]) for e in out],
                         [(0.86, 1.4, "講演", None, 0, [3, 5]), (5.9, 6.3, "first", "box", 2, [15, 20]),
                          (7.2, 7.6, "Thanks", "color", 3, [0, 6])])
        # the text is the caption's own (its case), and the trailing full stop stays outside the emphasis
        self.assertEqual(out[2]["words"], [11, 11])
        t = timeline(captions=self.cues, words=self.words, emphasis=out)
        self.assertEqual(_common.validate_timeline(t), [])

    def test_a_phrase_over_several_words(self):
        out, _ = self.resolve(["the first session"])
        self.assertEqual((out[0]["start"], out[0]["end"], out[0]["text"], out[0]["words"]),
                         (5.74, 6.4, "the first session", [8, 10]))

    def test_a_word_not_in_the_cue_is_refused(self):
        for bad, why in ((["second"], "not a whole word of any caption cue"),
                         ([{"text": "first", "at": 7.3}], "not a whole word of the cue at 7.3 s"),
                         (["講"], "not a whole word"),            # part of 講演, not a word of its own
                         (["firs"], "not a whole word"),
                         ([{"text": "first", "at": 3.0}], "no caption cue shows at 3 s"),
                         (["silence"], "has no word timings"),     # in a cue, but that cue was not timed
                         (["first", "first session"], "overlaps")):
            with self.subTest(bad=bad), self.assertRaises(_captions.CaptionError) as cm:
                self.resolve(bad)
            self.assertIn(why, str(cm.exception))

    def test_the_caption_text_is_what_is_marked(self):
        # captions and word timings given separately: the cue's own text wins and must agree
        words = [{"start": 0.0, "end": 0.5, "text": "Hello"}, {"start": 0.5, "end": 1.0, "text": " foot"},
                 {"start": 1.0, "end": 1.5, "text": " world!"}]
        cues = [{"start": 0.0, "end": 1.5, "text": "Hello, football world!"}]
        out, _ = _captions.resolve_emphasis(cues, words, [{"text": "WORLD", "at": None, "style": None}], [])
        self.assertEqual((out[0]["text"], out[0]["span"], out[0]["words"]), ("world", [16, 21], [2, 2]))
        with self.assertRaises(_captions.CaptionError) as cm:
            _captions.resolve_emphasis(cues, words, [{"text": "foot", "at": None, "style": None}], [])
        self.assertIn("disagree", str(cm.exception))

    def test_auto_marks_only_the_qualifying_occurrence(self):
        words = [{"start": 0.0, "end": 0.3, "text": "We"}, {"start": 0.3, "end": 0.6, "text": " met"},
                 {"start": 0.6, "end": 0.9, "text": " Mira."}, {"start": 0.9, "end": 1.2, "text": " Mira"},
                 {"start": 1.2, "end": 1.5, "text": " left."}]
        cues = [{"start": 0.0, "end": 1.5, "text": "We met Mira. Mira left."}]
        out, _ = _captions.resolve_emphasis(cues, words, [], ["names"])
        self.assertEqual([(e["span"], e["words"]) for e in out], [([7, 11], [2, 2])])

    def test_needs_word_timings(self):
        with self.assertRaises(_captions.CaptionError):
            _captions.resolve_emphasis(self.cues, [], [{"text": "first", "at": None, "style": None}], [])

    def test_bad_files_are_refused(self):
        for bad in ("[]", '[{"text": ""}]', '[{"text": "a", "style": "glow"}]', '[{"text": "a", "colour": 1}]',
                    '[{"text": "a", "at": "soon"}]', '{"x": 1}'):
            with self.subTest(bad=bad), self.assertRaises(_captions.CaptionError):
                _captions.read_emphasis(bad)

    def test_auto_numbers_and_names_come_from_the_captions(self):
        words = [{"start": 0.0, "end": 0.4, "text": "We"}, {"start": 0.4, "end": 0.8, "text": " met"},
                 {"start": 0.8, "end": 1.2, "text": " Mira"}, {"start": 1.2, "end": 1.6, "text": " 42"},
                 {"start": 1.6, "end": 2.0, "text": " times."}, {"start": 2.0, "end": 2.4, "text": " Then"},
                 {"start": 3.0, "end": 3.5, "text": "サクラ"}, {"start": 3.5, "end": 3.8, "text": "は"},
                 {"start": 3.8, "end": 4.2, "text": "３回"}]
        cues = [{"start": 0.0, "end": 2.4, "text": "We met Mira 42 times. Then"},
                {"start": 3.0, "end": 4.2, "text": "サクラは３回"}]
        out, warn = _captions.resolve_emphasis(cues, words, [], ["numbers", "names"])
        self.assertEqual([(e["text"], e["by"]) for e in out],
                         [("Mira", "names"), ("42", "numbers"), ("サクラ", "names"), ("３回", "numbers")])
        self.assertEqual(warn, [])   # "We" opens the cue and "Then" a sentence: not names
        with self.assertRaises(_captions.CaptionError):
            _captions.resolve_emphasis(cues, words, [], ["nouns"])

    def test_options_and_parity(self):
        ok = {"emphasisStyle": "box", "bubbles": [{"text": "Hi!", "start": 1, "end": 2, "side": "right"}],
              "comments": [{"text": "Nice", "author": "Pat", "start": 1, "end": 3}]}
        self.assertEqual(_common.validate_options(ok), [])
        for bad in ({"emphasisStyle": "glow"}, {"bubbles": [{"text": "", "start": 1, "end": 2}]},
                    {"bubbles": [{"text": "a", "start": 2, "end": 1}]}, {"bubbles": [{"text": "a", "start": 1, "end": 2,
                                                                                         "side": "up"}]},
                    {"comments": [{"text": "a", "start": 1, "end": 2, "author": 3}]},
                    {"comments": [{"text": "a", "start": 1, "end": 2, "likes": 3}]}):
            with self.subTest(bad=bad):
                self.assertTrue(_common.validate_options(bad))
        self.assertEqual(_common.expected_frames("Emphasis", timeline()), 240)
        self.assertIn("Emphasis", _common.BUILTIN_COMPOSITIONS)
        good = {"start": 0.86, "end": 1.4, "text": "講演", "cue": 0, "span": [3, 5], "words": [2, 2], "style": None}
        self.assertEqual(_common.validate_timeline(timeline(captions=self.cues, words=self.words, emphasis=[good])), [])
        for over in ({"cue": 9}, {"words": None}, {"span": [0, 2]}, {"words": [2, 99]}, {"end": float("inf")}):
            with self.subTest(over=over):
                bad = timeline(captions=self.cues, words=self.words, emphasis=[{**good, **over}])
                self.assertTrue(any("emphasis[0]" in p for p in _common.validate_timeline(bad)))
        self.assertTrue(_common.validate_timeline(timeline(emphasis=1)))           # an error, not a TypeError
        for bad in ({"bubbles": 1}, {"comments": True},
                    {"bubbles": [{"text": "a", "start": 1, "end": float("inf")}]}):
            with self.subTest(bad=bad):
                self.assertTrue(_common.validate_options(bad))


class Chapters(unittest.TestCase):
    def test_youtube_format_kept_as_written(self):
        ch = _captions.parse_chapters("0:00 Intro\n1:05 - Setup and tools\n# comment\n\n1:02:03.5 Q&A\n", 4000)
        self.assertEqual([(c["start"], c["title"]) for c in ch], [(0, "Intro"), (65, "Setup and tools"), (3723.5, "Q&A")])
        self.assertEqual([c["end"] for c in ch], [65, 3723.5, 4000])

    def test_refusals(self):
        for text in ("0:00\n", "1:00 B\n0:30 A\n", "0:00 A\n99:00 B\n", "x Intro\n", "", "1:2:3:4 A\n"):
            with self.subTest(text=text), self.assertRaises(_captions.CaptionError):
                _captions.parse_chapters(text, 600)

    def test_youtube_rules_are_warnings(self):
        ok = _captions.parse_chapters("0:00 A\n0:10 B\n0:20 C\n", 30)
        self.assertEqual(_captions.youtube_chapter_warnings(ok), [])
        bad = _captions.parse_chapters("0:05 A\n0:09 B\n", 30)
        w = " ".join(_captions.youtube_chapter_warnings(bad))
        self.assertIn("0:00", w)
        self.assertIn("three", w)
        self.assertIn("10 s", w)

    def test_option_and_parity(self):
        self.assertEqual(_common.validate_options({"chapterSeconds": 3}), [])
        self.assertTrue(_common.validate_options({"chapterSeconds": -1}))
        ts = (Path(__file__).resolve().parent.parent / "templates/remotion-project/src/timeline.ts").read_text()
        self.assertIn(f"chapterSeconds: {_sparse.CHAPTER_SECONDS:g},", ts)


class Sparse(unittest.TestCase):
    T = {"source": {"fps": 30.0, "duration": 60.0},
         "captions": [{"start": 1, "end": 3, "text": "a"}, {"start": 3.5, "end": 5, "text": "b"},
                      {"start": 30, "end": 32, "text": "c"}],
         "words": [{"start": 1.01, "end": 1.4, "text": " a"}, {"start": 29.99, "end": 30.6, "text": " c"}],
         "scenes": [{"start": 0, "end": 60}], "peaks": [{"time": 10, "rms": 0.5}]}

    def test_close_cues_share_a_stretch(self):
        self.assertEqual(_sparse.caption_stretches(self.T, 2.0), [(30, 150), (900, 960)])
        self.assertEqual(_sparse.caption_stretches(self.T, 0.0), [(30, 90), (105, 150), (900, 960)])

    def test_packed_back_to_back_with_one_blank_frame(self):
        packed, _, layout = _sparse.pack(self.T, _sparse.caption_stretches(self.T, 2.0))
        self.assertEqual(layout, [(0, 120, 30), (121, 60, 900)])
        self.assertEqual(_sparse.packed_frames(layout), 181)
        self.assertEqual(_common.sec_to_frames(packed["source"]["duration"], 30.0), 181)
        self.assertEqual([_common.sec_to_frames(c["start"], 30.0) for c in packed["captions"]], [0, 75, 121])
        self.assertEqual(packed["scenes"], [])
        self.assertEqual(packed["peaks"], [])

    def test_shift_is_whole_frames_so_sub_frame_word_times_survive(self):
        packed, _, _ = _sparse.pack(self.T, _sparse.caption_stretches(self.T, 2.0))
        w0, w1 = packed["words"]
        self.assertAlmostEqual(w0["start"] * 30, 1.01 * 30 - 30, places=6)
        # a word starting just before its cue still goes with it (Karaoke assigns words by midpoint)
        self.assertAlmostEqual(w1["start"] * 30, 29.99 * 30 - (900 - 121), places=6)

    def test_place_ranges_sit_half_a_frame_inside(self):
        _, _, layout = _sparse.pack(self.T, _sparse.caption_stretches(self.T, 2.0))
        self.assertEqual(_sparse.place_args(layout, 30.0),
                         ["--place", "0.000000-3.983333@1.000000", "--place", "4.016667-6.016667@30.000000"])

    def test_titled_moves_lower_thirds_and_titled_scene_cards(self):
        t = {"source": {"fps": 30.0, "duration": 60.0}, "captions": [],
             "scenes": [{"start": 0, "end": 20}, {"start": 20, "end": 21}, {"start": 21, "end": 60}]}
        o = {"sceneTitles": ["", "Part two", "Part three"],
             "lowerThirds": [{"text": "Name", "sub": "Role", "start": 40, "end": 44}]}
        spans = _sparse.plan_stretches("Titled", t, o, 0.0)
        # scene 2: 1 s scene -> 1 s card, touching scene 3's card (capped at 2.5 s); the lower third;
        # scene 1 has no title and draws nothing
        self.assertEqual(spans, [(600, 705), (1200, 1320)])
        spans = _sparse.plan_stretches("Titled", t, o, 2.0)
        self.assertEqual(spans, [(600, 705), (1200, 1320)])
        tl, opts, layout = _sparse.pack(t, spans, o)
        self.assertEqual(layout, [(0, 105, 600), (106, 120, 1200)])
        self.assertEqual(len(tl["scenes"]), 3)  # matched to sceneTitles by index
        self.assertEqual([_common.sec_to_frames(x, 30.0) for x in (tl["scenes"][1]["start"], tl["scenes"][1]["end"])], [0, 30])
        self.assertEqual([_common.sec_to_frames(x, 30.0) for x in (tl["scenes"][2]["start"], tl["scenes"][2]["end"])], [30, 105])
        self.assertEqual(_common.sec_to_frames(opts["lowerThirds"][0]["start"], 30.0), 106)
        self.assertEqual(opts["lowerThirds"][0]["text"], "Name")
        self.assertEqual(o["lowerThirds"][0]["start"], 40)  # the caller's options are not changed

    def test_chapter_cards_are_drawn_and_moved(self):
        t = {"source": {"fps": 30.0, "duration": 100.0}, "captions": [], "scenes": [],
             "chapters": [{"start": 0, "end": 2, "title": "A"}, {"start": 2, "end": 50, "title": "B"},
                          {"start": 50, "end": 100, "title": "C"}]}
        spans = _sparse.plan_stretches("Titled", t, {}, 0.0)
        self.assertEqual(spans, [(0, 180), (1500, 1620)])  # A (2 s) touches B's 4 s card
        tl, _, layout = _sparse.pack(t, spans, {})
        self.assertEqual([_common.sec_to_frames(c["start"], 30.0) for c in tl["chapters"]], [0, 60, 181])
        self.assertEqual([_common.sec_to_frames(c["end"], 30.0) for c in tl["chapters"]], [60, 180, 301])
        self.assertEqual([c["title"] for c in tl["chapters"]], ["A", "B", "C"])
        self.assertEqual(_sparse.plan_stretches("Titled", t, {"chapterSeconds": 0}, 0.0), [])

    def test_scene_card_length_matches_titled_tsx(self):
        tsx = (Path(__file__).resolve().parent.parent / "templates/remotion-project/src/compositions/Titled.tsx").read_text()
        self.assertIn(f"Math.round(fps * {_sparse.SCENE_CARD_SECONDS:g})", tsx)

    def test_cue_past_the_end_is_kept_inside(self):
        t = {"source": {"fps": 30.0, "duration": 2.0}, "captions": [{"start": 1.5, "end": 9, "text": "x"}]}
        self.assertEqual(_sparse.caption_stretches(t, 2.0), [(45, 60)])


if __name__ == "__main__":
    unittest.main()


class Conform(unittest.TestCase):
    """VFR / HDR sources are conformed (--conform) or refused; nothing only warns."""

    def probe(self, **video):
        return {"duration": 4.0, "video": {"fps": 30.0, "r_frame_rate": "30/1", "avg_frame_rate": "30/1",
                                           "variable_frame_rate_suspected": False, "hdr": False,
                                           "hdr_signal": False, "bt2020_or_hdr": False, **video}}

    def test_what_needs_conforming(self):
        self.assertEqual(analyze.conform_needs(self.probe()), [])
        self.assertEqual(analyze.conform_needs(self.probe(variable_frame_rate_suspected=True)), ["vfr"])
        for tags in ({"hdr": True, "hdr_signal": True, "bt2020_or_hdr": True},   # PQ / HLG / Dolby Vision
                     {"bt2020_or_hdr": True}):                                    # BT.2020 primaries on SDR
            self.assertEqual(analyze.conform_needs(self.probe(**tags)), ["hdr"])
        both = self.probe(variable_frame_rate_suspected=True, hdr=True, bt2020_or_hdr=True)
        self.assertEqual(analyze.conform_needs(both), ["vfr", "hdr"])
        self.assertEqual(analyze.conform_needs({"audio": {"codec": "aac"}}), [])   # audio only: nothing to draw

    def test_vfr_or_hdr_is_never_only_a_warning(self):
        for tags in ({"variable_frame_rate_suspected": True}, {"hdr": True, "bt2020_or_hdr": True}):
            self.assertEqual(analyze.warnings_for(self.probe(**tags)), [])

    def test_rate_keeps_every_frame(self):
        vfr = {"r_frame_rate": "30/1", "avg_frame_rate": "280/13", "fps": 21.538}
        self.assertEqual(analyze.conform_rate(vfr, None), 30.0)          # the base grid, not the average
        self.assertEqual(analyze.conform_rate(vfr, 25.0), 25.0)          # --conform-fps wins
        self.assertEqual(analyze.conform_rate({"r_frame_rate": "30000/1001", "fps": 29.9}, None), 29.97)
        # a timebase-like base rate (screen recorders) is no frame grid: fall back to the average
        self.assertEqual(analyze.conform_rate({"r_frame_rate": "1000/1", "fps": 29.99}, None), 30.0)
        self.assertEqual(analyze.conform_rate({"r_frame_rate": None, "fps": None}, None), 30.0)

    def test_plan_order_and_outputs(self):
        src, out, tmp = Path("/m/a.mov"), Path("/m/a_conformed.mp4"), Path("/m/.t/cfr.mp4")
        v = {"r_frame_rate": "30/1"}
        self.assertEqual(analyze.conform_plan(src, v, ["vfr"], out, tmp, None),
                         [("vfr", "fit", [str(src), "--fps", "30", "-o", str(out)])])
        self.assertEqual(analyze.conform_plan(src, v, ["hdr"], out, tmp, None),
                         [("hdr", "color", [str(src), "--to-sdr", "-o", str(out)])])
        # VFR first (color.py would otherwise conform to the average rate itself), then one tone map
        self.assertEqual(analyze.conform_plan(src, v, ["vfr", "hdr"], out, tmp, 24.0),
                         [("vfr", "fit", [str(src), "--fps", "24", "-o", str(tmp)]),
                          ("hdr", "color", [str(tmp), "--to-sdr", "-o", str(out)])])
        for _, _, args in analyze.conform_plan(src, v, ["vfr", "hdr"], out, tmp, None):
            self.assertNotEqual(args[0], str(out))   # the original is only ever read


FAKE_JOIN = """import json, sys
a = sys.argv[1:]
if "--duration" in a and a[a.index("--transition") + 1] == "none":   # ffmpeg-skill 4.26+
    print(json.dumps({"status": "failed", "kind": "input", "error": "INVALID_INPUT: --duration is a transition's length, and this join has none"}))
    sys.exit(2)
print(json.dumps({"status": "completed", "argv": a}))
"""


class JoinArgs(unittest.TestCase):
    """--duration is a transition's length: ffmpeg-skill 4.26+ refuses it with --transition none."""
    clips = [Path("a.mp4"), Path("b.mp4")]

    def test_duration_only_with_a_transition(self):
        none = analyze.build_join_args(self.clips, Path("j.mp4"), "none", 0.5, False)
        self.assertNotIn("--duration", none)
        self.assertEqual(none, ["a.mp4", "b.mp4", "-o", "j.mp4", "--transition", "none"])
        fade = analyze.build_join_args(self.clips, Path("j.mp4"), "fade", 0.8, True)
        self.assertEqual(fade[fade.index("--duration") + 1], "0.8")
        self.assertEqual(fade[-1], "--overwrite")

    def test_a_fake_engine_that_refuses_duration_without_a_transition(self):
        d = tmp_dir(self, "rfs-fakejoin-")
        (d / "scripts").mkdir()
        for name in ("probe", "check"):
            (d / "scripts" / f"{name}.py").write_text("", encoding="utf-8")
        (d / "scripts" / "join.py").write_text(FAKE_JOIN, encoding="utf-8")
        old = os.environ.get("FFMPEG_SKILL_DIR")
        os.environ["FFMPEG_SKILL_DIR"] = str(d)
        try:
            for transition in ("none", "fade"):
                with self.subTest(transition=transition):
                    res = _common.ffskill("join", analyze.build_join_args(self.clips, Path("j.mp4"), transition, 0.5, False))
                    self.assertEqual(res["status"], "completed")
                    self.assertEqual("--duration" in res["argv"], transition != "none")
        finally:
            if old is None:
                os.environ.pop("FFMPEG_SKILL_DIR", None)
            else:
                os.environ["FFMPEG_SKILL_DIR"] = old
