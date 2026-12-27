# Changelog

## Unreleased - 0.7.4 一致性与契约修补

收尾 0.7.3 之后的人工一致性复核，处理文档/示例/契约偏差与 `hybrid_depth=0` 丢节点问题，不改视觉模型调用与缓存键。

- **`hybrid_depth=0` 丢子节点**：此前校验只拒绝 `<0`，`density=hybrid, hybrid_depth=0` 时根节点是唯一独立卡片，而根卡片按设计只显示标题，导致所有后代从 Canvas 消失，与文档“每个节点只出现一次”矛盾。现在 `LayoutOptions` 构造与 `from_dict` 都要求 `hybrid_depth >= 1`（报 `ValueError`；渲染入口转 `RenderingError`，HTTP 返回 422），并补回归用例。
- **JSON Schema 与运行时口径对齐**：节点 `color`、象限 `canvas_color` 的 schema 模式允许首尾空白，与运行时一致；顶层 `nodes`/`edges` 增加 `maxItems`（5000/10000）与运行时规模上限对齐；契约测试补首尾空白与超限节点/边 4 条用例。象限条目合计上限仍是跨象限聚合，由运行时校验，文档已注明。
- **文档修订**：README 修正 `0.3.x` 旧版本措辞、“两条命令”计数、`cli.py` 子命令说明、`serve` 缺少 `--cache`、架构图空间信息措辞、`hybrid_depth >= 1`；`docs/API.md` 澄清缓存开关按子命令区分（`batch` 只有 `--no-cache`，强制刷新用任务字段 `force_refresh`）、配置 flag 仅 `run`/`extract` 提供、400/500 状态码说明与批处理报告顶层 `manifest` 字段；`docs/GRAPH-SCHEMA.md` 修正 `uncertain` 表述、规模上限与两份校验的分工说明。
- **集成示例**：`integrations/github-actions.yml` 升级为 `actions/checkout@v7` 与 `actions/setup-python@v7`（避免 Node.js 20 弃用警告），`batch` 示例补 `--root .` 使 Manifest 目录外的 `../build` 输出可通过路径围栏。
- **测试**：514 通过（新增 6 条：`hybrid_depth=0` 校验、布局 JSON 拒绝 0、schema 首尾空白 2 条、节点/边超限 2 条）；`ruff check` 与 `ruff format --check` 干净。版本号 0.7.3 → 0.7.4。

## Unreleased - 0.7.3 第二轮复核修复

按第二轮外部评审复核后按推荐顺序落地：批处理目录撞车缺口、`finish_reason` 截断防重复付费、批处理续跑与退避重试、缓存下沉到统一提取入口、布局与渲染共用卡片内容构造器，以及模型坐标提取改为可选（默认关闭）。

- **批处理并发目录冲突漏检**：`--workers` 的目录冲突检查此前只比较 Manifest 里显式写的 `output_dir` 字符串，任务显式指向另一个任务的默认 `build/<id>`，或同一目录分别写成相对/绝对路径时会漏检并互相覆盖。现在所有任务（含默认值）的最终输出目录都按 Manifest 所在目录解析成绝对路径并规范化大小写后再比较，撞车一律退回串行。
- **`finish_reason` 检查**：上游返回 `finish_reason=length`（撞到 `MAX_TOKENS=8192`）时，以前把截断的 JSON 当成「解析失败」，用更严格提示词再付费重试一次且大概率再次截断。现在直接抛出不可重试的 `ExtractionError`，提示输出超长、请拆图或减少内容；`finish_reason=content_filter` 同样直接失败。
- **批处理增量报告、续跑与退避重试**：报告每完成一个任务就原子落盘（`complete: false`），结束时写 `complete: true`；`--resume` 复用同 id、同任务定义哈希且产物仍存在的成功条目（标记 `resumed: true`），变更过的任务或产物缺失的任务重新执行，报告不属于当前 Manifest 直接报错；`--retries N`（默认 2）只对 `retryable=True` 的 429/5xx/超时/网络错误做指数退避重试（上限 30s，带抖动，`attempts` 记入报告），输入错误、解析失败、输出超长不重试。
- **缓存下沉到统一提取入口**：`DiagramPipeline._extract_request()` 统一校验并选择是否经过缓存，`run()`、Python `extract()`、CLI `run`/`extract`/`batch`、HTTP `/convert` 与 `run_manifest` 不再各走各的路径。CLI `extract` 现在与 `run` 一样默认使用本地 `DirCache`，支持 `--no-cache` / `--force-refresh`；`batch` 已默认启用缓存的说明保留。`include_coordinates` 计入请求与缓存键（缓存键版本 2 → 3）。
- **布局与渲染共用卡片内容构造器**：新增 `cards.py`（`card_lines` / `measure_text` / `markdown_lines`），`compass.py` 的文本量高度与 `render_canvas.py` 的 Markdown 输出都由同一份卡片行生成，避免「布局量一套、渲染画另一套」再次漂移；同时 `density=node` 布局现在会计入节点自身 description，与渲染一致。
- **模型坐标提取改为可选**：提示词默认不再要求 `x/y/width/height`，schema 也不再列出坐标字段，缩短输出并避免模型估计坐标把 process/graph 带进手动布局；模型多给的坐标会被剥离。需要还原原图位置时用 `--include-coordinates`（CLI）、`include_coordinates`（Python/manifest/job/HTTP 表单）显式开启。提示词模板默认变化使旧抽取缓存整体失效一次（一次性重新付费提取）。
- **文档与门禁**：`README.md` 项目树补 `cards.py`；`docs/API.md` 同步坐标开关、截断报错、`extract` 缓存、批处理 `--resume`/`--retries`/增量报告/绝对路径冲突检测与统一提取入口。
- **测试**：新增 `tests/test_review_fixes_r7.py`（22 条：目录绝对路径撞车与串行回退、`finish_reason=length`/`content_filter` 单次调用不重试、坐标默认剥离与显式保留、缓存键与统一提取入口、`density=node` 布局渲染一致、批处理增量报告/续跑/任务变更与产物缺失重跑/跨 Manifest 拒绝、可重试退避与不可重试不重试、CLI `extract` 缓存与 `--include-coordinates`、HTTP 表单解析）；486 → 508，`ruff check` 与 `ruff format --check` 干净。版本号 0.7.2 → 0.7.3。
- **已知限制（本轮未改，按评估暂缓）**：`requests.Session` 线程局部复用、pinned 布局空间索引、超深导图重复文本测量缓存、按图类型收拢 `kind` 分支、拆分 `extract.py`、超长截图按高度切片。`MAX_EDGE=2048` 对超长截图宽度的压缩仍影响识别质量。

## Unreleased - 0.7.2 性能优化与批处理并发

落地外部评审的 `perf-0.7.1.patch`（本地处理热点的实测优化），复核后补齐批处理缓存、HTTP 缓存开关、图规模上限与 `hybrid_depth >= 2` 的重复展示问题，回归基线 486 条。

