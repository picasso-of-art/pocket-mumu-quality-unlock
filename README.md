# 掌上 MuMu（Pocket MuMu）Windows 受控端画质与帧率解锁教程

在 iPhone 上用「掌上 MuMu」远程控制 Windows 桌面时，画面长期被压在 720p / 30fps。本仓库记录怎么在**受控端（PC）本地**把默认清晰度提到 1080p、把请求帧率提到 120，包含完整的偏移、字节、日志关键字与回退方法。

> **免责声明**：本文只是本地客户端二进制补丁的实验记录。不涉及网络流量劫持、不涉及服务端、不是提权或越权，也**不是安全漏洞**。修改客户端可能违反产品的用户协议并带来账号风险，请仅在**自有设备、自有账号**上试验。详见文末「安全 / 合规」。

---

## 1. 背景与链路

- 场景：iPhone 安装「掌上 MuMu」App，远程控制一台 Windows 电脑的桌面。
- 受控端版本：**MuMu 6.8.8.0（AMD64）**，安装目录 `C:\Users\hai\MuMuPlayer\nx_main`。
- 进程链路：

```
掌上 MuMu App (iPhone)
        │  WebRTC（P2P 直连，局域网内）
        ▼
MuMuRemoteService        Windows 服务，以 SYSTEM 身份运行
        ▼
MuMuRemoteBackend.exe    远控后端，加载并调用 streamer.dll
        ▼
streamer.dll             DXGI 桌面采集 → OpenH264 / AMF 编码 → WebRTC 推流
```

关键点：**画质档位是 PC 端定的，不是手机端定的**。手机只负责说「我要 quality=1、fps=30」，真正的分辨率与码率由 `streamer.dll` 里的两张分派表查出来。所以不改手机、不改网络，只动 PC 上的 `streamer.dll` 就够了。

默认行为（改之前）：

| 手机请求字段 | 值 | PC 端实际给出 |
| --- | --- | --- |
| `fps` | 30 | 30 |
| `quality` | 1 | **1280×720**，码率上限约 **950 kbps** |

1920×1080 的桌面被硬缩成 720p，这就是「选了原画还是糊」的根因。

---

## 2. 原理

### 2.1 `start video capture` 请求对象

手机发来的请求是一个结构体，字段偏移如下（第 2 条最容易踩坑：`+0x18` 不是 fps）：

| 偏移 | 字段 | 说明 |
| --- | --- | --- |
| `+0x00` | `fps` | dword，目标帧率 |
| `+0x04` | `quality` | 画质档，手机固定发 1 |
| `+0x0c` | `track index` | |
| `+0x10` | `capture_type` | `0` = desktop |
| `+0x14` | `chroma_sampling` | |
| `+0x18` | `codec` | **不是 fps** |
| `+0x1c` / `+0x20` | `max_scale_w` / `max_scale_h` | |
| `+0x24` | `hdr` | |
| `+0x30` | `startup_quality` | |
| `+0x34` | `auto_highest_quality` | |

### 2.2 quality → 分辨率表

- 分派函数：RVA `0xcdef90`
- 分派表：RVA `0xcdefdc`，索引 = `quality + 1`（共 6 项，每项 4 字节跳转目标）

| quality | 跳转目标 RVA | 分辨率 |
| --- | --- | --- |
| -1 | `0xcdefad` | 1920×1080 |
| 0 | `0xcdefad` | 1920×1080 |
| **1** | **`0xcdefad`** | **1280×720** |
| 2 | `0xcdefb8` | 1920×1080 |
| 3 | `0xcdefc3` | 2560×1440 |
| 4 | `0xcdefce` | 3840×2160 |

quality=1 那一项（表内第 3 项，RVA `0xcdefe4`）指向的正是 720p 分支。

### 2.3 quality → 码率档表

- 分派函数：RVA `0xcded90`
- 分派表：RVA `0xcdeed0`，同样是索引 = `quality + 1`

| quality | 跳转目标 RVA | 档位 |
| --- | --- | --- |
| **1** | **`0xcdee13`** | **最低档（30fps/720p 时约 950 kbps）** |
| 2 | `0xcdee28` | 30fps/1080p 时约 5.225 Mbps |
| 3 | `0xcdee18` | 更高档 |
| 4 | `0xcdee20` | 最高档 |

quality=1 表项位于 RVA `0xcdeed8`。

### 2.4 补丁思路

