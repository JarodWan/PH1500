#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
友华 PT1500-H10 原厂 env 备份 / factory 镜像 只读检查工具（纯标准库）。

复刻 rtl9617c-factory（上游 lyq1996/rtl9617c-factory）对
youhua-pt1500-h10-ct-2p5g 的 env 选择、kp_* 字段校验和 factory 布局，
用来定位 “invalid MAC value / invalid unicast MAC / keyparam ... missing”
等报错，并核对已生成的 factory.bin 是否与本机 env 一致。

本脚本只读，不修改任何输入文件，也不会连接光猫。

用法：
  python3 pt1500_check_env.py                      # 检查当前目录 mtd1_env.bin + mtd2_env2.bin
  python3 pt1500_check_env.py --env a.bin --env2 b.bin
  python3 pt1500_check_env.py --env mtd1_env.bin --factory factory.bin
  python3 pt1500_check_env.py --env mtd1_env.bin --expected-mac 'FC:34:E2:D0:4C:2C'
  python3 pt1500_check_env.py --json

退出码：0 = 没有 ERROR（可有 WARN）；1 = 有 ERROR；2 = 参数错误。
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import zlib
from pathlib import Path

FACTORY_SIZE = 64 * 1024
MODEL = "youhua-pt1500-h10-ct-2p5g"

# 字段布局：name -> (offset, capacity)；来自 rtl9617c-factory 的 layout 表（PT1500 仅用 env 源）
FIELD_OFF = {
    "BASE_MAC": 0x1000,
    "EPON_MAC": 0x1010,
    "PON_SN": 0x1020,
    "DEVICE_SN": 0x1030,
    "PON_VENDOR_ID": 0x1050,
    "OAM_MODEL": 0x1060,
    "EQUIPMENT_ID": 0x1070,
    "HARDWARE_VERSION": 0x1090,
    "SOFTWARE_VERSION": 0x10B0,
    "OMCC_VERSION": 0x10D0,
}
FIELD_CAP = {
    "BASE_MAC": 0x10,
    "EPON_MAC": 0x06,
    "PON_SN": 0x10,
    "DEVICE_SN": 0x20,
    "PON_VENDOR_ID": 0x10,
    "OAM_MODEL": 0x10,
    "EQUIPMENT_ID": 0x20,
    "HARDWARE_VERSION": 0x20,
    "SOFTWARE_VERSION": 0x20,
    "OMCC_VERSION": 0x10,
}
STRING_FIELDS = [k for k in FIELD_OFF if k not in ("BASE_MAC", "EPON_MAC")]
REQUIRED_KEYS = ["kp_ucaBaseMacAddr", "kp_ulNumMacAddrs", "kp_szXponSN"]
HEX_RE = re.compile(r"^[0-9a-fA-F]+$")


class Report:
    def __init__(self):
        self.lines = []
        self.errors = []
        self.warnings = []

    def add(self, level, msg):
        self.lines.append((level, msg))
        if level == "ERROR":
            self.errors.append(msg)
        elif level == "WARN":
            self.warnings.append(msg)

    def header(self, title):
        self.lines.append(("H", title))


# ----------------------------------------------------------------------------
# MAC 工具（与 rtl9617c-factory src/mac.rs 一致）
# ----------------------------------------------------------------------------
def parse_mac(value):
    """只去掉 ':'，要求剩下正好 12 位十六进制；不 trim。返回 6 字节或 None。"""
    hexs = value.replace(":", "")
    if len(hexs) != 12 or HEX_RE.fullmatch(hexs) is None:
        return None
    return bytes.fromhex(hexs)


def format_mac(mac):
    return ":".join("%02x" % b for b in mac)


def unicast_problem(mac):
    if mac == b"\x00" * 6:
        return "全 00 地址"
    if mac[0] & 1:
        return "组播/广播地址（首字节最低位为 1）"
    return None