- **大图上传准备**：长边超过 `MAX_EDGE=2048` 的 JPEG 缩放后仍编码为 JPEG（q92、4:4:4），不再一律转 PNG；PNG / 透明图仍走 PNG。只影响预处理，不算进 `extraction_fingerprint()`，旧缓存按原始图片字节继续有效。
- **两图拼接提速**：`merge_pair()` 保存 PNG 去掉 `optimize=True`，2 图拼接明显变快，代价是文件体积略增；拼接产物字节变化会让已缓存的 `merge` 任务多付费提取一次。
- **ORB 自动对齐分级特征**：先 6000 特征点，仅在「匹配/内点证据不足」时升到 12000；缩放/旋转不符属于确定性失败，不再白跑一遍 12000 的重试。样例偏移结果不变。
- **手动坐标布局碰撞检测改扫描线**：2000 节点两两比较由 O(n²) 降为按 x 排序的扫描线，同时用字典代替层内 `list.index`。部分坐标（pinned）避让仍为超线性，靠新增规模上限兜底。
- **CLI 延迟导入 `requests`**：仅真正调用视觉模型时才导入，缩短 `img2diagram` 命令行启动时间（`--help`、纯渲染不触发）。
- **批量并发**：`img2diagram batch --workers N`（默认 1），实际线程数不超过 `IMG2DIAGRAM_MAX_CONCURRENCY`；失败且未 `--continue-on-error` 时不再提交新任务，结果仍按 Manifest 顺序写入报告。重复输出目录检测补上默认 `build/<id>` 与显式 `output_dir` 撞车的情况，撞车时自动退回串行。
- **批处理默认缓存**：`batch` 默认启用本地 `DirCache`（与 `run` 相同目录），加 `--no-cache` 关闭；`run_manifest(..., cache=...)` 支持注入。HTTP `/convert` 默认仍不缓存，新增 `img2diagram serve --cache`（环境变量 `IMG2DIAGRAM_HTTP_CACHE=1`）或 `create_app(cache=...)` 显式开启，`DiagramPipeline.extract(..., use_cache=True)` 才会走缓存路径。
- **图规模上限**：`validate_graph()` 统一限制节点 ≤ 5000、边 ≤ 10000、象限条目合计 ≤ 5000，HTTP `/v1/diagrams/render` 返回 `422`，CLI / Manifest 同步拒绝；防止 8 MiB 请求体塞进超大规模图拖死布局。
- **`density=hybrid` 根卡片高度**：根卡片只渲染标题，布局此前却按整棵树折叠后的文字量量高（测试图 1236px），现在只按标题度量（150px）。
- **`hybrid_depth >= 2` 内容重复**：深度 ≤ `hybrid_depth` 的节点既有独立卡片、又被折叠进祖先卡片。现在每个节点只出现在一张卡片里：独立成卡的节点不再被祖先折叠，节点只折叠没有独立卡片的后代；`hybrid_depth=1` 输出保持不变。布局度量与 Canvas 渲染共用同一套「跳过独立节点」规则。
- **已知限制（未处理）**：`MAX_EDGE=2048` 按长边缩放，1300×6000 这类超长截图会缩到约 444px 宽、影响识别质量；按高度切片分多张上传需要改提示词与抽取指纹并使现有缓存整体失效，另立任务评估。
- **测试**：`tests/test_review_fixes_r6.py` 覆盖上述优化与修复（含 ORB 重试边界、批处理并发/串行回退/缓存、HTTP 缓存开关、规模上限）；466 → 486，`ruff check` 与 `ruff format --check` 干净。版本号 0.7.1 → 0.7.2。

## Unreleased - 0.7.1 代码审查补丁

第三轮代码审核（0.7.0，423 用例基线）的落地：1 个 P1（思维导图连线侧与坐标脱节）、3 个 P2（长标题写盘失败、HTTP 插件被冻结吞掉、并发失败各自重试上游）、9 个 P3（合并输入残留、schema 与运行时口径、`directed: null`、静默忽略显式尺寸、slug 碰撞与覆盖、坏缓存不自愈、Bearer 方案名大小写、重复预检、渲染器未用冻结字段），全部附回归用例，收口于 442。

- **思维导图出边方向与坐标脱节**：罗盘布局的分支如果由提示词给了 `x`/`y`，卡片位置按坐标摆放，出边却仍用预设方位，于是「分支在下方、连线从根的上边出去」。新增 `layout.contract.facing_sides()`（分层布局的 `_base_side` 迁入共用），罗盘改为 `_attachment()`：预设侧仍落在对应半平面就保留，否则按最终坐标重算。默认预设输出不变。
- **超长标题无法落盘**：`slugify()` 无长度上限，300 字标题在付费提取之后才因 `ENAMETOOLONG` 失败，`--no-cache` 时 `graph.json` 也留不下。现在超过 60 字符截断并追加原值的 6 位 sha1，长标题可写盘，不同长标题不会塌成同一文件名。
- **HTTP 启动时插件全部加载失败**：`create_app()` 先 `freeze()` 子副本，entry-point 插件惰性 `register` 撞冻结，全被记进 `load_errors`，请求插件格式返回 422。新增 `RendererRegistry.load_plugins()`，启动顺序改为「子副本 → 发现插件 → 冻结」。
- **single-flight 只合并成功**：首个请求失败后，等待者各自再调一次上游（6 并发 = 6 次计费）。`_LockEntry` 增加 `error` 字段，失败写入并在同一批等待者间共享；锁无人持有后清空，后续请求可正常重试。
- **合并输入图每次运行留一份**：`_work/merged-<uuid>.png` 不清理，跑三次留三张全尺寸 PNG。改为内容寻址的 `merged-<hash>.png`（输入大小/时间 + 拼接参数），同组截图复用一份，并按 mtime 只保留最近 5 份。
- **JSON Schema 与运行时互不覆盖**：`matrix_type: null` 运行通过/schema 拒绝，边色 `" #fff "` 通过/拒绝，`title: "   "` 与 `uncertain: ["  "]` 拒绝/通过。schema 现在允许 `matrix_type: null` 与颜色首尾空白，并要求 title/节点 id/label/边端点/uncertain 条目含非空白字符；象限颜色同步容忍首尾空白。
- **`directed: null` 被当成无向**：模型常把可选布尔写成 `null`，此前 canvas 出 `toEnd: "none"`、mermaid 出 `---`。新增 `schema.is_directed()`（只有 `false` 表示无向），model、两个渲染器与告警统计统一走它。
- **`density=node`/`hybrid` 静默忽略显式尺寸**：分支或非根节点写了 `width`/`height` 却被按文本重算，且没有任何提示。树布局与双列堆叠现在分别告警「忽略非根节点显式尺寸」「忽略分支显式尺寸」。
- **不同标题洗成同一 slug 时静默覆盖**：`"A/B"` 与 `"A:B"` 都变成 `a-b`，同目录重复渲染直接覆盖旧产物。写盘前若目标已存在，`warnings` 追加「产物已覆盖：<文件名>」。
- **坏缓存条目不当作 miss**：kind/matrix_type 不匹配的缓存条目抛 `RenderingError` 而非未命中，缓存一直报错直到过期。`_read()` 的捕获范围补上 `PipelineError`，坏条目按 miss 重抽并覆盖。
- **Bearer 方案名大小写敏感**：`bearer s3cret` 返回 401，只有 `Bearer` 能用。按 RFC 7235 改为 `scheme.casefold() == "bearer"`，token 用 `secrets.compare_digest` 常量时间比较。
- **同一张图一次运行被预检 4 次**：缓存键、提取器、请求构造各自重开图片。`_preflight_image()` 增加 `(path, size, mtime_ns)` 记忆表（上限 512），`_image_data_url()` 拿到 `expected_pixels` 后不再重复预检。
- **0.7.0 的冻结字段成死代码**：`Node.canvas_color`/`Quadrant.palette_color`/`Edge.from_id`/`to_id` 定义了却没人读。两个内置渲染器迁移到类型化 `Graph`，直接读这些字段，不再走 mapping 取值。
- **测试**：新增 `tests/test_review_fixes_r3.py`（18 条，覆盖上述除 F5/F10/F13 外的各项；F5 在 `test_review_fixes_r2.py`、F10 在 `test_architecture.py`、F13 由 golden 与渲染器迁移覆盖）。423 → 442，`ruff check` 与 `ruff format --check` 干净。
- **思维导图同级 `order` 补齐会把分支静默排到最前**：显式序号常是 5、10 这类稀疏值，缺失 `order` 的节点按同级下标补（如 1）后，稳定排序把它挪到最前面且不告警。现在同级已有显式序号时补到该级最大序号之后，并告警「缺少 order，已接在本级最大序号之后」；同级完全没有显式序号时仍按下标（即输入顺序）补。
- **HTTP 上传限额改为具名常量**：`convert` 端点里的 20 MiB / 60 MiB 内联字面量提为 `MAX_UPLOAD_FILE_BYTES` / `MAX_UPLOAD_TOTAL_BYTES`，与核心栅格预算（`imageutil.DEFAULT_RASTER_MAX_BYTES`，50 MiB）区分；总量超限文案由常量推导。
- **测试**：新增 4 条（`test_architecture.py` 2 条覆盖补齐位置与稀疏序号下的渲染顺序，`test_batch_api.py` 2 条覆盖单文件 / 合计 413 与默认限额取值），442 → 446；`docs/API.md` 的 order 软约束描述同步改写。
- **`run(merge=...)` 的未知选项静默透传**：manifest 或 HTTP 客户端把 `offset` 写成 `offest`、把选项写成嵌套对象时，未知键原样传给 `merge_pair(**options)`，要么 `TypeError` 兜底成含糊的合并失败，要么被函数忽略。现在在付费调用前校验：未知键列出合法选项（集合从 `merge_pair` 签名推导，新增选项时校验不会漂移），`merge` 不是 mapping 直接报错；校验先于合并路径的内容寻址哈希，病态 `__repr__` 的键值不会再在哈希阶段逃逸出非 `InputError`。
- **api.py 的临时目录残留**：`/convert` 的 `tempfile.TemporaryDirectory(prefix="img2diagram-api-")` 在进程被杀时留下空目录；`.gitignore` 增加 `img2diagram-api-*/`。
- **测试**：新增 `tests/test_review_fixes_r4.py`（3 条：未知键在付费前拒绝、`merge` 必须是 mapping、已知选项仍通过），446 → 449；`docs/API.md` 的 merge 段同步补上未知键拒绝的说明。
- 版本号 0.7.0 → 0.7.1。

