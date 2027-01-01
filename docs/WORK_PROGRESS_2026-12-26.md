# 本轮工作进度（2026-12-26，已于 2026-12-27 恢复并完成）

## 目标

按项目规划调试学习通 Windows 桌面应用，修复确定性回归，改善主界面识别度，并将产品范围固定为 Windows 电脑端。

## 已完成

- 修复 Rust 构建清单包名不一致。`src-tauri/Cargo.toml` 与 `Cargo.lock` 统一为 `studyflow`，Tauri 产品名仍为 `prismxxt`。
- 修复浏览器自动化引擎在未经过 `start` 直接 attach 时缺少默认选项的问题。
- 浏览器复用路径复用已经读取的 CDP 目标列表，避免重复调用 `Target.getTargets`。
- 移除启动时自动最小化窗口的副作用，保留用户可见的 Windows 浏览器窗口行为。
- 前端增加 `isWindowsDesktop()`，只有 Windows Tauri 桌面环境才启用本机能力。
- Rust 非 Windows 启动路径直接提示“prismxxt 仅支持 Windows 桌面端”并退出。
- 主界面标题栏增加“Windows 桌面版”标识和 `data-runtime="windows-desktop"`，在窄窗口自动隐藏徽标以避免拥挤。
- Sidecar 构建脚本会自动收集 Conda 虚拟环境所需的 `ffi.dll`、OpenSSL、BZip2、expat 和 mpdecimal 运行库，保证冻结 EXE 在干净 Windows 环境可启动。
- 补齐 `src-tauri/icons` 下的 Windows 图标资源，并取消该目录的忽略规则，避免 Tauri 构建因缺少 `icon.ico` 失败。
- 外部项目规划 `C:\Users\zhuzhenxuan\Documents\Skydive\学习通刷课项目\项目规划.txt` 已删除 Android、iPhone 和移动端打包规划，范围改为 Windows 电脑端。

## 验证结果

- Python：`942 passed, 2 skipped, 30 subtests passed`。
- Python：`compileall` 通过。
- 前端：`166 passed`。
- 前端：`tsc -b && vite build` 通过。
- 浏览器渲染冒烟：标题栏徽标、标题栏高度和状态栏位置检查通过。
- Sidecar：`scripts/build-sidecar.ps1` 打包完成，`[XUEXITONG_RUNTIME_OK]`、JSONL ping、设置读取和已移除平台拒绝检查均通过。
- Rust：在 Visual Studio 2022 Build Tools MSVC 环境下 `cargo test --locked --manifest-path src-tauri/Cargo.toml` 通过，29 个测试全部通过。
- 音频链路：项目使用 DOM 音频识别与心跳分流，不依赖本地音频解码器。音频 dtype 测试已包含在 Python 全量回归中。
- 自动清理：任务启动前和结束后只清理安装目录下的 `StudyFlow题目` 临时题目目录，跳过符号链接，不触碰登录会话、浏览器配置、题库或学习记录。
- 进度刷新：学习通课程页每 30 秒触发一次受 freshness gate 保护的课程同步，自动化状态与日志每 2.5 秒刷新，心跳进度保持每 2 秒刷新。
- 名称清洗：课程、章节和任务标题统一去除 `<font ...>` 等 HTML 标签，并在前端课程桥接层再次清洗。
- 二维码登录：官方 WebView2 登录在回跳后最多等待约 3 秒读取 Cookie，服务端校验失败会保留更长的重试窗口，降低重复扫码后误判失败的概率。
- 状态与视觉：任务表将服务端状态区分为已确认、未确认、拒绝确认和待核实，主界面新增跟随光标的柔和光晕效果并支持减少动态效果设置。
- 本轮安装包：`src-tauri/target/release/bundle/nsis/prismxxt_1.0.0-rc001_x64-setup.exe`，已重新构建并完成 release EXE 启动冒烟检查。

## 已安装调试依赖