def normalize_mac_arg(text):
    """--expected-mac 用：宽松接受冒号/横线/裸 12 位。"""
    hexs = re.sub(r"[^0-9a-fA-F]", "", text or "")
    if len(hexs) != 12:
        return None
    return bytes.fromhex(hexs)


# ----------------------------------------------------------------------------
# U-Boot env 解析（与 rtl9617c-factory src/env.rs 一致）
# ----------------------------------------------------------------------------
def flags_newer(candidate, current):
    """8 位环绕比较：candidate 比 current 新返回 True。"""
    diff = (candidate - current) & 0xFF
    if diff >= 0x80:
        diff -= 0x100
    return diff > 0


def parse_entries(body):
    entries = {}
    ordered = []
    dups = []
    nonutf8 = 0
    noeq = 0
    for raw in body.split(b"\x00"):
        if raw == b"":
            break
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            nonutf8 += 1
            continue
        if "=" not in text:
            noeq += 1
            continue
        key, val = text.split("=", 1)
        if key in entries:
            dups.append(key)
        entries[key] = val
        ordered.append((key, val))
    return entries, ordered, dups, nonutf8, noeq


def parse_env(data):
    res = {
        "size": len(data),
        "valid": False,
        "problems": [],
        "entries": {},
        "dups": [],
        "nonutf8": 0,
        "noeq": 0,
        "flags": data[4] if len(data) > 4 else None,
        "stored_crc": None,
        "calc_crc": None,
        "body_len": max(0, len(data) - 5),
    }
    if len(data) < 8:
        res["problems"].append("文件只有 %d 字节，不足 8 字节，不可能是 U-Boot env 分区" % len(data))
        return res
    res["stored_crc"] = int.from_bytes(data[0:4], "little")
    res["calc_crc"] = zlib.crc32(data[5:]) & 0xFFFFFFFF
    if data[0:4] == b"\xff\xff\xff\xff":
        res["problems"].append("文件头 4 字节为 FFFFFFFF（空分区 / 全 FF），上游直接视为无效")
        return res
    entries, ordered, dups, nonutf8, noeq = parse_entries(data[5:])
    res["entries"] = entries
    res["dups"] = dups
    res["nonutf8"] = nonutf8
    res["noeq"] = noeq
    if res["stored_crc"] != res["calc_crc"]:
        res["problems"].append(
            "CRC32 不符：文件头记录 0x%08x，按 data[5:] 共 %d 字节计算为 0x%08x"
            % (res["stored_crc"], res["body_len"], res["calc_crc"])
        )
        return res
    if not entries:
        res["problems"].append("CRC 正确，但解析不出任何 key=value 条目")
        return res
    res["valid"] = True
    return res


# ----------------------------------------------------------------------------
# env 字段校验（与 rtl9617c-factory src/source/keyparam.rs 一致）
# ----------------------------------------------------------------------------
def non_empty(entries, key):
    v = entries.get(key)
    if v is None:
        return None
    t = v.strip()
    return t if t else None


def parse_rust_u32(text):
    # Rust u32::from_str 接受可选 '+' 和纯十进制数字，不接受空格/下划线/负号
    if re.fullmatch(r"\+?[0-9]+", text) is None:
        return None
    val = int(text.lstrip("+"))
    if val > 0xFFFFFFFF:
        return None
    return val


def vendor_from_pon_sn(sn):
    b = sn.encode("utf-8")
    if len(b) == 12 and all(0x21 <= x <= 0x7E for x in b[:4]):
        return b[:4].decode("ascii")
    if len(b) == 16 and all(c in b"0123456789abcdefABCDEF" for c in b):
        out = bytearray()
        for i in range(4):
            x = int(b[i * 2:i * 2 + 2], 16)
            if not (0x21 <= x <= 0x7E):
                return None
            out.append(x)
        return out.decode("ascii")
    return None


def oam_model_from_product_class(product):
    base = product.split("-", 1)[0].strip()
    ascii_txt = "".join(c for c in base if c.isascii() and c.isalnum())
    if not ascii_txt:
        return None
    return ascii_txt if len(ascii_txt) <= 4 else ascii_txt[-4:]