## Unreleased - 0.7.x 代码复核补丁

外部复核（0.7.0，395 个用例为基线）的落地补丁：3 个产出错误结果或错误类型的缺陷、4 处静默降级，以及 5 处重复实现/并发边界收敛，全部附回归用例，收口于 423。

- **矩阵条目描述被二次转义**：`render_mermaid` 先把条目行拼好再整体 `_escape()`，导致描述里的 `<br/>` 与实体变成字面量 `&amp;lt;br/&amp;gt;`。现在只转义条目文本本身，已转义的描述直接拼接（与 flowchart 分支一致），并把恒真的能力判断收成模块级 `_MATRIX_ITEM_DESCRIPTION_INLINED`。
- **校验与模型解析不一致**：`validate_graph` 按 `kind` 跳过不渲染的集合（mindmap 的 `edges`、matrix 的 `nodes`/`edges`），而 `Graph._parse()` 无条件解析整个文档，于是畸形但“用不到”的数组会在模型层抛 `KeyError`——`save_graph`、`Extraction` 构造、坏缓存条目重校验都只捕 `GraphValidationError`，缓存因此可能一直报错而不自愈。现在只要 `nodes`/`edges`/`quadrants` 出现在文档里就校验形状与引用；`Graph.from_dict` 另加兜底，把 `_parse` 的 `KeyError`/`TypeError`/`ValueError`/`AttributeError` 统一转成 `GraphValidationError`。
- **图片预算的错误类型取决于是否启用缓存**：超过 `MAX_IMAGES` 或像素预算时，带缓存抛 `InputError`（HTTP 400，付费前失败），不带缓存抛 `ExtractionError`（HTTP 502）。新增 `_validate_image_budget()`，由 `VisionExtractor` 与 `CachingExtractor.key_for` 共用，两条路径都在付费前抛 `InputError`；`_validate_request()` 保持与供应商无关（不要求图片可解码，注入 fixture 的自定义 extractor 不受影响）。
- **罗盘布局静默退回双列堆叠**：分支卡片重叠时整图换成 `balanced`，所有卡片位置变化却没有任何告警。现在回退会写入「一级分支卡片重叠，已改用双列堆叠布局」；`fit="strict"` 下仍重叠也会告警并保留显式尺寸。
- **平行无向边被误判为环**：同一对节点的两条无向边会让 DFS 从另一端把灰祖先认成环，`cycle_backedge_ratio` 随即触发网格布局并输出假的「检测到环状关系」。现在无向关系按无序点对去重：重复边既不进入邻接表也不进入排名图，真实无向环仍能被检出。
- **矩阵在 `strict` 下从不告警**：分层与罗盘都会提示「文本超出显式高度」，矩阵缺失；现在按象限告警。
- **HTTP `/convert` 硬编码 4 张图**：改为复用 `extract.MAX_IMAGES`，上限调整时不再两处漂移。
- **`--show-config` 对未设置的密钥显示 `default (masked)`**：改为按取值判断，未设置时如实显示 `default (unset)`。
- **图片预检两份实现**：`extract.py` 与 `merge.py` 各有一份 `_preflight_image` 和各自的上限常量，改一侧另一侧会静默停在旧值。新增 `imageutil.preflight_raster(path, max_bytes=, max_pixels=)`，两处只留薄包装（错误文案、解码异常归一），并共享 `imageutil.DEFAULT_RASTER_MAX_BYTES` / `DEFAULT_RASTER_MAX_PIXELS` 规范常量，改上限不再两处漂移。
- **`child_map()` 与 `Graph.children()` 双份分组排序**：`Graph.children()` 改为委托 `schema.child_map()`，排序规则（含 `order` 类型校验）只剩一处。
- **请求体上限中间件可能二次响应**：应用已发出 `response.start` 后再遇到超限，会再发一次 413 start（ASGI 协议错误）。现在记录 `started`，此时只截断 body；尚未开始响应时仍返回 413。
- **合并输入图固定文件名**：并发跑同一个 `output_dir` 时两次运行互相覆盖 `_work/merged-input.png`。改为每次运行使用 `_work/merged-<token>.png`。
- **Windows 保留设备名**：标题为 `CON`/`NUL`/`COM1`/`LPT9` 时生成的 `con.canvas` 在 Windows 上写入失败（扩展名不能豁免），`slugify()` 现在追加 `-diagram`。
- **测试**：新增 `tests/test_review_fixes_r2.py`（25 条：转义、两个校验器一致性、`_parse` 兜底、付费前预算、回退与 strict 告警、真假环、HTTP 上限、`--show-config`、预检合并、体限中间件、唯一合并路径、保留名）；`test_public_api.py` 的两处占位字节改为真实 PNG，以匹配新的付费前解码。395 → 420，`ruff check` 与 `ruff format --check` 干净。
- **文档与代码一致性**：`docs/API.md` 的 `from img2diagram import get_renderer` 此前会 `ImportError`，`get_renderer` 现已随 `register_renderer` 一起从包根导出；`DiagramLayout` 字段清单补 `cycle`，`RendererSpec` 补 `capabilities`，`strategy` 取值补 `balanced`/`tree`；README 的 `imageutil.py` 说明补上图像预检。新增 3 条门禁：文档中的包级导入必须可解析、`DiagramLayout`/`RendererSpec` 字段必须全部出现在 `API.md`。420 → 423。

## Unreleased - graph 类型化（0.7.0）

复核第三节的最后一项：graph 一直是无类型 dict，`validate_graph` 在一条渲染链路上被调用 2 次（`run()` 全链路更多），而 `int_field`、`canvas_color`、空文本判断这类防御代码散落在各渲染器与布局模块。这一节把这些收拢到一个校验一次、不可变的类型里。

