# WebLab

WebLab 在本机保存网站的 HTTP(S) 请求、响应和浏览器操作。录制时可以打开专用 Firefox，在里面登录和操作网站。保存的会话可用于页面解析、操作回放和离线还原网站。

| 功能 | 命令 | 用途 |
|---|---|---|
| 工作台 | `weblab ui` | 管理会话，启动录制、解析和回放，支持浅色和深色主题。 |
| 录制 | `weblab record` | 保存网站流量和点击、输入、滚动、页面跳转等操作。 |
| 解析页面 | `weblab dissect` | 从截图点选页面元素，查看 HTML、位置、计算样式和相关资源。 |
| 操作回放 | `weblab replay-actions` | 按时间线重放操作，输出逐步截图、相关请求和执行结果。 |
| 离线还原网站 | `weblab replay-site` | 用已保存的响应还原页面，缺失的请求记入 `misses.log`。 |

## 安装

需要 Python 3.10 或更高版本。进入含 `pyproject.toml` 的目录后执行下列命令。使用安装包时，把 `pip install .` 中的 `.` 换成下载的 `.whl` 路径。

Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\weblab.exe setup
.\.venv\Scripts\weblab.exe doctor
.\.venv\Scripts\weblab.exe ui
```

macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/weblab setup
.venv/bin/weblab doctor
.venv/bin/weblab ui
```

录制、解析和回放的完整流程已在 Windows 上验证。下文用 `weblab` 简写，可先激活虚拟环境，也可继续使用上面的完整命令路径。

### 浏览器与系统依赖

| 依赖 | 用途 | 常见安装方式 |
|---|---|---|
| Firefox | 录制、回放和页面解析 | `weblab setup` 可自动下载，也可使用已安装的 Firefox |
| geckodriver | 驱动 Firefox | 由 `weblab setup` 下载，也可手动放进 `PATH` |
| mitmproxy | 流量录制和回放 | 随 Python 包安装 |
| certutil（可选） | 导入专用 Firefox 配置所需的 CA | Debian 和 Ubuntu 可用 `apt install libnss3-tools` 安装 |
| iptables 和 sudo（可选） | Linux 透明代理 | 使用系统工具 |

`weblab setup` 通过 Selenium Manager 下载浏览器和驱动，需要联网。已准备好 Firefox 与 geckodriver 时可直接运行 `weblab doctor` 查看依赖状态。

## 快速开始

1. 运行 `weblab ui`，在工作台切到「录制」，填写起始网址并勾选「自动打开 Firefox」。
2. 点击「开始录制」，在打开的 Firefox 中浏览网站。需要登录时，在 Firefox 中完成登录并继续访问要解析的页面。
3. 回到工作台点击「停止录制」，从左侧选择刚保存的会话。
4. 切到「解析页面」，点击「运行」。生成后点击「打开解析页面」。查看完可从报告左上角「返回工作台」回到当前会话。

### 查看解析报告

顶部标签对应回放中的页面状态。同一网址登录前后的内容可以分开查看。右侧有三个视图。

| 视图 | 查看内容 |
|---|---|
| 元素 | 点击截图上的文字、图标、背景图或控件，查看坐标、HTML、计算样式和同一位置的其他元素。也可以搜索 DOM 树。 |
| 区块 | 选择导航、表格、选项卡等区块，查看相关 CSS、脚本引用和接口关联依据。 |
| 覆盖情况 | 核对每个文档版本生成了哪些状态，按步骤检查直接打开的录制页、跳过或失败的操作，以及未命中的请求。点击状态编号可回到对应截图。 |

文字按浏览器返回的行框定位。控件内的文字按控件范围标注，CSS 生成的图标和文字按计算样式估算。截图期间布局发生变化时会重试，仍无法对齐时保留截图和 DOM，停用截图点选。

接口关联会列出回放命中的请求和相同的文字或图片文件名。只有内容相同或请求时间接近时，报告会单独说明。这些线索不能证明某次点击触发了请求。

