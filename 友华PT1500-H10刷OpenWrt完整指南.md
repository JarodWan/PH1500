# 友华 PT1500-H10 刷 OpenWrt 完整操作指南（RTL9617C 版 · 两台机适用）

> 适用机型：**友华 PT1500-H10 的 Realtek RTL9617C 版本**（2.5GE + 3×GE，无 Wi-Fi，原厂为 XG-PON 光猫）。
> 整理日期：2026-12-31。资料均来自公开 GitHub 仓库与发布页；本文是操作手册，不是官方文档。
> ⚠️ 刷机会清空原厂系统与配置、失去保修。请先完整读完第 0 节再动手。

---

## 0. 动手前的两个硬前提

### 0.1 必须是 RTL9617C 版，海思版绝对不能刷

PT1500-H10 这个型号下面至少有两种完全不同的硬件：

| 版本 | 主控 | 说明 |
|---|---|---|
| **Realtek RTL9617C** | 4×Cortex-A55，512 MB RAM，256 MB NAND | ✅ 本指南适用 |
| 海思 Hi5682V300 | 双核 A55，DDR3 | ❌ **不适用**，刷入 RTL9617C 的 U-Boot/固件必砖 |

有拆机文章和用户晒单证实海思版确实存在。因此**每一台**都要先验明正身，不能看外壳型号就刷：

1. 最好打开外壳看主板/芯片丝印；
2. 或者在原厂 root shell 里执行：

```sh
cat /proc/cpuinfo
uname -a
cat /proc/mtd
```

RTL9617C 版应是 `aarch64`、4 核，且 `/proc/mtd` 与第 3 节分区表中的 17 个分区（mtd0 `boot`、mtd4 `ubi_device` 等）对得上。若看到 HiSilicon/Hi5682、双核，或分区表对不上，**立即停止，不要尝试任何一步**。

> 迁移工具会按原厂 mtd0 的 BL2/BL31/BL33 指纹识别机型，且会校验待刷 U-Boot 的 BL2/BL31 是否与原机一致。**只要工具不识别、报错或弹出“仍要强刷/Force”之类选项，一律停手，绝不强刷。**

同时不要拿其他型号的镜像混刷：只认 `youhua_pt1500_h10_2p5g`（等于 `youhua-pt1500-h10-ct-2p5g`）。这不是 OpenWrt 官方主线发布的目标，而是 `lyq1996` 维护的 RTL9617C 社区分支（target 为 taurus/generic）；也不要拿 OpenWrt 官方下载站的通用镜像来刷。

### 0.2 两台机器：一次只连一台、一套一套来

- 两台都用相同的默认 IP（原厂 `192.168.1.1`、新 U-Boot `192.168.0.1`），**同时上电/接线会冲突**。刷完第一台验收合格，再动第二台。
- 公共文件（迁移工具、U-Boot `boot.bin`、OpenWrt 固件）只需下载一份、核对一次；
- **每台机器各自备份、各自生成 factory.bin、各自记录校验值，严禁混用**。factory 里含本机的 MAC、PON SN 等身份与校准信息，刷错会导致两台身份重复。
- 给两台机贴标签（按原厂 MAC 尾号区分），备份目录分开：`unit-A-<MAC尾号>`、`unit-B-<MAC尾号>`。

---

## 1. 下载与校验（先把文件备齐）

### 1.1 推荐组合：官方上游最新发布（截至 2026-12-31）