- **新增 `model.py`**：`Graph` / `Node` / `Edge` / `Quadrant` 四个冻结 dataclass。`Graph.from_dict()` 校验一次并解析出类型化字段（`title`、`kind`、`nodes`、`edges`、`quadrants`、`root`、`direction`、`matrix_type`、`uncertain`），同时保留 `width_or()`、`canvas_color`、`children()`、`by_id` 这类原先散在各处的取值逻辑。
- **只校验一次**：`Graph.coerce()` 对已解析实例直接复用，所以 `render(raw_dict)` 从 2 次降到 1 次，`render(Graph)` 为 0 次；`render_graph`、两个内置渲染器、`layout` 不再各自校验一遍。
- **不可变 + 不再原地改写**：`reconcile()` 改为在副本上调整并返回，`Extraction.graph` 是 `Graph`；缓存命中因此不再需要「先深拷贝一份才敢 reconcile」的防御。
- **向后兼容**：四个类型都实现 `Mapping`，`graph["nodes"]`、`node.get("order")`、`dict(graph)`、`graph == raw_dict` 全部照旧；`to_dict()` 返回新的可直接 `json.dumps` 的副本。`render/render_graph/render_file/save_graph/layout` 同时接受 `Graph` 与原始 dict。
- **破坏性变更（面向 plugin 与子类）**：renderer 收到的 `graph` 现在是 `Graph`——按字典读字段的代码不用改，`isinstance(graph, dict)` 与 `json.dumps(graph)` 要换成 `graph.to_dict()`；`DiagramPipeline.extract()` 与 `Extraction.graph` 同理返回 `Graph`（`PipelineResult.graph` 仍是 dict）。自定义 `Extractor` 可以继续返回 `Extraction(graph=原始 dict)`，`Extraction` 构造时校验并转换，不合法则抛 `ExtractionError`。
- **公开导出**：`__all__` 新增 `Graph`、`Node`、`Edge`、`Quadrant`。
- **测试**：新增 `tests/test_graph_model.py`（27 条：四类样例的解析与 `to_dict()` 往返、冻结与来源隔离、mapping 兼容与相等语义、`coerce` 复用、渲染链路校验次数 1/0、坏文档与自定义 extractor 的转换、`width_or`/`canvas_color` 的 null 与浮点语义、`children()` 排序、`reconcile` 不改输入）。368 → 395，`ruff check` 与 `ruff format --check` 干净。
- 版本号 0.6.0 → 0.7.0（0.6.0 的提取接缝与统一布局选项、更早一轮的复核补丁仍在本文件下方单列）。

## Unreleased - 提取接缝与统一布局选项（0.6.0）

复核第三节的前两项：把抽取做成可替换的接缝，把布局选项从 Python 专属变成四个入口共用。`run()` 从「合并 + 缓存键 + single-flight + 抽取 + reconcile + 渲染 + 落盘」收缩为「准备输入 → extract → render → 落盘」。

- **`Extractor` 接缝**：新增 `ExtractRequest`（图片 + `title`/`kind`/`direction`/`matrix_type`/`force_refresh`）、`Extraction`（已对齐已校验的 graph + 告警 + `cached` 标记）和 `Extractor` 协议；`VisionExtractor` 是默认实现。`DiagramPipeline(config, registry, cache, extractor=...)` 可注入任意实现（换供应商、注入样例、灰度），测试不再需要 monkeypatch 模块级函数。
- **`CachingExtractor` 装饰器**：缓存键、坏条目重校验、single-flight 从 `run()` 里搬出来，套在任意 `Extractor` 外面；`pipeline.extract()` 仍然直连底层实现、不读缓存（HTTP `/convert` 走这条路径，行为不变）。注入自定义实现时缓存同样生效。
- **行为变更**：`run()` 通过 `Extractor` 取图，不再调用 `DiagramPipeline.extract()`；子类若重写了 `extract()`，请改用 `extractor=` 注入。`extract()` 的公开签名新增可选 `direction`、`matrix_type`。
- **布局选项统一为 JSON**：`LayoutOptions.to_dict()` / `LayoutOptions.from_dict()`（未知键、类型错误、越界值直接报错，不静默退回默认几何）；`pipeline.render/run`、`render_graph`、`layout` 都接受 dict。
- **三个入口补齐 0.5.0 的 `density` 能力**：CLI 新增 `--layout`（JSON 或 `@file.json`）、`--direction`、`--matrix-type`；HTTP `/render` 接受 `layout`，`/convert` 接受 `layout`/`direction`/`matrix_type`；Manifest 支持 `layout`（所有任务）与 `direction`/`matrix_type`/`force_refresh`（图片任务）。
- **校验前置**：布局选项与请求意图在付费调用之前解析——CLI 直接 exit 2，HTTP `/render` 返回 422、`/convert` 返回 400（此前 `/convert` 的 `InputError` 被兜底成 422，与文档写的「400 = 参数非法」不符），Python 抛 `InputError`。
- **并发状态不再是导入期全局量**：新增 `UpstreamLimiter(limit, queue_timeout)`，持有自己的信号量并统计在飞数量；`from_env()` 在**构造时**读 `IMG2DIAGRAM_MAX_CONCURRENCY`/`IMG2DIAGRAM_QUEUE_TIMEOUT`。`VisionExtractor(config, limiter=...)` 可注入，`extract_graph(..., limiter=..., wait=...)` 可显式传入，同进程的两个 pipeline 因此可以有不同上限。
- **HTTP 准入改为非阻塞**：`/convert` 以 `slot_wait=0` 申请上游槽位，满员立刻 `503 + Retry-After`，不再占着线程池线程排队最长 30 秒——突发的转换请求不再饿死 `/render`、`/health`。
- **错误可按可重试性分流**：`ExtractionError` 新增 `retryable` 与 `status_code`，`ExtractionTimeout` / `ExtractionBusy` 天然 `retryable=True`；上游 429/5xx/网络中断标记可重试，401/403/404 与 kind 不符标记不可重试。`/convert` 把上游状态码放进 `X-Upstream-Status`，可重试失败带 `Retry-After`，上游 429 映射为 `503 + Retry-After: 10`。
- **测试**：新增 `tests/test_extractor_seam.py` 与 `tests/test_layout_options_json.py`（共 42 条），以及 `tests/test_concurrency_and_errors.py`（28 条：limiter 生命周期、注入链路、状态码→可重试映射、HTTP 快速 503 与响应头），覆盖注入、缓存装饰器、JSON 契约、CLI/HTTP/Manifest 三入口一致性；`test_architecture.py` 的并发/缓存用例改为注入假 extractor 与 limiter。298 → 368，`ruff check` 与 `ruff format --check` 干净。
- 版本号 0.5.1 → 0.6.0。

## Unreleased - 布局正确性与接缝缺陷复核

外部复核（v0.5.1，257 个用例为基线）的落地补丁：4 个产出错误结果的缺陷、6 处接缝问题，均附回归用例，收口于 298。架构层（Extractor 接缝、统一渲染选项、并发全局状态、错误分类）不在本节范围内。

