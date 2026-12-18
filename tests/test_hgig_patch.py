import contextlib
import hashlib
import json
import pathlib
import struct
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hgig_patch
import tvservice_inject


def build_elf(segments):
    phoff = 0x34
    phentsize = 32
    data = bytearray(0x1000)
    struct.pack_into("<I", data, 0x1C, phoff)
    struct.pack_into("<H", data, 0x2A, phentsize)
    struct.pack_into("<H", data, 0x2C, len(segments))
    for index, (p_type, p_offset, p_vaddr, p_filesz) in enumerate(segments):
        struct.pack_into(
            "<IIIIIIII",
            data,
            phoff + index * phentsize,
            p_type,
            p_offset,
            p_vaddr,
            p_vaddr,
            p_filesz,
            p_filesz,
            5,
            0x1000,
        )
    return bytes(data)


class BsonTest(unittest.TestCase):
    def test_roundtrip_preserves_supported_types(self):
        document = {
            "text": "héllo",
            "int32": -7,
            "int64_small": hgig_patch.Int64(42),
            "int64_large": 2**40,
            "bool_true": True,
            "bool_false": False,
            "float": 1.5,
            "nothing": None,
            "nested": {"inner": [1, "two", {"flag": True}]},
            "items": [3, None, False, {"k": "v"}],
        }

        decoded = hgig_patch.bson_decode(hgig_patch.bson_encode(document))

        self.assertEqual(decoded, document)
        self.assertIs(type(decoded["int32"]), int)
        self.assertIs(type(decoded["int64_small"]), hgig_patch.Int64)
        self.assertIs(type(decoded["int64_large"]), hgig_patch.Int64)
        self.assertIs(type(decoded["bool_true"]), bool)
        self.assertIs(type(decoded["nothing"]), type(None))

    def test_decode_rejects_malformed_documents(self):
        valid = hgig_patch.bson_encode({"a": 1})
        inner = struct.pack("<i", 12) + b"\x10x\x00" + struct.pack("<i", 1) + b"\x00"
        array_with_bad_keys = struct.pack("<i", 4 + 1 + 2 + len(inner) + 1) + b"\x04a\x00" + inner + b"\x00"
        cases = {
            "short length": b"\x04\x00\x00\x00",
            "truncated": b"\x10\x00\x00\x00\x00",
            "not null terminated": b"\x05\x00\x00\x00\x01",
            "trailing data": valid + b"\x00",
            "bad boolean": b"\x09\x00\x00\x00\x08b\x00\x02\x00",
            "unsupported type": b"\x08\x00\x00\x00\x05b\x00\x00",
            "empty string": struct.pack("<i", 12) + b"\x02s\x00" + struct.pack("<i", 0) + b"\x00",
            "array keys": array_with_bad_keys,
            "value beyond declared document length": struct.pack("<i", 9) + b"\x10b\x00" + struct.pack("<i", 1) + b"\x00",
        }

        for label, raw in cases.items():
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    hgig_patch.bson_decode(raw)

    def test_encode_rejects_unsupported_values(self):
        with self.assertRaises(TypeError):
            hgig_patch.bson_encode({"object": object()})
        with self.assertRaises(TypeError):
            hgig_patch.bson_encode({1: "value"})


class PatchDescriptionTest(unittest.TestCase):
    def descriptor(self, category="picture"):
        return {
            "key": "hdrDynamicToneMapping",
            "category": category,
            "values": {
                "arrayExt": [
                    {"active": True, "value": "on", "visible": True},
                    {"active": True, "value": "off", "visible": True},
                ]
            },
        }

    def test_patch_description_appends_invisible_hgig_once(self):
        entries = [self.descriptor(), {"key": "other", "values": {"arrayExt": []}}]

        patched = hgig_patch.patch_description(entries)

        array_ext = patched[0]["values"]["arrayExt"]
        self.assertEqual([item["value"] for item in array_ext], ["on", "off", "HGIG"])
        self.assertEqual(
            array_ext[-1],
            {"active": True, "value": "HGIG", "visible": False},
        )
        self.assertEqual(patched[1]["values"]["arrayExt"], [])

        hgig_patch.patch_description(patched)
        self.assertEqual(
            len([item for item in patched[0]["values"]["arrayExt"] if item["value"] == "HGIG"]),
            1,
        )

    def test_patch_description_rejects_wrong_descriptor_count(self):
        with self.assertRaises(ValueError):
            hgig_patch.patch_description([])
        with self.assertRaises(ValueError):
            hgig_patch.patch_description([self.descriptor(), self.descriptor()])
        with self.assertRaises(ValueError):
            hgig_patch.patch_description([self.descriptor(category="sound")])