def format_omcc_version(raw):
    text = raw.strip()
    if not text:
        return None
    if text.startswith("0x") or text.startswith("0X"):
        hexpart = text[2:]
        if not hexpart or HEX_RE.fullmatch(hexpart) is None:
            return None
        val = int(hexpart, 16)
    else:
        if not re.fullmatch(r"\+?[0-9]+", text):
            return None
        val = int(text)
    if val == 0 or val > 0xFF:
        return None
    return "0x%02x" % val


def printable_ascii(s):
    return all(0x20 <= ord(c) <= 0x7E for c in s)


def evaluate_env(entries):
    """返回 (lines, sections, info)。lines=[(level,msg)]；sections=[(name, data_bytes, display)]。"""
    lines = []
    sections = []
    info = {"mac": None, "mac_raw": entries.get("kp_ucaBaseMacAddr"), "mac_count": None, "pon_sn": None}

    def add(level, msg):
        lines.append((level, msg))

    def add_string(name, value, source):
        cap = FIELD_CAP[name]
        off = FIELD_OFF[name]
        data = value.encode("utf-8")
        if len(data) + 1 > cap:
            add("ERROR", "string field does not fit: %d bytes > %d capacity（%s @0x%04X，来源：%s）"
                % (len(data) + 1, cap, name, off, source))
            return
        if not printable_ascii(value):
            add("WARN", "%s 含非可打印 ASCII 字符（来源：%s），上游按 UTF-8 字节原样写入，请核对" % (name, source))
        sections.append((name, data, "%r ← %s" % (value, source)))
        add("INFO", "%s = %r  [偏移 0x%04X，容量 %d 字节（含结尾 NUL），最多 %d 字节] ← %s"
            % (name, value, off, cap, cap - 1, source))

    # ---- 必需 key 是否存在 ----
    for key in REQUIRED_KEYS:
        if key not in entries:
            add("ERROR", "keyparam %s is missing from the environment" % key)

    # ---- BASE MAC ----
    base_mac = None
    if "kp_ucaBaseMacAddr" in entries:
        raw = entries["kp_ucaBaseMacAddr"]
        add("INFO", "原始值 kp_ucaBaseMacAddr = %r" % raw)
        mac = parse_mac(raw)
        if mac is None:
            add("ERROR", "invalid MAC value: %s" % raw)
            stripped = raw.strip()
            if stripped != raw and parse_mac(stripped) is not None:
                add("HINT", "该值首尾有多余空白；上游不做 trim，去掉空白后是合法的 %s" % format_mac(parse_mac(stripped)))
            elif parse_mac(stripped.replace("-", ":").replace(" ", "")) is not None:
                add("HINT", "看起来是分隔符/空白问题；上游只允许 ':' 或不加分隔符的 12 位十六进制")
            elif len(raw.replace(":", "")) == 12:
                add("HINT", "长度是 12 但含有非十六进制字符；请检查是否混入了引号、空格、'0x' 或其他字符")
            else:
                add("HINT", "去掉 ':' 后应正好 12 位十六进制（现在是 %d 位）；请对照设备标签/原厂 env 的真实 MAC"
                    % len(raw.replace(":", "")))
        else:
            info["mac"] = format_mac(mac)
            problem = unicast_problem(mac)
            if problem:
                add("ERROR", "invalid unicast MAC: %s（%s）" % (format_mac(mac), problem))
                add("HINT", "这不是正常的单播设备 MAC，常见于 env 被恢复默认/清空、或 MAC 被写成全 0/组播地址；请用设备标签上的真实 MAC 核对")
            else:
                base_mac = mac
                add("OK", "MAC 格式与单播校验通过：%s" % format_mac(mac))

    # ---- kp_ulNumMacAddrs ----
    mac_count = None
    if "kp_ulNumMacAddrs" in entries:
        raw = entries["kp_ulNumMacAddrs"]
        add("INFO", "原始值 kp_ulNumMacAddrs = %r" % raw)
        val = parse_rust_u32(raw.strip())
        if val is None:
            add("ERROR", "invalid kp_ulNumMacAddrs: 无法按 Rust u32 解析（只接受 trim 后的十进制无符号整数）")
        else:
            mac_count = val
            info["mac_count"] = val
            add("OK", "kp_ulNumMacAddrs = %d" % val)
            if val == 0:
                add("WARN", "kp_ulNumMacAddrs 为 0：上游不会拒绝，但请与原厂备份核对")
            elif val > 256:
                add("WARN", "kp_ulNumMacAddrs = %d 偏大，请核对" % val)

    # ---- kp_szXponSN ----
    pon_sn = None
    if "kp_szXponSN" in entries:
        raw = entries["kp_szXponSN"]
        add("INFO", "原始值 kp_szXponSN = %r" % raw)
        sn = raw.strip()
        pon_sn = sn
        info["pon_sn"] = sn
        raw_b = sn.encode("utf-8")
        if len(raw_b) + 1 > FIELD_CAP["PON_SN"]:
            add("ERROR", "string field does not fit: %d bytes > %d capacity（PON_SN，容量 0x10 含结尾 NUL，即最多 15 字节）"
                % (len(raw_b) + 1, FIELD_CAP["PON_SN"]))
        else:
            add("OK", "PON_SN（trim 后）= %r，%d 字节" % (sn, len(raw_b)))
            if sn == "":
                add("WARN", "PON_SN 为空字符串，生成的 factory 中该字段为空")
            elif not printable_ascii(sn):
                add("WARN", "PON_SN 含非可打印 ASCII 字符，请核对")

    # ---- 组装会写入 factory 的 MAC 段 ----
    if base_mac is not None and mac_count is not None:
        sections.append(("BASE_MAC", base_mac + struct.pack("<I", mac_count),
                         "%s + count=%d" % (format_mac(base_mac), mac_count)))
        sections.append(("EPON_MAC", base_mac, format_mac(base_mac)))
        add("INFO", "BASE_MAC = %s，count = %d（偏移 0x1000）" % (format_mac(base_mac), mac_count))
        add("INFO", "EPON_MAC = %s（偏移 0x1010，等于 BASE_MAC）" % format_mac(base_mac))
    else:
        add("HINT", "BASE_MAC / EPON_MAC 段无法生成：需要 kp_ucaBaseMacAddr 通过校验且 kp_ulNumMacAddrs 能解析")

    # ---- PON_SN 段 ----
    if pon_sn is not None:
        raw_b = pon_sn.encode("utf-8")
        if len(raw_b) + 1 <= FIELD_CAP["PON_SN"]:
            add_string("PON_SN", pon_sn, "kp_szXponSN（trim 后）")

    # ---- DEVICE_SN ----
    device_sn = non_empty(entries, "kp_szSerialNumber")
    if device_sn is not None:
        add_string("DEVICE_SN", device_sn, "kp_szSerialNumber")
    else:
        add("INFO", "DEVICE_SN 省略（kp_szSerialNumber 缺失或为空）")

    # ---- PON_VENDOR_ID ----
    vendor_val = None
    vendor_src = None
    pv = non_empty(entries, "kp_szPonVendorId")
    if pv is not None:
        vendor_val, vendor_src = pv, "kp_szPonVendorId"
    else:
        if pon_sn is not None:
            derived = vendor_from_pon_sn(pon_sn)
            if derived is not None:
                vendor_val, vendor_src = derived, "由 PON_SN=%r 推导" % pon_sn
        if vendor_val is None:
            kv = non_empty(entries, "kp_szVendor")
            if kv is not None:
                vendor_val, vendor_src = kv[:4], "kp_szVendor 前 4 个字符"
    if vendor_val is not None:
        add_string("PON_VENDOR_ID", vendor_val, vendor_src)
    else:
        add("INFO", "PON_VENDOR_ID 省略（kp_szPonVendorId、PON_SN 推导、kp_szVendor 都取不到值）")

    # ---- product class / OAM_MODEL / EQUIPMENT_ID ----
    product_class = non_empty(entries, "kp_szProductClass")
    oam = non_empty(entries, "kp_szOamModel")
    if oam is not None:
        add_string("OAM_MODEL", oam, "kp_szOamModel")
    elif product_class is not None:
        derived = oam_model_from_product_class(product_class)
        if derived is not None:
            add_string("OAM_MODEL", derived, "由 kp_szProductClass=%r 推导" % product_class)
        else:
            add("INFO", "OAM_MODEL 省略（kp_szOamModel 为空，kp_szProductClass 也推导不出字母数字）")
    else:
        add("INFO", "OAM_MODEL 省略（kp_szOamModel 为空，kp_szProductClass 缺失或为空）")

    if product_class is not None:
        add_string("EQUIPMENT_ID", product_class, "kp_szProductClass")
    else:
        add("INFO", "EQUIPMENT_ID 省略（kp_szProductClass 缺失或为空）")

    # ---- HARDWARE_VERSION ----
    hw = non_empty(entries, "kp_szHwVersion")
    if hw is not None:
        add_string("HARDWARE_VERSION", hw, "kp_szHwVersion")
    else:
        add("INFO", "HARDWARE_VERSION 省略（kp_szHwVersion 缺失或为空）")

    # ---- SOFTWARE_VERSION ----
    sw_active_raw = entries.get("sw_active")
    if sw_active_raw is not None and sw_active_raw.strip() == "1":
        first, second = "sw_version1", "sw_version0"
    else:
        first, second = "sw_version0", "sw_version1"
    sw = non_empty(entries, first) or non_empty(entries, second)
    if sw is not None:
        used = first if non_empty(entries, first) is not None else second
        add_string("SOFTWARE_VERSION", sw, "%s（sw_active=%r，优先 %s 再 %s）"
                   % (used, sw_active_raw, first, second))
    else:
        add("INFO", "SOFTWARE_VERSION 省略（%s 与 %s 都缺失或为空）" % (first, second))

    # ---- OMCC_VERSION ----
    omcc_raw = non_empty(entries, "omcc_version")
    if omcc_raw is not None:
        fmt = format_omcc_version(omcc_raw)
        if fmt is None:
            add("WARN", "omcc_version=%r 无法解析为 1~255 的十进制或 0x 十六进制（或等于 0），上游会静默省略 OMCC_VERSION"
                % omcc_raw)
        else:
            add_string("OMCC_VERSION", fmt, "omcc_version=%r 格式化" % omcc_raw)
    else:
        add("INFO", "OMCC_VERSION 省略（omcc_version 缺失或为空）")

    sections.sort(key=lambda x: FIELD_OFF[x[0]])
    return lines, sections, info