- **自环让下游塌到第 0 层**：`rank_levels` 把自环算进节点入度，该节点永远出不了队，其下游也没被访问到（10 步链加 `D→D` 后 E–J 全是 0 层）；3 节点小图则因回边占比超阈值整体退成网格。`layout/layered.py` 现在在排名时跳过自环，并把自环排除出回边占比。小流程图有自环也不再退网格，只保留「检测到环状关系」告警。
- **无向边闭合成环时下游同样塌层**：回边反转原先假设「存储方向 = DFS 遍历方向」，对无向边不成立，反转后反而在秩图里造出环（同一张图存成 `D→G` 出错、`G→D` 正常）。新增 `_dfs_edges()` 记录每条边的 DFS 遍历方向，无向边按遍历方向定向。
- **超过 2048px 的透明图上传后背景变黑**：`image.convert("RGB")` 把透明像素涂成黑色，黑线条叠黑底。新增 `imageutil.flatten_to_rgb()` 合成到白底，抽取上传与 `merge.py` 共用。
- **缩放丢掉 EXIF 方向**：大图缩放后 EXIF 被丢弃，手机竖拍照片会横着发给视觉模型。现在缩放或带非 1 方向标签的图先 `exif_transpose` 再编码；小图且无标签仍按原字节发送。
- **缓存键覆盖不全**：原先只哈希 `SYSTEM_PROMPT`，用户侧指令模板（`_build_instruction`）与 `MAX_EDGE`/`MAX_TOKENS` 改了仍会命中旧结果。新增 `extraction_fingerprint()` 一并哈希。
- **缓存命中不重新校验**：坏条目会让每次运行都失败到 TTL 到期。命中时先 `validate_graph`，不通过按未命中处理并由新结果覆盖。
- **缓存写入自造原子写**：`DirCache.put` 改走 `fsutil.write_text_atomic()`（fsync + Windows `WinError 5` 重试）。全库原子写收敛为 `fsutil` 与 `merge.py` 两处。
- **只出 Mermaid 时带出 Canvas 布局告警**：`collect_warnings(plan=None)` 会拿默认选项重新布局，环图只出 Mermaid 也报「已改用网格布局」。新增 `with_layout` 开关，`DiagramPipeline.render` 在无需求布局的格式下不再重算。
- **HTTP `/render` 布局算两次**：端点此前重复实现 `pipeline.render`，实测 `layout()` 被调 2 次（`run()` 是 1 次），且自定义 `layout_options` 在告警里被忽略。改为直接调 `engine.render`；非法 payload 422、意外异常 500 并记日志，与 `/convert` 的映射一致。
- **破坏性变更：边 `color` 只接受 Canvas 编号或十六进制**。此前任意字符串（`"red; x"`、`"<script>"`）都会原样写进 `.canvas`；现要求 `"1"`–`"6"` 或 `#RGB`/`#RRGGBB`，否则 `GraphValidationError`。象限 `canvas_color` 同步补校验（此前 `<script>` 也能直接进 `.canvas`）。`schemas/graph.schema.json`、包内副本与 `docs/GRAPH-SCHEMA.md` 已对齐，schema 契约用例补了边颜色与 `canvas_color` 三条。
- **reconcile 覆盖 `direction` 时静默**：docstring 承诺「never silently」，实测 `warnings == []`。现在覆盖会告警「方向已按请求覆盖：LR → TB」，与 `title` 的覆盖语义一致。
- **测试**：新增 `tests/test_review_fixes.py`（37 条：自环/无向回边排名、透明图与 EXIF、缓存键与坏条目、告警、HTTP 单次布局、颜色契约），schema 契约补 3 条、缓存失效链路补 1 条。257 → 298，`ruff check` 与 `ruff format --check` 干净。

## Unreleased - Review Fixes

对 v0.5.1 的复核修复：用户可见缺陷、契约/稳健性问题与工程质量收口，均附回归用例。0.5.1 发布时套件是 181 个用例，`cd26ce9`（修复资源边界与图渲染契约回归）补到 222，本节以 222 为起点，收口于 257。

- **`--format` 逗号列表**：`img2diagram render/run --format canvas,mermaid` 此前被当成单个格式名直接报 `Unsupported output format(s): canvas,mermaid`，与 help 文本和 HTTP 侧行为不符。`normalise_formats()` 现在统一拆分逗号列表（去空白、去重、支持 `both` 混写），CLI / Python API / `render_file` 共用同一逻辑。
- **Canvas 能力表**：Canvas 节点是纯文本卡片，JSON Canvas 没有形状概念，但 `RendererSpec.capabilities` 一直声称canvas 无损保留 `shape`，与「不允许静默丢弃」的契约矛盾。已从 Canvas 能力集合移除 `shape`（仍由 Mermaid 保留），并在 `docs/API.md` 说明退化方式。
- **布局只算一次**：`DiagramPipeline.render()` 此前先由 `render_graph` 规划几何、再在 `collect_warnings()` 里重算一遍（CLI `run` 之后 `_report_warnings` 还会算第三次）。现在 `layout()` 只调用一次，结果通过新增的 `render_graph(..., plan=...)` 与 `collect_warnings(graph, plan=...)` 共用；误传其他图的 plan 会直接报 `RenderingError`，不会错位渲染。
- **显式坐标被静默忽略**：matrix、mindmap balanced（>9 分支）与 density=node/hybrid 三处不读 `x/y` 也不告警，与 layered 的 manual/pinned 语义不一致。现在三处都会产出降级告警并列出受影响的 id。
- **矩阵格子对齐**：列宽/行高本就取同列/同行最大值，但每张卡仍用自身尺寸，导致边缘参差。现改为卡片填满所属格子。
- **`PipelineConfig(timeout=...)`**：`nan` / `inf` 能通过原先的 `timeout <= 0` 校验并延迟到 HTTP 层才炸，现按文档改为「正有限数」。
- **批处理输出目录冲突**：不同 job id 清洗后可能同名（`g/one` 与 `g-one` 都落到 `build/g-one`），后一个 job 会静默覆盖前一个的产物且报告仍写成功。现在在执行前直接拒绝。
- **工程质量**：`pyproject.toml` 补上 `[tool.ruff]` 规则集（E/F/W/I/B/UP/C4/SIM/RUF/BLE，行宽 120，忽略中文全角标点误报）并清零 9 条告警；新增 `py.typed`（PEP 561）并纳入 wheel；新增 `.github/workflows/ci.yml`（Linux 3.10/3.13 + Windows 3.13 跑 lint 与测试，独立 job 构建 wheel 校验 `py.typed` 与 schema 打包）。测试总数 238 → 239。
- **原子写入**：新增 `fsutil.write_text_atomic()`（同目录临时文件 + `os.replace`），`.canvas` / `.md` / `graph.json` / `batch-report.json` 全部改走它；中断不再留下半截文件。Windows 上并发写同一路径会触发 `WinError 5`，用短暂退避重试吸收（并发渲染同一输出目录是正常用法）。
- **抽取可观测性**：`extract.py` 补 `logging`（起止耗时、端点、模型、图片像素、HTTP 状态、重试）；重试改为「剩余预算不足 2s 就不再重试」，直接返回首次的解析错误并说明预算耗尽，而不是再发一次注定超时的请求；单次请求的 `timeout` 也收敛到剩余预算内。
- **格式化**：全库跑 `ruff format`（30 个文件重排，含 Markdown 内嵌 Python 示例），CI 增加 `ruff format --check`。测试总数 239 → 245。
- **非 ASCII 路径下的自动对齐**：`estimate_translation` 用 `cv2.imread` 读图，而 Windows 的该函数按本地代码页打开文件，中文路径会静默返回 `None`，最终报「Could not read one of the input images」——可本仓库的样例文件名本身就是 `Linux学习路线1.PNG`。改为 `np.fromfile` + `cv2.imdecode` 后，两张样例截图可直接自动对齐（实测 `(53, 208)`）。新增 2 条回归用例，CI 的安装目标补上 `auto-stitch`，让这段此前永远被 skip 的分支真正跑起来。测试总数 245 → 247。
- **缓存不会无限增长**：`DirCache` 原来只写不删，而键里含图片哈希、模型名与提示词哈希，长期运行的机器会为每个组合留一个再也不会命中的文件。现在写入时先删过期条目（`IMG2DIAGRAM_CACHE_TTL`，默认 30 天），再按最旧优先淘汰到 `IMG2DIAGRAM_CACHE_MAX_ENTRIES`（默认 512）以内，两项设 0 表示不限制；清理只碰缓存根目录下的 `*.json`，读命中不做目录扫描。默认目录也从 POSIX 的 `~/.cache/img2diagram` 改为平台惯例：Windows 用 `%LOCALAPPDATA%\img2diagram\Cache`，其他平台仍按 `XDG_CACHE_HOME`。
- **分层交叉最小化混用跨层下标**：`_crossing_order` 的重心计算直接比较各层内下标，于是「第 2 个」在第 3 层的 3 个节点与在第 4 层的 40 个节点里被当成同一位置；长边跨层时排序会被节点少的层带偏。改为按所在层归一化到 `[0, 1]` 再取平均，顺带删掉未使用的 `ref` 形参。
- **补齐直接用例**：`render_file`（加载文件 → 双格式落盘 → 未知格式在读文件前被拒）、`convert_images`（`PipelineConfig` 透传 + 产物落盘）、`_strip_json_fence` 的三条兜底分支（围栏、夹在说明文字里、完全无花括号），以及「夹在说明文字里的答案不该触发第二次付费调用」。测试总数 247 → 257。

