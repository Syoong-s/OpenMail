# TeleMail 桌面界面预览与检查

TeleMail 0.58.0 的界面改版基于提交 `3c674df`，沿用原始标志、GTK 3 客户端和现有邮箱资料格式。下文记录的是更新版本号前的本地验证，测试包仍标注 0.57.1。演示界面使用合成邮件。仓库中另有[上一轮正确性与性能审查](REVIEW_2026-12.md)。

## 怎么看新版

- 在 Windows 中将本地预览 ZIP 完整解压到一个新目录。在解压出的 `TeleMail-Windows-amd64` 目录打开终端，执行 `./TeleMail.exe --demo`。不要覆盖原安装目录。
- 在 Linux 中解压本地预览 tar.gz，在 `TeleMail-Linux-amd64` 目录执行 `./TeleMail --demo`。从源码预览可在仓库根目录执行 `./run.sh --demo`。
- 在 **设置 → 外观** 选择深色、浅色或跟随系统。想让主题决定整个界面时，把 **界面配色** 设为 **沿用当前主题**。已有明确配色的用户可继续使用原来的选择。试用后可点 **取消** 恢复，或点 **保存** 保留。语言切换需要重启。
- 按 `Ctrl+F` 搜索，打开左侧文件夹菜单查看二级操作，试试写信窗口的地址补全和稍后发送。日历支持方向键按天或周移动，`Page Up` 和 `Page Down` 切换月份。

[中文主界面](screenshots/main-zh_CN.png) · [英文主界面](screenshots/main-en.png) · [文件夹与二级菜单](screenshots/folders-zh_CN.png) · [浅色外观设置](screenshots/appearance-zh_CN.png)

本地验收生成的离线图册收录了 905 张截图，包含同一页面的多种环境和交互状态。图册仅用于本地检查，发行包不含此文件。若已取得 `TeleMail-UI-gallery.zip`，可解压后打开 `TeleMail-UI/index.html`，用右上角切换环境，按功能、弹窗、菜单或侧栏筛选。点击缩略图查看完整窗口，左右方向键翻页，按 Esc 返回。

## 界面变化

主窗口把常用入口、邮件列表、阅读区分开。左侧固定工具栏宽 52 个逻辑像素，置顶项超出高度后可滚动。顶栏保留全局搜索和窗口控制。未读状态同时显示圆点和字重，选中项使用底色和图标反馈。邮件概览按可用宽度调整月份间距，附件可在右侧独立预览。

[基础样式](../maildesk/desktop_assets/style.css)和[主题颜色](../maildesk/semantic_style.py)统一定义工作区、列表、弹窗、文字、选中项、危险操作和键盘焦点。单色图标使用当前控件的文字颜色，保留品牌和文件图标原色。六套预设与自定义配色继续可用。切换外观时，主窗口、菜单、对话气泡和已打开的阅读器一起更新。Windows 窗框使用当前主题颜色并尊重系统高对比度设置。

窗内弹层共享标题栏、关闭按钮和操作区。长表单可滚动，底部操作保留在可见区域。编辑中的弹窗会拦截主窗口快捷键。移除账号、忘记凭据、删除和合并联系人都有明确确认动作。撰写正文和对话输入的占位提示会在输入法预编辑阶段隐藏，检查空白状态无需复制整段正文。

## 核对了哪些界面

[原生界面检查程序](../tools/verify_ui_surfaces.py)通过真实 GTK 控件打开弹层和侧栏，记录每张 PNG 的窗口尺寸、所有可见受管弹层的实际位置和尺寸，并在结束时检查是否有遗留弹层。下表按功能整理，**状态数包含同一窗口的不同页面、菜单、主题预览和错误状态**。入口与回到同一页面时可能出现相同截图。普通下拉控件使用同一实现，检查代表性实例及嵌套菜单，未穷举每个选项值和任意数据组合。

| 区域 | 核对内容 |
| --- | --- |
| 主窗口与侧栏 | 搜索、批量操作与通知条、收件箱切换、账号筛选、邮箱与文件夹侧栏、置顶菜单、账号色板、文件夹的颜色、删除、移动和编辑、文件夹管理器、智能文件夹 |
| 收件箱 | 新增与编辑视图、卡片设置、账号颜色、聚焦列表、未读卡片、简洁列表、对话列表 |
| 设置侧栏 | 16 页逐一切换。通用、账号、通讯录、编辑器、模板、收件箱、过滤器、对话列表、通知、计划、外观、邮件阅读、快捷键、隐私、储存空间、关于 |
| 联系人与规则 | 新增及编辑抽屉、多选、删除、合并、详情、模板、标签、自动抄送与密送、识别规则、发件人审核、优先发件人、过滤器及其来源、学习和手动运行范围 |
| 账号与登录 | Gmail、Outlook、Microsoft 365、其他邮箱，登录方式、密码和令牌表单、高级设置、验证中、失败和成功页面，编辑、重新登录、忘记凭据及移除确认 |
| 外观与日历 | 深浅切换、切换预设、调色板与预览撤销、自定义气泡色保留、快捷时间、闰日及跨月键盘导航、改期、清除和取消 |
| 阅读 | 分类与类别、邮件详情、行内与展开回复、移动与复制、稍后处理、提醒、标签、发件人规则、永久删除、退订、回复附件选择、独立窗口 |
| 写信 | 地址补全、抄送与密送、格式及更多菜单、切换发件账号、收件人及多个地址、移除附件、模板及变量、放弃草稿、弹出窗口与独立写信窗口 |
| 对话与文件 | 对话输入及展开、发件账号、文件侧栏、附件卡片及菜单、邮件串菜单。检查右侧预览展开与关闭后的窗口宽度 |
| 桌面工具 | 托盘、两张通知卡片及隐藏预览、迁移进度和错误状态。Linux 还检查打开、保存、选择文件夹、登录导入入口与文件选择、打印及页面设置 |
| 本地网页及 PDF | 侧栏抽屉、邮件、分类、附件、撰写、回复、草稿、帮助，PDF 口令、错误重试和紧凑窗口 |