# ----------------------------------------------------------------------------
# factory.bin 检查
# ----------------------------------------------------------------------------
def inspect_factory(data, env_sections, rep):
    """检查 64 KiB factory 镜像内容；env_sections 为 None 表示无法与 env 对比。"""
    rep.header("factory 镜像检查")
    if len(data) != FACTORY_SIZE:
        rep.add("ERROR", "factory.bin 大小 %d 字节，PT1500-H10 应为 %d 字节（64 KiB）；U-Boot failsafe 只校验大小，大小不符会拒绝刷入"
                % (len(data), FACTORY_SIZE))
    else:
        rep.add("OK", "factory.bin 大小 = 65536 字节（64 KiB）")
    if len(data) < FIELD_OFF["OMCC_VERSION"] + FIELD_CAP["OMCC_VERSION"]:
        rep.add("ERROR", "factory.bin 太小，不足以包含 OMCC_VERSION 字段，无法继续解析")
        return

    parsed = {}
    base = data[0x1000:0x1006]
    cnt = struct.unpack("<I", data[0x1006:0x100A])[0]
    epon = data[0x1010:0x1016]
    parsed["BASE_MAC"] = base
    parsed["EPON_MAC"] = epon
    rep.add("INFO", "factory BASE_MAC = %s，count = %d" % (format_mac(base), cnt))
    rep.add("INFO", "factory EPON_MAC = %s" % format_mac(epon))
    for name in STRING_FIELDS:
        off, cap = FIELD_OFF[name], FIELD_CAP[name]
        seg = data[off:off + cap]
        if seg == b"\xff" * cap:
            rep.add("INFO", "factory %s = (未写入，整段 0xFF)" % name)
            continue
        nul = seg.find(b"\x00")
        if nul < 0:
            rep.add("WARN", "factory %s 在 %d 字节容量内没有 NUL 结尾，可能不是工具正常产出的镜像" % (name, cap))
            raw = seg.rstrip(b"\xff")
            parsed[name] = raw
        else:
            raw = seg[:nul]
            parsed[name] = raw
            tail = seg[nul + 1:]
            if tail != b"\xff" * len(tail):
                rep.add("WARN", "factory %s 的 NUL 之后存在非 0xFF 残留字节" % name)
        rep.add("INFO", "factory %s = %r" % (name, raw))

    # 已知字段之外应全为 0xFF（上游以 0xFF 填满 64 KiB 后逐字段写入）
    covered = bytearray(FACTORY_SIZE)
    for name in FIELD_OFF:
        off, cap = FIELD_OFF[name], FIELD_CAP[name]
        covered[off:off + cap] = b"\x01" * cap
    unexpected = [i for i in range(FACTORY_SIZE) if not covered[i] and data[i] != 0xFF]
    if unexpected:
        rep.add("WARN", "factory 在已知字段之外有 %d 个非 0xFF 字节（首个偏移 0x%04X）；PT1500 的 env 源 factory 其余区域预期全为 0xFF，请确认镜像来源/机型"
                % (len(unexpected), unexpected[0]))
    else:
        rep.add("OK", "已知字段以外区域全为 0xFF（符合 env 源 factory 的格式）")

    if env_sections is None:
        rep.add("INFO", "没有可用的 env 校验结果，跳过 factory 与 env 的一致性对比")
        return

    expected_names = set()
    for name, sdata, desc in env_sections:
        expected_names.add(name)
        off, cap = FIELD_OFF[name], FIELD_CAP[name]
        actual = data[off:off + cap]
        if name in ("BASE_MAC", "EPON_MAC"):
            exp = sdata + b"\xff" * (cap - len(sdata))
        else:
            exp = sdata + b"\x00" + b"\xff" * (cap - len(sdata) - 1)
        if actual == exp:
            rep.add("OK", "factory %s 与本机 env 预期一致" % name)
        else:
            if name == "BASE_MAC":
                exp_desc = "%s count=%d" % (format_mac(sdata[:6]), struct.unpack("<I", sdata[6:10])[0])
            elif name == "EPON_MAC":
                exp_desc = format_mac(sdata)
            else:
                exp_desc = repr(sdata)
            rep.add("ERROR", "factory %s 与本机 env 预期不一致：factory 实际=%r，按本机 env 应为 %s"
                    % (name, actual.rstrip(b"\xff").rstrip(b"\x00") if name not in ("BASE_MAC", "EPON_MAC") else actual.hex(), exp_desc))
    for name in STRING_FIELDS:
        if name in parsed and name not in expected_names:
            rep.add("ERROR", "factory 中写入了 %s=%r，但本机 env 不会生成该字段；这个 factory 可能来自另一台设备/另一份 env"
                    % (name, parsed[name]))


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------
def read_file(path, rep, label):
    p = Path(path)
    if not p.is_file():
        rep.add("ERROR", "%s 文件不存在：%s" % (label, p))
        return None
    try:
        return p.read_bytes()
    except OSError as e:
        rep.add("ERROR", "读取 %s 失败：%s（%s）" % (label, p, e))
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="PT1500-H10 原厂 env 备份 / factory.bin 只读检查（复刻 rtl9617c-factory 上游校验）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 pt1500_check_env.py\n"
            "  python3 pt1500_check_env.py --env mtd1_env.bin --env2 mtd2_env2.bin\n"
            "  python3 pt1500_check_env.py --env mtd1_env.bin --factory factory.bin\n"
            "  python3 pt1500_check_env.py --env mtd1_env.bin --expected-mac FC:34:E2:D0:4C:2C\n"
        ),
    )
    ap.add_argument("--env", help="主 env 备份文件（默认 mtd1_env.bin）")
    ap.add_argument("--env2", help="备 env 备份文件（默认 mtd2_env2.bin）")
    ap.add_argument("--factory", help="已生成的 factory.bin，可选；给出则与本机 env 对比")
    ap.add_argument("--expected-mac", help="设备标签/Web 上的真实 LAN MAC（可选，用于核对 env 中 MAC 是否一致）")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = ap.parse_args(argv)

    if args.env is None and args.env2 is None:
        env_paths = ["mtd1_env.bin", "mtd2_env2.bin"]
    else:
        env_paths = [p for p in (args.env, args.env2) if p]

    rep = Report()
    env_data = {}
    env_parsed = {}
    for p in env_paths:
        data = read_file(p, rep, "env")
        if data is not None:
            env_data[p] = data
            env_parsed[p] = parse_env(data)

    expected_mac = None
    if args.expected_mac:
        expected_mac = normalize_mac_arg(args.expected_mac)
        if expected_mac is None:
            ap.error("--expected-mac 格式不正确，应类似 FC:34:E2:D0:4C:2C")

    rep.header("一、env 文件与 CRC")
    valid_items = []
    invalid_items = []
    for p in env_paths:
        if p not in env_parsed:
            continue
        d = env_parsed[p]
        rep.add("INFO", "%s：大小 %d 字节（0x%X），flags=0x%02X（%d），env 数据区 %d 字节，文件头 CRC=0x%08x，计算 CRC=0x%08x"
                % (p, d["size"], d["size"], d["flags"] or 0, d["flags"] or 0, d["body_len"],
                   d["stored_crc"] if d["stored_crc"] is not None else 0,
                   d["calc_crc"] if d["calc_crc"] is not None else 0))
        if d["valid"]:
            valid_items.append((p, d))
            rep.add("OK", "%s：CRC32 校验通过，解析到 %d 个 key=value 条目" % (p, len(d["entries"])))
            if d["dups"]:
                rep.add("WARN", "%s：存在重复 key（后出现的值覆盖前面的）：%s" % (p, ", ".join(sorted(set(d["dups"])))))
            if d["nonutf8"]:
                rep.add("WARN", "%s：有 %d 条条目不是 UTF-8，被上游跳过" % (p, d["nonutf8"]))
            if d["noeq"]:
                rep.add("WARN", "%s：有 %d 条条目不含 '='，被上游跳过" % (p, d["noeq"]))
        else:
            invalid_items.append((p, d))
            for prob in d["problems"]:
                rep.add("INFO", "%s：%s" % (p, prob))
            if d["entries"]:
                rep.add("INFO", "%s：CRC 虽不符，仍解析出 %d 个条目（仅作诊断参考，上游不会使用）" % (p, len(d["entries"])))

    if invalid_items:
        if valid_items:
            for p, d in invalid_items:
                rep.add("WARN", "%s 不是上游认可的有效 env（%s）；因为还有另一个有效分区，上游会自动忽略它，一般不影响生成"
                        % (p, "；".join(d["problems"])))
        else:
            for p, d in invalid_items:
                rep.add("ERROR", "%s 无效且没有其它有效分区，rtl9617c-factory 会报 no valid U-Boot environment partition" % p)

    chosen_path = None
    chosen = None
    if valid_items:
        best_p, best_d = valid_items[0]
        for p, d in valid_items[1:]:
            if flags_newer(d["flags"], best_d["flags"]):
                best_p, best_d = p, d
        gui_p, gui_d = valid_items[0]
        for p, d in valid_items[1:]:
            if d["flags"] > gui_d["flags"]:
                gui_p, gui_d = p, d
        chosen_path, chosen = best_p, best_d
        rep.add("INFO", "上游逻辑（8 位环绕比较 flags）选中：%s（flags=0x%02X）" % (best_p, best_d["flags"]))
        if gui_p != best_p:
            rep.add("WARN", "另一个工具的实现（qwe-qaq GUI）用普通 > 比较 flags，会选中 %s（flags=0x%02X）；两者结论不同，建议以官方 exe 为准，或重新做一份两分区一致的 env"
                    % (gui_p, gui_d["flags"]))
        for p, d in valid_items:
            if p != chosen_path:
                rep.add("INFO", "被忽略的有效分区：%s（flags=0x%02X，上游不会选它）" % (p, d["flags"]))

    chosen_lines = []
    chosen_sections = None
    chosen_info = None
    if chosen is not None:
        rep.header("二、选中分区 %s 的字段校验（上游 keyparam 规则）" % chosen_path)
        chosen_lines, chosen_sections, chosen_info = evaluate_env(chosen["entries"])
        for lvl, msg in chosen_lines:
            rep.add(lvl, msg)

        # 非选中有效分区：只做摘要，避免把不影响上游的旧坏值算成 ERROR
        for p, d in valid_items:
            if p == chosen_path:
                continue
            _l, _s, oinfo = evaluate_env(d["entries"])
            problems = [m for lvl, m in _l if lvl == "ERROR"]
            if problems:
                rep.add("WARN", "未被选中的分区 %s 字段有报错（当前不会被上游选中）：%s" % (p, "；".join(problems[:2])))
            else:
                rep.add("INFO", "未被选中的分区 %s 字段本身也能通过校验（MAC=%s）" % (p, oinfo.get("mac")))
    else:
        rep.header("二、字段校验")
        rep.add("ERROR", "没有有效 env，无法校验 kp_* 字段")

    # 期望 MAC 对比
    if expected_mac is not None:
        rep.header("三、与设备标签/Web MAC 核对")
        exp_txt = format_mac(expected_mac)
        if chosen_info is None:
            rep.add("INFO", "没有选中的有效 env，跳过与 %s 的对比" % exp_txt)
        elif chosen_info.get("mac") is None:
            rep.add("WARN", "选中的 env 中 MAC 未通过校验，无法与期望 MAC %s 对比" % exp_txt)
        elif chosen_info["mac"] == exp_txt:
            rep.add("OK", "env 中的 MAC %s 与期望值一致" % exp_txt)
        else:
            rep.add("ERROR", "env 中的 MAC %s 与期望值 %s 不一致：请确认是否拿错备份，或设备 MAC 是否被改过"
                    % (chosen_info["mac"], exp_txt))

    # factory 检查
    if args.factory:
        fdata = read_file(args.factory, rep, "factory")
        if fdata is not None:
            inspect_factory(fdata, chosen_sections, rep)

    rep.header("结论")
    if rep.errors:
        rep.add("ERROR", "发现 %d 个错误、%d 个警告：按当前 env 生成 factory 会失败或结果与本机不符，请先处理上面的 ERROR"
                % (len(rep.errors), len(rep.warnings)))
    else:
        rep.add("OK", "没有错误（%d 个警告）：选中的 env 可通过 rtl9617c-factory 的 MAC 与字段校验，可以生成 factory" % len(rep.warnings))
        rep.add("HINT", "本脚本只是离线复刻上游校验逻辑，不等于已在真机验证；对 PT1500 可继续用 rtl9617c-factory 生成并用 --factory 复核")

    if args.json:
        out = {
            "ok": not rep.errors,
            "errors": rep.errors,
            "warnings": rep.warnings,
            "report": [{"level": lvl, "message": msg} for lvl, msg in rep.lines],
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for lvl, msg in rep.lines:
            if lvl == "H":
                print("\n==== %s ====" % msg)
            else:
                print("[%s] %s" % (lvl, msg))
    return 0 if not rep.errors else 1


if __name__ == "__main__":
    sys.exit(main())