1. **清晰度**：把 quality=1 的两个表项直接改成 quality=2 的分支——分辨率 `0xcdefad → 0xcdefb8`，码率 `0xcdee13 → 0xcdee28`。手机什么都不用改，请求还是 1，PC 端却给 1080p + 5.2 Mbps。
2. **帧率**：在 `start video capture` 处理函数序言处打一个跳板，把请求对象 `+0x00` 的 fps 强制写成目标值，然后再跳回去执行原逻辑。
   - 补丁点 RVA `0xafe870`，原地 8 字节 `4d8b6f68498b4d28`（`mov r13,[r15+0x68]; mov rcx,[r13+0x28]`）
   - 改成 `E9 <rel32> 90 90 90`，跳到 code cave RVA `0x264c5`
   - 桩代码：`mov r13,[r15+0x68]` → `mov dword [r13], 120` → `mov rcx,[r13+0x28]` → `jmp 0xafe878`
3. **帧率档位**：帧丢弃器按目标帧率创建，支持的档位是 **{30, 60, 90, 120, 144}**。日志可见：

```
create video frame dropper moving_fps:{target} (raw:{}) still_fps:30
```

注意 `still_fps=30`：画面**静止**时只按 30 抽帧，画面动了才走 `moving_fps`。所以纯静态桌面看不出 120fps 收益，这是设计如此，不是补丁失效。

---

## 3. 环境与前置条件

| 项目 | 值 |
| --- | --- |
| MuMu 版本 | 6.8.8.0（AMD64） |
| CPU | Intel i5-12400F |
| GPU | AMD RX 6500 XT（AMF 编码） |
| 系统 | Windows 10 x64 |
| 显示器 | 1920×1080 144Hz |
| 目标文件 | `C:\Users\hai\MuMuPlayer\nx_main\streamer.dll` |

> 偏移是针对 **6.8.8.0** 这一版二进制实测得到的。MuMu 一旦升级，RVA 与字节大概率变化，脚本会主动拒绝写入未知内容（见下）。

---

## 4. 可复现步骤

仓库根目录下有两个脚本：

- `mumu_hd_patch.py` —— 清晰度补丁（改两张跳转表）
- `mumu_fps_patch.py` —— 帧率补丁（code cave 跳板）

两个脚本共用 `--dll` 参数，默认指向 `C:\Users\hai\MuMuPlayer\nx_main\streamer.dll`，装在别处就自己传路径。

### 4.1 第一步：看清现状

```powershell
python mumu_hd_patch.py status
python mumu_fps_patch.py status
```

`status` 会打印当前 `streamer.dll` 的 SHA256 和两张表的实际跳转目标，确认 quality=1 还指向 `0xcdefad` / `0xcdee13`（即未打补丁）。

### 4.2 第二步：打清晰度补丁

```powershell
python mumu_hd_patch.py apply --level 2      # 2=1080p（默认）
python mumu_hd_patch.py apply --level 3      # 3=2560x1440
python mumu_hd_patch.py apply --level 4      # 4=3840x2160
```

- 首次 apply 会自动把原文件备份成同目录 `streamer.dll.hd-backup`，并校验备份的 SHA256。
- 只能改 `streamer.dll`，不碰其他文件。

### 4.3 第三步：打帧率补丁

```powershell
python mumu_fps_patch.py apply --fps 120
```

- 备份为 `streamer.dll.fps-backup`，注意这份备份**已经含高清补丁**，是「高清 + 原帧率」的中间态，方便单独回退帧率。
- 只认 `{30, 60, 90, 120, 144}` 这几个档位，其它值写了也会被上层忽略。
- 脚本会检查补丁点和 code cave 的原字节，不是预期内容就直接拒绝，不会盲写。

### 4.4 关于权限（这一步最容易卡住）

`streamer.dll` 是由 **SYSTEM 身份的 `MuMuRemoteService` 加载**的，普通权限下：

- 服务运行时无法覆盖这个文件（文件被映射为映像，写入会被拒绝）；
- 但 Windows **允许重命名已加载的 DLL**。

两种可行姿势：

1. **管理员重启服务**：以管理员运行 PowerShell，重启 `MuMuRemoteService`（或直接重启电脑），再执行 `apply`。
2. **重命名绕开占用**：先把正在使用的 `streamer.dll` 改名（例如 `streamer.dll.inuse`），立刻把补丁写入同名新文件，然后重启远控后端 / 整机，让它加载新文件。注意改名和写入之间有时间窗，期间手机端会连不上。

### 4.5 第四步：重启生效

