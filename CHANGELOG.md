# Changelog

本项目遵循 [Semantic Versioning](https://semver.org/)。

## [1.5.0] - 2026-12-09

### Added

- 自上一个 GitHub 版本 v1.3.0 起，新增直连 OpenAI 官方 Images API 的预设，支持文生图和局部蒙版编辑。1.4.0 为本地预览，首次 GitHub 发布包含以下完整的输出参数。
- 选用 OpenAI 预设时，`gpt-image-2.6-flare` 和 `gpt-image-2.6-sunburst` 的文生图、局部蒙版编辑共用 1K、2K、4K 和自定义输出尺寸，三个预设档位均有 15 种宽高比。界面显示确切的请求像素宽高；自定义尺寸按 GPT-Image-2.6 的边长、比例和总像素数限制校验。
- 两种模式均可独立设置渲染质量（`quality`：`auto`／`low`／`medium`／`high`／`xhigh`／`max`，默认 `auto`）和渲染前的规划复杂度（`complexity`：`low`／`medium`／`high`，默认 `high`）。两者都作为实际请求字段发送给 OpenAI。参见官方指南的[尺寸与质量](https://developers.openai.com/api/docs/guides/image-generation#size-and-quality-options)及[图像复杂度](https://developers.openai.com/api/docs/guides/image-generation#set-image-complexity)。
- OpenAI 结果的 JSON sidecar 另存 `requested_width`、`requested_height`、`requested_quality` 和 `requested_complexity`，与实际结果信息分开。

### Changed

- OpenRouter、AiHubMix 的设置和流程不变。OpenAI 仍每次只请求一张 PNG；本地 PNG/JPEG 保存与 DPI 选项不变，不新增 GIF 等导出格式。不会自动重试 OpenAI 请求，本次未使用真实 OpenAI API 进行测试。
- 新版可读取旧版设置，新字段缺失时使用默认值。旧版（含 1.4.0）不识别这些新增选项；如需保留回退能力，请在升级前备份设置和 DPAPI 加密凭据。

## [1.4.0] - Windows x64 本地构建（未在 GitHub 发布）

### Added

- 新增直连 OpenAI 官方 Images API 的预设，使用 OpenAI 项目 API Key。`gpt-image-2.6-flare`（默认，适合快速迭代）和 `gpt-image-2.6-sunburst`（适合细节编辑）均支持文生图和局部蒙版编辑。两款模型于 [2026-11-04](https://developers.openai.com/api/docs/changelog) 发布。
- 文生图以 JSON 请求固定端点 `https://api.openai.com/v1/images/generations`；编辑以 `multipart/form-data` 请求 `https://api.openai.com/v1/images/edits`，发送提示词、完整的标准化 PNG 源图（小于 50 MB）和同尺寸的 PNG alpha 蒙版（小于 4 MB，选区透明），不上传彩色标注图。蒙版不保证选区外像素不变。
- 两种模式在本构建中提供 1024×1024、1536×1024、1024×1536 三种输出尺寸，每次请求一张 PNG，质量设为 `auto`。应用不会自动重试 OpenAI 请求；本构建没有使用真实 OpenAI API 请求进行测试。

### Changed

- OpenRouter 和 AiHubMix 的 Gemini 模型、接口及编辑流程不变；本地 PNG/JPEG 保存与 DPI 选项不变。
- 支持升级旧版应用数据。旧版不识别 OpenAI 预设和相关设置；如需保留回退能力，请在升级前备份设置与加密凭据。

## [1.3.0] - 2026-12-09

### Added

- 新增 Gemini Nano Banana 3；AiHubMix 和 OpenRouter 的模型列表仅保留它、Gemini Nano Banana 2.1 和 Gemini 3.1 Flash Image。模型选择器显示 Google 正式发布日期及当前平台标注的日期。
- AiHubMix 的 Nano Banana 3 和 2.1 使用图片接口同步生成和编辑；界面提供「异步任务」账户权限说明及官方设置入口。

### Changed

- OpenRouter 的三款模型均使用 Chat Completions 处理 1K/2K、Images API 处理 4K。AiHubMix 的 3.1 Flash Image 仍使用 Gemini 原生流式接口。
- 模型偏好以稳定 ID 保存。升级保留 3.1 Flash Image 或 Nano Banana 2.1 的已有选择；已移除模型回到 3.1 Flash Image。预设、密钥与导出偏好不变。

### Fixed

- AiHubMix 返回 `403 async_not_enabled` 时解释如何启用账户权限并手动重试，不自动重发可能计费的请求。
- 修正 PySide6 6.11 下读取网络响应头的方式，避免服务商返回图片下载链接时误报下载失败。

## [1.2.0] - 2026-10-07

### Added

- 新增 Nano Banana 2.1，支持 OpenRouter 和 AiHubMix 的 1K/2K/4K 文生图、局部标注编辑及串行队列。
- 全新配置默认选择 Nano Banana 2.1；模型列表末尾追加新条目，保留原三个模型索引及已有选择，设置格式保持兼容。
- 增加双平台新模型协议、图片解析、配置恢复及队列回归测试，并记录官方接入依据与实机验收步骤。

### Changed

- Nano Banana 2.1 在 OpenRouter 的全部尺寸统一使用官方 Images API，保留旧模型的 1K/2K Chat Completions 与 4K Images API 路由。
- AiHubMix 改用官方稳定域名 `aihubmix.com`；Nano Banana 2.1 使用原生 `generateContent` 非流式接口，保持原有两张 JPEG 编辑参考图与请求体预算。

### Fixed

- 忽略 Gemini 响应中 `thought: true` 的中间图片和文字，防止较大的思考草图覆盖最终成图。
- OpenRouter 自定义 HTTPS 端点按 URL 路径转换 Images API，保留原域名及查询参数，并支持已配置的 Images API 路径。
- 构建在图标生成后记录源码指纹，避免更换工具链后生成资源变化导致发布校验误报。
- 隔离打包时的 DLL 搜索路径，防止电脑上其他软件的 ICU/OpenSSL/CRT 被误打包，造成 Qt 启动失败。

## [1.1.2] - 2026-08-27

### Fixed

- 编辑请求改为仅上传原图和彩色标注图两张 JPEG 95 网络副本，黑白蒙版保留在本地；请求超过 16 MiB 时两图同步等比缩小，避免大型图片触发 OpenRouter HTTP 413/502，并保持标注坐标一致。

## [1.1.1] - 2026-08-27

### Fixed

- 禁止关闭状态的下拉框响应鼠标滚轮，避免鼠标悬停时误改 API 预设、模型、尺寸、输出格式、DPI 或标注颜色；滚轮仍可用于滚动所在页面，展开列表后仍可正常浏览选项。

## [1.1.0] - 2026-08-27

### Added

- 新增 PNG/JPEG 保存格式和 72/96/150/300 DPI 选项，并显示当前尺寸与比例的参考像素尺寸。
- 新增红、绿、洋红、青、黄五种局部编辑标注颜色，默认红色；同时发送黑白选区蒙版以强化位置约束。
- 图片放大后可在查看模式用鼠标左键拖动画布。

### Changed

- 模型、尺寸、比例、输出格式、DPI 和标注颜色均自动保存并在下次启动恢复；队列冻结入队时的输出参数。
- OpenRouter 4K 编辑最长等待时间调整为 15 分钟，并显示上传参考图、服务商生成、接收结果三个阶段。
- 生成与编辑 sidecar 增加请求格式/DPI、实际格式/DPI；编辑 sidecar 增加标注颜色与蒙版格式。

### Fixed

- 修复大型 4K 编辑请求在持续上传或服务商仍生成时被客户端固定 300 秒提前中止的问题。
- 通过同尺寸黑白权威选区蒙版减少 AiHubMix 将彩色标注误当作普通图像内容、忽略局部位置的情况。

## [1.0.2] - 2026-08-27

### Changed

- OpenRouter 4K 使用官方专用 Images API，保留正式模型 ID 与所选比例；1K/2K 继续使用 Chat Completions。
- 1K、2K、4K 生成结果与编辑结果统一尝试写入 300 DPI 元数据，不改变像素尺寸；
  容器不支持时记录真实回读值并提示。

### Fixed

- 修复 `google/gemini-3.1-flash-image` 经 Chat Completions 请求 4K 时被当前后端以 HTTP 400 拒绝的问题。
- 兼容 Images API 的 `data[].b64_json` 响应与两张有序编辑参考图。

## [1.0.1] - 2026-08-27

### Changed

- 主窗口启动时自动居中并最大化，保留位于当前屏幕工作区内的还原位置。
- 通过控制台密码验证后，可对所选预设的 API Key 进行掩码查看、显隐和复制。
- 生成或编辑成功后同步保存同名 JSON sidecar，并在日志中显示其路径；保留旧版核心字段。

### Fixed

- 修复 Qt 将 OpenRouter HTTP 401/402/429/5xx 响应误报为普通网络故障的问题。
- 网络错误现在区分服务商 HTTP 响应、DNS、TLS、超时、拒绝连接和连接中断，并在显示前清洗和脱敏详情。
- 兼容 OpenRouter 在 HTTP 200 响应或 SSE 中返回的嵌入式 provider error，避免误判为文字-only 结果。

## [1.0.0] - 2026-08-26

### Added

- 从 NanaBananaStudio 3.0.0 发布包恢复并重建全部已确认业务功能。
- BananaPrism 新品牌、Windows DPAPI 凭据保护、可取消网络任务和安全队列。
- Python 3.12/3.13 源码、自动化测试及 PyInstaller onedir 构建流程。

### Changed

- 更新 Gemini 图像模型至正式 GA 标识。
- 按模型能力限制输出尺寸；Gemini Native 使用大小写正确的 1K/2K/4K 参数。
- 编辑分辨率与宽高比变为可见的共享设置。
- 标注统一为黄色 PNG，撤销历史改为轻量命令。

### Fixed

- 修复文字-only 响应锁死线程、队列启动竞态和关闭活动线程的问题。
- 修复旧设置静默损坏、API Key 明文、编辑 DPI sidecar 错误与大图撤销内存暴涨。
- 修复队列行移动导致的终态错配，并通过编码回读记录真实 DPI。
- 增加单实例保护，阻止并发覆盖设置和加密凭据。