## 0.5.1 - Capability Matrix, Single-Flight & Sample Coverage

0.5.0 的收尾补丁：把「格式降级」从硬编码提升为可查询的能力矩阵，补上并发去重、样例覆盖与文档缺口，并修正一批文档与代码不一致的地方。

- **能力矩阵（#9 结构落地）**：`render_mermaid` 现按图类型声明 `CAPABILITIES`（无损渲染字段）与 `DEGRADATIONS`（非原生字段的保留方式），降级代码直接读同一张表，改表即改行为；`RendererSpec.capabilities` 对外暴露，Canvas 声明 `coordinates`/`edge_label`/`description`，Mermaid 声明其能无损处理的字段。第三方渲染器可通过 `register_renderer(..., capabilities=...)` 声明能力。查询接口：`capabilities(kind)` / `degradations(kind)`。
- **缓存 single-flight（#13 补齐）**：同进程内同键并发请求合并为一次上游调用，其余请求等锁后直接读缓存；`force_refresh` 在刷新后回写缓存。锁表按内容哈希管理，超过 512 条自动裁剪。新增并发测试：3 个同键并发 run 只触发 1 次提取。
- **样例覆盖**：新增 `samples/mindmap-branches-15/`（15 个一级分支、46 节点、纯 graph 无截图），覆盖 >9 分支的 balanced 布局，16 张卡片无重叠；样例一致性门禁改为扫描 `samples/*/graph.json`，新增样例自动纳入。
- **文档一致性修复**：`docs/API.md` 补齐 `density`/`hybrid_depth`/`DiagramLayout` 全字段/`RendererSpec` 字段/`IMG2DIAGRAM_CACHE_DIR`/reconcile 规则/环境变量读取时机；README 项目结构补 `__main__.py` 与 `cache.py`/`config.py`；“当前版本边界”的“后续升级为逐节点布局”改为 `density` 三档说明；README 补 `merge` 全部参数、`serve --reload`、`pip install -e` 卡住时的替代安装。
- **Canvas 矩阵条目描述**：`items` 为对象时，`description` 输出为缩进子项，不再静默丢弃（Mermaid 侧同版起并入条目标签）。
- **HTTP 适配器**：`/v1/diagrams/render` 使用启动时冻结的注册表快照，并返回 Mermaid 截断等渲染告警；`/v1/diagrams/convert` 并发饱和映射 503 + `Retry-After: 5`。
- **测试**：新增能力表与行为一致性、single-flight、force-refresh 回写、tomli 回退解析、HTTP 渲染告警与 503 用例；文档门禁新增「模块/包必须全列」「环境变量双向核对」「用户可见布局选项」「文档 CLI 参数已注册」四项。测试总数 170 → 181，ruff 零告警。

## 0.5.0 - Mindmap Density, Format Degradation & Architecture Guards

设计报告 M4 + M5（#6/#8/#9/#10/#12/#14/#11/#13）。M6 多图拼接仍单独排期。

- **导图布局（#6）**：compass 预设改为相对根节点盒推导，显式根坐标不再与回退环中心漂移；一级分支 >9 时切换到 balanced 双列贪心堆叠（按度量高度分左右、根居中），任意分支数不碰撞。≤9 分支观感与旧样例一致。
- **卡片粒度（#8）**：新增 `LayoutOptions.density`（`branch` 默认 / `node` / `hybrid`）与 `hybrid_depth`，不进 graph schema。`node` 用简化 Reingold–Tilford 块树给每个节点独立成卡（子树高度由共享度量得出，O(n)）；`hybrid` 深度 ≤k 独立成卡、更深的折叠进父卡片列表。0.5.0 默认仍为 `branch`。
- **格式能力降级（#9）**：Mermaid 不再静默丢 description。mindmap 把描述输出为「备注：」子叶子；flowchart 与 matrix 条目把描述以 `<br/>` 追加进标签，超过 160 字截断并告警。所有截断经 `render_graph(..., warnings=...)` / `PipelineResult.warnings` 上报。Canvas 节点级描述本就保留，矩阵条目描述自本版起也输出为缩进子项；HTTP `/v1/diagrams/render` 同时返回渲染告警。
- **请求一致性 reconcile（#10）**：extract 之后、validate 之前新增 `reconcile()`。`kind`/`matrix_type` 为硬约束（不一致报错）；`title`/`direction` 为软约束（覆盖并告警「标题已按请求覆盖」）；mindmap 同级 `order` 缺失按输入顺序补齐、重复告警。不触发付费重试。
- **配置统一（#12）**：`PipelineConfig.from_sources()` 与 `config.resolve()` 按 显式 > CLI > `IMG2DIAGRAM_*` > `OPENAI_*` > 配置文件 > 默认 的优先级合并；配置文件用 TOML（Python 3.10 经 `tomli` 条件依赖）或 JSON，且只允许 `api_key_env` 指向环境变量、不存明文密钥。CLI 补 `--config/--base-url/--model/--timeout/--no-verify-tls/--show-config`（密钥脱敏打印来源）。
- **注册表实例化（#14）**：`RendererRegistry` 带 `child()` 继承与 `freeze()` 快照；`DiagramPipeline(registry=...)` 注入；HTTP 启动时冻结子副本，并发请求不受动态增删影响。entry points（`img2diagram.renderers`）惰性加载，单个插件失败只记入 `load_errors`、被请求时才报错，其余格式不受影响。模块级 `register_renderer` 等转调 `DEFAULT_REGISTRY`，签名不变。
- **并发与请求护栏（#11）**：进程内 `BoundedSemaphore`（`IMG2DIAGRAM_MAX_CONCURRENCY`，默认 2）限制同时上游调用，排队超时（`IMG2DIAGRAM_QUEUE_TIMEOUT`，默认 30s）抛 `ExtractBusy`，HTTP 映射 503 + `Retry-After`。请求级护栏：最多 4 张图、总像素上限 40MP、长边 >2048 先经 Pillow 缩放再发送（直接降低视觉输入成本）、上游 `max_tokens` 上限 8192。
- **缓存与幂等（#13）**：键 = sha256(图片字节 + 规范化参数)，参数含 `SYSTEM_PROMPT` 哈希（升级提示词不会命中旧结果）；只缓存通过校验的 graph JSON、不缓存渲染产物（布局改进无需失效），失败不缓存。`DirCache` 临时文件 + 原子重命名，`Cache` 为 Protocol 可换后端。CLI `run` 默认开启（`--no-cache` / `--force-refresh`），HTTP 默认关闭。
- **测试**：新增 `test_mindmap_density.py`、`test_architecture.py`，覆盖 balanced 无碰撞、density node/hybrid、Mermaid 降级告警、reconcile、配置优先级、注册表 child/freeze/失败隔离、缓存命中与 force-refresh、并发饱和 503、图片数/像素/缩放护栏。测试总数 149 → 170，ruff 零告警。

部署注意：多 worker 时总并发 = workers × `IMG2DIAGRAM_MAX_CONCURRENCY`，请在 nginx 用 `limit_req` 兜底；线程池中的上游调用无法被客户端断开取消，只能靠 `timeout` 兜底。

## 0.4.0 - Layout Contract & Size-Driven Geometry