class PatchOverrideTest(unittest.TestCase):
    def override_keys(self):
        keys = []
        for hdmi in range(1, 5):
            for pc in ("", "_pc"):
                for mode in ("2d", "3d"):
                    keys.append(f"hdrDynamicToneMapping@picture$hdmi{hdmi}{pc}.hdrGame.{mode}.x")
        return keys

    def test_patch_override_updates_sixteen_matching_entries(self):
        entries = [
            {
                "key": key,
                "ui": {"visible": False},
                "values": {"arrayExt": []},
                "vtype": "Old",
            }
            for key in self.override_keys()
        ]
        unrelated = {
            "key": "hdrDynamicToneMapping@picture$hdmi1.hdrGame.2d.y",
            "ui": {"visible": False},
            "values": {"arrayExt": []},
            "vtype": "Old",
        }
        entries.append(unrelated)

        patched = hgig_patch.patch_override(entries)

        expected_values = {
            "arrayExt": [
                {"active": True, "value": "on", "visible": True},
                {"active": True, "value": "off", "visible": True},
                {"active": True, "value": "HGIG", "visible": True},
            ]
        }
        for entry in patched[:16]:
            self.assertEqual(entry["ui"], {"active": True, "visible": True})
            self.assertEqual(entry["values"], expected_values)
            self.assertEqual(entry["vtype"], "ArrayExt")
        self.assertEqual(patched[16], unrelated)

    def test_patch_override_rejects_wrong_count(self):
        base = [{"key": key} for key in self.override_keys()]

        with self.assertRaises(ValueError):
            hgig_patch.patch_override(base[:15])
        with self.assertRaises(ValueError):
            hgig_patch.patch_override(base + [{"key": base[0]["key"]}])
        with self.assertRaises(ValueError):
            hgig_patch.patch_override([])


