#!/usr/bin/env python3
import hashlib
import json
import re
import struct
from pathlib import Path

import tv_model as tm

TVSERVICE_STOCK_SHA256 = tm.TVSERVICE_STOCK_SHA256
TVSERVICE_PATCHED_SHA256 = "5a2d8a20206cfd3f6d881828f220143d8ce1ef6a0c0469354b7e4ff2a2210451"
STOCK_SETTINGS_SHA256 = tm.STOCK_SETTINGS_SHA256

HGIG_HDR_SHA256 = "e2cbd0fe2644e0a2b2723cf5c9ec40bc9d2cd582f8d5550cfecda6cd361dc04d"
HGIG_HLG_SHA256 = "88c91efff96fd10756393ab343b8892904975dd791818a714e39fb0c66c00cf0"

CAVE_OFFSET = 0x4C2A000
CAVE_VADDR = 0x01510000
CAVE_SIZE = 0x2000
ENUM_REGISTER_FUNC = 0x74C35D
ENUM_STOCK_TABLE_VADDR = 0x123C840
REFRESH_OFFSET = 0x100
REFRESH_FUNC = CAVE_VADDR + REFRESH_OFFSET + 1
CAVE_CODE_BYTES = bytes.fromhex(
    "43f60273c0f26e131b78022b03d02de9f041bef64d912de9f04184b00c46"
    "b9f60bd478b1cdf614d0064640f66007c0f2511707f1240507f599680923"
    "0093242301930ee0ccf6f6d5064640f20027c0f2511707f1300507f5cc68"
    "0c23009330230193304639462a46009bcdf65dd744f8040b019b1d444545"
    "f3d104b0bde8f0417047"
)
HELPER_CODE_BYTES = bytes.fromhex(
    "2de9104043f60273c0f26e131b78022b0ed149f6dc03c0f26c1300221a704bf2"
    "8011c0f26b110020bdf6a0d2bde81080bde81040bef60a92"
)
ENUM_STUB_CODE_BYTES = bytes.fromhex("41f20000c0f2511039f73895")
REFRESH_CODE_BYTES = bytes.fromhex(
    "f0b56c4686b06a46d208d200954668464ef62513c0f274039847684642f65811"
    "c0f2d5014df60513c0f274039847032809d24df2fd73c0f27d0398474df2c913"
    "c0f27d039847a546f0bd"
)

PATCHES = {
    0x7CE2AC: (bytes.fromhex("2de9f041"), bytes.fromhex("41f1a896")),
    0x7DCFEC: (bytes.fromhex("141c18bf0124"), bytes.fromhex("012a18bf0024")),
    0x7CFCF0: (bytes.fromhex("fff74cfa"), bytes.fromhex("41f126d0")),
    0x84A7F8: (bytes.fromhex("04f59870"), bytes.fromhex("c6f0c292")),
}

HGIG_HDR = b"HGIG\x00"
ONOFF_STOCK = b'case"onoff":return{on:Object(r.b)("On"),off:Object(r.b)("Off")};'
ONOFF_PATCHED = b'case"onoff":return{on:Object(r.b)("On"),off:Object(r.b)("Off"),HGIG:"HGIG"};'

ASSETS = Path(__file__).resolve().parent / "assets"


class Int64(int):
    pass


def _va_to_offset(data, va):
    phoff = struct.unpack_from("<I", data, 0x1C)[0]
    phentsize = struct.unpack_from("<H", data, 0x2A)[0]
    phnum = struct.unpack_from("<H", data, 0x2C)[0]
    for index in range(phnum):
        off = phoff + index * phentsize
        p_type, p_offset, p_vaddr, _paddr, p_filesz, _memsz, _flags, _align = struct.unpack_from(
            "<IIIIIIII", data, off
        )
        if p_type == 1 and p_vaddr <= va < p_vaddr + p_filesz:
            return p_offset + va - p_vaddr
    raise ValueError("virtual address is not file-backed: 0x%x" % va)


def _load_asset(name, expected_sha, expected_len):
    raw = (ASSETS / name).read_bytes()
    if len(raw) != expected_len or hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError("asset is missing or corrupt: %s" % name)
    return raw