- 项目本地 `.venv`，包含 pytest、PyInstaller 和 Python 运行依赖。
- 前端依赖已安装到 `frontend/node_modules`。
- Playwright Chromium、FFmpeg、Headless Shell 和 Winldd 已安装到本机 Playwright 缓存。
- Rustup 与 stable MSVC Rust 工具链已安装。
- Visual Studio 2022 Build Tools 的“使用 C++ 的桌面开发”工作负载已安装，`link.exe` 可用。

## 当前阻塞

无。Python、前端、浏览器渲染、sidecar 和 Rust 测试均已完成。

## 当前改动文件

- `frontend/src/App.tsx`
- `frontend/src/bridge.ts`
- `frontend/src/ui/AppShell.tsx`
- `frontend/src/ui/foundation.css`
- `frontend/src/components/CacheSettingsPanel.tsx`
- `frontend/src/components/XuexitongAutomationPanel.tsx`
- `frontend/src/components/XuexitongHeartbeatPanel.tsx`
- `frontend/src/components/XuexitongHeartbeatPanel.css`
- `frontend/src/text.ts`
- `src/studyflow/core/text.py`
- `src/studyflow/platforms/xuexitong/adapter.py`
- `src/studyflow/platforms/xuexitong/taskparse.py`
- `src-tauri/src/official_login.rs`
- `src-tauri/Cargo.toml`
- `src-tauri/Cargo.lock`
- `src-tauri/src/lib.rs`
- `src/studyflow/platforms/xuexitong/browser/engine.py`
- `src/studyflow/platforms/xuexitong/browser/launcher.py`
- `scripts/build-sidecar.ps1`
- `.gitignore`
- `src-tauri/icons/32x32.png`
- `src-tauri/icons/128x128.png`
- `src-tauri/icons/icon.png`
- `src-tauri/icons/icon.ico`

## 恢复入口

从本文件读取进度后，先检查 `git status --short` 和构建产物，再根据需要重跑 Python、前端或 Rust 回归。当前工作已完成，外部规划文件也已同步为 Windows 电脑端范围。

## 恢复记录

- 用户已发出“继续执行”，因此恢复了暂停点。
- MSVC Build Tools 已完成安装。
- sidecar 初次冻结运行时检查发现 Conda DLL 未被 PyInstaller 收集，已修复构建脚本并重新打包通过。
- Tauri 初次编译发现图标资源缺失，已生成并纳入工作区后重新测试通过。

## 2026-12-28 课程自动清理与自动刷新进度

### 本轮已完成

- 进度界面保留默认定时刷新，不增加需要用户手动开启的开关。课程同步定时器每 30 秒检查一次，由 freshness gate 防止并发请求和重复请求。界面显示自动同步中、自动同步失败、结果可能过期和上次成功时间，不把失败结果标成已同步。
- 浏览器自动化状态继续每 2.5 秒刷新，心跳状态继续每 2 秒刷新。状态请求使用组件级 in-flight 防护，课程切换时丢弃旧结果。
- 题目 Markdown、题目截图和题干/选项图片的实际生成目录是安装目录下的 `StudyFlow题目`。带课程 ID 的新文件写入 `StudyFlow题目/courses/course-<课程ID哈希>/<课程名>/<章节名>`，目录根部写入 `.studyflow-course.json` 归属清单。
- 新增 `src/studyflow/platforms/xuexitong/browser/course_cleanup.py`。只有课程 ID、平台、哈希和归属清单完全匹配，且目录没有符号链接时才会处理。完成事件必须读取到所有课程章节 `unfinished is False` 才触发。
- 自动清理不永久删除。整个课程目录移动到安装目录下的 `StudyFlow回收站`，返回文件数量、字节数、回收路径和原因。重复完成事件返回已在回收站，缺失归属标记、未知完成状态、符号链接或移动失败都会跳过并报告。
- 清理状态保存为 `%LOCALAPPDATA%\\StudyFlow\\data\\xuexitong-cleanup-state-v1.json`，进度界面通过 `xuexitong.cleanup.status` 读取并显示。会显示已移入回收站、已跳过原因、失败原因或尚未触发。
- 原有不带课程 ID 的旧版 `StudyFlow题目/<课程名称>/...` 目录不自动处理，避免把旧文件误归属到课程。手动缓存清理入口仍保留原行为，本轮新增的课程完成自动清理使用回收站路径。