## 验证结果与边界

| 环境 | 结果 |
| --- | --- |
| Linux GTK，简体中文 | 深色及浅色各 145 个状态，其中 79 张最上层为应用对话框，34 张为应用菜单。其余含主窗、侧栏和独立窗口 |
| Linux GTK，英文 | 浅色 20 px，请求窗口 1024 × 720。深色 32 px，请求窗口 1280 × 800。每组检查 145 个状态。实际分配尺寸还包含标题栏、边框及控件最小尺寸 |
| Windows GTK | 中文深色与英文浅色各 138 个状态。两端共用的界面均在各自平台上打开并关闭 |
| 样式和图标 | GTK 3.24.52 成功解析 144 种组合，涵盖 6 套配色、4 档字号、3 档对比度和 2 档面板透明度。120 个 SVG 在 14、21、32 px 下共完成 360 次解码，其中 96 个单色图标可随主题着色 |
| 字号与显示缩放 | 96、144、192 DPI 下检查文字和弹层。12 个置顶项可见，40 个置顶项可滚动。检查 6 套预设的关键文字对比度，另对 1,024 个自定义强调色样本检查按钮前景色 |
| 本地网页 | Chromium 152，宽度 1360、1200、805、390、320 像素共 43 个界面状态。单独验证附件读取延迟、重复提交、保存时按 Esc、失败恢复、下载内容和本地数据库状态 |
| PDF | Chromium 的 6 个深浅色口令界面状态。Windows WebView2 另测 9 项，含实际页面渲染、选取、跨页搜索、缩放、密码错误重试、关闭和重开 |
| 测试与预览包 | Linux CPython 3.12.13、3.14.4 和 Windows 3.14.5 各发现 459 项，通过 453，跳过 6，失败与错误均为 0。两端各执行 31 项桌面自测。另跑邮件概览、聚焦与撰写、双语界面和 Windows 阅读交互检查 |

Linux 的跳过项涉及 Windows 专用功能和当前 GdkPixbuf 环境下无法模拟的加载器缺失情况。Windows 跳过 Linux 图标构建、POSIX 文件权限与系统集成测试。所有测试均使用临时资料和合成邮件。登录进度与错误由本地测试事件驱动，未向真实服务商认证或投递邮件，未执行打印或实际迁移。

文件选择器使用 GTK 自身的初始字号决定对话框尺寸。改版后，容器单独计算初始大小，子控件继续使用界面字号。此机 32 px 英文测试时，保存窗口从 2590 × 1942 调整至 1160 × 662。打印选项随界面字号变化，纸张缩略图内的尺寸标注保持 10 pt。原生检查会核对 GTK 文件选择器与显示器工作区的边界。

Windows 的打开、保存、选择目录和 Google 配置导入使用系统文件选择器。在深浅两种主题下，用单独的临时进程核对了窗口归属、尺寸与取消结果。8 次均返回取消，未选取真实文件，未截取系统文件列表。两端均通过原生 PDF 导出检查。Linux 还核对了打印窗口与页面设置。Windows 打印时只能从测试主窗口定位到尺寸为 0 × 0 的系统代理窗口，取消检查超时，实际系统面板的外观与取消流程仍未验证。系统通知、浏览器授权页面和桌面门户沿用平台样式，未自动操作。

Windows 的 GTK 截图不合成独立 WebView2 子窗口，正文可能留白。测试机 Linux 环境缺少 WebKitGTK 4.1，原生 GTK 纯文本回退可用，未验证 Linux 内嵌网页引擎。Windows 的实际 WebView2 验证和独立 Chromium 验证分别记录。

Linux tar.gz 与 DEB 均从当前源码构建，解包后的文件清单一致。Windows 本地预览沿用已安装同版本的启动器、运行库和许可材料，逐个比对原清单中 3,018 个文件的 SHA-256，重新打入当前应用文件并验证 ZIP 内容。未重编译 Windows 原生启动器，未改动已安装版本。正式发布仍按[构建文档](BUILDING.md)和[发布流程](RELEASING.md)执行。

## 一封邮件变化时的界面开销