class PatchTextTest(unittest.TestCase):
    STOCK_SNIPPET = b'case"onoff":return{on:Object(r.b)("On"),off:Object(r.b)("Off")};'
    PATCHED_SNIPPET = b'case"onoff":return{on:Object(r.b)("On"),off:Object(r.b)("Off"),HGIG:"HGIG"};'

    def test_patch_main_js_replaces_onoff_snippet_once(self):
        patched = hgig_patch.patch_main_js(b"before;" + self.STOCK_SNIPPET + b"after;")

        self.assertEqual(patched, b"before;" + self.PATCHED_SNIPPET + b"after;")
        self.assertEqual(patched.count(self.STOCK_SNIPPET), 0)

    def test_patch_main_js_rejects_wrong_content(self):
        for raw in (
            b"",
            b'case"onoff":return{};',
            self.STOCK_SNIPPET + self.STOCK_SNIPPET,
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    hgig_patch.patch_main_js(raw)

    def test_patch_appinfo_removes_snapshot_and_disables_prerendering(self):
        raw = json.dumps(
            {
                "id": "com.palm.app.settings",
                "v8SnapshotFile": "snapshot.bin",
                "usePrerendering": True,
                "version": "1.0",
                "nested": {"keep": [1, 2]},
            }
        ).encode("utf-8")

        patched = hgig_patch.patch_appinfo(raw)

        self.assertTrue(patched.endswith(b"\n"))
        data = json.loads(patched.decode("utf-8"))
        self.assertNotIn("v8SnapshotFile", data)
        self.assertIs(data["usePrerendering"], False)
        self.assertEqual(data["id"], "com.palm.app.settings")
        self.assertEqual(data["version"], "1.0")
        self.assertEqual(data["nested"], {"keep": [1, 2]})


class ElfOffsetTest(unittest.TestCase):
    def test_va_to_offset_maps_file_backed_segments(self):
        data = build_elf(
            [
                (1, 0x1000, 0x8000, 0x2000),
                (1, 0x4000, 0x10000, 0x100),
                (4, 0x5000, 0x20000, 0x100),
            ]
        )

        self.assertEqual(hgig_patch._va_to_offset(data, 0x8000), 0x1000)
        self.assertEqual(hgig_patch._va_to_offset(data, 0x9FFF), 0x2FFF)
        self.assertEqual(hgig_patch._va_to_offset(data, 0x10000), 0x4000)
        self.assertEqual(hgig_patch._va_to_offset(data, 0x10080), 0x4080)

        for va in (0x7FFF, 0xA000, 0x20000, 0x20010):
            with self.subTest(va=hex(va)):
                with self.assertRaises(ValueError):
                    hgig_patch._va_to_offset(data, va)


class PatchManifestTest(unittest.TestCase):
    def test_manifest_matches_patch_table_and_cave(self):
        cave, sites, calls = tvservice_inject.parse_manifest(
            hgig_patch.render_patch_manifest().encode("ascii")
        )

        self.assertEqual(
            cave,
            (hgig_patch.CAVE_VADDR, hgig_patch.CAVE_OFFSET, hgig_patch.CAVE_SIZE),
        )
        self.assertEqual(
            sites,
            [
                (va, old, new)
                for va, (old, new) in sorted(hgig_patch.PATCHES.items())
            ],
        )
        self.assertEqual(
            calls,
            [
                (hgig_patch.ENUM_REGISTER_FUNC, hgig_patch.CAVE_VADDR + 0x1000, (hgig_patch.ENUM_REGISTER_FUNC, 0x123C840)),
                (hgig_patch.REFRESH_FUNC, 0, None),
            ],
        )

    def test_manifest_requires_a_valid_call(self):
        manifest = hgig_patch.render_patch_manifest().splitlines()
        without_call = [line for line in manifest if not line.startswith("call|")]
        cases = (
            "", "call|0x74c35d|0x1511000", "call|0|0x1511000|0|0",
            "call|0x100000000|0x1511000|0|0", "call|0x74c35d|0x100000000|0|0",
            "call|0x74c35d|0x1511000|0|0x123c840",
            "call|0x74c35d|0x1511000|0x74c35d|0x100000000",
            "call|0x74c35d|0x1511000|0x100000000|0x123c840",
        )
        for entry in cases:
            text = "\n".join(without_call + ([entry] if entry else [])) + "\n"
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError):
                    tvservice_inject.parse_manifest(text.encode("ascii"))


class AssetPinTest(unittest.TestCase):
    def test_load_asset_enforces_pinned_hash_and_length(self):
        pins = {
            "hgig_hdr.bin": (1632, hgig_patch.HGIG_HDR_SHA256),
            "hgig_hlg.bin": (1224, hgig_patch.HGIG_HLG_SHA256),
        }

        for name, (length, digest) in pins.items():
            with self.subTest(name):
                raw = hgig_patch._load_asset(name, digest, length)
                self.assertEqual(len(raw), length)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
                with self.assertRaises(ValueError):
                    hgig_patch._load_asset(name, "0" * 64, length)
                with self.assertRaises(ValueError):
                    hgig_patch._load_asset(name, digest, length + 1)


