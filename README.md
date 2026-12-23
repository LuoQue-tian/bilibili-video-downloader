<p align="center">
  <img src="assets/icon.png" width="96" alt="bili-dl icon">
</p>

<h1 align="center">bilibili视频下载器（bili-dl）</h1>

<p align="center">一个面向 Windows 的 B 站视频 / 番剧下载器：原生桌面界面、粘贴链接即可解析、自选清晰度、实时进度、Cookie 图形化设置。</p>

> 仅用于下载你有权访问和保存的内容；请遵守 B 站用户协议与相关法律，不要搬运、二次分发他人的付费或受版权保护的内容。

## 功能

- **图形界面**：Tkinter 原生窗口，白底圆角卡片 + B 站粉色强调色，高 DPI 自适应，独立 exe 无需安装 Python。
- **普通视频**：支持 `bilibili.com/video/BV...`、`av` 号、`BV` 号、`b23.tv` 短链、带 `?p=2` 的分P链接，以及含链接的分享文案。
- **番剧 / 影视**：支持 `/bangumi/play/ep...`、`/bangumi/play/ss...`、`ep123`/`ss123`；多集番剧有滚动选集窗口，主剧集按集数排序、预告/花絮排后面。
- **画质选择**：解析后列出当前账号实际可用的清晰度（360P / 480P / 720P / 1080P / 1080P+ / 4K / HDR 等，以 B 站接口下发为准），默认选最高档。
- **下载与合并**：自动选择 DASH 视频流 + 音频流并发下载，调用 ffmpeg `-c copy` 无损封装为 MP4；整段 MP4 源则直接保存。
- **进度显示**：总百分比、总进度条、已下载 / 总大小、实时速度、剩余时间；DASH 同时显示视频、音频子进度。
- **断点续传 / 取消**：`.part` 临时文件续传；取消或意外中断后重新下载会从断点继续。
- **Cookie 设置页**：右上角「设置」→ 粘贴 Cookie →「保存并验证」自动规范化、验证登录、写入 `cookie.txt` 并刷新账号状态；支持从剪贴板自动识别、从文件导入、清空。
- **多P / 番剧**：多P视频可选分P；番剧按集选择，清晰度随当前集实际权限变化。

## 下载安装

前往本仓库的 [Releases](../../releases/latest) 页面：

| 文件 | 说明 |
|---|---|
| `bili-dl.exe` | **推荐**。桌面可视化版，单文件便携程序，下载后双击即可运行（Windows 10/11 x64）。 |
| `bili-dl-v1.0.0-windows-x64.zip` | 压缩包：图形版 + 命令行版 + 批处理启动器 + 图标，解压即用。 |
| `bili_dl.exe` | 命令行版，供脚本或批处理调用。 |

> Windows 可能对未签名的个人开发者程序弹出 SmartScreen 提示：点「更多信息」→「仍要运行」即可。

### 依赖：ffmpeg（可选，但推荐安装）

- 不带 Cookie 的普通视频默认走 html5 整段 MP4 直链，**不需要 ffmpeg**。
- 带 Cookie 的 DASH 视频、番剧免费集、高清画质需要 `ffmpeg` 合并音视频。Windows 可在终端执行：

```powershell
winget install Gyan.FFmpeg
```

安装后重开程序即可。若未安装 ffmpeg，带 Cookie 下载高清视频时程序会提示缺少 ffmpeg。

## 使用方法

1. 双击 `bili-dl.exe` 打开程序；右上角显示当前账号状态（游客 / 已登录 · 普通账号 / 已登录 · 大会员）。
2. 把 B 站视频或番剧链接粘贴到「视频 / 番剧链接」输入框，按回车或点「解析链接」。
3. 解析完成后可看到标题、UP 主或番剧集数、时长等信息；多P视频在「分P」下拉框选择，番剧在「选集」下拉框选择。
4. 在「下载画质」里点选一个清晰度胶囊（默认最高可用档）。
5. 「保存到」填目标文件夹，或点「选择文件夹」；默认保存到程序同目录的 `downloads` 文件夹。
6. 点「下载视频」，进度面板会显示百分比、大小、速度和剩余时间；可点「取消下载」保留断点。
7. 完成后状态面板变绿，显示文件名 / 大小 / 清晰度，点「打开文件夹」直接查看文件。