| 用途 | 文件 / 来源 | SHA-256 |
|---|---|---|
| 原厂提权/迁移工具 v0.6.0 | [rtl9617c-migration-tools v0.6.0](https://github.com/lyq1996/rtl9617c-migration-tools/releases/tag/v0.6.0) → 资产 `rtl9617c-migration-tools` | `d59e44b7029a012f0fd12028b290895e11cc531ef60204385274bdca43a8159d` |
| U-Boot v0.9.0（完整 2 MiB `boot.bin`） | [rtl9617c-uboot v0.9.0](https://github.com/lyq1996/rtl9617c-uboot/releases/tag/v0.9.0) → 资产 `youhua-pt1500-h10-ct-2p5g.boot.bin` | `cb41bc0af7c318f213b860e43274a73f597d577b0a3cab5be18dbf780ce452a8` |
| factory 生成工具 v1.4（Windows x64） | [rtl9617c-factory v1.4](https://github.com/lyq1996/rtl9617c-factory/releases/tag/v1.4) → `rtl9617c-factory-v1.4-x86_64-pc-windows-gnu.zip` | `ef550239ee0a8576c2cbaa772f19704fc3158599f3404dd55173af9e122dbe16` |
| OpenWrt 固件（sysupgrade，必需） | [CI 滚动发布页](https://github.com/lu-1991/Taurus-openwrt-CI/releases/tag/rtl9617c-openwrt-youhua_pt1500_h10_2p5g-refactor) → 取文件名时间戳最新的 `openwrt-taurus-generic-youhua_pt1500_h10_2p5g-squashfs-sysupgrade-<构建时间>.itb` | 2026-12-28_072126 构建：`1c32c1aa72983b58b0486a337dfcf6b32cf7b9ae52847bc115e43c07feb311bc` |
| 救援用 initramfs（可选，本次首刷不用） | 同发布页 `...-initramfs-recovery-2026-12-28_072126.itb` | `e82d8b201a374d0a08378b29e0812eb22d390ee97f12c5dda03f689225d28e32` |

说明：

- U-Boot 资产要的是 **`.boot.bin`（完整 2 MiB mtd0 镜像）**，不是 `.fip.bin`，也不是 `manifest`/`sha256sums`。
- 固件发布是 **固定 tag 滚动更新**：上表哈希对应 2026-12-28_072126 构建（`version.buildinfo` 为 `r0-8efc586`）。如果隔几天你下载到的文件名时间戳变了，请以发布页最新文件及同页 `sha256sums` 为准，不要拿旧哈希去对不上新文件。
- factory v1.4 还有 Linux x86_64 的 gnu / musl 两个包，**没有 macOS 原生包**。Mac 用户请用 x86_64 虚拟机（Windows 或 Linux），或借一台 x64 电脑只做“生成 factory.bin”这一步（生成后把 64 KiB 的 `factory.bin` 传回即可）。

校验命令（macOS / Linux，在下载目录执行）：

```sh
shasum -a 256 rtl9617c-migration-tools youhua-pt1500-h10-ct-2p5g.boot.bin rtl9617c-factory-v1.4-x86_64-pc-windows-gnu.zip
# Linux 可把 shasum -a 256 换成 sha256sum
```

任何一项对不上：**删掉重下，不要刷**。

### 1.2 备选：yufan666 指南实测过的锁版组合

[yufan666/PT1500-H10-OpenWrt-Guide](https://github.com/yufan666/PT1500-H10-OpenWrt-Guide) 把它们打包并实测通过（SNAPSHOT `r0-5e878e1`，Linux 6.18.64）。如果你想完全复刻已验证环境，可以整套使用它的文件，**不要和 1.1 的哈希混搭**：

| 该仓库内文件 | SHA-256 | 说明 |
|---|---|---|
| `firmware/openwrt-pt1500-h10-sysupgrade.itb` | `bfe1a0bfe301a5273282d2301ed77221490060b67fbd23f03953d3fa8de4cffa` | 实为 2026-12-14_163640 CI 构建 |
| `firmware/youhua-pt1500-h10-ct-2p5g.boot.bin` | `df13e716ea199ae9fb451672034e679fbac2e4aa0a7d0a3d18da30c9ba60cf5c` | manifest 构建时间 2026-12-18；README 也称 v0.9.0，但**哈希与上游正式 v0.9.0 资产（`cb41bc…`）不同**，属另一构建 |
| `tools/rtl9617c-migration-tools` | `19b202fa3b1bced92636beea2801080a4bfb289343f4d23ae1091d751285ed05` | 与上游 v0.6.0 资产字节不同 |
| `tools/rtl9617c-factory-v1.4-win.zip` | `ef550239ee0a8576c2cbaa772f19704fc3158599f3404dd55173af9e122dbe16` | 与官方 Windows 包同一文件，仅改名 |

本文主流程按 1.1 官方上游最新版编写；两套的操作步骤完全一致。

### 1.3 准备目录（建议）

```text
pt1500-flash/
├── tools/                 # 迁移工具、factory 工具
├── firmware/              # boot.bin、sysupgrade.itb、sha256sums
├── unit-A-<MAC尾号>/
│   ├── backup-original/   # mtd0~mtd4 原厂分区备份
│   ├── factory.bin        # 仅本机
│   └── uboot-full-flash.bin
└── unit-B-<MAC尾号>/
    └── ...
```

---

## 2. 前置准备

- 一台有有线网卡的电脑（Windows/macOS/Linux 均可，factory 步骤见上）；浏览器建议关闭代理/VPN/广告拦截；防火墙若拦 HTTP 临时放行。
- 网线直连光猫 LAN 口，不要经过路由器/交换机做刷机；不要用 Wi-Fi。
- 稳定的电源，刷写过程（尤其迁移工具写 mtd0、U-Boot 重建 UBI、写固件）**绝对不能断电**。
- 记录原厂重要信息：宽带类型（PPPoE/IPTV/VOIP/VLAN）、PON 认证方式与 LOID/密码、原厂 Web 超管密码、设备标签上的 MAC/SN。刷机后这些配置不会自动带过来（factory 只带设备身份，不带宽带业务配置）。
- 第 3–9 节一台一台做：A 全流程验收合格后再做 B；其中第 3、4 节的备份必须每台单独做。

---

## 3. 开启原厂 Telnet 并确认硬件

1. 电脑有线设为静态 IP `192.168.1.2`，子网掩码 `255.255.255.0`，网关 `192.168.1.1`。
2. 浏览器打开 `http://192.168.1.1/` 确认能进原厂页面（部分固件需要先登录一次，记下普通账号密码；若原厂被改过 IP，先按实际网段调整）。
3. 触发隐藏 CGI（**端口必须是 8080**，80 端口会返回 404）：

```sh
curl "http://192.168.1.1:8080/cgi-bin/abcdidfope94e0934jiewru8ew414.cgi"
```

4. 连接 Telnet：`192.168.1.1:23`。Windows 可在“启用或关闭 Windows 功能”里勾选 Telnet 客户端；macOS 可用 `nc 192.168.1.1 23` 或指南的 Python 脚本。
5. 用原厂页面上的普通账号登录（脚本默认用户 `admin`，密码按你机器实际密码通过 `ONT_PASS` 环境变量提供），再 `su` 提权。**root 密码常见规则是 `TeleCom_` + 本机 MAC 后 6 位小写**，以你的设备为准；**连续输错 3 次会锁定几分钟**，不要乱试。MAC 改过，密码也会联动。
6. 看见 `#` 提示符即拿到 root。立刻核对第 0.1 节的三条命令，并记录 `cat /proc/mtd` 输出，与下面的基准对照。

**基线分区表**（来自 v0.6.0 迁移工具页面；以本机 `/proc/mtd` 为准）：

| 设备 | 名称 | 大小 | 擦除块 | 物理偏移 | 说明 |
|---|---|---|---|---|---|
| mtd0 | boot | 2 MiB | 128 KiB | 0x00000000 | 原厂 U-Boot/引导；之后会被替换 |
| mtd1 | env | 256 KiB | 128 KiB | 0x00280000 | 环境变量；生成 factory 必用 |
| mtd2 | env2 | 256 KiB | 128 KiB | 0x002c0000 | 备用环境变量；生成 factory 用 |
| mtd3 | static_conf | 256 KiB | 128 KiB | 0x00300000 | 静态配置 |
| mtd4 | ubi_device | 245.75 MiB | 128 KiB | 0x00340000 | 整片 UBI 主分区 |
| mtd5–mtd16 | ubi_Config / ubi_DTB0 / ubi_k0 / ubi_r0 / ubi_DTB1 / ubi_k1 / ubi_r1 / ubi_framework1 / ubi_framework2 / ubi_otherConfig / ubi_apps / ubi_BakConfig | — | 124 KiB | 无（位于 mtd4 内） | UBI 卷，不是独立物理分区 |

> 备份时只需认真备好 **mtd0–mtd4**。mtd5–mtd16 只是 mtd4 里的 UBI 卷，不能当整机镜像用于恢复。

---

## 4. 备份原厂（最重要的保命步骤）

### 4.1 用迁移工具页面下载（推荐，两台都做）

把迁移工具传到光猫并启动（下面会讲），浏览器打开 `http://192.168.1.1:3333/`，在“备份分区”列表里逐个把 **mtd0、mtd1、mtd2、mtd3、mtd4** 下载到该机专属目录。页面显示 UBI 卷“含于 ubi_device/in ubi_device”而无法单独下载，是正常的。

- 至少要有：mtd0（约 2 MiB）、mtd1（256 KiB）、mtd2（256 KiB）、mtd4（约 245.75 MiB，下载需要一会儿）。
- 校验文件大小与页面/分区表一致，并生成校验清单：

```sh
cd unit-A-<MAC尾号>/backup-original
shasum -a 256 mtd0* mtd1* mtd2* mtd3* mtd4* > SHA256SUMS.txt   # Linux 用 sha256sum
ls -lh
```

- 另外把原厂的 `psi.cfg`、`romfile.cfg`（如果存在）也留存一份；记录 MAC、SN、PON SN、LOID、宽带账号等。
- 备份含设备身份与校准数据，**只存本地/自己加密盘，不要上传网盘公开链接或提交到 GitHub**。

### 4.2 手工 dd 备选（仅当页面下载不可用时）

```sh
# 光猫 root shell：把 mtd0 推到电脑 9001 端口
dd if=/dev/mtd0 | nc 192.168.1.2 9001
# 电脑端接收（macOS / Linux 写法略有差异）
nc -l 9001 > mtd0.boot.bin        # macOS
# nc -l -p 9001 > mtd0.boot.bin   # 部分 Linux
```

对 mtd1、mtd2、mtd3、mtd4 分别重复并改名（`dd if=/dev/mtd1` …）。每次只传一个分区，传完核对大小。

### 4.3 进入新 U-Boot 后再加一道保险

新 U-Boot 的 **分区备份** 页面提供“整片 Flash”备份（完整主数据镜像，坏块位置填 FF、不含 OOB，可用于之后的“整片恢复”）。建议在重建 UBI **之前**下载一份存到 `unit-X/uboot-full-flash.bin`。

注意：这份整片备份是在新 U-Boot 环境下做的，**包含的是新 U-Boot**，不能替代第 4.1 节的原厂 mtd0 备份。

---

## 5. 运行迁移工具并刷入 U-Boot（只写 mtd0）

1. 电脑进入放迁移工具的目录，起一个临时 HTTP 服务（电脑 IP 现在是 `192.168.1.2`）：

```sh
cd pt1500-flash/tools
python3 -m http.server 8000
```

2. 在光猫的 root Telnet 会话里：

```sh
cd /tmp
wget http://192.168.1.2:8000/rtl9617c-migration-tools -O rtl9617c-migration-tools
chmod +x /tmp/rtl9617c-migration-tools
/tmp/rtl9617c-migration-tools
```

3. 保持这个 Telnet 窗口开着（前台进程随会话结束可能被终止；断了就重新登录再启动，或使用指南里的 `scripts/run_migration.py` 保活）。
4. 浏览器打开 `http://192.168.1.1:3333/`。先完成第 4.1 节的备份下载；然后在“刷入 U-Boot”里上传 `youhua-pt1500-h10-ct-2p5g.boot.bin`（2 MiB）。
5. 工具会校验 BL2/BL31 与你的原厂 mtd0 是否一致，并显示识别到的机型。只接受校验通过的镜像。
6. 成功后你会看到类似 `Both FIP slots rewritten in /dev/mtd0 (12 eraseblocks, standby first, readback verified); U-Boot … bytes, 0 bytes headroom` 的提示。**中途不要断电、不要拔线**。

工具只改 mtd0：写两个 FIP 槽位（先备后主）、回读校验；mtd1–mtd4 原封不动。如果它不认你的机器，停手回到第 0.1 节。

---

## 6. 进入新 U-Boot 恢复页

1. 电脑网卡改为静态：IP `192.168.0.2`，掩码 `255.255.255.0`，网关留空。
2. **网线插 1GE 网口**（不是 2.5G 口：上游明确说明 U-Boot 暂不支持 2.5G 外置 PHY RTL8221B）。
3. 光猫断电 → 按住 Reset 不放 → 上电 → 保持约 5–10 秒（上游说等指示灯进入流水灯状态）后松开。
4. 浏览器打开 `http://192.168.0.1/`，应看到 U-Boot 恢复页面（可切中文）。

进不去时依次排查：Reset 时机（多试一两次）、换另一个 1GE 口、换网线、关闭电脑代理/VPN/防火墙、确认静态 IP 与掩码。恢复页只在“按住 Reset 启动”时出现，正常启动进的是 OpenWrt。

---

## 7. 生成每台机器专属的 factory.bin（在电脑上）

先解压你下载的 factory zip。以下命令在 `unit-A-<MAC尾号>/` 下执行，`mtd1_env.bin`、`mtd2_env2.bin` 换成你实际备份文件名：

```bat
:: Windows x64
rtl9617c-factory.exe dump --model youhua-pt1500-h10-ct-2p5g --env mtd1_env.bin --env2 mtd2_env2.bin
rtl9617c-factory.exe build --model youhua-pt1500-h10-ct-2p5g --env mtd1_env.bin --env2 mtd2_env2.bin -o factory.bin
```

```sh
# Linux x86_64（解压对应 tar.gz 后）
./rtl9617c-factory dump  --model youhua-pt1500-h10-ct-2p5g --env mtd1_env.bin --env2 mtd2_env2.bin
./rtl9617c-factory build --model youhua-pt1500-h10-ct-2p5g --env mtd1_env.bin --env2 mtd2_env2.bin -o factory.bin
```

检查点：

- `dump` 列出的 MAC、PON SN、设备标识等应和该机标签/原厂页面吻合，且 A、B 两台明显不同。
- `build` 会打印各段偏移、大小、CRC32。
- **PT1500-H10 的 factory.bin 必须恰好 65,536 字节（64 KiB）**。确认：Windows 资源管理器/`dir factory.bin`，macOS `stat -f %z factory.bin`，Linux `stat -c %s factory.bin`。不是这个大小就是错了（例如误用了天邑机型的 8 MiB 定义）。
- 第二台机器用第二台自己的 mtd1/mtd2 重新执行一遍，得到第二份 `factory.bin`。**不要把 A 的 factory 刷进 B。**
- factory 只解决 MAC/PON SN 等身份校准；LOID/PLOAM/PPPoE 等宽带配置需刷完后在系统里重新配。

---

## 8. 新 U-Boot 首次安装（顺序不能乱）

保持电脑 `192.168.0.2/24`、插 1GE 口、打开 `http://192.168.0.1/`。

### 8.1 先做整片备份（推荐）

**分区备份** → 备份目标选 **整片 Flash** → 下载备份，保存为该机的 `uboot-full-flash.bin`。确认文件非空、大小合理后，再进入破坏性步骤。

### 8.2 五步首装流程

| 顺序 | 页面 / 操作 | 说明与注意 |
|---|---|---|
| ① | **环境变量** → **恢复默认** | 清掉原厂 env（之前已备份并已生成 factory，别担心）。 |
| ② | **UBI 管理** → **重建 UBI** | 红色危险操作：擦除整个 `ubi_device` 并重新附加，只建一个空的 factory 静态卷；fit 卷在刷固件时创建，rootfs_data 首次启动自动创建。**之前 UBI 里的东西全没**。 |
| ③ | **身份与校准** → 导入本机 `factory.bin` | 大小必须与页面显示的 factory 卷定义完全一致（64 KiB）。 |
| ④ | **固件升级** → 上传 `...-squashfs-sysupgrade-<构建时间>.itb` | 边传边写、回读校验，大小不受内存限制；会清空旧系统与配置。**不要上传 initramfs-recovery，也不要拔电**。 |
| ⑤ | **启动与重启** → **重启设备** | 之后等待首次启动完成。 |

补充：

- 顺序必须按上表：先恢复 env 默认，再重建 UBI，再导入 factory，再刷固件。**若在导入 factory 之后又重建 UBI，factory 会被擦掉，必须重新从第 ② 步后再导入。**
- “内存启动”只是把 FIT 加载进内存试跑、不写 Flash，可用来验证但救不了断电重启；首装请走“固件升级”写入。
- “更新 U-Boot”是以后升级 boot 分区用的，不是首次安装步骤的一部分。

---

## 9. 首次启动与验收

1. 等 1–3 分钟（首次启动要初始化 UBI，较慢）。期间不要断电。
2. 电脑网卡改回自动获取 DHCP，或静态 `192.168.1.x/24`。
3. 浏览器打开 `http://192.168.1.1/`（LuCI）。SSH：`ssh root@192.168.1.1`，端口 22，**初始 root 密码为空**。
4. **第一件事：设置 root 密码**（LuCI：系统 → 管理权，或 SSH 里 `passwd`）。
5. 验收清单（每台都做）：
   - `uname -a` 显示 aarch64，内核为 6.18 系列（以该构建实际为准）；版本为所刷构建的 SNAPSHOT（2026-12-28 构建为 `r0-8efc586`）。
   - `ip link` 里各网口 MAC 与 factory dump 及原厂记录一致；2.5G 与 3 个 GE 口都能识别。
   - UBI 卷：factory 约 124 KiB（卷保留大小）、fit 约 13.5 MiB、rootfs_data 约 218 MiB（以实际显示为准）。
   - 能进 LuCI，能 SSH 登录；WAN/PPPoE/PON 按你的宽带方式配置后能上网。
6. 常见小问题：
   - 能 SSH 但 LuCI 打不开：等一会儿、清浏览器缓存，或 `/etc/init.d/uhttpd restart`。
   - 进不去 192.168.1.1：确认不是还插着旧静态地址；断电重启后多等 1–2 分钟；检查是否误插了未启用的口。

**升级提醒**：以后升级 OpenWrt 也只刷这个 RTL9617C 分支为 `youhua_pt1500_h10_2p5g` 构建的 sysupgrade 镜像（LuCI 系统→备份/升级或 `sysupgrade`），不要刷 OpenWrt 官方通用镜像或其他机型镜像。

---

## 10. 救砖与回原厂

### 10.1 OpenWrt 启动不了

只要 mtd0 里的新 U-Boot 还在，就还能救：断电 → 按住 Reset 上电 5–10 秒 → 进 `http://192.168.0.1/`（电脑 `192.168.0.2/24`、1GE 口），重新在“固件升级”上传正确 `.itb`；必要时重新“重建 UBI → 导入 factory → 刷固件”。U-Boot 提供双 FIP 槽位。

### 10.2 回原厂固件

U-Boot 页面给出的标准做法：进入 `http://192.168.0.1/` → **闪存管理** → 写回该机原厂备份的 `env`、`env2`、`ubi_device`（即 mtd1、mtd2、mtd4）→ 重启。这样会启动原厂系统，而 boot 分区仍是新 U-Boot（仍可再次进恢复页切回 OpenWrt）。

指南 FAQ 的完整还原写法是：写回原厂 mtd0、mtd1、mtd2，以及完整的 `mtd4_ubi_device.bin`，重启即恢复双系统。只有 mtd0 也严重损坏、U-Boot 页面都起不来时，才需要拆机上编程器。

> “闪存管理 → 整片恢复”用的是第 8.1 节在新 U-Boot 下做的 `uboot-full-flash.bin`（包含新 U-Boot）；想彻底回到出厂状态应使用第 4 节的原厂分区备份按上面方式写回，而不是整片恢复。

### 10.3 其他排障

- Telnet 连不上：确认用了 8080 端口触发、直连 LAN、先登录过一次 Web；root 被锁就等几分钟。
- `:3333` 打不开：确认 `/tmp/rtl9617c-migration-tools` 进程还活着（Telnet 会话是否断），用 `http://` 不是 `https://`。
- U-Boot 不接受 factory：核对是 64 KiB、机型是 `youhua-pt1500-h10-ct-2p5g`、文件来自本机 mtd1/mtd2。
- 配置文件误删/想重来：备份在电脑上，U-Boot 仍可重新导入。

---

## 11. 两台机执行清单（可逐项打勾）

公共准备（只做一次）：
- [ ] 下载并校验：迁移工具、`boot.bin`、factory 工具、sysupgrade `.itb`
- [ ] 准备好 x64 环境运行 factory 工具（Mac 尤其先确认）

每台机器（A、B 各做一遍；一次只连一台）：

| 步骤 | A 号机（MAC尾号 ______） | B 号机（MAC尾号 ______） |
|---|---|---|
| 确认 RTL9617C（cpuinfo/mtd/丝印，非海思） | [ ] | [ ] |
| 记录 MAC/SN/PON SN/LOID/宽带账号 | [ ] | [ ] |
| 开启 Telnet、root 核对分区表 | [ ] | [ ] |
| 备份 mtd0–mtd4 到本机专属目录并存校验 | [ ] | [ ] |
| 运行迁移工具，刷入官方 `boot.bin` 成功 | [ ] | [ ] |
| 进入 192.168.0.1 恢复页（1GE 口） | [ ] | [ ] |
| 整片 Flash 备份（新 U-Boot 下） | [ ] | [ ] |
| 本机生成 factory.bin，确认 65,536 字节 | [ ] | [ ] |
| 恢复默认 env | [ ] | [ ] |
| 重建 UBI | [ ] | [ ] |
| 导入本机 factory.bin | [ ] | [ ] |
| 固件升级刷入 sysupgrade `.itb` | [ ] | [ ] |
| 重启，等待首次启动 | [ ] | [ ] |
| LuCI/SSH 验收，MAC 正确 | [ ] | [ ] |
| 已设置 root 密码，记录新参数 | [ ] | [ ] |
| 贴标签、备份归档 | [ ] | [ ] |

---

## 12. 参考来源

- 中文实测指南：[yufan666/PT1500-H10-OpenWrt-Guide](https://github.com/yufan666/PT1500-H10-OpenWrt-Guide)（`刷机步骤.md`、`常见问题.md`、`scripts/`）
- U-Boot v0.9.0：[lyq1996/rtl9617c-uboot](https://github.com/lyq1996/rtl9617c-uboot) / [Release](https://github.com/lyq1996/rtl9617c-uboot/releases/tag/v0.9.0)
- 迁移工具 v0.6.0：[lyq1996/rtl9617c-migration-tools](https://github.com/lyq1996/rtl9617c-migration-tools) / [Release](https://github.com/lyq1996/rtl9617c-migration-tools/releases/tag/v0.6.0)
- factory v1.4：[lyq1996/rtl9617c-factory](https://github.com/lyq1996/rtl9617c-factory) / [Release](https://github.com/lyq1996/rtl9617c-factory/releases/tag/v1.4)
- OpenWrt 源码：[lyq1996/rtl9617c-openwrt](https://github.com/lyq1996/rtl9617c-openwrt)（refactor 分支）
- 固件 CI 发布：[lu-1991/Taurus-openwrt-CI](https://github.com/lu-1991/Taurus-openwrt-CI) → tag `rtl9617c-openwrt-youhua_pt1500_h10_2p5g-refactor`
- 海思版存在的拆机佐证：[搜狐·失传科技 PT1500-H10 拆机（Hi5682V300）](https://www.sohu.com/a/1114059758_120148537)（2026-12-13）、[什么值得买相关晒单](https://post.smzdm.com/p/a95k5o4e/)

> 免责声明：以上为公开资料整理与操作建议；刷机风险自负，因硬件版本误判、文件混用、断电等造成的损坏由操作者自行承担。
