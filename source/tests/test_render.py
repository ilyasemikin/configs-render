import contextlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from configs_render.cli import RenderError, main, render, run, write_atomic


class RenderTests(unittest.TestCase):
    def test_utf8_bom_in_structured_templates_is_accepted(self):
        result = render('\ufeff{"value":"${TOKEN}"}', "json", {"TOKEN"}, {"TOKEN": "value"})
        self.assertEqual(json.loads(result), {"value": "value"})
        result = render('\ufeffvalue = "${TOKEN}"', "toml", {"TOKEN"}, {"TOKEN": "value"})
        self.assertEqual(tomllib.loads(result), {"value": "value"})

    def test_json_preserves_values_and_types(self):
        value = 'quote " slash \\ newline\nreturn\rtab\tzero\x00 unicode Привет ${OTHER}'
        template = '{"token":"prefix ${TOKEN}","nested":["$TOKEN",false,12,null],"$TOKEN":"$OTHER"}'
        result = json.loads(render(template, "json", {"TOKEN"}, {"TOKEN": value}))
        self.assertEqual(result, {
            "token": "prefix " + value,
            "nested": [value, False, 12, None],
            "$TOKEN": "$OTHER",
        })

    def test_toml_preserves_special_characters_and_types(self):
        value = 'quote " triple """ literal \' slash \\ newline\nreturn\rtab\tzero\x00 Привет'
        template = '''token = "${TOKEN}"
literal = '$TOKEN'
multiline = """${TOKEN}"""
count = 3
enabled = true
date = 2026-12-26
[nested]
values = ["$TOKEN", "${OTHER}"]
'''
        result = tomllib.loads(render(template, "toml", {"TOKEN"}, {"TOKEN": value}))
        self.assertEqual(result["token"], value)
        self.assertEqual(result["literal"], value)
        self.assertEqual(result["multiline"], value)
        self.assertEqual(result["nested"]["values"], [value, "${OTHER}"])
        self.assertEqual(result["count"], 3)
        self.assertIs(result["enabled"], True)
        self.assertEqual(str(result["date"]), "2026-12-26")

    def test_text_replaces_only_exact_selected_names_once(self):
        template = '${TOKEN} $TOKEN $TOKEN_SUFFIX $runtime ${OTHER} $(date) $$'
        result = render(template, "text", {"TOKEN"}, {"TOKEN": "$runtime ${OTHER}"})
        self.assertEqual(result, '$runtime ${OTHER} $runtime ${OTHER} $TOKEN_SUFFIX $runtime ${OTHER} $(date) $$')

    def test_invalid_structured_templates_do_not_expose_values(self):
        for format_name, template in [
            ("json", '{"secret":"sensitive",}'),
            ("json", '{"a":1,"a":2}'),
            ("json", '{"value":NaN}'),
            ("toml", 'secret = "sensitive'),
        ]:
            with self.subTest(format_name=format_name, template=template):
                with self.assertRaises(RenderError) as error:
                    render(template, format_name, set(), {})
                self.assertNotIn("sensitive", str(error.exception))


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.manifest = self.root / "render.json"
        (self.root / "template.json").write_text('{"value":"${TOKEN}"}', encoding="utf-8")
        self.job = {
            "template": "template.json", "output": "nested/result.json",
            "format": "json", "variables": ["TOKEN"],
        }

    def save(self, jobs=None):
        self.manifest.write_text(json.dumps({"version": 1, "files": jobs or [self.job]}), encoding="utf-8")

    def test_paths_are_relative_to_manifest_and_output_is_private(self):
        self.save()
        run(self.manifest, {"TOKEN": "secret"})
        output = self.root / "nested/result.json"
        self.assertEqual(json.loads(output.read_text()), {"value": "secret"})
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

    def test_missing_and_empty_variables_fail(self):
        self.save()
        for environment, expected in [({}, "missing"), ({"TOKEN": ""}, "empty")]:
            with self.subTest(environment=environment):
                with self.assertRaisesRegex(RenderError, expected):
                    run(self.manifest, environment)
                self.assertFalse((self.root / "nested").exists())

    def test_allow_empty_requires_variable_to_be_present(self):
        self.job["allow_empty"] = ["TOKEN"]
        self.save()
        run(self.manifest, {"TOKEN": ""})
        self.assertEqual(json.loads((self.root / "nested/result.json").read_text()), {"value": ""})
        with self.assertRaisesRegex(RenderError, "missing"):
            run(self.manifest, {})

    def test_all_jobs_are_validated_before_writing(self):
        first_output = self.root / "nested/result.json"
        first_output.parent.mkdir()
        first_output.write_text("original")
        second = dict(self.job, output="second.json", variables=["MISSING"])
        self.save([self.job, second])
        with self.assertRaisesRegex(RenderError, "MISSING"):
            run(self.manifest, {"TOKEN": "new"})
        self.assertEqual(first_output.read_text(), "original")
        self.assertFalse((self.root / "second.json").exists())

    def test_duplicate_outputs_and_template_overwrites_fail(self):
        jobs = [
            [self.job, dict(self.job)],
            [dict(self.job, output="template.json")],
            [dict(self.job, output="render.json")],
        ]
        for value in jobs:
            with self.subTest(jobs=value):
                self.save(value)
                with self.assertRaises(RenderError):
                    run(self.manifest, {"TOKEN": "secret"})

    def test_invalid_manifest_fields_fail(self):
        for changes in [
            {"format": "yaml"}, {"format": []}, {"variables": "TOKEN"},
            {"variables": ["TOKEN", "TOKEN"]}, {"variables": ["INVALID-NAME"]},
            {"allow_empty": ["OTHER"]}, {"output": ""}, {"unknown": True},
        ]:
            with self.subTest(changes=changes):
                self.save([dict(self.job, **changes)])
                with self.assertRaises(RenderError):
                    run(self.manifest, {"TOKEN": "secret"})

    def test_invalid_manifest_structure_fails(self):
        for value in [[], {}, {"version": True, "files": [self.job]},
                      {"version": 2, "files": [self.job]}, {"version": 1, "files": []}]:
            with self.subTest(value=value):
                self.manifest.write_text(json.dumps(value))
                with self.assertRaises(RenderError):
                    run(self.manifest, {})

    def test_failed_replace_preserves_original_and_removes_temporary_file(self):
        target = self.root / "result.json"
        target.write_text("original")
        before = set(self.root.iterdir())
        with patch("configs_render.cli.os.replace", side_effect=OSError("failed")):
            with self.assertRaises(OSError):
                write_atomic(target, "new")
        self.assertEqual(target.read_text(), "original")
        self.assertEqual(set(self.root.iterdir()), before)

    def test_cli_reports_errors_without_secret_values(self):
        (self.root / "template.json").write_text('{"secret":"sensitive",}')
        self.save()
        output = io.StringIO()
        with patch.dict(os.environ, {"TOKEN": "sensitive"}, clear=True), contextlib.redirect_stderr(output):
            status = main([str(self.manifest)])
        self.assertEqual(status, 1)
        self.assertIn("file 1", output.getvalue())
        self.assertNotIn("sensitive", output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())

    def test_cli_missing_file_has_nonzero_status(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            status = main([str(self.manifest)])
        self.assertEqual(status, 1)
        self.assertIn("cannot read or write", output.getvalue())