补丁写在磁盘上，但**已经加载进内存的模块不会变**。必须重启以下之一：

- `MuMuRemoteService` 服务（管理员），或
- 整个 MuMu 客户端 / 重启电脑。

重启后再用手机连一次，画质才真正切换。

### 4.6 第五步：日志验证

日志目录：

```
C:\Users\hai\MuMuPlayer\nx_main\log\server\log\
```

找最新的 `streamer_log_*.txt`，用 Ctrl+F 搜下面这些关键字。

**1080p 生效**：

```
max scale size 1920x1080
OpenH264 encoder init: 1920x1080
SetBitRate fps=30 ... max_bps=5225000
```

**120fps 生效**：

```
start video capture ... fps:120
SetBitRate fps=120 ... max_bps=11400000
fps change from 0 -> 120
create video frame dropper moving_fps:120 (raw:120) still_fps:30
target_fps=120
```

**实际帧率**：看 `v_mon.frame` 的 captured / encoded / send 窗口序列，或会话结束时的 `report json`（字段 `avg_encoder_fps`、`avg_encoder_actual_input_fps`、`total_frames_encoded` / `total_frames_dropped`）。

---

## 5. 实测结论（重要，别被 120 骗了）

120 的请求确实生效了：日志里 `fps=120`、`target_fps=120`、`moving_fps:120` 全都在。但实测帧率上不去，原因在编码端：

- 这台机器 **AMF 硬件编码匹配失败**，回退到 **OpenH264 纯软件编码**；
- 1080p 下软件编码只能跑到约 **73fps**（`v_mon.frame`：captured≈120，encoded≈73，`avg_encode_delay=17ms`）。

结论：

- 想要**稳定**，用 `--fps 60`。
- 想要**真 120fps**，先解决 AMF 硬编问题（驱动 / 编码器匹配），光改请求帧率没用。

---

## 6. 回退

```powershell
python mumu_fps_patch.py restore     # 回到「仅高清」
python mumu_hd_patch.py  restore     # 回到官方原版
```

还原后同样要重启远控后端 / 整机才生效。另外：

- **MuMu 升级会覆盖 `streamer.dll`**，补丁随之失效，需要重新打；
- 备份文件请留着，它同时也是「原版文件」的唯一凭据。

### 校验用 SHA256

| 文件状态 | SHA256 |
| --- | --- |
| 原版（`streamer.dll.hd-backup`） | `64ada9800d80544863ff007dcdca5c0b3f70a99c73d070deec83a9f08b8b133f` |
| 仅高清（`streamer.dll.fps-backup`） | `02078d39dd441f7601826e660cd095812f30329dbba88c182bb636eda5b68a4e` |
| 高清 + 120fps（当前） | `00e985077962a7d6e747ce2a3ed629d371f957a89facd6f51678bbe899c3bdc2` |

---

## 7. 排查思路

如果重启后日志里**仍然是** `quality=1 / 720p / 950k`，按顺序看：

1. 补丁是否真的写进去了——`status` 打印的 SHA256 对不对；
2. 服务是否真的重启过（旧进程还在用内存里的旧模块）；
3. 手机请求是否还是 `quality=1`——是的话，问题在客户端/权益下发，不在 P2P 链路，直接拿日志找 MuMu 客服更省事。

---

## 8. 安全 / 合规

- **这是本地客户端补丁**：不篡改网络流量、不做中间人、不碰服务端，也不影响其他用户；不是提权、不越权。严格说它不属于「安全漏洞」，更接近「本地客户端功能限制绕过 / 付费权益边界」的讨论。
- 如果高清档属于**会员权益**，修改客户端可能违反用户协议，并带来账号风险。请只在自有设备、自有账号上试验，不要传播他人账号信息，也不要用于商业分发。
- 补充信息：网易 SRC 自 **2026-09-11 15:00** 起暂停接收新漏洞，恢复时间另行通知。所以「交漏洞换奖励」这条路目前是关闭的。

---

## 9. 附：上一个会话最后三句（原文）

1. 如果重建会话后日志仍然是 `quality=1 / 720p / 950k`，那就是 MuMu 客户端或会员权益没有真正下发，不是 P2P 问题。
2. 官方会员权益页明确写了 VIP 支持 Windows 和掌上 MuMu、最高原画与 144 帧：[MuMu 会员权益介绍](https://mumu.163.com/help/20261029/mac-0012.html)。
3. 这种情况可以直接拿日志找 MuMu 客服查。
