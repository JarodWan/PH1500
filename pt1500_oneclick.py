#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
友华 PT1500-H10 光猫 一键 Telnet 工具（纯标准库，Windows / macOS / Linux 通用）

它做四件事：
  1. 持续刷新隐藏 CGI（默认 http://192.168.1.1:8080/cgi-bin/abcdidfope94e0934jiewru8ew414.cgi），
     让临时打开的 23 端口保持开启；
  2. 用正确的 IAC 协商方式连接 Telnet 并自动登录（避免 PuTTY 协商或手速慢导致窗口关闭）；
  3. 自动从本机 ARP 表读取光猫 MAC，按规则 TeleCom_<MAC后6位小写> 尝试 su 提权到 root；
  4. 执行 --command 指定的命令；不指定命令则进入交互式 shell。

用法示例：
    # 最简：交互模式（会交互式询问 telnet 登录密码）
    python3 pt1500_oneclick.py

    # 指定账号密码并执行只读命令
    python3 pt1500_oneclick.py --user admin --password 'TeleCom_1234' \\
        --command 'cat /proc/mtd' --command 'uname -a'

    # 联通/新版：账号 yhtcAdmin，密码 Cuc@YHfw
    python3 pt1500_oneclick.py --user yhtcAdmin --password 'Cuc@YHfw'

    # 手动指定 MAC 或 su 密码
    python3 pt1500_oneclick.py --mac 'FC:34:E2:12:34:56'
    python3 pt1500_oneclick.py --su-password 'TeleCom_123456'

    # 如果 CGI 需要登录 Web 后的 cookie，从浏览器开发者工具复制 Cookie 头传入
    python3 pt1500_oneclick.py --cookie 'SESSION=xxxx'

