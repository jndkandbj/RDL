# RDL Studio

## 版本管理

当前软著登记快照：**V3.2**，Git 标签：[`v3.2-softcopyright`](https://github.com/jndkandbj/RDL/releases/tag/v3.2-softcopyright)。当前 `main` 指向提交 [`c026975`](https://github.com/jndkandbj/RDL/commit/c026975)，该提交包含软件著作权用户手册和登记材料。

版本历史已经写入 Git，不是一次性压缩包：

| 版本节点 | Git 提交 / 标签 | 用途 |
| --- | --- | --- |
| 初始版本 | [`ff1ec89`](https://github.com/jndkandbj/RDL/commit/ff1ec89) | 项目初始代码 |
| 应用基线 | [`55e0e10`](https://github.com/jndkandbj/RDL/commit/55e0e10) | 申请软著时可作为之前的应用版本 |
| 质量优化 | [`04f11ce`](https://github.com/jndkandbj/RDL/commit/04f11ce) | 增加布线质量指标和候选比较 |
| V3.2 | [`33ec48d`](https://github.com/jndkandbj/RDL/commit/33ec48d) / [`v3.2`](https://github.com/jndkandbj/RDL/releases/tag/v3.2) | 限制无收益优化耗时的版本 |
| 软著快照 | [`c026975`](https://github.com/jndkandbj/RDL/commit/c026975) / [`v3.2-softcopyright`](https://github.com/jndkandbj/RDL/releases/tag/v3.2-softcopyright) | 当前登记材料对应版本 |

在 GitHub 页面点击 **Code → Tags** 可查看固定版本；点击文件列表上方的 **5 Commits** 可查看逐次修改记录。需要复现登记版本时使用 `git checkout v3.2-softcopyright`，需要复现早期应用基线时使用 `git checkout 55e0e10`。完整变更说明见 [`CHANGELOG.md`](CHANGELOG.md)。

## Local persistence

The single-machine application stores project/job metadata and artifact indexes in `logs/rdl.sqlite3` (SQLite, WAL mode). A default local project is created automatically. Full route results and review/manufacturing outputs remain ordinary files under `logs/rdl-<job-id>/`; SQLite stores their paths, sizes, status, and compact summaries rather than BLOB copies. Diagnostic event streams remain in `logs/rdl-<job-id>.jsonl`. On restart, completed jobs are restored from the database and result files; jobs interrupted while queued/running are marked as interrupted instead of being silently reported as active. Back up the SQLite file together with the `logs/rdl-*` artifact directories to preserve a complete history.

## Optional MCP server

RDL can also be called from MCP-capable agent clients without opening the Web UI. The stdio server and Web API use the same import, preflight, routing, DRC, and artifact services. MCP support is optional; the Web workbench does not require the MCP package.

Install the optional dependency in the Python environment used by the client:

```powershell
python -m pip install -r requirements-mcp.txt
```

Example MCP client entry (replace the command with the absolute path to this project's Python executable if needed):

```json
{
  "mcpServers": {
    "rdl-router": {
      "command": "python",
      "args": ["-m", "rdl.mcp_server"],
      "cwd": "C:\\path\\to\\agentRDL"
    }
  }
}
```

Available tools: `rdl_import_table`, `rdl_analyze`, `rdl_start_route`, `rdl_get_job`, `rdl_cancel_job`, `rdl_get_result`, and `rdl_get_artifact`. Table files are passed as Base64 content, not as arbitrary local paths; the MCP server does not grant an agent general filesystem access. The client must support sending an attachment's bytes to a tool (or let the user provide Base64). Routing is asynchronous; poll by job ID and fetch result/artifacts only when complete. As with the Web UI, DRC is a project check and is not foundry signoff.

### Remote MCP clients (for example, WeKnora)

The same server also supports MCP Streamable HTTP. Start it in the project directory with:

```powershell
python -m rdl.mcp_server --transport streamable-http --host 0.0.0.0 --port 8767 --path /mcp
```

Configure the MCP client with the endpoint `http://<RDL-host>:8767/mcp` (the SDK's default Streamable HTTP MCP path). For a client on the same machine, bind to `127.0.0.1`; use `0.0.0.0` only when a remote client must connect, and restrict access with a trusted LAN/firewall or authenticated reverse proxy. This endpoint currently has no built-in authentication and should not be exposed directly to the public internet. Omit `--transport` to keep using the existing stdio mode.

本机 Web RDL 自动布线智能体：导入 Bump / Pad Excel，检查与清理数据、解释网络功能、复用工艺模板、自动布线、诊断并有限重试，保存可复核的结果包。核心仍是现有的 OpenROAD RDLRouter 独立 C++ 引擎。

## 启动

需要 Python 3.10 或更新版本和随项目提供的 `native/bin/rdl_router.exe`。运行时无需完整 OpenROAD、OpenDB、WSL、Docker 或 Python 第三方依赖。首次重建 C++ 引擎的方法见 [native/README.md](native/README.md)。

```powershell
python app.py
```

浏览器打开 http://127.0.0.1:8765 。或双击 `start.cmd`。端口冲突时使用 `python app.py --port 8766`。服务只监听本机，Ctrl+C 停止。升级后需停止旧服务、重新启动并刷新网页。网页任务缓存最多保留 15 个，最长一小时，下次请求时清理；日志及完整结果包保存在磁盘，不随缓存过期或重启删除。

## 智能体流程

1. 导入后清理单元格首尾空白、识别工作表与列，保留原行号、名称大小写和异常行。重复表头会提示核对；不会擅自合并网络。
2. 根据名称解释电源、地、时钟、复位、SPI、接收、测试和 OTP 等功能。这些是线索，不是经过验证的电气规格。
3. 使用本项目工艺值，或保存、应用规则模板。模板保存在当前浏览器的 localStorage；换浏览器、换端口或清除站点数据后不会自动同步。每个项目仍需重新确认规则，未确认时只生成预览。单位冲突会阻止布线，不自动换算。
4. 默认启用自适应优化，最多运行 1～3 次同一引擎，每次搜索上限 300 秒。每轮结束后运行独立 DRC；先按失败/违规网络、再按几何跨度确定布线优先级。存在干净且完整的网络时冻结其线路，只局部重布问题网络；随后才尝试新的网格或转弯参数。线宽、间距、允许方向、端点、连接关系和原始布线边界保持不变；超过网格规模限制的候选会跳过，端点中心被异网禁布区覆盖时停止无效重试。
5. 按固定字典序目标选优：硬 DRC 错误数、未连接网络数、未布通分支数、绕行比大于 2 的分支数、P95/最大绕行比、总线长、转弯数，全部越少越好。满足 DRC 和连通性后，仅在存在明显绕行/高转弯网络时追加一次不超过 45 秒的质量候选；最多局部重布 6 个最差网络并冻结其他网络。候选改善则采用，否则立即保留原结果，不再继续无收益搜索。记录每轮策略、DRC、质量指标、冻结/重布范围、选择结果和停止原因。未全通也会保留当前最佳结果，不保证任意输入都全通。
6. 自动保存 `logs/rdl-<任务ID>/report.md`、`layout.svg`、`paths.csv`、`result.json`，并提供包含诊断日志的 ZIP 下载。结果图是可复核输出，不等于可投产版图。

## 可选 AI 模型

无需模型也可完成上述本地流程。模型只辅助列识别与结果解释，不直接生成路径坐标或修改布线规则；当明确启用时，结果解释会收到各轮候选质量摘要及最差路径证据，帮助说明优化前后差异，但路径仍由确定性引擎生成并经独立 DRC 复核。未配置时，网页明确显示“本地规则助手”。

如需接入支持 Chat Completions JSON 输出的模型，在启动服务的 PowerShell 窗口设置：

```powershell
$env:RDL_AI_API_KEY = '填写你的密钥'
$env:RDL_AI_MODEL = 'gpt-4.1-mini'
# 可选：兼容接口的 HTTPS 基础地址（包含 /v1，不包含 /chat/completions）
# $env:RDL_AI_BASE_URL = 'https://api.openai.com/v1'
python app.py
```

密钥仅从服务端环境变量读取，不写入网页或日志。网页需明确勾选“启用 AI 模型解释与列识别建议”，才会调用配置的服务：手动请求发送列名和前 3 行样例；完成布线后的解释发送网络名及诊断摘要，不发送完整原始 Excel。列对应建议需点击“采用建议”才能生效。模型不可用时保留本地分析和布线结果；模型解释不替代工艺与电气核对。

## 使用

1. 界面按“上传表格 → 核对连接 → 设置并布线 → 查看结果”四步操作，主要按钮固定在底部。点击“没有文件？载入示例”可体验 20 对连接，再按“下一步”进入参数设置。也可下载两份 CSV 模板。
2. 上传 `.xlsx`、`.csv`、`.tsv`；单文件不超过 8 MB。旧 `.xls` 请先另存为 `.xlsx`。Excel 公式只读取缓存值，无缓存结果请重新计算保存或粘贴为值。
3. 自动识别表头、序号、Ball Name / PADName、X、Y、PAD Type、加粗标记与表旁尺寸。通常无需手工映射；调整时展开“高级：列对应 / 表头设置”，可选择工作表并预览前 8 行。至少需要 X、Y；空 ID 自动生成。
   程序同时生成带证据等级的设计意图摘要：优先采用上传表格中的 Type 与加粗字段，再以网络名称推测电源、地、时钟、复位、SPI、接收、测试和 OTP/编程候选；显式字段与名称推测分开保存。若同一网络出现不同 Type，会列为数据冲突而不会自动选择。缺少模型配置时仍输出本地自动化工程审查；启用模型后，AI 在这些结构化证据和布线质量指标基础上生成说明与搜索参数建议。
4. 默认同名 Net 组网（大小写敏感）。同名的多个 Bump / Pad 属于同一网络，由 OpenROAD 引擎动态选择连接目标，形成包含全部端点的 n−1 条分支，可含 Bump–Bump、Pad–Pad 连接。同网铜线允许汇合。项目内明确确认的名称对应见 `rdl/confirmed_aliases.json`，导入时自动采用且可在界面取消；其他名称候选仍需逐项确认。未匹配端点不布线但保留为障碍。按行模式仅用于两表有效行数相同且已经明确逐行对应的文件，会忽略名称关系与加粗标记。
5. 确认坐标原点、方向与单位相同。单位选项只标注，不做换算。Bump 和 Pad 均按圆形处理：优先使用 Diameter 作为直径；没有直径时，取 Width/Height（缺失项使用默认直径）中的较大值。显示、避障和 SVG 导出均使用圆形边界。
6. 在第 3 步设置工艺线宽/间距、网格步长、边界余量，以及制造几何中的硬边界、禁布区、GDS layer/datatype 和蚀刻偏置。只有显式边界、规则确认且独立 DRC 全通过时才会生成 GDS；不通过时 ZIP 仍保留报告和 DRC，但不含 GDS。GDS 是单层几何交换输出，不是晶圆厂签核。真实表未提供工艺线宽/间距，默认 4 / 4 µm 仅供预览。标记加粗的网络可指定固定加粗线宽；空值仍以基础线宽预览并提示待设置，尚未实现“加粗到 space 极限”。结果页可直接查看未布通线路、运行日志或下载完整结果包。滚轮缩放、拖动平移，点击高亮整个网络。可点击顶部步骤返回修改；修改文件、映射、名称确认或规则会清除旧结果，需重新生成。
7. 指标按树分支统计，完整布通网络数和未匹配端点数另列。红色虚线只是未布通连接意图，不能当作铜线。失败原因在列表与 JSON / CSV 中保留。SVG 按当前标注/飞线显示选项导出整幅布局，不受当前缩放或高亮影响。CSV 每个路径顶点一行，失败分支保留状态且无坐标，未匹配网络单列；JSON 包含端点、名称确认、加粗待设置项、规则、完整路径和统计。

## 这两份实际 Excel

`Bump List.xlsx` 的 `Ball List`：序号用于 ID，Ball Name 用于网络，X / Y 用于坐标；共 66 个 Bump。表旁 Ball Size 200×200 µm 按圆形直径 Ø200 µm 使用。

`Pad List.xlsx` 的 `Pad List`：序号用于 ID，PADName 用于网络，PAD Type 和“是否加粗RDL線寬”保留；共 146 个 Pad。表旁 PA Size 50×50 µm 按圆形直径 Ø50 µm 使用。两表的 Die 3550×3280 µm、中心原点会显示为参考框；目前布线边界由端点外扩余量计算，允许线路超出 Die。

确认上述 13 组映射后为 56 个匹配网络、156 条树分支、0 个未匹配端点。其中 VSS_SW 与 VSS_VSW 合并成同一网络，包含 2 个 Bump 和 8 个 Pad，共规划 9 条树分支。这仅是连接关系统计，不代表全部可布通。

## 算法与边界

当前网页调用从 [OpenROAD RDLRouter.cpp](https://github.com/The-OpenROAD-Project/OpenROAD/blob/5df43f4989fe7c323a66b26c78e5f488f0c1e549/openroad/pad/src/RDLRouter.cpp) 抽取的真实 C++ 源码，引擎固定在提交 `5df43f4989fe7c323a66b26c78e5f488f0c1e549`。原始源码及 BSD-3-Clause 许可保存在 `native/upstream/`，可重复抽取脚本为 `native/extract.py`。这是一份经过圆形几何、禁布区避让和数据接口适配的独立源码版本；不等同于未经修改的完整 OpenROAD。

保留上游的图构建、Boost A* 搜索及转弯启发项、动态目标选择、优先队列和局部拆线重布。全部输入端点使用上游 COVER-to-COVER 多端连接语义；原先 Python 分析阶段的 MST 仅用于预计分支数，实际目标由 C++ 选择。网格支持 90° 或 45°/90°，圆形端点通过轴向接入段连接网格。圆形几何采用净距过滤器动态判断：同网重叠圆可以穿行，异网圆和线路保持净距。保留已知已布分支最多的结果。旧 `rdl/router.py` 的 Python 搜索器仅保留作历史实现；网页没有回退到旧搜索器的路径。

搜索会主动绕开硬边界、禁布矩形、异网圆形端点和异网已布线路径；结果再由独立 DRC 检查边界、禁布区、线宽/线间距、端点间距、最短线段、端点着陆和全网连通性。通过时把中心线路径转为单层 GDSII 铜形，并读回检查记录、层号、datatype 和边界数。

本版限制：单层、最多 800 个端点、最多 1000000 格点（单方向最多 2000 个）、每次执行最多 40 轮重布、单次 A* 最多扩展 2000000 次、每次引擎搜索上限 300 秒。智能体最多执行 3 次，另需几何复核、GDS 输出和可选模型解释的时间。网格上限支持这两份实际表在余量 100 µm 下使用 5 µm 步长；更细网格会增加内存与运行时间，不保证提高布通率。达到时间限制返回已知最佳部分结果。全部端点连通性由独立并查集复核，不能仅凭“所有端点都有线”判为完成。内部精度为 0.001 输入单位，坐标绝对值不超过 1000000；线宽及网格步长至少 0.001，更精细的尺寸需先统一换算为 µm。混合线宽的搜索避障统一采用最大线宽，输出使用各网指定线宽，因此可能比实际必要的空间保守。GDS 圆形以多边形近似；本项目 DRC 与自身 GDS 回读不等于 foundry DRC、网表 LVS、封装厂格式验收或制造签核。不含过孔、多层、任意形状障碍、差分对、等长、电气约束、DEF 导出、自动求最大可用加粗宽度。路径始终由本地布线引擎计算；可选模型仅提供需要核对的建议和解释。

两份实际表格在基础线宽 1、间距 1、网格 10、余量 100、转弯参数 15、启用对角搜索时，已实测 56/56 个网络、156/156 条连接布通，约 22 秒，独立几何复核未剔除任何线路。表中的加粗要求仍待指定，默认界面 4/4 参数也未据此宣称全布通。可以运行 `python native/verify_actual.py` 重现该参数，完整结果和逐事件日志保存到 `logs/native-actual-*.json` / `.jsonl`。

## 验证

```powershell
python -m unittest discover -s tests -v
node --check web/app.js
```

## 本地诊断日志

服务 3.0 启动时会检查日志是否可写，并记录 `logs/rdl-server.jsonl`。网页同时检查本地引擎、上游版本和智能体接口，旧服务不能继续提交布线。
每次布线自动保存到项目目录的 `logs/rdl-<任务ID>.jsonl`，网页会显示绝对路径。
目录与启动服务时的工作目录无关。每条事件写入后立即刷新到磁盘；完成摘要写入后才会向网页报告任务结束。
日志包含参数、分支端点与坐标、每次尝试结果、A* 搜索进度、失败原因、异常堆栈和最终失败分支汇总；不保存上传 Excel 的原始内容。
刷新页面或重启服务不会删除文件。如果任务中途写盘失败，网页会显示错误，布线仍会继续，后续事件会继续尝试写入；故障期间缺失的事件不会自动补写。
成功整理的结果另外保存在 `logs/rdl-<任务ID>/`：包含专业评审 HTML/PDF、简明 Markdown 报告、布线 SVG、路径 CSV、DRC 与完整 JSON。专业报告由每次布线结果动态生成，带全局/异常路径图、逐分支绕行与转弯分析、制造门控及签核缺口；网页结果页可直接在内嵌预览窗查看 HTML，再选择下载 HTML/PDF，完整 ZIP 也包含两种报告。布线完成后 HTML 立即可用；PDF 由独立后台队列调用本机 Microsoft Edge/Chrome/Chromium 无界面打印，不占用布线队列，网页会自动刷新 PDF 状态，PDF 就绪或失败后才允许下载完整结果包。找不到浏览器或打印失败时会保留 HTML，并在结果状态中说明原因。网页提供的 `/api/jobs/<任务ID>/bundle` 地址可在服务重启或内存任务过期后继续下载结果包，其中包含原任务日志。磁盘文件不自动删除；请按需要备份或清理。结果文件写盘失败会明确提示，不能把网页完成状态当成文件已保存。
若网页提示旧版服务，请关闭旧服务窗口，重新运行 `start.cmd`，再刷新页面。服务会独占监听端口；端口已被占用时将报错退出，不会显示启动成功。找不到旧窗口时，可运行 `.\start.cmd --port 8766`，然后打开 http://127.0.0.1:8766 。
`/api/health` 返回服务版本与日志目录；任务接口中的 `log_path`、`log_file` 和 `log_error` 分别表示绝对路径、相对路径和最近一次写入错误；写入恢复后仍保留错误提示，避免遗漏丢失的事件。

测试涵盖 Excel/CSV 解析、公式缓存异常、实际表头/旁注识别、显式名称确认、多端树连通、同网汇合、不同线宽的净距、离网格端点接入、对角交叉距离、局部冻结重布、网络优先级、独立 DRC 目标排序、示例全布通，以及 HTTP 导入/分析/异步布线、失败路径和取消。原始 Excel 位于项目上一级时会额外验证真实端点数及网络数。