### 关于清晰度与会员权限

- **未登录 / 无 Cookie**：走 B 站公开的 html5 播放接口，通常为 720P 整段 MP4（部分视频可到 1080P），无需登录。
- **登录普通账号**：保存 Cookie 后走 DASH 接口，可获得账号实际有权限的清晰度（通常 1080P；部分免费番剧实测可到 1080P+ / 4K / HDR）。
- **大会员专享内容**：4K / 8K / HDR / 杜比视界、部分番剧集数由 B 站服务端按账号权益下发。本工具**不绕过会员鉴权**：如果账号没有有效大会员，会员专享番剧集只能获取官方下发的试看片段，界面会显示黄色提示、`仅试看` 标注，文件名带 `[试看]`。
- 要下载会员清晰度或会员专享剧集，请使用**有效大会员账号**的 Cookie；过期会员请在设置页更新 Cookie。
- 直链带时效，过期后重新解析即可；CDN 返回 403 时程序会自动尝试备用地址。

## 如何获取自己的 Cookie（浏览器 F12）

Cookie 是你的 B 站登录凭据，**只保存在本机**。推荐使用 Edge 或 Chrome：

1. 用浏览器打开 [bilibili.com](https://www.bilibili.com) 并登录你的账号（普通账号即可；想下会员清晰度需要有效大会员账号）。
2. 打开任意 B 站视频页，按键盘 **`F12`** 打开开发者工具（也可以在页面空白处右键 →「检查」）。
3. 在开发者工具顶部切换到 **Network（网络）** 标签。
4. 按 **`F5`** 刷新页面（或点击任意视频开始播放），让网络请求出现。
5. 在筛选框输入 `api.bilibili.com`，或点击 `Fetch/XHR` 类型；在列表中点任意一条请求（例如 `nav` 或 `playurl`）。
6. 在右侧 **Headers（标头）** → **Request Headers（请求标头）** 中找到 `Cookie:` 这一行，**复制整行的值**（不要带 `Cookie:` 前缀）。
   - 也可以切到 **Application（应用）** → 左侧 **Cookies** → `https://www.bilibili.com`，找到 `SESSDATA` 并复制它的值；设置页只粘贴这一段也可以。
   - 还可以在 Network 请求上右键 → **Copy（复制）** → **Copy as cURL**，整段复制，设置页会自动提取其中的 Cookie。
7. 回到下载器，点右上角 **「设置」**：
   - 把复制的内容粘贴到「粘贴 Cookie」输入框；或者先复制好，再点 **「从剪贴板填入」**，程序会自动规范化（去掉 `Cookie:` 前缀、识别 cURL、转换 Netscape cookies.txt）。
   - 点 **「保存并验证」**。程序会请求 B 站账号接口验证，成功后自动写入程序目录的 `cookie.txt`，右上角变成「已登录 · 你的用户名（普通账号 / 大会员）」，设置页稍后自动关闭。
   - 验证失败时设置页会显示红色原因，不会覆盖旧 Cookie。也可以点「从文件导入…」选择已有的 Cookie 文本文件。

### Cookie 安全与有效期

- **Cookie 等同于登录密码**：不要把 `cookie.txt` 发给别人、截图公开或提交到 GitHub；本仓库 `.gitignore` 已忽略 `cookie.txt`、`cookies.txt` 和下载目录。
- 程序只在请求 `api.bilibili.com` 的账号接口时发送 Cookie；请求 CDN 下载流时只带 UA 和 Referer，不发送 Cookie，也不写日志。
- Cookie **不是永久有效**：`SESSDATA` 通常约 180 天后过期；主动退出登录、修改密码或触发安全风控也会让它提前失效。
- 过期后下载器会显示「Cookie 无效/未登录」，此时重新按上面步骤获取并保存一次即可；浏览器里继续使用 B 站时服务器可能会续期，但复制到 `cookie.txt` 的是静态副本，不会自动跟着更新。

## 命令行版（可选）

发布包里的 `bili_dl.exe`、`下载视频.bat`、`带Cookie下载.bat` 是命令行版本，适合批处理或脚本：

```powershell
# 普通视频，游客公开清晰度
.\bili_dl.exe "https://www.bilibili.com/video/BV1E5UTzoEoC"

# 带同目录 cookie.txt，选 1080P，下载到指定目录
.\bili_dl.exe "https://www.bilibili.com/video/BVxxxxxxxxxx" --cookie-file cookie.txt -q 1080p -o D:\Videos

# 只看解析信息不下载
.\bili_dl.exe "BVxxxxxxxxxx" --list

# 多P全部下载
.\bili_dl.exe "https://www.bilibili.com/video/BVxxxxxxxxxx" --cookie-file cookie.txt --all-pages
```

说明：番剧 / 影视链接请使用图形版 `bili-dl.exe`（命令行版仅处理普通投稿视频）。使用源码运行需要 Python 3.8+，无需安装第三方库：

```powershell
python bili_dl_gui.py     # 图形界面
python bili_dl.py "视频链接" --cookie-file cookie.txt
python -m unittest discover -s . -p "test_*.py"   # 37 项离线单元测试
```

## 常见问题

- **提示需要 ffmpeg**：安装 ffmpeg 并加入 PATH（`winget install Gyan.FFmpeg`），重新打开程序。无 Cookie 的普通视频整段直链不需要 ffmpeg。
- **番剧只能下 3 分钟试看**：该集是大会员专享，当前账号没有有效大会员。免费/限免集可完整下载；会员集完整版需要有效大会员 Cookie，本工具不绕过会员鉴权。
- **账号显示普通账号，但我开过会员**：会员可能已到期；设置页会按 `nav` 接口的实时状态验证账号。
- **清晰度只有 480P / 720P**：未登录或 Cookie 过期时只能拿到公开清晰度；在设置页重新保存有效 Cookie 后再解析。
- **分P / 选集很多**：番剧超过 28 集会在点击「选集」时弹出带滚动条的选集窗口；主剧集合集按集数升序排在前面，预告/花絮排后面。
- **403 / 解析失败**：直链过期或接口风控，稍等片刻重新解析；带 Cookie 的视频确认 `cookie.txt` 有效。
- **软件安全吗**：源码全部在本仓库（`bili_dl.py`、`bili_dl_gui.py`），可自行审阅或用 PyInstaller 重新打包；Release 中的 exe 由同一份源码打包。

## 项目结构

```
bili-dl/
├── bili_dl_gui.py          # 图形界面（Tkinter）
├── bili_dl.py              # 下载核心：解析、DASH、下载续传、ffmpeg 合并、Cookie 规范化
├── test_bili_dl.py         # 37 项离线单元测试
├── assets/
│   ├── icon.ico
│   └── icon.png
├── 下载视频.bat            # 命令行版启动器（无 Cookie）
├── 带Cookie下载.bat        # 命令行版启动器（读取同目录 cookie.txt）
├── .gitignore              # 忽略 cookie.txt / 下载文件 / 构建目录
└── README.md
```

## 技术说明

- 普通投稿视频：`x/web-interface/view` 取标题与 cid/分P → `x/player/wbi/playurl`（WBI 签名）取 DASH / html5 直链。
- 番剧 / 影视：`pgc/view/web/season` 取剧集列表 → `pgc/player/web/playurl` 按 `ep_id + cid` 取当前账号可用的 DASH（整集）或 durl（试看/整段 MP4）。
- 下载：流式分块写入 `.part`，支持 HTTP Range 断点续传、备用 URL 切换、失败重试；DASH 音视频并发下载后 `ffmpeg -c copy -movflags +faststart` 无损封装。
- Cookie 只保存在程序同目录 `cookie.txt`（UTF-8 单行），设置页保存时使用临时文件原子替换。

## 免责声明

本项目与哔哩哔哩（bilibili）官方无关，仅是一个第三方下载工具。请仅下载你有权访问、且用于个人学习或备份的内容；不要用于侵犯版权、传播盗版或任何违法用途。因使用本工具产生的任何后果由使用者自行承担。
