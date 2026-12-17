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
import hgig_patch
import tv_model as tm

EXPECTED_ARTIFACTS = (
    (
        "tvservice",
        "tvservice_patched",
        "/mnt/lg/tvservice/lgapp/tvservice",
        "c49db33db82f73ffdbd1dfe757d50c948505c524d02f9198a4f2997025a38764",
    ),
    (
        "ui",
        "ui/description.json",
        "/etc/palm/description.json",
        "e0eaccf4f7e77dc945d7f6b758c88dd4270651a8bbae2f027dd63b2fc4cbd87c",
    ),
    (
        "ui",
        "ui/description.bson",
        "/etc/palm/description.bson",
        "a74ff53d15f8147890b2f9880cf4819da1863b909eccf3728f56b4e6f62ce50c",
    ),
    (
        "ui",
        "ui/override.json",
        "/etc/palm/override.json",
        "9f95fc444a2f29fc7872ae47b89987f20d7029bd0ee1665e466a97691975aea6",
    ),
    (
        "ui",
        "ui/override.bson",
        "/etc/palm/override.bson",
        "5a7c49840f4fcaeed7e55001dad4b023c16290b55cc685a1db641e977dd9543a",
    ),
    (
        "ui",
        "ui/main.js",
        "/usr/palm/applications/com.palm.app.settings/main.js",
        "e4e7b4f1989b2f5f473fdaa1179f5d4ae738cf8ecc7d439f79b646e7b28af839",
    ),
    (
        "ui",
        "ui/appinfo.json",
        "/usr/palm/applications/com.palm.app.settings/appinfo.json",
        "3074a6d250110f2ecdc1e0cd16a635bdad591d3c2f99f15ea53bdf175278d32a",
    ),
)


class ModelTest(unittest.TestCase):
    def test_artifact_table_and_manifest_cover_seven_artifacts(self):
        self.assertEqual(tm.ARTIFACTS, EXPECTED_ARTIFACTS)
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
        for name in (
            tm.STARTUP_SCRIPT,
            tm.INJECT_SCRIPT,
            tm.PATCH_MANIFEST_NAME,
            tm.HOOK_NAME,
        ):
            self.assertNotIn(b"\r", (staging / name).read_bytes())
        self.assertEqual(
            (staging / tm.PATCH_MANIFEST_NAME).read_bytes(),
            hgig_patch.render_patch_manifest().encode("ascii"),
        )
        self.assertEqual(
            (staging / tm.INJECT_SCRIPT).read_bytes(),
            (ROOT / tm.INJECT_SCRIPT).read_bytes().replace(b"\r\n", b"\n"),
        )


if __name__ == "__main__":
    unittest.main()