def patch_tvservice(stock):
    if hashlib.sha256(stock).hexdigest() != TVSERVICE_STOCK_SHA256:
        raise ValueError("unsupported stock tvservice binary")

    out = bytearray(stock)

    phoff = struct.unpack_from("<I", out, 0x1C)[0]
    phentsize = struct.unpack_from("<H", out, 0x2A)[0]
    phnum = struct.unpack_from("<H", out, 0x2C)[0]
    converted = 0
    for index in range(phnum):
        off = phoff + index * phentsize
        if struct.unpack_from("<I", out, off)[0] == 4:
            struct.pack_into(
                "<IIIIIIII",
                out,
                off,
                1,
                CAVE_OFFSET,
                CAVE_VADDR,
                CAVE_VADDR,
                CAVE_SIZE,
                CAVE_SIZE,
                5,
                0x1000,
            )
            converted += 1
    if converted != 1:
        raise ValueError("unexpected tvservice program headers")

    for va, (old, new) in PATCHES.items():
        off = _va_to_offset(stock, va)
        if out[off : off + len(old)] != old:
            raise ValueError("unexpected stock bytes at 0x%x" % va)
        out[off : off + len(new)] = new

    hdr = _load_asset("hgig_hdr.bin", HGIG_HDR_SHA256, 1632)
    hlg = _load_asset("hgig_hlg.bin", HGIG_HLG_SHA256, 1224)

    enum_table_off = _va_to_offset(stock, ENUM_STOCK_TABLE_VADDR)
    orig_entries = stock[enum_table_off : enum_table_off + 1608]
    orig_sentinel = stock[enum_table_off + 1608 : enum_table_off + 1620]
    if orig_sentinel != b"\x00" * 12:
        raise ValueError("unexpected enum table layout")
    extended_enum_table = (
        orig_entries
        + struct.pack("<III", 0x00D52958, 0x01510D28, 2)
        + b"\x00" * 12
    )

    cave = bytearray(CAVE_SIZE)
    cave[0 : len(CAVE_CODE_BYTES)] = CAVE_CODE_BYTES
    cave[REFRESH_OFFSET : REFRESH_OFFSET + len(REFRESH_CODE_BYTES)] = REFRESH_CODE_BYTES
    cave[0x200 : 0x200 + len(hdr)] = hdr
    cave[0x860 : 0x860 + len(hlg)] = hlg
    cave[0xD28 : 0xD28 + len(HGIG_HDR)] = HGIG_HDR
    cave[0xD40 : 0xD40 + len(HELPER_CODE_BYTES)] = HELPER_CODE_BYTES
    cave[0xD80 : 0xD80 + len(ENUM_STUB_CODE_BYTES)] = ENUM_STUB_CODE_BYTES
    cave[0x1000 : 0x1000 + len(extended_enum_table)] = extended_enum_table

    if len(out) > CAVE_OFFSET:
        raise ValueError("unexpected tvservice size")
    out.extend(b"\x00" * (CAVE_OFFSET - len(out)))
    out.extend(cave)

    result = bytes(out)
    if hashlib.sha256(result).hexdigest() != TVSERVICE_PATCHED_SHA256:
        raise ValueError("patched tvservice hash mismatch")
    return result


def _hgig_override_values():
    return {
        "arrayExt": [
            {"active": True, "value": "on", "visible": True},
            {"active": True, "value": "off", "visible": True},
            {"active": True, "value": "HGIG", "visible": True},
        ]
    }


def patch_description(entries):
    found = 0
    for entry in entries:
        if entry.get("key") != "hdrDynamicToneMapping":
            continue
        if entry.get("category") != "picture":
            continue
        array_ext = entry["values"]["arrayExt"]
        if not any(item.get("value") == "HGIG" for item in array_ext):
            array_ext.append({"active": True, "value": "HGIG", "visible": False})
        found += 1
    if found != 1:
        raise ValueError("unexpected hdrDynamicToneMapping descriptor count")
    return entries


OVERRIDE_KEY_RE = re.compile(
    r"^hdrDynamicToneMapping@picture\$hdmi[1-4](?:_pc)?\.hdrGame\.(?:2d|3d)\.x$"
)


def patch_override(entries):
    changed = 0
    for entry in entries:
        if not OVERRIDE_KEY_RE.match(entry.get("key", "")):
            continue
        ui = entry.setdefault("ui", {})
        ui["active"] = True
        ui["visible"] = True
        entry["values"] = _hgig_override_values()
        entry["vtype"] = "ArrayExt"
        changed += 1
    if changed != 16:
        raise ValueError("unexpected hdrDynamicToneMapping override count: %d" % changed)
    return entries


def patch_main_js(raw):
    if raw.count(ONOFF_STOCK) != 1:
        raise ValueError("unexpected settings main.js content")
    return raw.replace(ONOFF_STOCK, ONOFF_PATCHED)


def patch_appinfo(raw):
    data = json.loads(raw.decode("utf-8"))
    data.pop("v8SnapshotFile", None)
    data["usePrerendering"] = False
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def _patch_json(raw, patcher):
    data = json.loads(raw.decode("utf-8"))
    patcher(data)
    return (json.dumps(data, ensure_ascii=False, indent=4) + "\n").encode("utf-8")


def _decode_doc(data, offset):
    length = struct.unpack_from("<i", data, offset)[0]
    if length < 5 or offset + length > len(data):
        raise ValueError("invalid BSON document length")
    end = offset + length - 1
    if data[end] != 0:
        raise ValueError("BSON document is not null-terminated")
    result = {}
    pos = offset + 4
    while pos < end:
        value_type = data[pos]
        pos += 1
        name_end = data.index(0, pos)
        name = data[pos:name_end].decode("utf-8")
        pos = name_end + 1
        value, pos = _decode_value(value_type, data, pos)
        result[name] = value
    if pos != end:
        raise ValueError("malformed BSON document")
    return result, end + 1


