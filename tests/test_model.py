import hashlib
import pathlib
import re
import shutil
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import e8_hgig
import tv_model as tm


class ModelTest(unittest.TestCase):
    def test_artifact_table_and_manifest_cover_seven_artifacts(self):
        self.assertEqual(len(tm.ARTIFACTS), 7)
        kinds = [artifact.kind for artifact in tm.ARTIFACTS]
        self.assertEqual(kinds.count("tvservice"), 1)
        self.assertEqual(kinds.count("ui"), 6)
        self.assertEqual(tm.ARTIFACTS[0].kind, "tvservice")
        for artifact in tm.ARTIFACTS:
            self.assertFalse(artifact.source.startswith("/"))
            self.assertTrue(artifact.destination.startswith("/"))
            self.assertRegex(artifact.stock_sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(len({artifact.source for artifact in tm.ARTIFACTS}), 7)
        self.assertEqual(len({artifact.destination for artifact in tm.ARTIFACTS}), 7)
        manifest = tm.render_manifest()
        self.assertNotIn("\r", manifest)
        self.assertTrue(manifest.endswith("\n"))
        self.assertEqual(
            manifest.splitlines(),
            [
                "%s|%s|%s" % (artifact.kind, artifact.source, artifact.destination)
                for artifact in tm.ARTIFACTS
            ],
        )

    def test_readme_stock_hashes_match_model(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        found = {}
        for label, digest in re.findall(
            r"^([a-z0-9. ]+?)[ \t]+([0-9a-f]{64})$", text, re.M
        ):
            name = label[len("settings "):] if label.startswith("settings ") else label
            found[name] = digest
        expected = {"tvservice": tm.TVSERVICE_STOCK_SHA256}
        expected.update(tm.STOCK_SETTINGS_SHA256)
        self.assertEqual(found, expected)

    def test_staged_manifest_and_data_are_lf(self):
        patched_tv = b"patched tvservice"
        patched_ui = {
            name: (name + "\n").encode("ascii") for name in tm.UI_ARTIFACT_NAMES
        }
        staging = e8_hgig.build_install_files(patched_tv, patched_ui)
        self.addCleanup(shutil.rmtree, staging, ignore_errors=True)
        manifest = (staging / tm.MANIFEST_NAME).read_bytes()
        self.assertEqual(manifest, tm.render_manifest().encode("ascii"))
        self.assertNotIn(b"\r", manifest)
        digest = (staging / tm.TVSERVICE_SHA256_FILE).read_bytes()
        self.assertEqual(
            digest, hashlib.sha256(patched_tv).hexdigest().encode("ascii") + b"\n"
        )
        self.assertNotIn(b"\r", digest)
        for artifact in tm.ARTIFACTS:
            data = (staging / artifact.source).read_bytes()
            self.assertNotIn(b"\r", data)
            if artifact.kind == "ui":
                self.assertEqual(
                    data, patched_ui[artifact.source.rsplit("/", 1)[-1]]
                )
            else:
                self.assertEqual(data, patched_tv)
        for name in (tm.STARTUP_SCRIPT, tm.HOOK_NAME):
            self.assertNotIn(b"\r", (staging / name).read_bytes())


if __name__ == "__main__":
    unittest.main()