### 隔离验证

- 新增 `tests/test_xuexitong_course_cleanup.py`，使用临时目录，不访问用户数据。
- 覆盖课程隔离、其他课程保留、用户自选文件保留、重复触发幂等、缺失归属清单跳过、损坏状态文件、平台章节未全部确认时不清理。
- Python 全量回归：`947 passed, 2 skipped, 30 subtests passed`。
- 前端回归：`166 passed`。
- 前端生产构建：`tsc -b && vite build` 通过。
- Rust IPC 回归：`29 passed`。
- sidecar 冻结检查：`[XUEXITONG_RUNTIME_OK]`、`[READY] Frozen Xuexitong automation...`。

### 本轮未执行

- 未安装、启动或替换 Windows 安装包。
- 未启动项目程序，未连接学习通，未访问真实课程、题目或考试。
- 未重新生成 NSIS 安装包，因此现有安装包不包含本轮新清理逻辑，需审阅后再单独构建。
- 未在 Windows 回收站资源管理器中做真实恢复演练。当前实现使用同盘 `StudyFlow回收站` 可恢复目录，恢复动作尚未提供独立 UI。

### 暂停检查点

本轮代码修改、隔离模拟测试和构建检查已完成。工作树保留全部修改，未安装、启动或替换新安装包，未连接真实学习通账号，未触发课程或考试。后续恢复时先读取本文件，检查 `git status --short`，再按需运行回归测试或继续审阅。当前状态为等待用户手动发送“继续执行”。

### 恢复后构建检查

- 使用现有本地 Tauri CLI 和临时 Windows release 配置重新生成 NSIS 包，未安装、未启动。
- 新安装包：`src-tauri/target/release/bundle/nsis/prismxxt_1.0.0-rc001_x64-setup.exe`
- 大小：19,625,495 bytes
- SHA-256：`2840DE8B471D5DAA2F164841DDCE494AB89F4CA8779B4F149F5D11891EA83D5F`
- 签名：`NotSigned`
- 配套 EXE：`src-tauri/target/release/studyflow.exe`
- EXE SHA-256：`FB1B056F1B51D88216E064259FF8362411DE50D9E64A9E7EBA6F8E02F2AD7DB4`
- 包和 EXE 版本均为 `1.0.0-rc001`。

### 恢复后补充修正

- 修正设置页旧文案，移除“任务结束或启动新任务时自动清理”的不准确描述，改为说明服务端逐章确认后的课程文件回收，以及手动缓存清理入口的边界。
- 前端回归复核：`166 passed`。
- `tsc -p frontend/tsconfig.json` 通过，Vite 生产构建通过。
- 因文案变更重新生成 NSIS 包，当前包大小为 19,628,173 bytes，SHA-256 为 `CCF9A5983C5B7BA7BDE2CA1B2B3D63862C1E94B184AA04D122CD2AF1DB2A4C02`，签名仍为 `NotSigned`。
- 当前状态继续保留为等待审阅，未安装或启动该安装包。

### 快捷方式核对

- 现有桌面快捷方式 `C:\Users\zhuzhenxuan\Desktop\prismxxt.lnk` 指向 `C:\Users\zhuzhenxuan\AppData\Local\prismxxt\studyflow.exe`。
- 该目标版本为 `1.0.0-rc001`，但 SHA-256 为 `080B69B77B2903440AE1E7FA95F102A0938B95014CA6D0E7A74360EFFD24B2B4`，与本次新构建的 release EXE 和 NSIS 包不相同。
- 未安装新包，也未替换快捷方式，因此快捷方式当前不会自动切换到本轮新构建内容。

### 课程名称英文标记修正