def _decode_value(value_type, data, offset):
    if value_type == 0x01:
        return struct.unpack_from("<d", data, offset)[0], offset + 8
    if value_type == 0x02:
        size = struct.unpack_from("<i", data, offset)[0]
        offset += 4
        if size < 1 or offset + size > len(data) or data[offset + size - 1] != 0:
            raise ValueError("invalid BSON string")
        return data[offset : offset + size - 1].decode("utf-8"), offset + size
    if value_type == 0x03:
        return _decode_doc(data, offset)
    if value_type == 0x04:
        doc, end = _decode_doc(data, offset)
        if set(doc.keys()) != {str(i) for i in range(len(doc))}:
            raise ValueError("invalid BSON array keys")
        return [doc[str(i)] for i in range(len(doc))], end
    if value_type == 0x08:
        if data[offset] not in (0, 1):
            raise ValueError("invalid BSON boolean")
        return data[offset] == 1, offset + 1
    if value_type == 0x0A:
        return None, offset
    if value_type == 0x10:
        return struct.unpack_from("<i", data, offset)[0], offset + 4
    if value_type == 0x12:
        return Int64(struct.unpack_from("<q", data, offset)[0]), offset + 8
    raise ValueError("unsupported BSON type 0x%02x" % value_type)


def bson_decode(raw):
    document, end = _decode_doc(raw, 0)
    if end != len(raw):
        raise ValueError("trailing data after BSON document")
    return document


def _encode_doc(document):
    body = bytearray()
    for name, value in document.items():
        if not isinstance(name, str):
            raise TypeError("BSON document keys must be strings")
        value_type, payload = _encode_value(value)
        body.append(value_type)
        body.extend(name.encode("utf-8"))
        body.append(0)
        body.extend(payload)
    total = 4 + len(body) + 1
    return struct.pack("<i", total) + bytes(body) + b"\x00"


def _encode_value(value):
    if isinstance(value, bool):
        return 0x08, b"\x01" if value else b"\x00"
    if isinstance(value, Int64):
        return 0x12, struct.pack("<q", int(value))
    if isinstance(value, int):
        if -(2**31) <= value < 2**31:
            return 0x10, struct.pack("<i", value)
        return 0x12, struct.pack("<q", value)
    if isinstance(value, float):
        return 0x01, struct.pack("<d", value)
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return 0x02, struct.pack("<i", len(raw) + 1) + raw + b"\x00"
    if isinstance(value, dict):
        return 0x03, _encode_doc(value)
    if isinstance(value, list):
        return 0x04, _encode_doc({str(i): item for i, item in enumerate(value)})
    if value is None:
        return 0x0A, b""
    raise TypeError("unsupported BSON value type: %r" % type(value))


def bson_encode(document):
    return _encode_doc(document)


def _patch_bson(raw, patcher):
    document = bson_decode(raw)
    patcher(document["BSON"])
    return bson_encode(document)


PATCHERS = {
    "description.json": lambda raw: _patch_json(raw, patch_description),
    "description.bson": lambda raw: _patch_bson(raw, patch_description),
    "override.json": lambda raw: _patch_json(raw, patch_override),
    "override.bson": lambda raw: _patch_bson(raw, patch_override),
    "main.js": patch_main_js,
    "appinfo.json": patch_appinfo,
}


def patch_settings(stock_files):
    for name in tm.UI_ARTIFACT_NAMES:
        raw = stock_files[name]
        if hashlib.sha256(raw).hexdigest() != STOCK_SETTINGS_SHA256[name]:
            raise ValueError("unsupported stock file: %s" % name)

    result = {name: PATCHERS[name](stock_files[name]) for name in tm.UI_ARTIFACT_NAMES}

    desc_json = json.loads(result["description.json"].decode("utf-8"))
    over_json = json.loads(result["override.json"].decode("utf-8"))
    desc = [item for item in desc_json if item.get("key") == "hdrDynamicToneMapping"]
    if len(desc) != 1:
        raise ValueError("patched description validation failed")
    hgig = [item for item in desc[0]["values"]["arrayExt"] if item.get("value") == "HGIG"]
    if len(hgig) != 1:
        raise ValueError("patched description validation failed")
    patched_overrides = [item for item in over_json if OVERRIDE_KEY_RE.match(item.get("key", ""))]
    if len(patched_overrides) != 16 or any(item.get("vtype") != "ArrayExt" for item in patched_overrides):
        raise ValueError("patched override validation failed")
    return result


def render_patch_manifest():
    lines = [
        "cave|0x%x|0x%x|0x%x" % (CAVE_VADDR, CAVE_OFFSET, CAVE_SIZE),
        "call|0x%x|0x%x|0x%x|0x%x"
        % (
            ENUM_REGISTER_FUNC,
            CAVE_VADDR + 0x1000,
            ENUM_REGISTER_FUNC,
            ENUM_STOCK_TABLE_VADDR,
        ),
        "call|0x%x|0|0|0" % REFRESH_FUNC,
    ]
    for va in sorted(PATCHES):
        old, new = PATCHES[va]
        lines.append("site|0x%x|%s|%s" % (va, old.hex(), new.hex()))
    return "\n".join(lines) + "\n"
