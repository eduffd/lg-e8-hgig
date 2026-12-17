from typing import NamedTuple

FIRMWARE = "05.50.70"
BASE = "/home/root/lg-e8-hgig"
WEBOSBREW_DIR = "/var/lib/webosbrew"
HOOK_NAME = "60-lg-e8-hgig"
HOOK = WEBOSBREW_DIR + "/init.d/" + HOOK_NAME
SETTINGS_APP = "/usr/palm/applications/com.palm.app.settings"
UI_DIR = "ui"
STARTUP_SCRIPT = "startup.sh"
INJECT_SCRIPT = "tvservice_inject.py"
PATCH_MANIFEST_NAME = "tvservice.patch"
TVSERVICE_SHA256_FILE = "tvservice.sha256"
MANIFEST_NAME = "mounts.manifest"


class Artifact(NamedTuple):
    kind: str
    source: str
    destination: str
    stock_sha256: str


ARTIFACTS = (
    Artifact(
        "tvservice",
        "tvservice_patched",
        "/mnt/lg/tvservice/lgapp/tvservice",
        "c49db33db82f73ffdbd1dfe757d50c948505c524d02f9198a4f2997025a38764",
    ),
    Artifact(
        "ui",
        UI_DIR + "/description.json",
        "/etc/palm/description.json",
        "e0eaccf4f7e77dc945d7f6b758c88dd4270651a8bbae2f027dd63b2fc4cbd87c",
    ),
    Artifact(
        "ui",
        UI_DIR + "/description.bson",
        "/etc/palm/description.bson",
        "a74ff53d15f8147890b2f9880cf4819da1863b909eccf3728f56b4e6f62ce50c",
    ),
    Artifact(
        "ui",
        UI_DIR + "/override.json",
        "/etc/palm/override.json",
        "9f95fc444a2f29fc7872ae47b89987f20d7029bd0ee1665e466a97691975aea6",
    ),
    Artifact(
        "ui",
        UI_DIR + "/override.bson",
        "/etc/palm/override.bson",
        "5a7c49840f4fcaeed7e55001dad4b023c16290b55cc685a1db641e977dd9543a",
    ),
    Artifact(
        "ui",
        UI_DIR + "/main.js",
        SETTINGS_APP + "/main.js",
        "e4e7b4f1989b2f5f473fdaa1179f5d4ae738cf8ecc7d439f79b646e7b28af839",
    ),
    Artifact(
        "ui",
        UI_DIR + "/appinfo.json",
        SETTINGS_APP + "/appinfo.json",
        "3074a6d250110f2ecdc1e0cd16a635bdad591d3c2f99f15ea53bdf175278d32a",
    ),
)

TVSERVICE_ARTIFACT = next(artifact for artifact in ARTIFACTS if artifact.kind == "tvservice")
UI_ARTIFACTS = tuple(artifact for artifact in ARTIFACTS if artifact.kind == "ui")
UI_ARTIFACT_NAMES = tuple(artifact.source.rsplit("/", 1)[-1] for artifact in UI_ARTIFACTS)
TVSERVICE_STOCK_SHA256 = TVSERVICE_ARTIFACT.stock_sha256
STOCK_SETTINGS_SHA256 = {
    name: artifact.stock_sha256 for name, artifact in zip(UI_ARTIFACT_NAMES, UI_ARTIFACTS)
}


def render_manifest():
    lines = [
        "%s|%s|%s" % (artifact.kind, artifact.source, artifact.destination)
        for artifact in ARTIFACTS
    ]
    return "\n".join(lines) + "\n"