安全提示：仅在你自有或已获授权的设备上使用；连续输错 3 次 telnet/su 密码会被锁定几分钟。
"""
import argparse
import codecs
import getpass
import os
import re
import socket
import subprocess
import sys
import threading
import time
from urllib.request import Request, urlopen

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b[()][A-Z0-9]")
DEFAULT_USER = "admin"
DEFAULT_CGI = "http://{host}:8080/cgi-bin/abcdidfope94e0934jiewru8ew414.cgi"
SHELL_PROMPT = r"(?m)[^\r\n]*[$#]\s*$"
PROMPTS = [("prompt", SHELL_PROMPT)]


class Log:
    """带锁的日志/输出，避免 CGI 线程与主线程输出打架。"""

    def __init__(self):
        self._lock = threading.Lock()

    def _write(self, stream, text):
        with self._lock:
            stream.write(text)
            stream.flush()

    def out(self, text):
        """原样显示设备输出（去掉 ANSI 控制码，统一换行）。"""
        if not text:
            return
        t = ANSI_RE.sub("", text)
        t = t.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
        if not t.endswith("\n"):
            t += "\n"
        self._write(sys.stdout, t)

    def info(self, msg):
        self._write(sys.stdout, "[*] " + msg + "\n")

    def warn(self, msg):
        self._write(sys.stderr, "[!] " + msg + "\n")


class CgiKeeper(threading.Thread):
    """后台循环访问隐藏 CGI，让临时开放的 telnet 端口保持可用。"""

    def __init__(self, url, cookie=None, interval=0.7, log=None):
        super().__init__(daemon=True)
        self.url = url
        self.cookie = cookie
        self.interval = max(0.1, interval)
        self.log = log
        self._stop_evt = threading.Event()
        self.status = None
        self._first_report = True

    def run(self):
        while not self._stop_evt.is_set():
            headers = {"User-Agent": "Mozilla/5.0"}
            if self.cookie:
                headers["Cookie"] = self.cookie
            try:
                req = Request(self.url, headers=headers)
                with urlopen(req, timeout=1.5) as r:
                    body = r.read(200).decode("latin-1", "replace").strip()
                    self.status = "%s %s" % (r.status, body[:80])
            except Exception as e:  # noqa: BLE001 - 状态上报即可
                self.status = "ERR %s" % e
            if self.log and self._first_report:
                self._first_report = False
                self.log.info("CGI 刷新状态: %s" % self.status)
            self._stop_evt.wait(self.interval)

    def stop(self):
        self._stop_evt.set()


class TelnetSession:
    """最小可用的 Telnet 客户端：处理 IAC 协商，其余按文本处理。"""

    def __init__(self, host, port=23, connect_timeout=5.0):
        self.sock = socket.create_connection((host, port), timeout=connect_timeout)
        self.sock.settimeout(0.2)
        self._raw = b""
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.closed = False

    def _send_raw(self, data):
        try:
            self.sock.sendall(data)
        except OSError:
            self.closed = True

    def send_line(self, line):
        self._send_raw(line.encode("utf-8") + b"\r")

    def _parse(self, data):
        """返回解析出的普通文本，并顺手回应 WILL/DO 协商。"""
        self._raw += data
        raw = self._raw
        out = bytearray()
        i, n = 0, len(raw)
        while i < n:
            b = raw[i]
            if b != IAC:
                out.append(b)
                i += 1
                continue
            if i + 1 >= n:
                break
            c = raw[i + 1]
            if c == IAC:  # 转义的 0xFF
                out.append(IAC)
                i += 2
            elif c in (DO, DONT, WILL, WONT):
                if i + 2 >= n:
                    break
                opt = raw[i + 2]
                if c == WILL:
                    self._send_raw(bytes([IAC, DO, opt]))
                elif c == DO:
                    self._send_raw(bytes([IAC, WONT, opt]))
                i += 3
            elif c == SB:  # 子协商直接丢弃
                j = raw.find(bytes([IAC, SE]), i + 2)
                if j == -1:
                    break
                i = j + 2
            else:  # 双字节命令
                i += 2
        self._raw = raw[i:]
        if out:
            return self._decoder.decode(bytes(out))
        return ""

    def read_until(self, patterns, timeout):
        """
        patterns: [(名字, 正则), ...]
        返回 (读到的新文本, 命中的名字或 None)。超时/对端关闭时名字为 None。
        """
        compiled = [(name, re.compile(pat)) for name, pat in patterns]
        deadline = time.time() + timeout
        text = ""
        while True:
            clean = ANSI_RE.sub("", text).replace("\r", "")
            for name, cre in compiled:
                if cre.search(clean):
                    return text, name
            remaining = deadline - time.time()
            if remaining <= 0:
                return text, None
            self.sock.settimeout(min(0.2, remaining))
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                self.closed = True
                return text, None
            if not chunk:
                self.closed = True
                return text, None
            text += self._parse(chunk)

    def read_for(self, seconds):
        deadline = time.time() + seconds
        text = ""
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return text
            self.sock.settimeout(min(0.2, remaining))
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                self.closed = True
                return text
            if not chunk:
                self.closed = True
                return text
            text += self._parse(chunk)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def do_login(sess, user, password, log):
    """处理 login / Password 提示；成功返回 (True, '')，失败返回 (False, 原因)。"""
    pats = [
        ("user", r"(?im)(?:login|user\s*name|username)\s*:"),
        ("pass", r"(?im)password\s*:"),
        ("fail", r"(?i)(login\s*incorrect|incorrect|invalid|access\s+denied|failed|locked|too\s+many)"),
        ("shell", SHELL_PROMPT),
    ]
    sent_user = False
    sent_pass = False
    deadline = time.time() + 20
    while time.time() < deadline:
        text, name = sess.read_until(pats, 2.0)
        if text:
            log.out(text)
        if name == "user" and not sent_user:
            sess.send_line(user)
            sent_user = True
            continue
        if name == "pass" and not sent_pass:
            sess.send_line(password)
            sent_pass = True
            continue
        if name == "fail":
            return False, "设备提示认证失败或被锁定（多半密码不对；连续失败会锁几分钟）"
        if name == "shell" and sent_pass:
            return True, ""
        if sess.closed:
            return False, "连接被设备关闭（常见原因：密码错误、连续失败被锁定、或临时 telnet 窗口已关）"
    return False, "等待登录提示超时（请看上面设备输出）"


def do_su(sess, su_password, log):
    """发送 su 并输入 root 密码，成功返回 True。"""
    log.info("尝试 su 提权 ...")
    sess.send_line("su")
    pats = [
        ("pass", r"(?im)password\s*:"),
        ("fail", r"(?i)(incorrect|denied|failed|locked|not\s+found)"),
        ("root", r"(?m)[^\r\n]*#\s*$"),
        ("shell", r"(?m)[^\r\n]*\$\s*$"),
    ]
    sent = False
    deadline = time.time() + 10
    while time.time() < deadline:
        text, name = sess.read_until(pats, 2.5)
        if text:
            log.out(text)
        if name == "pass" and not sent:
            sess.send_line(su_password)
            sent = True
            continue
        if name == "root":
            return True
        if name == "fail":
            return False
        if name == "shell" and sent:
            return False
        if sess.closed:
            return False
    return False


def run_command(sess, cmd, log, timeout=10.0):
    """执行一条命令并等待提示符返回。"""
    if not cmd.strip():
        return True
    sess.send_line(cmd)
    text, name = sess.read_until(PROMPTS, timeout)
    if text:
        log.out(text)
    if name == "prompt":
        return True
    if sess.closed:
        log.warn("执行 %r 时连接已断开" % cmd)
        return False
    more = sess.read_for(1.0)
    if more:
        log.out(more)
    return not sess.closed


def interactive(sess, log):
    """行式交互：输入命令回车发送，Ctrl+C 或 exit 退出。"""
    log.info("已进入交互模式：输入命令回车执行，输入 exit 退出（需要管道/自动化请用 --command）")
    stop = threading.Event()

    def reader():
        while not stop.is_set() and not sess.closed:
            t = sess.read_for(0.2)
            if t:
                log.out(t)

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    try:
        while not sess.closed:
            try:
                line = sys.stdin.readline()
            except KeyboardInterrupt:
                break
            if line == "":
                break
            line = line.rstrip("\r\n")
            if line.strip().lower() in ("exit", "quit"):
                break
            sess.send_line(line)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        th.join(timeout=1)


def derive_su_password(mac):
    """由 MAC 推导 PT1500-H10 的 root 密码：TeleCom_ + MAC 后 6 位小写。"""
    norm = re.sub(r"[^0-9a-fA-F]", "", mac or "").lower()
    if len(norm) != 12:
        return None
    return "TeleCom_" + norm[-6:]


def normalize_mac(text):
    """把 MAC 规范成小写 xx:xx:xx:xx:xx:xx；格式不对返回 None。"""
    if not text:
        return None
    parts = text.strip().replace("-", ":").split(":")
    if len(parts) != 6:
        return None
    if any(not re.fullmatch(r"[0-9a-fA-F]{1,2}", p) for p in parts):
        return None
    return ":".join("%02x" % int(p, 16) for p in parts)


def mac_problem(mac):
    """判断 MAC 是否属于明显不能用于自动推导 su 的值；正常返回 None。"""
    octets = [int(x, 16) for x in mac.split(":")]
    if octets == [0] * 6:
        return "全 00 地址"
    if octets == [0xff] * 6:
        return "广播地址"
    if octets[0] & 1:
        return "组播地址（首字节最低位为 1）"
    if octets[3:] == [0, 0, 0]:
        return "后三字节全为 0，像是占位 MAC（友华 OUI fc:34:e2 的起始地址就是 fc:34:e2:00:00:00）"
    return None


def _run(cmd, timeout=4):
    """执行一个辅助命令并返回 stdout；失败返回空串。"""
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return cp.stdout or ""
    except Exception:  # noqa: BLE001 - 取不到就返回空串
        return ""


# macOS 的 arp 输出不补前导零（例如 4:56:65:f2:fc:cc），因此每段允许 1~2 位十六进制
_MAC_TEXT_RE = re.compile(
    r"(?i)(?<![0-9a-f:])((?:[0-9a-f]{1,2}:){5}[0-9a-f]{1,2}|(?:[0-9a-f]{1,2}-){5}[0-9a-f]{1,2})(?![0-9a-f:])"
)


def _mac_from_text(text):
    """从 arp 输出的一行/一段文本中提取并规范化 MAC。"""
    m = _MAC_TEXT_RE.search(text or "")
    if not m:
        return None
    parts = re.split(r"[:-]", m.group(1))
    return ":".join("%02x" % int(p, 16) for p in parts)


def detect_mac(host):
    """从系统 ARP 表读取光猫 MAC（必要时先 ping 一次触发 ARP）。

    返回规范化的小写 xx:xx:xx:xx:xx:xx，读不到返回 None。
    这里只读取操作系统邻居表，不会向设备写入任何 MAC 配置。
    """
    host_re = re.compile(r"(?<![\d.])" + re.escape(host) + r"(?![\d.])")

    def lookup():
        win = sys.platform.startswith("win")
        out = _run(["arp", "-a", host] if win else ["arp", "-n", host])
        mac = _mac_from_text(out)
        if mac:
            return mac
        out = _run(["arp", "-a"] if win else ["arp", "-an"])
        for line in out.splitlines():
            # 精确匹配 IP，避免 192.168.1.1 误配 192.168.1.10
            if host_re.search(line):
                mac = _mac_from_text(line)
                if mac:
                    return mac
        if sys.platform.startswith("linux"):
            out = _run(["ip", "neigh", "show", "to", host])
            for line in out.splitlines():
                if host_re.match(line.strip()):
                    mac = _mac_from_text(line)
                    if mac:
                        return mac
        return None

    mac = lookup()
    if mac:
        return mac
    # 表项不存在时先 ping 一下让系统做一次 ARP 解析
    if sys.platform.startswith("win"):
        _run(["ping", "-n", "1", "-w", "1000", host], timeout=3)
    elif sys.platform == "darwin":
        _run(["ping", "-c", "1", "-t", "1", host], timeout=3)
    else:
        _run(["ping", "-c", "1", "-W", "1", host], timeout=3)
    return lookup()


def build_parser():
    ap = argparse.ArgumentParser(
        description="友华 PT1500-H10 一键开启 Telnet + 自动登录 + su 提权 + 执行命令",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python3 pt1500_oneclick.py\n"
            "  python3 pt1500_oneclick.py --user admin --password 'TeleCom_1234' -c 'cat /proc/mtd'\n"
            "  python3 pt1500_oneclick.py --user yhtcAdmin --password 'Cuc@YHfw'\n"
            "  python3 pt1500_oneclick.py --mac 'FC:34:E2:12:34:56'\n"
        ),
    )
    ap.add_argument("--host", default="192.168.1.1", help="光猫管理 IP（默认 192.168.1.1）")
    ap.add_argument("--port", type=int, default=23, help="Telnet 端口（默认 23）")
    ap.add_argument("--user", default=os.environ.get("PT_USER", DEFAULT_USER),
                    help="Telnet 用户名（默认 admin；联通/新版可试 yhtcAdmin）")
    ap.add_argument("--password", default=os.environ.get("PT_TELNET_PASS"),
                    help="Telnet 登录密码；也可用环境变量 PT_TELNET_PASS，缺省时交互询问")
    ap.add_argument("--su-password", default=os.environ.get("PT_SU_PASS"),
                    help="su (root) 密码；也可用环境变量 PT_SU_PASS；不填则按 MAC 自动推导")
    ap.add_argument("--mac", help="光猫 MAC（用于推导 su 密码；不填则尝试从 ARP 表获取）")
    ap.add_argument("--no-su", action="store_true", help="不提权，只保持受限 shell ($)")
    ap.add_argument("--no-cgi", action="store_true", help="不访问隐藏 CGI（用于 telnet 端口常开的情况）")
    ap.add_argument("--cgi-url", default=None,
                    help="自定义开 telnet 的 CGI 地址（默认 8080 端口的隐藏 CGI）")
    ap.add_argument("--cookie", default=os.environ.get("PT_WEB_COOKIE"),
                    help="访问 CGI 时携带的 Cookie（部分固件要求先登录 Web；也可用 PT_WEB_COOKIE 环境变量）")
    ap.add_argument("--refresh-interval", type=float, default=0.7, help="CGI 刷新间隔秒（默认 0.7）")
    ap.add_argument("--connect-timeout", type=float, default=5.0, help="连接超时秒（默认 5）")
    ap.add_argument("--command-timeout", type=float, default=10.0, help="单条命令等待提示符的超时秒（默认 10）")
    ap.add_argument("--command", "-c", action="append", default=None,
                    help="登录后要执行的命令，可重复指定；不指定则进入交互模式")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    log = Log()

    if not args.password:
        if not sys.stdin.isatty():
            log.warn("缺少 Telnet 密码：请用 --password 或环境变量 PT_TELNET_PASS 指定")
            return 2
        try:
            args.password = getpass.getpass("Telnet 登录密码 (%s@%s): " % (args.user, args.host))
        except (KeyboardInterrupt, EOFError):
            return 130

    keeper = None
    if not args.no_cgi:
        url = args.cgi_url or DEFAULT_CGI.format(host=args.host)
        keeper = CgiKeeper(url, cookie=args.cookie, interval=args.refresh_interval, log=log)
        keeper.start()
        log.info("已启动 CGI 刷新线程（保持 Telnet 开启）：%s" % url)
        time.sleep(0.4)

    su_password = args.su_password
    if not args.no_su and not su_password:
        mac = None
        if args.mac:
            mac = normalize_mac(args.mac)
            if mac is None:
                log.warn("--mac 格式不正确（应类似 fc:34:e2:12:34:56），跳过自动 su")
        else:
            mac = detect_mac(args.host)
            if mac:
                log.info("本机 ARP 表显示 %s 的 MAC=%s" % (args.host, mac))
        if mac:
            problem = mac_problem(mac)
            if problem:
                log.warn("MAC=%s 不像是设备的真实 MAC：%s；不会用它自动推导 su。请核对光猫标签/原厂 env 后用 --mac 或 --su-password 指定"
                         % (mac, problem))
            else:
                derived = derive_su_password(mac)
                if derived:
                    su_password = derived
                    log.info("使用 %s 的 MAC=%s，将尝试 su 密码 %s" % (args.host, mac, derived))
        else:
            log.warn("未从 ARP 表获取到 %s 的 MAC，跳过自动 su；可用 --mac 或 --su-password 指定" % args.host)

    sess = None
    try:
        last_err = None
        deadline = time.time() + max(args.connect_timeout, 3.0)
        while time.time() < deadline:
            try:
                sess = TelnetSession(args.host, args.port, args.connect_timeout)
                break
            except OSError as e:
                last_err = e
                if keeper is not None and not keeper.is_alive():
                    break
                time.sleep(0.3)
        if sess is None:
            log.warn("连接 %s:%s 失败: %s" % (args.host, args.port, last_err))
            return 1

        ok, msg = do_login(sess, args.user, args.password, log)
        if not ok:
            log.warn("Telnet 登录失败：" + msg)
            return 1
        log.info("Telnet 登录成功")

        if not args.no_su and su_password:
            if do_su(sess, su_password, log):
                log.info("已提权到 root（提示符为 #）")
            else:
                log.warn("su 提权失败（密码不对或已触发锁定），继续使用受限 shell")
        else:
            log.info("当前不执行 su，保持受限 shell（提示符为 $）")

        if args.command:
            for cmd in args.command:
                if not run_command(sess, cmd, log, args.command_timeout):
                    return 1
            return 0

        interactive(sess, log)
        return 0
    except KeyboardInterrupt:
        return 130
    finally:
        if sess is not None:
            sess.close()
        if keeper is not None:
            keeper.stop()


if __name__ == "__main__":
    sys.exit(main())