- 课程列表和自动化启动现在统一采用规范化课程名称。自动化启动请求携带课程列表标题，后端不会再用浏览器 `document.title` 中的页面标记覆盖它。
- 文本清理新增对 HTML 残片、缺失左尖括号的 `font color=...>` 片段和 `courseName:`、`课程名称=` 等字段前缀的处理，同时保留普通英文课程名。
- 新增隔离字符串测试，并覆盖课程列表、浏览器标题和自动化启动相关回归。
- 相关回归：Python 全量 `949 passed, 2 skipped, 30 subtests passed`，前端 `166 passed`，Rust `29 passed`。
- 已重新构建 NSIS 包，当前 SHA-256 为 `10EC246CA239A17B9F7E03C5AEB6DDCDD58A713CA39299E8D91669E1BF4BCACB`，大小 19,628,777 bytes，签名 `NotSigned`。
- 未启动应用，未连接真实账号。若真实登录后仍出现未知格式的英文前缀，需要保留一条实际课程名称样例或截图再补充针对性规则。

### 桌面快捷方式更新

- `C:\Users\zhuzhenxuan\Desktop\prismxxt.lnk` 已更新为当前 release 构建。
- 目标：`D:\shuake\src-tauri\target\release\studyflow.exe`
- 版本：`1.0.0-rc001`
- SHA-256：`77E89374C00591774E9E6A0850DAE4EF9B9F81C549CE02AE09EAA0D3800EBF90`
- 未启动程序，未安装安装包。

### 视觉主题优化补充