布局主线重构（设计报告 M0–M3）。核心是把「三套坐标来源 + 渲染器反推连线」收敛为一份独立的布局数据契约，其余改进都建立在契约之上。本版本含有意的输出变化，已有 `.canvas` 重新渲染后会与旧文件不同。

- **布局数据契约（#7）**：新增 `img2diagram.layout` 包，对外只暴露 `layout(graph, options=None, measurer=None) -> DiagramLayout`。`DiagramLayout` 携带 `boxes`（最终盒，含自动增高）、`edges`（`EdgePlan`，含附着侧）、`bounds`、`warnings` 与 `strategy`。调用链改为 `validate → layout → render(graph, layout)`；`render_canvas` 不再自己算坐标。旧 `LayoutPlan` / `plan_positions` 保留为带 `DeprecationWarning` 的薄封装。
- **告警下沉**：`collect_warnings()` 不再重新推断环与坐标，直接合并 `layout.warnings` 与 uncertain / 无向边等非布局告警，函数签名不变。`schema.has_cycle` 委托 `layout.find_back_edges`，消除两份拓扑排序。
- **文本度量（#3）**：新增 `TextMeasurer` 协议与默认 `HeuristicMeasurer`（东亚宽字符 1.0 em、ASCII 0.55 em，字号 16 / 行高 1.5 / 内边距 12 / 标题 1.3× / 安全系数 1.1，常量经样例校准）。可选 `FontMeasurer` 用 Pillow `ImageFont.getlength` 精确度量。布局与渲染共用同一 measurer，避免「算的和画的不一致」。
- **尺寸驱动间距（#1）**：分层间距由节点实际尺寸推算（层主轴厚度 + gutter，层内按实际尺寸累加），不再用固定列距/行距常量。默认尺寸 300×120 下与旧输出逐字节一致。
- **节点尺寸语义**：默认 `fit='grow'`，最终高度 = max(显式 height, 度量高度)，宽度保持显式或默认；`fit='strict'` 严格用显式尺寸，溢出只告警。
- **矩阵自适应**：列宽取左右象限较大者、行高取上下较大者，条目多时按度量增高；默认尺寸下坐标不变。
- **部分坐标（#2）**：`coordinates` 选项 `auto`（默认）/ `manual` / `pinned` / `strict`。部分有坐标时走 `pinned`：显式节点固定为障碍，其余沿交叉轴推到首个空位，保证不重叠且确定，产出 `PARTIAL_COORDS` 告警；`strict` 对部分坐标直接抛 `GraphValidationError`。
- **环图分层（#5，有意变化）**：少量回边的环图改为分层布局 + 回边反向排名，回边用相对侧画成回路（LR/RL 走 bottom→bottom，TB/BT 走 right→right）；回边占比超过阈值（默认 30%）仍退回网格。旧版「任何环都退网格」的行为改变。
- **边侧分配（#4，有意变化）**：同一侧超过 `max_side_edges`（默认 2）条边时挪到相邻侧；同一对节点的多条边按序号旋转侧组合避免重合；跨层长边插入虚拟通道占位。受 JSON Canvas 规范限制（边只有 fromSide/toSide，无沿边偏移），不做折线路由。
- **兼容开关**：`LayoutOptions.compat()` 复现 v0.3.3 几何（start 对齐、关闭交叉最小化/边侧分摊/长边通道、环图全退网格），供特征化测试与需要旧输出的场景使用。
- **特征化与不变量测试**：`tests/golden/` 冻结 v0.3.3 的 Canvas/Mermaid 字节，`test_golden.py` 校验 compat 逐字节一致；`test_layout_invariants.py` 覆盖增高、尺寸驱动间距、矩阵自适应、pinned/strict/manual、环图阈值，以及固定种子随机图（1/10/60 节点）的无重叠、bounds 包含、确定性。测试总数 93 → 149。
- **样例再生**：`samples/*/outputs` 按新默认重新生成（spring-mvc 的边侧因平行边旋转而变化；linux-roadmap 导图与 swot 矩阵默认观感不变）。重新渲染会覆盖在 Obsidian 里手工调整过的 `.canvas`。

推迟到后续版本（本轮仅记录决策，不实现）：M4 思维导图 balanced/density 与格式能力降级（#6/#8/#9，含 flowchart/matrix 的 Mermaid 丢 description）；M5 reconcile/配置统一/注册表实例化/并发护栏/缓存（#10–#14）；M6 多图拼接（#15）。已拍板：配置文件用 TOML（需 `tomli` 条件依赖，requires-python 3.10）；CLI 缓存默认开启、HTTP 默认关闭。

## 0.3.3 - Review Fixes

对 0.3.2 复审报告的逐条修复：把「校验器允许、渲染器处理不了」的缺口补齐，并加固提取、合并、批处理与 HTTP 边界。