模拟邮箱查询延迟一秒时，聚焦收件箱曾有多次未达到项目原有 300 毫秒的显示检查。一次跟踪中，GTK 很早就映射了卡片，但在下一次界面轮询前，邮件概览给 48 行的已读和归档按钮全部换了一遍图标。

[时间线](../maildesk/desktop_activity.py)现按已绘制的状态更新图标、提示、无障碍名称和未读字重。即使界面无需重绘，也会更新邮件副本 ID。新增或替换行、列表顺序变化时才重新定位对应控件。[单元测试](../tests/test_ui_surfaces.py)检查完整的 48 行样本，[原生交互测试](../tools/verify_mail_activity.py)检查真实 GTK 图片和按钮状态。

同样是 48 行中的一封邮件改为已读，图标更新从 96 次降至 1 次。两次本地分析中，`render_rows` 累计耗时分别约 284 和 4 毫秒。优化后，[原来的切换测试](../tools/verify_focus_composer.py)保留的三份结果为 38.2、31.7、29.2 毫秒，均在 300 毫秒内。切换耗时包含测试定时器等待时间。测试期间机器负载有变化，耗时仅用作现场记录。

## 空闲资源抽样

使用 WSL2、CPython 3.14.4 和 GTK 3.24.52，在 `3c674df` 与新版之间交替运行三轮，取各组中位数。每轮新建进程，载入 1,000 封合成邮件和 8 封演示邮件，列表显示 100 行。等待后台任务完成、界面稳定后采样约 10 秒。

| 指标 | 上一轮提交 | 本轮界面 |
| --- | ---: | ---: |
| 空闲常驻内存 | 111.082 MiB | 110.547 MiB |
| 空闲 CPU，100% 代表一个逻辑核心 | 0.976% | 0.965% |

本机样本中的内存差约 0.54 MiB，CPU 差约 0.01 个百分点。新版三轮 CPU 读数依次为 0.965%、0.924%、1.280%，波动大于两组中位数的差异。这些短时样本不足以推断长期使用的性能变化。

## 复现方式

在 TeleMail 仓库目录中执行。需要 Python 3.12+、GTK 3.24、GdkPixbuf 的 SVG 支持、Fontconfig、OpenSSL 3、图形桌面和 D-Bus。Linux 打包另需 GCC 兼容编译器、binutils 和 dpkg-deb。完整 Linux 阅读界面还需 WebKitGTK 4.1。桌面界面检查仅用项目代码、Python 标准库和原生运行库。本轮没有安装新依赖。

```bash
out=.runtime/ui-check
mkdir -p "$out"
python3 -B tools/build_linux.py --cc gcc --output "$out/dist"
(cd "$out/dist" && sha256sum --check SHA256SUMS-linux-amd64)
bundle="$out/dist/TeleMail-Linux-amd64"
python3 -B tools/run_tests.py --output "$out/tests" --bundle "$bundle"
python3 -B tools/verify_ui_typography.py --output "$out/fonts" --bundle "$bundle"
python3 -B tools/verify_mail_activity.py --output "$out/activity"
python3 -B tools/verify_focus_composer.py --output "$out/composer"
python3 -B tools/verify_localization.py --language zh_CN --output "$out/chinese"
python3 -B tools/verify_localization.py --language en --output "$out/english"
"$bundle/TeleMail" --demo --data "$out/demo-data" --self-test --report "$out/smoke.json"
```

以下命令适用于有 X11 会话的 Linux 或 WSLg。其他图形环境按本地配置选择后端。测试中会打开真实窗口，建议顺序执行，避免其他窗口抢走输入焦点。每组独立保存 PNG 和 `report.json`。

```bash
export GDK_BACKEND=x11 G_DEBUG=fatal-criticals
python3 -B tools/verify_ui_surfaces.py --theme dark --output "$out/dark"
python3 -B tools/verify_ui_surfaces.py --theme light --output "$out/light"
python3 -B tools/verify_ui_surfaces.py --language en --theme light --font-size 20 --size 1024x720 --output "$out/narrow"
python3 -B tools/verify_ui_surfaces.py --language en --theme dark --font-size 32 --size 1280x800 --output "$out/large"
python3 -B tools/benchmark_mail.py --messages 1000 --desktop
```

只检查部分区域时可附加 `--groups workspace editors appearance` 等参数。完整分组见 `python3 -B tools/verify_ui_surfaces.py --help`。在 Windows 上使用解压后随包附带的 Python 执行同一脚本，省略仅适用于 Linux 的文件与打印分组。例如在仓库目录下，以 `.runtime/TeleMail-Windows-amd64` 为已解压的预览目录运行以下命令。

```powershell
$bundle = ".runtime/TeleMail-Windows-amd64"
$python = "$bundle/runtime/python/python.exe"
& $python -B -X utf8 tools/verify_ui_surfaces.py --theme dark --output .runtime/ui-check/windows-dark
& $python -B -X utf8 tools/verify_ui_surfaces.py --theme light --language en --output .runtime/ui-check/windows-light
& $python -B -X utf8 tools/verify_pdfjs_desktop.py --bundle $bundle --encrypted tests/fixtures/pdfjs-encrypted.pdf --output .runtime/ui-check/windows-pdf
```
