# RenderDoc MCP — 项目计划 & 上下文快照

> 最后更新：2026-05-09 15:48 CST
> 状态：Phase 1 + Phase 2 + Phase 4.1 完成；GUI 状态读取（gui_state.py）已实现；
> 二进制已 vendored 进仓库（瘦身 & 打包 ✅）；
> 本轮（5/9 下午）修复 Phase 2 三个真 bug + Phase 4.1 加 Mermaid subgraph 模式；
> **Phase 4.2（mesh/贴图导出）/ 4.3（shader 转译）/ Phase 5 全部按需暂缓**；
> 当前所有 14 个工具 smoke 通过，AI 端到端可用。

---

## 项目目标

做一个 MCP Server，让 AI（CodeMaker/Claude Desktop）能通过 MCP 协议调用 RenderDoc 分析 `.rdc` 抓帧文件。

**架构**：
```
AI Client (CodeMaker)  ←→  MCP stdio JSON-RPC  ←→  我们的 Python MCP Server
                                                       │ import renderdoc
                                                       ↓
                                              renderdoc.pyd + renderdoc.dll
                                              (自编译 RenderDoc 1.43)
```

**核心原则**：
- 不动用户已有的 RenderDoc 安装（`C:\Program Files\RenderDoc`）
- 所有代码在 `e:\Project\AI\RenderDocMCP\`
- 从离线 `.rdc` 分析切入，逐步扩展

---

## 环境信息

| 项 | 值 |
|---|---|
| 项目根 | `e:\Project\AI\RenderDocMCP` |
| Python | 3.11.9 64-bit（`C:\Users\chenyankai\AppData\Local\Programs\Python\Python311\python.exe`） |
| venv | `e:\Project\AI\RenderDocMCP\.venv`（Python 3.11） |
| RenderDoc 版本 | 1.43（自编译，已 vendored） |
| Vendored 二进制 | `src/renderdoc_mcp/_vendor/`（renderdoc.pyd / renderdoc.dll / dbghelp.dll / d3dcompiler_47.dll，共 ~37 MB） |
| Vendored 来源 | `E:\Project\ATW\RenderDocFbxExport\RenderDoc_build\renderdoc-1.43\x64\Release`（升级版本时重拷即可） |
| 测试 .rdc | `E:\Project\G67\260310VFXimprovement\Water\rdc\editor.rdc`（D3D11/Vulkan, max eid 2757） |
| CodeMaker MCP 配置 | `C:\Users\chenyankai\AppData\Roaming\Code\User\globalStorage\techcenter.codemaker\settings\codemaker_mcp_settings.json` |

### 关键约束
- `renderdoc.pyd` 强绑定 **CPython 3.11 ABI**，3.10/3.12/3.13 都会 ImportError
- MCP 走 **stdio** 传输，stdout 被 JSON-RPC 占用，所有日志必须走 stderr
- 单 capture session（同一时间只开一个 .rdc，open 新的自动关旧的）
- `.gitignore` 里的 `*.py[cod]` 会误杀 `_vendor/renderdoc.pyd`，已加白名单

---

## 已完成：Phase 0 + Phase 1

### Phase 0 — 环境搭建 ✅
- Python 3.11.9 安装（winget）
- venv 创建 + `pip install -e .[dev]`（mcp, pydantic, python-dotenv, pytest, ruff）
- `rd_loader.py`：`os.add_dll_directory` + `sys.path.insert` 加载 renderdoc.pyd
- `check_env.py`：端到端自检通过（import renderdoc → GetVersionString → OpenCaptureFile → OpenCapture → GetRootActions）

### Phase 1 — MCP MVP ✅
已实现的 5 个 MCP tool：

| Tool | 功能 | 文件 |
|---|---|---|
| `open_capture(path)` | 打开 .rdc，返回 capture info | `tools/capture.py` |
| `close_capture()` | 关闭当前 capture（幂等） | `tools/capture.py` |
| `get_capture_info()` | 返回 API 类型、vendor、action 数等 | `tools/capture.py` |
| `list_actions(parent_eid, max_depth)` | 遍历 action 树 | `tools/action.py` |
| `get_action_detail(eid)` | 单个 action 详情 + children + neighbours | `tools/action.py` |

**已验证**：
- `scripts/smoke_phase1.py` 冒烟测试全部通过
- CodeMaker 端到端调用成功（AI 能 open_capture → list_actions → 看到 100 个 root pass 名）

### 项目文件结构
```
e:\Project\AI\RenderDocMCP\
├── .env                    # 本地配置（gitignored）
├── .env.example
├── .gitignore
├── pyproject.toml          # 项目元数据 + 依赖
├── README.md
├── PLAN.md                 # ← 本文件
├── .venv\                  # Python 3.11 venv（gitignored）
├── scripts\
│   ├── check_env.py        # 环境自检
│   ├── smoke_phase1.py     # Phase 1 冒烟测试
│   ├── smoke_phase2.py     # Phase 2 冒烟测试
│   ├── smoke_phase4_1.py   # Phase 4.1 冒烟（接受 fast|medium|deep + flat|subgraph）
│   └── check_subgraph.py   # 喂手造数据校验 Mermaid subgraph 渲染逻辑
└── src\renderdoc_mcp\
    ├── __init__.py
    ├── _vendor\            # renderdoc.pyd / renderdoc.dll / dbghelp.dll / d3dcompiler_47.dll
    ├── rd_loader.py        # 加载 renderdoc.pyd（_vendor 优先，env 次之）
    ├── rd_utils.py         # SWIG 帮助：int → ResourceId 反查
    ├── session.py          # 单 capture 单例
    ├── server.py           # FastMCP 入口
    └── tools\
        ├── __init__.py     # register_all(mcp)
        ├── capture.py      # open/close/get_capture_info
        ├── action.py       # list_actions/get_action_detail
        ├── pipeline.py     # get_pipeline_state（已修，统一 PipeState API）
        ├── render_pass.py  # summarize_render_passes（4.1 + subgraph 模式）
        ├── resource.py     # list_resources/get_resource_info/dump_texture
        ├── shader.py       # get_shader（含 disassembly + reflection）
        └── gui_state.py    # get_renderdoc_gui_state/_selected_eid/_pixel