class StockRejectionTest(unittest.TestCase):
    def test_patch_tvservice_rejects_wrong_stock_bytes(self):
        with self.assertRaises(ValueError):
            hgig_patch.patch_tvservice(b"not the stock tvservice binary")

    def test_patch_settings_rejects_wrong_stock_bytes(self):
        names = (
            "description.json",
            "description.bson",
            "override.json",
            "override.bson",
            "main.js",
            "appinfo.json",
        )
        stock = {name: b"wrong " + name.encode("ascii") for name in names}

        with self.assertRaises(ValueError):
            hgig_patch.patch_settings(stock)

        real_hashes = {name: hashlib.sha256(raw).hexdigest() for name, raw in stock.items()}
        for name in names:
            with self.subTest(name):
                hashes = dict(real_hashes)
                hashes[name] = "0" * 64
                with mock.patch.object(hgig_patch, "STOCK_SETTINGS_SHA256", hashes):
                    with self.assertRaises(ValueError) as caught:
                        hgig_patch.patch_settings(stock)
                self.assertEqual(str(caught.exception), f"unsupported stock file: {name}")


class AttachCleanupTest(unittest.TestCase):
    PID = 4242
    SIGSTOP = 19
    SIGCONT = 18

    class FakeClock:
        def __init__(self):
            self.now = 0.0

        def time(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    @contextlib.contextmanager
    def stubbed_attach(self, stopped, ptrace_failure=None, stop_signal=None,
                       stopped_error=None, wait_error=None, detach_error=None):
        events = []
        clock = self.FakeClock()

        def kill(pid, sig):
            events.append(("kill", pid, sig))

        def ptrace(req, tid, addr=0, data=0):
            events.append(("ptrace", req, tid))
            if req == tvservice_inject.PTRACE_ATTACH and ptrace_failure is not None:
                raise ptrace_failure
            if req == tvservice_inject.PTRACE_DETACH and detach_error is not None:
                raise detach_error
            return 0

        def all_tasks_stopped(pid):
            if stopped_error is not None:
                raise stopped_error
            return stopped

        def wait_stop(pid):
            if wait_error is not None:
                raise wait_error
            return stop_signal

        signal_stub = mock.Mock(SIGSTOP=self.SIGSTOP, SIGCONT=self.SIGCONT)
        with mock.patch.object(tvservice_inject, "signal", signal_stub), \
                mock.patch.object(tvservice_inject.os, "kill", side_effect=kill), \
                mock.patch.object(tvservice_inject, "time", clock), \
                mock.patch.object(tvservice_inject, "all_tasks_stopped",
                                  side_effect=all_tasks_stopped), \
                mock.patch.object(tvservice_inject, "wait_stop", side_effect=wait_stop), \
                mock.patch.object(tvservice_inject, "ptrace", side_effect=ptrace):
            yield events

    def test_attach_failures_resume_after_sigstop(self):
        stop = ("kill", self.PID, self.SIGSTOP)
        resume = ("kill", self.PID, self.SIGCONT)
        attach = ("ptrace", tvservice_inject.PTRACE_ATTACH, self.PID)
        detach = ("ptrace", tvservice_inject.PTRACE_DETACH, self.PID)
        cases = (
            ("stop timeout", {"stopped": False}, RuntimeError, [stop, resume]),
            (
                "stop interrupt",
                {"stopped": False, "stopped_error": KeyboardInterrupt()},
                KeyboardInterrupt,
                [stop, resume],
            ),
            (
                "attach failure",
                {"stopped": True, "ptrace_failure": OSError(1, "ptrace attach failed")},
                OSError,
                [stop, attach, resume],
            ),
            (
                "attach interrupt",
                {"stopped": True, "wait_error": KeyboardInterrupt()},
                KeyboardInterrupt,
                [stop, attach, detach, resume],
            ),
            (
                "detach interrupt",
                {"stopped": True, "stop_signal": 5, "detach_error": KeyboardInterrupt()},
                RuntimeError,
                [stop, attach, detach, resume],
            ),
            (
                "unexpected attach stop",
                {"stopped": True, "stop_signal": 5},
                RuntimeError,
                [stop, attach, detach, resume],
            ),
        )
        for label, kwargs, error, expected in cases:
            with self.subTest(label):
                caught = None
                with self.stubbed_attach(**kwargs) as events:
                    try:
                        tvservice_inject.attach(self.PID)
                    except BaseException as exc:
                        caught = exc
                self.assertEqual(events, expected)
                self.assertIsInstance(caught, error)

    def test_successful_attach_sends_no_resume(self):
        with self.stubbed_attach(stopped=True, stop_signal=self.SIGSTOP) as events:
            orig = tvservice_inject.attach(self.PID)

        self.assertIsInstance(orig, tvservice_inject.UserRegs)
        self.assertEqual(
            events,
            [
                ("kill", self.PID, self.SIGSTOP),
                ("ptrace", tvservice_inject.PTRACE_ATTACH, self.PID),
                ("ptrace", tvservice_inject.PTRACE_GETREGS, self.PID),
            ],
        )

    def test_ensure_patch_failure_after_attach_detaches_then_resumes(self):
        target = "/mnt/lg/tvservice/lgapp/tvservice"
        with self.stubbed_attach(stopped=True, stop_signal=self.SIGSTOP) as events:
            with mock.patch.object(tvservice_inject, "check_state", return_value=False), \
                    mock.patch.object(tvservice_inject.os, "readlink", return_value=target), \
                    mock.patch.object(tvservice_inject, "find_svc_gadget",
                                      side_effect=RuntimeError("no gadget")):
                with self.assertRaises(RuntimeError):
                    tvservice_inject.ensure_patch(
                        self.PID, target, 0x1510000, b"\x00" * 4, [], []
                    )

        self.assertEqual(
            events,
            [
                ("kill", self.PID, self.SIGSTOP),
                ("ptrace", tvservice_inject.PTRACE_ATTACH, self.PID),
                ("ptrace", tvservice_inject.PTRACE_GETREGS, self.PID),
                ("ptrace", tvservice_inject.PTRACE_SETREGS, self.PID),
                ("ptrace", tvservice_inject.PTRACE_DETACH, self.PID),
                ("kill", self.PID, self.SIGCONT),
            ],
        )


class CallFunctionRestoreTest(unittest.TestCase):
    PID = 4242
    FUNC = 0x74C35D
    ARG = 0x1511000
    SIGSTOP, SIGSEGV, SIGBUS = 19, 11, 7

    @contextlib.contextmanager
    def stubbed_call(self, initial, fail_getregs_on=()):
        requests, restore_regs = [], []
        getregs_count = [0]
        wait_signals = [self.SIGSTOP, self.SIGSEGV]

        def ptrace(req, tid, addr=0, data=0):
            requests.append(req)
            if req == tvservice_inject.PTRACE_GETREGS:
                getregs_count[0] += 1
                if getregs_count[0] in fail_getregs_on:
                    raise OSError(5, "Input/output error")
                for index, value in enumerate(initial):
                    data.uregs[index] = value
            elif req == tvservice_inject.PTRACE_SETREGS:
                restore_regs.append([int(value) for value in data.uregs])
            return 0

        def wait_stop(pid):
            return wait_signals.pop(0)

        signal_stub = mock.Mock(SIGSTOP=self.SIGSTOP, SIGSEGV=self.SIGSEGV, SIGBUS=self.SIGBUS)
        with mock.patch.object(tvservice_inject, "signal", signal_stub), \
                mock.patch.object(tvservice_inject, "wait_stop", side_effect=wait_stop), \
                mock.patch.object(tvservice_inject, "ptrace", side_effect=ptrace):
            yield requests, restore_regs

    def test_getregs_failure_detaches_without_setregs(self):
        with self.stubbed_call(
            initial=[0] * 18, fail_getregs_on=(1,)
        ) as (requests, restore_regs):
            with self.assertRaises(OSError) as caught:
                tvservice_inject.call_function(self.PID, self.FUNC, self.ARG)

        self.assertEqual(caught.exception.errno, 5)
        self.assertEqual(
            requests,
            [
                tvservice_inject.PTRACE_ATTACH,
                tvservice_inject.PTRACE_GETREGS,
                tvservice_inject.PTRACE_DETACH,
            ],
        )
        self.assertEqual(restore_regs, [])

    def test_later_failure_restores_original_registers_then_detaches(self):
        initial = [0x100 + index for index in range(18)]
        with self.stubbed_call(
            initial=initial, fail_getregs_on=(2,)
        ) as (requests, restore_regs):
            with self.assertRaises(OSError) as caught:
                tvservice_inject.call_function(self.PID, self.FUNC, self.ARG)

        self.assertEqual(caught.exception.errno, 5)
        self.assertEqual(
            requests,
            [
                tvservice_inject.PTRACE_ATTACH,
                tvservice_inject.PTRACE_GETREGS,
                tvservice_inject.PTRACE_SETREGS,
                tvservice_inject.PTRACE_CONT,
                tvservice_inject.PTRACE_GETREGS,
                tvservice_inject.PTRACE_SETREGS,
                tvservice_inject.PTRACE_DETACH,
            ],
        )
        self.assertEqual(restore_regs[-1], initial)


class EnsurePatchRollbackTest(unittest.TestCase):
    PID, SVC = 4242, 0x12345678
    TARGET = "/mnt/lg/tvservice/lgapp/tvservice"
    CAVE_ADDR, CAVE = 0x1510000, b"CAVE" * 4
    SITE1, OLD1, NEW1 = 0x7CE2AC, b"OLD1", b"NEW1"
    SITE2, OLD2, NEW2 = 0x7DCFEC, b"OLD2", b"NEW2"
    SITE_MAP = (0x7CE000, 0x7DD000, "r-xp", TARGET)
    ENUM, STOCK, REFRESH = 0x74C35D, 0x123C840, 0x1510101

    def setUp(self):
        self.mem = {}
        self.put(self.SITE1, self.OLD1)
        self.put(self.SITE2, self.OLD2)
        self.maps_list, self.syscalls, self.calls_made = [self.SITE_MAP], [], []
        self.fail_calls, self.write_hook = set(), None
        self.attaches = self.detaches = self.detach_failures = 0
        self.sites = [(self.SITE1, self.OLD1, self.NEW1), (self.SITE2, self.OLD2, self.NEW2)]
        self.calls = [(self.ENUM, self.CAVE_ADDR + 0x1000, (self.ENUM, self.STOCK)), (self.REFRESH, 0, None)]

    def run_patch(self):
        return tvservice_inject.ensure_patch(self.PID, self.TARGET, self.CAVE_ADDR, self.CAVE, self.sites, self.calls)

    def put(self, addr, data):
        self.mem.update(zip(range(addr, addr + len(data)), bytearray(data)))

    def read_mem(self, pid, addr, size):
        return bytes(self.mem.get(addr + offset, 0) for offset in range(size))

    def write_mem(self, pid, addr, data):
        data = bytes(data)
        if self.write_hook:
            self.write_hook(addr, data)
        self.put(addr, data)

    def maps(self, pid): return list(self.maps_list)

    def attach(self, pid):
        self.attaches += 1
        return self.attaches

    def detach(self, pid, orig):
        self.detaches += 1
        if self.detach_failures:
            self.detach_failures -= 1
            raise OSError("detach failed")

    def call_syscall(self, pid, orig, svc, nr, args):
        addr, size = args[0], args[1]
        if nr == tvservice_inject.SYS_MMAP2:
            self.maps_list.append((addr, addr + size, "rwxp", ""))
            self.syscalls.append(("mmap", addr))
            return addr
        if nr == tvservice_inject.SYS_MUNMAP:
            self.maps_list = [m for m in self.maps_list if not (m[0] <= addr and m[1] >= addr + size)]
            self.syscalls.append(("munmap", addr))
            return 0
        raise AssertionError("unexpected syscall %d" % nr)

    def call_function(self, pid, func, arg):
        self.calls_made.append((func, arg))
        if (func, arg) in self.fail_calls:
            raise RuntimeError("call failed at 0x%x" % func)

    @contextlib.contextmanager
    def fake_process(self):
        with mock.patch.multiple(
            tvservice_inject, attach=self.attach, detach=self.detach,
            find_svc_gadget=lambda pid: self.SVC, call_syscall=self.call_syscall,
            read_mem=self.read_mem, write_mem=self.write_mem, maps=self.maps,
            call_function=self.call_function,
        ), mock.patch.object(tvservice_inject.os, "readlink", return_value=self.TARGET):
            yield

    def cave_mapped(self):
        return any(m[0] <= self.CAVE_ADDR and m[1] >= self.CAVE_ADDR + len(self.CAVE) for m in self.maps_list)

    def test_partial_site_write_rolls_back_site_and_cave(self):
        def partial(addr, data):
            if addr == self.SITE1 and data == self.NEW1:
                self.put(addr, data[:2])
                raise OSError("short write")

        self.write_hook = partial
        with self.fake_process(), self.assertRaises(OSError):
            self.run_patch()
        self.assertEqual(
            (self.read_mem(self.PID, self.SITE1, 4), self.read_mem(self.PID, self.SITE2, 4)),
            (self.OLD1, self.OLD2),
        )
        self.assertEqual((self.cave_mapped(), self.calls_made, self.syscalls), (False, [], [("mmap", self.CAVE_ADDR), ("munmap", self.CAVE_ADDR)]))

    def test_call_failure_undoes_enum_call_and_restores_memory(self):
        self.fail_calls.add((self.REFRESH, 0))
        with self.fake_process(), self.assertRaises(RuntimeError) as caught:
            self.run_patch()
        self.assertEqual(str(caught.exception), "call failed at 0x%x" % self.REFRESH)
        self.assertEqual(self.calls_made, [(self.ENUM, self.CAVE_ADDR + 0x1000), (self.REFRESH, 0), (self.ENUM, self.STOCK)])
        self.assertEqual(
            (self.read_mem(self.PID, self.SITE1, 4), self.read_mem(self.PID, self.SITE2, 4)),
            (self.OLD1, self.OLD2),
        )
        self.assertEqual((self.cave_mapped(), self.attaches, self.detaches), (False, 2, 2))

    def test_rollback_restore_failure_is_reported(self):
        def fail_restore(addr, data):
            if addr == self.SITE2 and data == self.NEW2:
                self.put(addr, data[:2])
                raise OSError("site write failed")
            if addr == self.SITE1 and data == self.OLD1:
                raise OSError("restore failed")

        self.write_hook = fail_restore
        self.detach_failures = 1
        with self.fake_process(), self.assertRaises(RuntimeError) as caught:
            self.run_patch()
        message = str(caught.exception)
        for text in ("rollback failed", "restore failed", "site write failed", "detach after rollback", "cave left mapped"):
            self.assertIn(text, message)
        self.assertEqual(
            (self.read_mem(self.PID, self.SITE1, 4), self.read_mem(self.PID, self.SITE2, 4)),
            (self.NEW1, self.OLD2),
        )
        self.assertEqual((self.cave_mapped(), ("munmap", self.CAVE_ADDR) in self.syscalls), (True, False))

    def test_detach_failure_after_patch_rolls_back_memory(self):
        self.detach_failures = 1
        with self.fake_process(), self.assertRaises(OSError) as caught:
            self.run_patch()
        self.assertEqual(str(caught.exception), "detach failed")
        self.assertEqual(
            (self.read_mem(self.PID, self.SITE1, 4), self.read_mem(self.PID, self.SITE2, 4)),
            (self.OLD1, self.OLD2),
        )
        self.assertFalse(self.cave_mapped())
        self.assertEqual((self.calls_made, self.attaches, self.detaches), ([], 2, 2))


if __name__ == "__main__":
    unittest.main()
