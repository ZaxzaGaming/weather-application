import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from user_profiles import PREFERENCE_DEFAULTS, UserProfiles


class UserProfileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "profiles.json"
        self.profiles = UserProfiles(self.path)

    def test_defaults_are_independent_and_preferences_persist(self):
        first = self.profiles.preferences("first")
        first["thresholds"]["temperatureWarning"] = 20
        self.assertEqual(self.profiles.preferences("first"), PREFERENCE_DEFAULTS)
        self.profiles.save_preferences("first", {"temperatureUnit": "f", "theme": "ocean"})
        self.profiles.save_preferences("first", {"windSpeedUnit": "mph"})
        reloaded = UserProfiles(self.path)
        self.assertEqual(reloaded.preferences("first")["temperatureUnit"], "f")
        self.assertEqual(reloaded.preferences("first")["windSpeedUnit"], "mph")
        self.assertEqual(reloaded.preferences("second"), PREFERENCE_DEFAULTS)

    def test_invalid_preferences_are_rejected_without_overwriting(self):
        self.profiles.save_preferences("first", {"theme": "daylight"})
        before = self.path.read_bytes()
        for patch in (
            [],
            {"username": "other"}, {"role": "admin"}, {"theme": "invalid"},
            {"windSpeedUnit": "bad"}, {"temperatureUnit": "bad"}, {"thresholds": {}},
            {"thresholds": {**PREFERENCE_DEFAULTS["thresholds"], "temperatureWarning": float("nan")}},
            {"thresholds": {**PREFERENCE_DEFAULTS["thresholds"], "temperatureWarning": 40}},
            {"thresholds": {**PREFERENCE_DEFAULTS["thresholds"], "humidityWarning": -1}},
        ):
            with self.assertRaises(ValueError):
                self.profiles.save_preferences("first", patch)
            self.assertEqual(self.path.read_bytes(), before)

    def test_failed_write_preserves_saved_and_in_memory_preferences(self):
        self.profiles.save_preferences("first", {"theme": "ocean"})
        before = self.path.read_bytes()
        with patch("user_profiles.os.replace", side_effect=OSError("test disk failure")):
            with self.assertRaises(OSError):
                self.profiles.save_preferences("first", {"theme": "ember"})
        self.assertEqual(self.profiles.preferences("first")["theme"], "ocean")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.glob(".profiles-*.json")), [])