文档统计只计入归档中有正文的站内 GET HTML 成功响应，不含嵌入页。请求统计汇总操作回放和逐页补解析，重复请求按次数计入。文档全部解析后仍可能缺少图片、脚本或接口数据。

### 命令行

```bash
# 1. 用专用 Firefox 配置打开站点并录制
weblab record --url https://www.example.com/ --mode proxy --open
#    完成操作后按 Ctrl+C，记下输出的会话目录

# 2. 将路径替换为实际会话目录，按需执行
weblab replay-site    "<会话目录>"
weblab replay-actions "<会话目录>"
weblab dissect        "<会话目录>"
```

每次录制使用独立会话目录。指定已存在的 `--name` 会报错并保留原会话。

`weblab dissect` 默认把报告保存到会话的 `dissect/` 目录。`-o` 可指定空目录或已有的 WebLab 解析报告目录。目录中有其他文件时会停止，成功生成后才替换旧报告。

回放按请求方法、网址、查询参数和请求体匹配。相同请求按录制顺序使用各次响应，用尽后复用最后一份。默认允许忽略部分缓存和追踪参数，候选请求必须唯一。`weblab replay-site --strict "<会话目录>"` 可关闭这项匹配。缺失的请求由本地代理返回 404。

旧会话首次使用时会从 `traffic.flows` 重建归档。仅有旧版归档时，只能回放其中保留的内容。

#### 录制参数

```bash
weblab record --site example.com                 # 默认先试透明代理，失败后用常规代理
weblab record --url https://www.example.com/ --open
weblab record --site example.com --mode proxy    # 浏览器代理设为 127.0.0.1:8081
weblab record --site example.com --pcap          # 使用 tcpdump 保存数据包
```

- Linux 透明代理使用 sudo，把当前用户的 TCP 80 和 443 流量导向 WebLab。退出时会清理 iptables 规则，残留规则可运行 `weblab cleanup` 清理。
- Windows 和 macOS 使用 `--mode proxy`。自动打开 Firefox 时，WebLab 会将本机 CA 导入专用浏览器配置。
- `weblab sites` 可列出录制中的主机。`weblab extract` 可导出站点归档，加上 `--bodies` 可导出解压后的响应正文。旧命令 `weblab replay` 等同于 `weblab replay-site`。

## 数据目录

默认数据目录为 `~/.local/share/weblab/`，也可通过 `WEBLAB_HOME` 指定。

```text
~/.local/share/weblab/
  sessions/     每次录制的流量 + 操作时间线
  archives/     extract 导出的站点归档
  recordings/   可选的原始 .flows
  profiles/     录制/回放用的专用 Firefox 配置
  .mitmproxy/   专用 CA（含私钥）
```

操作时间线会遮盖密码类字段。原始录制仍可能保存密码、Cookie、令牌以及完整的请求和响应正文。截图、报告和回放日志也可能含有个人信息。分享前请检查这些文件，真实会话、归档、Firefox 配置和 CA 私钥应留在本机。

## 录制和解析的范围

- 离线还原的范围以录制期间实际保存的请求和响应为准。使用证书锁定的应用可能无法录制 HTTPS。
- 操作回放依赖浏览器中的元素选择器。页面结构变化可能使某一步失败，结果会写入回放报告。
- 页面解析以浏览器可读取的结构和样式为依据。图片、画布和视频按各自的元素整体标注。无法读取内部结构的嵌入页只标注外框。

## 开发

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
weblab doctor
weblab --help
python -m unittest discover -s tests
```

设置环境变量 `WEBLAB_BROWSER_TESTS=1` 后再运行测试，可用本机 Firefox 和 geckodriver 检查缩放嵌入页的坐标、报告跳转和文字点选。

页面识别规则位于 `weblab/dissect_blocks.js`，打包和命令入口位于 `pyproject.toml`。

## 许可证

[MIT](LICENSE)