- **空坐标崩溃**：视觉模型常把可选字段写成 `null`。`x/y/width/height` 为 `null` 时，`int(None)` 会直接抛 `TypeError`。现在 `int_field()` 把 `null`、`NaN`、`±inf` 一律当作“未提供”并回退默认值；校验器同时改为只接受有限数值，`NaN`/`inf` 在校验阶段就报 `GraphValidationError`。
- **带标签的无向边多出箭头**：`render_mermaid` 此前只看是否存在标签就输出 `-->|"rel"|`，忽略了 `directed: false`，与 `collect_warnings()` 的“无箭头”承诺矛盾。现在无向边输出 `---|"rel"|`。
- **保留字节点 ID**：`end`、`graph`、`subgraph`、`style`、`class`、`click` 是 Mermaid 关键字，裸用会破坏流程图。`_mermaid_ids()` 改为统一加 `n_` 前缀，顺带去掉“数字开头”特判，ID 碰撞哈希逻辑保留。
- **Canvas 色值类型**：JSON Canvas 规范要求颜色是字符串。整型 `color: 3` 不再原样输出为数字，`color: null` 也不再写成 `"color": null`，而是省略字段或回退预设色。
- **格式校验前置**：`DiagramPipeline.run()`、`render_file()` 与 `POST /v1/diagrams/convert` 现在先校验 `formats`，传错参数（如 `canvs`）不会先消耗一次计费的视觉模型调用。
- **API Key 泄露**：`PipelineConfig.api_key` 改为 `field(repr=False)`，`repr(config)` 与异常栈不再打印密钥。
- **Authorization 非 ASCII 崩溃**：`secrets.compare_digest` 只接受 ASCII 字符串，非 ASCII 请求头会让鉴权返回 500。比对改为字节级，正常返回 401。
- **ORB 匹配对少于两个邻点**：`knnMatch` 在描述子稀疏时返回单元素列表，原列表推导解包会抛 `ValueError`。抽出 `filter_ratio_matches()`，跳过不足两项的匹配对。
- **提取健壮性**：容忍模型把 JSON 包在 ```json 围栏或前后夹带说明文字（先就地剥离，不额外消耗调用）；首次解析失败时用更严格的系统提示重试一次；HTTP 错误带上响应体摘要，不再被 `raise_for_status()` 丢弃；响应结构异常给出可读报错而非裸 `KeyError`；默认端点指向 `api.openai.com` 且未配 Key 时明确提示 `OPENAI_API_KEY`，不再用 `"ollama"` 占位换来困惑的 401；显式请求了 `kind` 而模型返回其他类型时直接报错。
- **HTTP 状态码语义**：上游提取失败由 422 改为 502，超时为 504，格式/参数错误为 400；未预期异常的 500 响应不再回显 `str(exc)`（原信息可能包含上游地址），改为服务端记录日志。
- **非回环地址保护**：`img2diagram serve` 在未设置 `IMG2DIAGRAM_SERVICE_TOKEN` 时拒绝绑定非 loopback 地址，避免把计费模型变成开放代理。
- **合并模块**：`Image.open` 句柄改为上下文管理；按 EXIF 方向校正；RGBA 透明区域改为合成到白底而不是变黑；`__import__("math")` 换回头部 `import math`。
- **批处理安全**：任务 `id` 拼进输出目录前做路径片段清洗，`../../x` 不再逃出 manifest 目录；重复 `id`、`images` 不是数组、`graph` 不是字符串都会在校验阶段被拒。
- **布局警告**：环状关系图只给了部分坐标时，`collect_warnings()` 用 `all()` 判断导致漏报；现在区分“全部缺坐标（网格回退）”和“部分缺坐标（估算位置可能重叠）”。
- **Canvas 文本转义**：分支卡片文本与矩阵卡片统一 HTML 转义；列表项内的换行折叠为空格，避免破坏 Markdown 列表结构。
- **CLI 收敛**：`cli.py` 不再重复实现提取/渲染/合并，改为薄封装 `DiagramPipeline`；`_slug` 与流水线共用 `slugify()`（此前 CLI 少剔除 `._`，同名标题落盘不一致）；`--format` 不再写死 choices，进程内注册的自定义 renderer 也可用；CLI 合并图路径统一为 `{output_dir}/_work/merged-input.png`，与 API 一致。
- **回归测试**：`tests/test_correctness.py` 与 `tests/test_batch_api.py` 新增 20 项，覆盖空坐标、非有限数、无向标签边、保留字 ID、色值类型、`repr`、格式前置校验、非 ASCII 鉴权、上游 502、批处理路径穿越与重复 ID、ORB 单邻点、JSON 围栏与重试。测试总数 73 → 93。

## 0.3.2 - Correctness & Reliability

纯质量版本：不新增功能模块，只修正确性缺陷、补齐契约校验和回归测试。

- **Mermaid 节点 ID 碰撞**：`node-1` 与 `node_1` 清洗后同名的问题修复。`_mermaid_ids()` 维护 `原始 id → Mermaid id` 映射，冲突时追加原始 id 的短哈希后缀，节点声明与连线统一走映射。
- **Canvas 无向边**：JSON Canvas 的 `toEnd` 默认是 `arrow`，此前 `directed: false` 的边仍带箭头。现在显式写 `toEnd: "none"`，有向边显式写 `toEnd: "arrow"`。
- **环状关系图布局**：拓扑分层无法表达环。新增 `layout.py`：无环图继续按拓扑分层，有环且无坐标时改用简单网格，有坐标时优先用坐标；连线附着方向一律按最终几何计算，不再只看拓扑层级。
- **Schema 契约统一**：`validate_graph()` 现在强制 `schema_version == "1.0"` 与非空 `title`，并校验 `order`（整数）、坐标/尺寸（数值且宽高为正）、颜色（Canvas 1–6 或十六进制）、`shape`、`direction`、`directed`、`uncertain` 等字段；`process`/`graph` 必须带 `edges` 数组。类型错误统一抛 `GraphValidationError`，`child_map()` 不再把 `int`/`str` 混排的 `order` 变成 `TypeError`。
- **文本与颜色转义**：Canvas 矩阵卡片标题与条目、Mermaid 标签统一 HTML 转义；Mermaid 含括号类结构字符的思维导图文本自动加引号；非法十六进制颜色在校验阶段拒绝，渲染器另有安全回退。
- **`uncertain` 转警告**：`PipelineResult.warnings` 不再恒为空，`collect_warnings()` 把未确认内容、无向边、环状网格布局等降级信息汇总，CLI 输出 `WARN:` 到 stderr，HTTP 响应新增 `warnings` 字段，批处理报告沿用。
- **图片 MIME**：按 Pillow 解码出的真实格式判断，扩展名与实际内容不一致时不再向模型谎报 MIME。
- **CLI 参数互斥**：`run` 的 `--offset` 与 `--auto-stitch` 放进同一互斥组。
- **HTTP 并发**：`/v1/diagrams/convert` 的同步模型调用改走 `run_in_threadpool`，不阻塞事件循环。
- **Renderer 扩展名冲突**：注册时检测已被占用的输出后缀（`.md`、`.canvas` 等），避免两个 renderer 覆盖同一文件。
- **Schema 随包分发**：`schemas/graph.schema.json` 增加包内副本 `src/img2diagram/schemas/graph.schema.json`，通过 `package-data` 进入 wheel；测试断言两份内容一致，避免漂移。
- **回归测试**：新增 `tests/test_correctness.py`（24 项）、`tests/test_schema_contract.py`（6 项，含与 JSON Schema 的一致性比对）和 `tests/test_docs_consistency.py`（18 项，文档断言门禁），测试总数 25 → 73。
- **文档与代码一致性**：README 的一级主题名与样例 `graph.json` 对齐（`Linux网络编程`、`Linux系统编程` 去掉多余空格）；README/API 的 Python 示例换行转义多写了一个反斜杠，会打印字面量 `\n`，已修正；API.md 更正 merge 的 `offset` 说明（可省略，省略时走 OpenCV 自动对齐）；WORKFLOW 的类型清单补上 `matrix`。
- 版本文档统一：README、GIT-QUICKSTART、INTEGRATION、API 中残留的 `v0.3.0` / `v0.3.1` 引用更新为 `v0.3.2`。

## 0.3.1 - 依赖分层与元数据修正

- `requests` 从必装依赖改为可选 `extract` 额外依赖：只做 Canvas / Mermaid / 自定义 renderer 导出的项目不必再引入 HTTP 客户端。
- `img2diagram.extract` 在缺少 `requests` 时仍可导入；真正调用提取时抛出 `ExtractionError`，消息指明 `pip install 'image-to-diagram-pipeline[extract]'`，不静默降级。
- `pyproject.toml` 元数据改用 PEP 639：`license = "MIT"` + `license-files`，构建后端提升到 `setuptools>=77`，消除 setuptools 弃用告警。
- 新增回归用例：模拟缺少 `requests` 时提取路径给出可操作报错；另加一条 `__version__` 与 `pyproject` 的 `version` 一致性断言，避免发布漂移。
- `ruff check src tests` 全库清零（原 20 条）：`typing.Tuple/Optional` 改内建泛型、`collections.abc` 导入、`__all__` 排序、冗余 `encode("utf-8")`、嵌套 `if` 合并；两处 `except Exception` 属刻意设计（批处理隔离单任务错误、CLI 顶层收敛退出码），保留并标注原因。
- HTTP 服务 `FastAPI(version=...)` 改为引用包内 `__version__`，不再写死；`File(...)` 默认值提到模块级单例，避免参数默认值里做调用。

## 0.3.0 - Integration & Embedding

- 新增公开 Python API：`DiagramPipeline`、`PipelineConfig`、`PipelineResult`、`load_graph`、`save_graph`、`render_graph`、`render_file`、`convert_images`。
- 统一格式参数，支持 `canvas`、`mermaid`、`both` 和注册的自定义 renderer。
- 新增 Renderer Registry：可由下游项目注册自定义文本导出格式。
- 新增可选 FastAPI HTTP 服务：健康检查、graph JSON 渲染、图片上传提取与导出；支持通过环境变量启用 Bearer Token。
- 新增 JSON Batch Manifest：支持 render-only 与 image-to-diagram jobs、失败报告和 continue-on-error。
- 增强输入校验：文件存在性、图片格式可读性、50 MiB 单图限制；HTTP 上传有单文件与总大小限制。
- 视觉提取增加 timeout / TLS verify 配置项。
- 新增 Python、Node.js、PowerShell、GitHub Actions 接入示例与语言无关 Graph JSON Schema。
- 原有 process / mindmap / matrix 数据结构与三个样例保持兼容。

## 0.2.0

- 新增 2×2 matrix / SWOT Schema、Canvas 和 Mermaid 输出。
- 新增 Linux 路线图、Spring MVC 流程图和 SWOT 样例。