- 背景改为两组多气泡簇。每组气泡使用不同尺寸、层级和轻微漂移，形成相互挤压的重叠关系，不再是三个孤立圆球。
- 星空层使用两组不同密度的径向粒子，并通过遮罩将粒子集中在环境区域，避免覆盖正文和控件。支持 `prefers-reduced-motion` 时停止漂移动画。
- 液态玻璃主题收敛为低反光参数。模糊从 24px 降到 16px，饱和度从 1.32 降到 1.12，降低白色高光、边缘反光和透明度，让文本层更稳定。
- 日志、运行诊断和题库输入区使用主题色深色撞色背景，边框采用当前 accent 的低强度混合色，正文和控件明确继承 `var(--text)`，避免撞色覆盖字体可读性。
- 参考了 [W3C WCAG 对比度说明](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum) 和 [MDN background-image 分层说明](https://developer.mozilla.org/en-US/docs/Web/CSS/background-image?retiredLocale=it)。这些规则用于保持文字对比度和控制多层背景的绘制顺序。

### 本轮视觉验证

- 前端回归：`166 passed`。
- TypeScript：`tsc -b frontend/tsconfig.json` 通过。
- Vite 生产构建：通过，CSS 产物约 236.66 kB。
- Windows release 构建：通过，NSIS 包 `src-tauri/target/release/bundle/nsis/prismxxt_1.0.0-rc001_x64-setup.exe`。
- 当前 NSIS 包大小：20,443,987 bytes，SHA-256：`62E016AC531E137D07720A42FE2FF2805A681B58D49AE28CA18C42D9BDF928C4`，未签名。
- 配套 `studyflow.exe` 大小：11,608,576 bytes，SHA-256：`1F3D5B7180208F3F0AAF55DD6F6645E170131F88B2C53B4EE434CA20D26D5B59`。
- 为解除构建文件锁，仅结束了项目目录下正在运行的 `D:\shuake\src-tauri\target\release\studyflow.exe`，没有结束用户本机安装目录中的旧版本进程。
- 未安装或替换 NSIS 包。桌面快捷方式仍指向 `D:\shuake\src-tauri\target\release\studyflow.exe`，该路径已被本轮 release 构建更新。
- 未重新打开桌面窗口做截图复核，因为此前的 Computer Use 会话被物理 Escape 中止。本轮已完成代码、测试和构建验证，视觉截图复核需要后续新会话执行。

### 字体与系统输入法边界

- `NotoSansMath-Regular.ttf` 和 `NotoSansSymbols2-Regular.ttf` 已随前端打包，用于保证应用内罗马数字、数学和复杂符号有可用字形。
- 本轮没有修改 Windows 系统输入法或安装全局键盘布局。应用内字体覆盖不能保证其他软件的输入法行为，后续如需系统级输入方案应单独评估。

### 桌面快捷方式自动更新

- 已重新写入 `C:\Users\zhuzhenxuan\Desktop\prismxxt.lnk`。
- 当前目标为 `D:\shuake\src-tauri\target\release\studyflow.exe`。
- 当前目标 SHA-256：`1F3D5B7180208F3F0AAF55DD6F6645E170131F88B2C53B4EE434CA20D26D5B59`。
- 新增 `scripts/update-desktop-shortcut.ps1`。它只在 Windows 上运行，自动寻找最新 release EXE，写入目标、工作目录、图标和说明，不安装程序、不修改用户数据。
- `scripts/build-windows.ps1` 在安装包和便携包构建成功后自动调用该脚本。以后通过该 Windows 构建入口更新软件时，桌面快捷方式会自动切换到新 EXE。
- 未自动改写已安装目录中的快捷方式。若绕过 `scripts/build-windows.ps1` 直接调用其他构建命令，需要手动运行 `powershell -ExecutionPolicy Bypass -File scripts/update-desktop-shortcut.ps1`。

### 背景效果移除与本地试运行

- 按用户最新要求移除了气泡簇、星空粒子、跟随光标的环境光晕，以及主窗口和主内容区的装饰性渐变背景。经典主题主背景现在使用纯色主题变量，避免视觉干扰。
- 液态玻璃仍作为可选界面风格保留，其功能性弹窗和表面材质规则没有删除。若选择该风格，仍会看到该风格自带的材质效果。
- 前端回归：`166 passed`。
- Python 全量回归：`949 passed, 2 skipped, 30 subtests passed`。
- 生产构建通过，最新 release EXE SHA-256：`8A0FB8859AC6B6D781B9886E166F4C9427CD1175C72F7C3620655DB96479D921`。
- 最新 NSIS 包 SHA-256：`1C90708FC8A9E92929358A5AAC10DA499CFE7D89F9005C1459CD2DF060D79DBF`，大小 20,445,954 bytes，未安装。
- 本地试运行已完成。release EXE 启动 8 秒后进程保持正常，未打开登录页面、未连接学习通，随后已关闭项目进程和本地 sidecar。
- 输入代码检查通过。`input`、`select`、`textarea`、`button` 使用应用内符号字体回退链，数学文本使用数学字体回退链。课程名称清洗回归仍通过，未发现 `<font>` 或 `课程名称=` 残片进入显示层的问题。

### 托盘单实例修复

- 原因：每次从快捷方式启动都会创建新的 Tauri 进程和新的托盘图标，关闭窗口只隐藏进程，旧实例继续留在托盘。
- 修复：Windows 启动阶段使用命名互斥体 `Local\\prismxxt-single-instance`。同一台电脑只保留一个 prismxxt 进程和一个托盘图标。重复启动会尝试唤醒已有窗口，然后立即退出新进程。
- 双启动隔离验证：连续启动两个 release EXE 后，`studyflow.exe` 数量为 1，`studyflow-bridge.exe` 数量为 1，结果 `SINGLE_INSTANCE_OK`。
- Rust 回归：29 passed。
- 最新 release EXE SHA-256：`A5FCDDC021D8E2810056CE29C2A93D3BAA7EF7EA3D75E7E9B6E1DC9C733CB918`。
- 最新 NSIS 包 SHA-256：`9E077950AE280256341BB48FAC7875DF69B052D8CF0D3AE2D32CB05DDA0525A8`，大小 20,440,452 bytes，未安装。
- 桌面快捷方式已重新指向 `D:\shuake\src-tauri\target\release\studyflow.exe`。

### 官方扫码登录修复检查点

- 真实测试现象：官方登录窗口显示头像和昵称，页面提示扫码成功，但应用未完成登录。
- 已定位原因：Rust 端旧逻辑先要求 WebView URL 跳到 `i.chaoxing.com`，再读取 Cookie。扫码确认后 Cookie 可能已经写入，但页面仍短暂停留在 `passport2.chaoxing.com`，因此一直返回 pending。
- 已修复：先读取受限域名范围内的 Cookie，再交给服务端 `accept_native_session` 做 UID、个人空间和会话有效性核验。页面 URL 不再作为唯一成功条件。Cookie 读取 settling 窗口由约 3 秒缩短到约 1 秒，前端在确认失败的短暂窗口显示“已检测到扫码，正在确认学习通会话”。
- 前端登录回归：`166 passed`。Rust 回归：`29 passed`。
- 已重新构建 Windows release，未安装、未启动新包。
- 最新 EXE SHA-256：`6FF203B3E3DE9BD5DAE000EEEBFD641BD854BD0CB5B12C95868D778A89C39DB1`。
- 最新 NSIS 包 SHA-256：`D697A51F387DE0E8D173A9AE51B9EC34CB099AB71A2F9413DAC90027C3148EC3`，大小 20,434,525 bytes。
- 当前暂停点：等待用户回来后，用新 release EXE 手动重新扫码验证。未启动自动刷课，未触发课程任务或考试。

### 官方扫码登录实测结果

- 使用最新 release EXE 手动扫码并在手机端确认后，主界面显示“学习通 · 已连接”。
- 账号卡片显示“朱振轩”，课程“金山WPS演示课程”成功载入，章节统计显示共 39 章，平台待完成任务点显示 32 个。
- 课程标题没有出现 `<font>`、`</font>` 或英文代码前缀。
- 登录窗口在确认后关闭，没有残留第二个官方登录窗口。
- 进程检查：1 个 `D:\shuake\src-tauri\target\release\studyflow.exe`，1 个对应的 `studyflow-bridge.exe`，sidecar 的父进程为主程序。
- 登录成功反馈已在本轮实测确认。未点击“开始”，未启动刷课、答题、课程任务或考试。

### 任务进度表固定横向滚动条与刷新提示（2026-12-29）

- `frontend/src/components/XuexitongHeartbeatPanel.tsx` 增加固定到窗口底部的横向滚动条。它与任务表的横向位置双向同步，页面滚动到表格上方时仍可拖动查看右侧列。
- 任务表原生横向滚动条隐藏，固定滚动条使用当前主题色、键盘可聚焦，并在表格没有横向溢出时自动隐藏。
- 任务记录标题下增加“最后成功更新”时间。状态读取失败时显示“更新失败”并保留明确的失败提示，不把旧数据伪装成已同步。
- 前端离线构建通过，`pnpm run build` 成功。前端回归测试 `166 passed`，`git diff --check` 通过。
- 当前 release 程序仍在运行，未覆盖可执行文件、未重启任务、未替换桌面快捷方式。Windows Tauri 包构建和实际窗口复核待当前运行结束后执行。

### 撞色主题与高对比布局重构（2026-12-29）

- 新增 `frontend/src/ui/themePalettes.ts`，提供 8 套三色撞色主题。每套主题分别定义主操作色、确认进度色和警告色，替代单一绿色或单一蓝紫强调色。
- 深色经典主题改为黑蓝底色，主背景使用 `#05070c`，面板使用深蓝黑层级，避免出现不够黑的中性灰。
- 主题选择器改为撞色系列卡片，显示主题名称和三色组合。旧的自定义颜色入口保留在高级设置中，旧本地颜色会自动回退到默认撞色主题。
- 运行控制卡片、课程概览和任务记录区重新分层。顶部课程栏固定，运行控制使用主色边线，任务记录独立成工作区。
- 前端构建通过，前端回归测试 `166 passed`，`git diff --check` 通过。
- 当前 release 程序仍在运行，未覆盖可执行文件、未重启任务、未安装新包。Windows release 构建和实际截图复核待当前运行结束后执行。

### UI 撞色主题重构暂停点（2026-12-29）

已完成

- 新增 `frontend/src/ui/themePalettes.ts`，提供 8 套三色撞色主题。主题包括霓虹轨道、太阳脉冲、酸性兰花、绯红潮汐、薄荷珊瑚、钴蓝焰、紫外青柠和极光红。
- `ThemeAccentPicker` 已从单色主题按钮改为撞色系列卡片。高级自定义颜色入口保留，用于兼容历史配置。
- `useAppearance` 已支持撞色主题变量。历史自定义颜色仍可读取，未知或旧值会回退到默认撞色主题。
- 深色基础色改为黑蓝底色，主背景 `#05070c`，面板使用深蓝黑层级。
- 顶部课程栏改为固定显示。运行控制、课程概览和任务记录区重新分层，任务区成为独立工作区。
- 之前完成的任务表自动刷新时间提示、失败状态显示、固定窗口底部横向滚动条和表格同步逻辑均保留在当前源代码中。
- 当前没有运行中的学习通任务。为避免覆盖运行实例，已确认并关闭空闲的 `studyflow.exe` 和 `studyflow-bridge.exe`。
- 已安装缺失构建依赖 `PyInstaller`、`websocket-client` 和项目桌面依赖集合。

验证结果

- 前端构建通过，最新 `pnpm run build` 成功。
- 前端回归测试 `166 passed`。
- Rust 回归测试 `29 passed`。
- PyInstaller 桥接程序构建通过，冻结运行时检查输出 `[XUEXITONG_RUNTIME_OK]`。
- 桥接 IPC 离线探针输出 `[READY] Frozen Xuexitong automation, browser bridge and JSONL output verified without server access.`
- Tauri release 构建成功，产物为 `D:\shuake\src-tauri\target\release\studyflow.exe`，时间为 2026-12-29 14:34 左右。

暂停原因与下一步

- `scripts/build-inno.ps1` 当前仍按旧命名寻找 `D:\shuake\src-tauri\target\release\prismxxt.exe`，而本次 Tauri release 产物名为 `studyflow.exe`。因此 Inno 安装包、便携包和桌面快捷方式替换尚未执行。
- 恢复任务后，先统一构建脚本、Inno 脚本和快捷方式脚本中的 EXE 命名约定，确认全部指向 `studyflow.exe`，再运行 `scripts/build-inno.ps1` 和 `scripts/build-portable.ps1`。
- 之后核对 EXE 和安装包 SHA-256，检查桌面快捷方式目标，启动新版本做一次离线 UI 截图复核。不要使用真实账号启动课程任务。
- 当前新版本尚未安装，也未替换桌面快捷方式。

### 发布收尾与离线 UI 验证（2026-12-29）

- 已统一发布脚本、Inno 配置和安装验证脚本中的可执行文件名，全部以 `studyflow.exe` 为实际 Tauri release 入口，产品显示名仍为 `prismxxt`。
- Inno Setup 编译器在本机不存在，默认路径 `D:\Program Files\Inno Setup 7\ISCC.exe` 和常见 `Program Files` 目录均未找到，因此本轮未声称生成新的安装包，也未执行安装或升级。
- 便携 ZIP 已生成：`D:\shuake\src-tauri\target\release\bundle\portable\prismxxt-1.0.0-rc001-portable-x64.zip`，大小 27,691,347 bytes，SHA-256 `019DF4679B83F2020AD8FCB2B6D4D98BC40F21D6893D1A411E546DD0A03B01AB`。
- release EXE：`D:\shuake\src-tauri\target\release\studyflow.exe`，大小 11,608,064 bytes，SHA-256 `B5DEACDFFE539B2BAE2687F3F843A618F05801E8609022122C44D77DDFA85B58`。
- 桌面快捷方式 `C:\Users\zhuzhenxuan\Desktop\prismxxt.lnk` 已指向上述 EXE，目标存在且哈希一致。
- 通过启动 release EXE 的离线实例确认窗口可打开并保持响应。首页视觉为黑蓝底、高对比撞色卡片、清晰主导航和统计区域。未登录、未访问真实学习通、未启动课程或考试。检查后已关闭主进程和 sidecar。
- 回归结果：前端 `166 passed`，Rust `29 passed`，`git diff --check` 通过。此前冻结 sidecar 的环境检查和离线 JSONL 探针也已通过。
- 未覆盖项：由于缺少 Inno Setup 编译器，本轮未重新生成或安装 Windows 安装包，未执行安装器升级/卸载烟测。桌面快捷方式和便携 ZIP 已完成核验。
- 收尾检查后，`studyflow.exe` 和 `studyflow-bridge.exe` 均已退出，未留下运行实例。

### 浅色工作台与应用内登录计划收尾（2026-12-29）

- 新增计划文件 `docs/PLAN_UI_LOGIN_CLOSE_2026-12-29.md`，已登记并完成控制面板、应用内登录、关闭流程、离线验证和快捷方式交付检查点。
- 本轮 UI 使用浅色工作台作为默认方案，采用暖白、冷灰蓝、靛蓝、青绿和珊瑚橙的高对比层级，压缩课程列表和空状态的无效留白。深色主题继续可手动选择。
- 参考项目取舍已记录在计划中。未找到与“bilipai”完全匹配的仓库，采用最接近的 [Bili.Copilot](https://github.com/Linsamawtaps/Bili.Copilot) 作为 Windows 工作区布局参考，未引入其业务或运行时依赖。
- 学习通登录入口已移入应用内工作区，支持二维码刷新、扫码状态、手机号密码安全输入和官方网页备用流程。密码默认遮罩，用户可在当前窗口临时显示，提交后清空，未写入日志、计划或测试数据。
- 应用内关闭按钮改为调用统一 `studyflow_exit`。离线启动检查期间主窗口保持响应，检查结束后主程序和 sidecar 均已退出。
- 回归结果为前端 `167 passed`，Rust `29 passed`，release 构建通过，便携 ZIP 已生成。桌面快捷方式 `C:\Users\zhuzhenxuan\Desktop\prismxxt.lnk` 已指向 `D:\shuake\src-tauri\target\release\studyflow.exe`。
- 当前 EXE SHA-256 为 `15BC426A6B888368F889A308A66E9CF199251577F01C1154108F6EBF3702E262`。便携 ZIP SHA-256 为 `8d4ecfb080150743f2ebaf470d9fee0029fd5d832380cb1e6e658a7a16ccc712`，大小约 26.41 MiB。
- 未覆盖项为真实学习通会话、课程任务和考试流程，以及 Inno Setup 安装包重建。原因分别是本轮按要求不触发真实课程，和本机未安装 Inno Setup 编译器。

### 第一计划回归与二维码故障改进（2026-12-29）

- 重新读取并复核 shadcn/ui、Ant Design Pro、Excalidraw、screenshot-to-code、Penpot、MUI、Motion 和 Lucide 的公开项目记录。采用布局密度、状态反馈、设计令牌、可访问控件和统一图标经验，未增加这些项目的运行时依赖。
- 在源码环境和冻结版 sidecar 中隔离调用 `xuexitong.session.qr.start`，均成功返回二维码图片和 attempt_id。没有连接真实账号，也没有启动课程或考试。
- 定位到前端错误反馈过于笼统。二维码后台启动失败、二维码元素读取失败和 IPC 不可用都显示为同一句话，失败后没有可靠的备用操作。
- 已增加二维码专用错误码显示。二维码启动失败后自动转入应用自带的学习通官方登录窗口，并保留手动“打开官方登录窗口”按钮。该窗口仍由应用创建，不跳转到外部浏览器。
- 顶部新增连接状态、课程选择状态和 Windows 桌面运行环境状态带，使用现有 `lucide-react` 图标，保持浅色工作台信息层级。
- 回归结果：前端 `167 passed`，Rust 29 项此前通过，二维码与登录 Python 测试 `18 passed`，前端构建成功，`git diff --check` 已执行。
- 未覆盖真实二维码扫码确认，原因是用户要求不使用真实账号进行本轮验证。当前冻结 sidecar 能生成二维码，但手机确认后的平台会话仍需用户审阅后手动验证。

### 二维码回归后的 Windows release 交付（2026-12-29）

- 已重新构建 Windows release，程序路径为 `D:\\shuake\\src-tauri\\target\\release\\studyflow.exe`。
- 新 EXE SHA-256：`27580F4700664B3D1B07E31974BEF69727D4908625707DBD7095F632DBC342F3`。
- 新便携 ZIP SHA-256：`BA249F66BD9FD781C715C824597A9D02D9D3D287E44215897A03C589729EAAA9`，大小 27,693,933 bytes。
- 桌面快捷方式已更新到上述 EXE。离线启动检查显示主程序响应正常，并加载对应 `studyflow-bridge.exe`。检查结束后两者均已退出。
- 本轮没有安装新软件包，也没有使用真实账号或启动课程任务。