```

---

## 已完成：Phase 2 — 资源 & Pipeline 分析 ✅

### 目标
让 AI 不仅能看 action 树，还能问"这个 draw 用了什么 shader/贴图/RT"、"这张 RT 长什么样"。

### 2.1 Pipeline State（`tools/pipeline.py`）✅
**工具**：`get_pipeline_state(eid: int) -> dict`

底层调用 `SetFrameEvent(eid, force=True)` 后通过统一 `PipeState` API 读全部阶段：
- `state.GetShader(stage)` / `GetShaderEntryPoint(stage)` / `GetShaderReflection(stage)`
  覆盖 Vertex / Hull / Domain / Geometry / Pixel / Compute（含 Mesh / Task / RayGen 之类）
- 每个 stage 返回：`resourceId`, `entryPoint`, `constants`, `srvs`, `samplers`,
  `debugInfoAvailable`
- `state.GetOutputTargets()` → `renderTargets`（每个 Descriptor 含 rid+format+mip/slice）
- `state.GetDepthTarget()` → `depthTarget`
- 注：原先按 D3D11 风格写的 `GetVertexShader()` / `GetOutputMerger()` 在 1.43
  根本不存在，2026-05-09 已统一改为上面的 PipeState 接口。

### 2.2 Resource Enumeration（`tools/resource.py`）✅
**工具**：
- `list_resources(kind: str = "texture", limit: int = 100) -> list[dict]`
  - kind: "texture" | "buffer" | "shader"
  - 底层：`controller.GetTextures()` / `GetBuffers()` / `GetResources()` 过滤 `Shader`
    （1.43 没有 `GetShaders()`，统一从 `GetResources()` 按 type 筛）
- `get_resource_info(rid: int) -> dict`
  - 单个资源详情（format, dimensions, mips, arrays, creation flags），附加 `kind` 字段
  - `format` / 枚举字段都用 `format.Name()` / `enum.name` 序列化（不是 str(obj)）

### 2.3 Texture Dump（`tools/resource.py`）✅
**工具**：`dump_texture(rid, output_path, eid=0, mip=0, slice=0, fmt="png") -> dict`

- 内建 `SetFrameEvent`（eid=0 时自动用最后一个 event）
- 支持 png / jpg / bmp / tga 输出
- 兼容新旧 RenderDoc `FileType` 枚举
- `save.resourceId` 是 SWIG `ResourceId` 字段，**不能直接赋 int**，必须先经
  `rd_utils.resolve_resource_id(controller, rid)` 反查回 ResourceId 对象。

### 2.4 Shader 反汇编（`tools/shader.py`）✅
**工具**：`get_shader(rid: int, entry_index=0, target=None) -> dict`
- 返回 entry point / stage / encoding / byteCodeSize / debugInfoAvailable
  + 反汇编文本 + reflection（constantBlocks / readOnly / readWrite / 输入输出 signature）
- 底层 3 步（1.43 真实签名）：
  1. `controller.GetShaderEntryPoints(rid_obj)` — 取 entry 列表
  2. `controller.GetShader(Null, rid_obj, entry)` — 取 ShaderReflection
  3. `controller.DisassembleShader(Null, refl, target_name)` — 取反汇编文本
- `target` 可从 `GetDisassemblyTargets(False)` 选（如 `"AMD GCN ISA"`），默认走 API 原生
- rid 入参是 int，内部用 `rd_utils.resolve_resource_id` 反查回 ResourceId 对象

---

## 已完成：Phase 2.5 — 瘦身 & 打包 ✅（2026-05-08 18:30）

### 动机
让仓库 clone 即用，不再依赖外部 `RENDERDOC_RELEASE_DIR`，方便其他人/其他机器接入。

### 做了什么
1. **Vendor 4 个核心二进制**到 `src/renderdoc_mcp/_vendor/`：
   - `renderdoc.pyd` (6.3 MB) — Python C 扩展
   - `renderdoc.dll` (25.0 MB) — 主库
   - `dbghelp.dll` (1.4 MB) — symbol 解析
   - `d3dcompiler_47.dll` (4.7 MB) — DXBC 反汇编
   - 共 ~37 MB，git 直接管
2. **改造 `rd_loader.py`**：加载顺序变为
   `release_dir 参数` → `RENDERDOC_RELEASE_DIR env` → `_vendor/`（默认）
3. **`pyproject.toml`**：
   - 补 `uiautomation>=2.0.29` + `comtypes>=1.4.16` 依赖（之前手装）
   - `[tool.hatch.build.targets.wheel.force-include]` 让 wheel 带 vendored 二进制
   - 版本号升到 0.0.2
4. **`.gitignore`**：白名单 `_vendor/*.pyd` `_vendor/*.dll`（防止被 `*.py[cod]` 误杀）
5. **`.env.example`**：`RENDERDOC_RELEASE_DIR` 标为可选 fallback
6. **删除 12 个探测脚本**：`scripts/probe_uia*.py` × 8 + `scripts/probe_speed*.py` × 4
7. **README.md**：同步状态、文件结构、CodeMaker 配置（去掉 env 强依赖）

### 没做（明确推迟）
- `qrenderdoc.pyd` 暂不 vendor（将来要做 GUI 集成时随手补上即可）
- 未实际跑端到端验证（按"快"路线推进，留待用 Phase 4 时自然验证）
- 还未 `git init`（仓库尚未初始化，等正式入库时再做）

### 不再急迫的事
- **原 Phase 3（自建 RenderDoc 源码编译环境）** 暂时不需要，vendored 1.43 完全够用。
  仅当需要扩展 RenderDoc C API / 改 SWIG 绑定时才回来做。

---

## 已完成：Phase 4.1 — Render Pass 梳理 + 可视化输出 ✅（2026-05-09 15:10，subgraph 模式 15:45 补完）

### 工具
`summarize_render_passes(eid_range=None, marker_depth=2, depth="medium", include_mermaid=True, mermaid_grouping="flat")`

底层文件：`src/renderdoc_mcp/tools/render_pass.py`

### 设计三大决策
1. **边界识别**：自动选 strategy，**marker → flag → RT** 优先级（marker 最贴近代码语义）。
   每个 pass 输出 `boundary_source` 字段告诉调用方走的是哪条。
2. **采样档位**：`fast`（首 draw 1 次）/ `medium`（首+末 2 次）/ `deep`（每个 draw）。
   medium 是默认，对每个 pass 取 RT/shader 的并集。
3. **输出形态**：一个工具同时返回结构化 dict + 可选 mermaid 字段。
   AI 想看摘要读 dict，想画图直接把 `mermaid` emit 到 markdown 渲染。

### Mermaid 渲染：flat vs subgraph（5/9 下午补充）
- `mermaid_grouping="flat"`（默认）：所有 pass 一条直线，节点标签是完整 marker 路径。
  最朴素，永远能看，token 也省。
- `mermaid_grouping="subgraph"`：按 `marker_path` 做嵌套 `subgraph` 分组。
  适合 marker 真的有多层嵌套（`MainView/Lighting/ShadowMap`）的引擎。
  G67 当前 capture 是单层 marker（`SCOPED_DRAW_EVENT_FORMAT` 平铺写的），
  实测 subgraph 输出与 flat 等同 — **不是代码 bug，是引擎侧暂未启用嵌套 marker**。
- 每个 pass 的 JSON 多一个 `marker_path: list[str]` 字段（祖先 marker 链，叶子在末尾），
  flag/rt 策略下退化为单元素列表。
- 实现：单遍线性 + 栈式开关 group，O(n)；边在最后统一连，跨 subgraph 合法。
- 验证脚本：`scripts/check_subgraph.py` — 喂手造的 3 层嵌套数据对比 flat/subgraph 输出。

### 实测结果（G67 `editor.rdc`，D3D11，2757 events，57 drawcalls，100 root pass）
- strategy=marker 自动命中
- fast 档跑全帧 **909 ms**，输出 99 个 pass（root 第一个 eid=1 的裸 Clear 归到 `<unmarked>`）
- pass 名 = marker 嵌套路径，如 `MainScene/GBufferPass`、`SunlightPass_DEFAULT` 直接可读
- 多 RT pass（VelocityBufferGenPass）正确显示 `RT=4`
- depth target rid 正确（#3675 / #4933 等随阶段切换）
- mermaid 输出可直接贴 markdown 渲染

### 已知小遗憾
- pass 内的 shader 集合在 `fast` 档下永远 VS=1 PS=1（因为只采样一个 draw）。
  medium/deep 档应能反映 pass 内的 shader 切换，留待下次手测。
- RT 没有人话名字（都是 `#5040` 这种 rid）。**不是代码问题**，是 Messiah 没给 RT 调
  `SetPrivateData` 起名。要修就要在引擎侧加。
- `marker_depth=2` 默认下，CSMDetonatePass 这种深嵌套（`CSM/Light0/CSMDetonatePass`）
  会出现 4 个同名 pass。提高 `marker_depth=3` 即可看到完整路径。
- subgraph 模式效果取决于引擎 marker 嵌套深度，G67 当前是平铺的。

### 实现细节备忘 — RenderDoc 1.43 marker 表达
**关键发现**（之前的设计假设全错了，靠 `scripts/probe_pass_flags.py` 探出真相）：

- **marker 不是 PushMarker + ... + PopMarker 成对**，而是**一个带 PopMarker flag 的
  action，children 才是 marker 内的 draws**。也就是 `PushMarker` flag 在 1.43 的
  G67 capture 里**计数为 0**！
- `_is_marker` 必须同时接受 `PushMarker | PopMarker`（兼容老版本 capture）。
- `BeginPass`/`EndPass` flag 在 D3D11 capture 里多数是 `Clear+EndPass` 这种隐式
  pass 副作用，**不能当真正的 pass 边界**。所以策略优先级才把 marker 排第一。
- pass 内的 "GPU op" 不能只算 Drawcall/Dispatch，**必须含 Clear/Copy/Resolve/
  GenMips/Present**——否则像 `ShadowMapClearPass` 之类只有 Clear 的 pass 全部被丢光，
  导致 pass_count=0 的假 bug。

### 实现细节备忘 — RenderDoc 1.43 PipeState API
**统一 API 才是正解**，按 stage 名一个个 getter 是错的：
- 拿 RT：`state.GetOutputTargets()` → `List[Descriptor]`，每个 `Descriptor.resource`
  是 ResourceId（**不是** `state.GetOutputMerger().renderTargets`）
- 拿 depth：`state.GetDepthTarget()` → `Descriptor`
- 拿 shader：`state.GetShader(rd.ShaderStage.Vertex)` → ResourceId
- 拿 entry：`state.GetShaderEntryPoint(rd.ShaderStage.Vertex)` → str
- `ShaderStage` 枚举：`Vertex / Hull / Domain / Geometry / Pixel / Compute / Mesh / Task / RayGen / ...`

---

## 已完成：Phase 2 / 4.1 修复轮 ✅（2026-05-09 下午）

5/9 下午一次性把 Phase 2 的 3 个真 bug + Phase 4.1 的 Mermaid 渲染分组都补齐：

1. **`tools/pipeline.py`** — 旧版用了 1.43 不存在的 `GetVertexShader()` 系列 getter，
   全部改成统一 `state.GetShader(stage)` / `GetShaderEntryPoint` / `GetShaderReflection`
   + `GetOutputTargets()` / `GetDepthTarget()`。
2. **`tools/resource.py`**
   - `list_resources("shader")` 原来调不存在的 `GetShaders()`，改成
     `controller.GetResources()` + 按 `ResourceType.Shader` 过滤；
   - `format` / 枚举字段序列化全部改用 `format.Name()` / `enum.name`，
     不再 `str(swig_obj)` 出"<Swig Object at 0x...>"；
   - `dump_texture` 里 `save.resourceId = int(rid)` 在 SWIG 上抛
     `TypeError: argument 2 of type 'ResourceId *'`，改用 `resolve_resource_id` 反查。
3. **`tools/shader.py`** — `GetShader` 在 1.43 是 3 参签名 `(pipeline, rid, entry)`，
   旧代码用 1 参直接 `TypeError`。重写整套：
   `GetShaderEntryPoints` → `GetShader(Null, rid_obj, entry)` → `DisassembleShader`，
   并支持 `GetDisassemblyTargets(False)` 选 ISA 反汇编（如 AMD GCN）。
4. **新文件 `src/renderdoc_mcp/rd_utils.py`** — 抽出公共的 `resolve_resource_id`
   helper：SWIG 不支持 `ResourceId(int)` 构造，必须从 `controller.GetResources()` 反查。
   shader.py / resource.py 都用它。
5. **`tools/render_pass.py`** — 加 `mermaid_grouping="flat"|"subgraph"` 参数，
   每个 pass 多一个 `marker_path: list[str]` 字段；新增 `_make_mermaid_subgraph`
   栈式分组渲染。

冒烟（`smoke_phase2.py` + `smoke_phase4_1.py` + `check_subgraph.py`）全部通过。

---

## 待做：Phase 4 — 剩余两块（**已暂缓 2026-05-09**）

> 用户决策：4.2 / 4.3 暂时不做，优先稳固现有功能 + 修 bug + 按需做 Phase 5。
> 留在 PLAN 里作为路线图参考，回头随时可以接着做。

### 4.2 一键导出当前帧所有 Mesh + 贴图（暂缓）
**为什么是第二**：依赖 4.1 的 pass 划分（导出时按 pass 分目录）—— 现在 4.1 已就位。

**当前能力**：`dump_texture` 已实现单张导出，`summarize_render_passes` 能给出按 pass
分组的 RT/depth 集合。

**要补的**：
- `get_mesh_data(eid, stage)` 工具（README 待办里已确认 API 可行）：
  - `ctrl.GetPostVSData(0, 0, MeshDataStage.VSOut)` 拿 VS 输出
  - `ctrl.GetBufferData(rid, offset, length)` 拿原始 buffer
  - 解析 input layout 还原 vertex 结构
- 高层工具 `dump_frame(output_dir, include={mesh, texture, shader})`：
  - 复用 `summarize_render_passes` 的 pass 划分按子目录输出
  - mesh 导成 OBJ / glTF（待选；OBJ 简单，glTF 保留材质引用）

### 4.3 一键导出 + 转译 Shader（暂缓）
**为什么是第三**：相对独立，可以并行做。

**当前能力**：`get_shader` 已能拿反汇编（DXBC / DXIL / SPIR-V）。

**要补的**：
- 反编译回类 HLSL：用 `d3dcompiler_47.dll` 的 `D3DDisassemble`（已有）+
  考虑挂 [d3d12shader / Mesa NIR / SPIRV-Cross] 做更高级的反编译
- 跨 API 转译：HLSL ↔ SPIR-V ↔ GLSL ↔ MSL（SPIRV-Cross 是事实标准）
- 高层工具 `export_shader(rid, target_lang, output_path)`
- 评估：是否要把 `spirv-cross.exe` 也 vendor 进来（~5 MB），还是走 pip 包

---

## 待做：Phase 5 — 进阶能力（按需）

- **Pixel History**：`controller.PixelHistory(x, y)` → 某个像素被哪些 draw 写过
  （README 已验证 API 可行）
- **Shader Debug**：`controller.DebugPixel(x, y, eid)` → 单步调试 shader
  （需要 shader 编译时带 debug info）
- **跨帧 Diff**：两个 .rdc 对比（action 树 diff、RT 像素 diff）
- **GUI 联动深化**：`get_renderdoc_selected_eid` 已能读 GUI 选中，
  可用它做"对当前选中 draw 自动跑深度分析"

---

## 已知问题 & 改进点

1. **未命名 action**：`name = "<action eid=1>"` —— 一些 API 事件（Clear、Present）的
   `customName` 为空。可以从 flag 字符串或 chunk 反查 API call 名（小事，不阻塞）。
2. **vendor 字段没解码**：`vendor: "6"` → 应映射为 "Nvidia"（RenderDoc `GPUVendor` enum），
   1 行 dict 映射就能修。
3. **MCP 客户端看到 `list_actions` 多个 TextContent 逐个 emit**：不是 bug，是 FastMCP
   对 `list[dict]` 返回值的默认行为；smoke 脚本已适配 `(content_blocks, structured_dict)`
   二元组返回。
4. **GUI 状态读取的 RT 颜色通道数**：R11G11B10_FLOAT 没有 alpha，正则已改成动态拿 `:`
   后所有逗号分隔的浮点数（字段名为 `color` 不是 `rgba`）。
5. **RT/depth 没有人话名字**（4.1 实测发现）：Messiah 没给资源调 `SetPrivateData`，
   导出来都是 `#5040` 这种 rid。要修要在引擎侧加。
6. **subgraph 模式效果取决于引擎 marker 嵌套**：G67 当前 capture 是单层 marker，
   subgraph 与 flat 等同；嵌套 `SCOPED_DRAW_EVENT` 出现后无需改代码即生效。
7. **Phase 4.1 medium/deep 档实际效果未在多 shader pass 上验证**：fast 档已验证，
   下次手测时找一个 pass 内部明确切了 shader 的 capture 跑一下 medium/deep 看 union 行为。

---

## 实现细节备忘 — GUI 状态读取（UIA 探测结论）

`tools/gui_state.py` 用 `uiautomation` 库读 RenderDoc Qt 窗口。
12 个 `scripts/probe_uia*.py` 脚本（已删）的探测结论：

### 能读到
- **选中 eid**：找 `HasKeyboardFocus=True` 的 TreeItem，**它的下一个兄弟 TreeItem 才是 eid**
  - 例：focused = `"DrawIndexed(3000)"`（drawIndex 3000），下一个兄弟 = `"1771"`（真正的 eid）
- **像素信息**：解析 Texture Viewer 的 QLabel 文本
  - `"Hover -     0,  639 (0.0000, 0.7831)  - "` → pixel + UV
  - `"Right click -  652,  431: 0.13086, 0.16992, 0.20703"` → pixel + 颜色（注意可能没 alpha）
- **RT 信息**：`"Swapchain Image 5040"`、`"1064x816 1 mips"`、`"R11G11B10_FLOAT"`

### 读不到
- `SelectionItemPattern.IsSelected` 在 Qt QTreeView 里**不可靠**（所有项都返回 False，所以才靠 `HasKeyboardFocus`）
- Texture Viewer 的 OpenGL 渲染区是黑盒，UIA 穿透不进去（拿不到任意像素颜色，只能拿 RD 自己显示出来的 hover / right-click）

### 性能优化
- **必须缓存 RenderDoc 窗口对象**（`_CACHED_WINDOW` + `_CACHED_HWND`）
- 不缓存时 `_find_renderdoc_window` 要 3 秒（遍历所有顶层窗口）；缓存后 < 5ms

### RenderDoc 窗口标题识别
- 加载 .rdc 时：`"editor.rdc - RenderDoc v1.43 (Administrator)"`
- 启动初期或某些状态：`"qrenderdoc"`（class 名固定为 `MainWindow`）

---

## 技术决策记录

| 决策 | 结论 | 日期 |
|---|---|---|
| 实现语言 | Python（FastMCP + renderdoc.pyd） | 2026-05-08 |
| Session 模型 | 单 capture（open 新自动关旧） | 2026-05-08 |
| RenderDoc 来源 | 自编译 1.43 → **vendored 进仓库** | 2026-05-08 |
| MCP 传输 | stdio | 2026-05-08 |
| 日志策略 | 全部 stderr（stdout 归 JSON-RPC） | 2026-05-08 |
| 项目结构 | `src/renderdoc_mcp/` + `tools/` 子包，`register(mcp)` 模式 | 2026-05-08 |
| GUI 状态读取 | Windows UIA + uiautomation 库（缓存窗口对象） | 2026-05-08 |
| 二进制分发 | vendor 4 个核心 dll/pyd 入库（~37 MB），不依赖外部环境 | 2026-05-08 |
| Phase 4 优先级 | 4.1 Pass 可视化 → 4.2 Mesh/贴图导出 → 4.3 Shader 转译 | 2026-05-08 |
| Pass 可视化输出 | 候选 Mermaid（首选）/ DOT / 文本树，待实操时定 | 2026-05-08 |

---

## 下次接手时的启动命令

```bat
cd /d e:\Project\AI\RenderDocMCP
.venv\Scripts\activate

:: 环境自检（vendored 模式，不需要设 RENDERDOC_RELEASE_DIR）
python scripts\check_env.py

:: 冒烟测试（需要 .rdc）
python scripts\smoke_phase1.py "E:\Project\G67\260310VFXimprovement\Water\rdc\editor.rdc"
python scripts\smoke_phase2.py "E:\Project\G67\260310VFXimprovement\Water\rdc\editor.rdc"
python scripts\smoke_phase4_1.py "E:\Project\G67\260310VFXimprovement\Water\rdc\editor.rdc" fast
python scripts\smoke_phase4_1.py "E:\Project\G67\260310VFXimprovement\Water\rdc\editor.rdc" medium
python scripts\smoke_phase4_1.py "E:\Project\G67\260310VFXimprovement\Water\rdc\editor.rdc" medium subgraph

:: 纯 Python 校验 Mermaid subgraph 渲染（无 RenderDoc 依赖）
python scripts\check_subgraph.py

:: 启动 MCP server（stdio 模式，给 CodeMaker 用）
python -m renderdoc_mcp.server
```

> Phase 2.5 之后 `RENDERDOC_RELEASE_DIR` 不再必需，
> 仅当想覆盖到本地新编译的 RenderDoc 时才设。
