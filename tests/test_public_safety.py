import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hub_data


class PublicSafetyTests(unittest.TestCase):
    def test_example_configuration_contains_only_safe_placeholders(self):
        cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["bins"]["uprn"], "")
        self.assertEqual(cfg["location"]["name"], "Hometown")
        self.assertIn("example.invalid", cfg["school_cal"]["url"])
        self.assertEqual(cfg["trains"]["stop"], "HOME_STATION_ID")
        self.assertEqual(cfg["trains"]["crs"], "HOME_STATION")
        self.assertNotIn("app_key", cfg["trains"])

    def test_server_defaults_to_loopback(self):
        source = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('ap.add_argument("--bind", default="127.0.0.1"', source)

    def test_calendar_fixture_is_synthetic_and_parseable(self):
        rows, errors = hub_data.load_raw(ROOT / "fixtures" / "calendar_raw.example.txt")
        self.assertFalse(errors)
        self.assertGreater(len(rows), 0)
        self.assertTrue(all(r["calendar"] in {"Family", "Birthdays", "UK Holidays", "Bins"} for r in rows))

    def test_title_scrubber_removes_common_location_data(self):
        value = hub_data.scrub("Dentist at 10 Example Road AB1 2CD https://example.test/x")
        self.assertNotIn("Example Road", value)
        self.assertNotIn("AB1 2CD", value)
        self.assertNotIn("https://", value)

    def test_private_words_are_hidden(self):
        cfg = {"bin_keywords": ["bin"]}
        members = [{"name": "Parent A", "aliases": []}]
        event = {
            "calendar": "Family",
            "title": "Parent A - surprise party",
            "start": "2026-12-03T18:00:00",
            "end": "2026-12-03T19:00:00",
            "all_day": False,
        }
        shaped = hub_data.shape([event], cfg, members, ["family"])
        self.assertEqual(shaped[0]["clean"], "Private plan")

    def test_tracked_text_has_no_private_project_markers(self):
        markers = ["shed" + "dad", "/Users/" + "richard", "." + "sheddad.org"]
        excluded = {"tests/test_public_safety.py"}
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            rel = path.relative_to(ROOT).as_posix()
            if rel in excluded or path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif"}:
                continue
            try:
                text = path.read_text(encoding="utf-8").lower()
            except UnicodeDecodeError:
                continue
            for marker in markers:
                self.assertNotIn(marker.lower(), text, rel)


if __name__ == "__main__":
    unittest.main()
