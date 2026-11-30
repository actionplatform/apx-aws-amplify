import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from apx_aws_amplify.target import AmplifyTarget

BUILDSPEC = "version: 1\nfrontend:\n  phases:\n    preBuild:\n      commands:\n        - nvm use\n        - npm ci\n"


class RuntimesTest(unittest.TestCase):
    def test_a_node_app_gets_the_node_versions_with_their_end_of_life(self):
        rows = AmplifyTarget.runtimes("node")

        self.assertEqual(
            [r.id for r in rows], ["nodejs22.x", "nodejs24.x", "nodejs26.x"]
        )
        self.assertEqual(rows[0].deprecates.isoformat(), "2027-04-30")

    def test_another_language_gets_none(self):
        self.assertEqual(AmplifyTarget.runtimes("python"), [])


class PinTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_nvm_use_gets_the_runtime_s_major_version(self):
        (self.root / "amplify.yml").write_text(BUILDSPEC, encoding="utf-8")

        self.assertEqual(
            AmplifyTarget.pin_runtime(self.root, "nodejs24.x"), ["amplify.yml"]
        )
        self.assertIn(
            "        - nvm use 24\n        - npm ci\n",
            (self.root / "amplify.yml").read_text(encoding="utf-8"),
        )
        self.assertEqual(AmplifyTarget.pin_runtime(self.root, "nodejs24.x"), [])

    def test_no_buildspec_or_no_node_version_changes_nothing(self):
        self.assertEqual(AmplifyTarget.pin_runtime(self.root, "nodejs24.x"), [])

        (self.root / "amplify.yml").write_text(BUILDSPEC, encoding="utf-8")

        self.assertEqual(AmplifyTarget.pin_runtime(self.root, "python3.12"), [])


if __name__ == "__main__":
    unittest.main()
