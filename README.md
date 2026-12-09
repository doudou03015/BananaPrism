# BananaPrism

[简体中文](#简体中文) | [English](#english)

## 简体中文

BananaPrism 是面向 Windows 的简体中文 AI 图像工作室，可通过 OpenRouter 或 AiHubMix 调用 Gemini 图像模型，
也可直连 OpenAI 官方 Images API，支持文生图、局部编辑、串行任务队列和自动保存。

**Windows x64 便携版 1.5.0：** [GitHub 发布页][v150-release] · [下载 ZIP][v150-zip] ·
[ZIP 的 SHA-256][v150-sha-txt] · [解压文件的 SHA-256][v150-sha-json]。完整解压后运行 `BananaPrism.exe`，无需安装。
旧版本可从 [GitHub Releases][releases] 下载。

当前版本由 `pyproject.toml` 唯一确定，并在构建时同步写入窗口、PE 资源和发布清单。

### 功能

- OpenRouter 和 AiHubMix 各有三款正式版 Gemini 图像模型；均可选择 1K、2K、4K 和六种宽高比。在这两个平台间切换预设时保留所选模型，并显示当前平台的名称和发布日期。
- 本地 PNG/JPEG/WEBP/BMP 导入。
- 矩形、笔刷、橡皮擦与轻量撤销；标注颜色可选红、绿、洋红、青、黄，默认红色。
- OpenRouter 和 AiHubMix 的编辑请求只发送原图和彩色标注图两张 JPEG 95 网络副本；黑白选区蒙版仅在本地用于生成和校验标注，不上传。透明输入的两张副本会采用完全相同的白色背景合成策略，避免透明像素在 JPEG 化时造成位置或颜色差异。
- 这两张 JPEG 网络副本始终使用相同像素尺寸；完整 JSON 超过 16 MiB 时自动按同一比例缩小（包括必要时将极窄边缩到 512 px 以下），避免大图触发 413/502，同时保持标注坐标一致。
- 编辑预检展示原图、选区、服务商将收到的图片类型和最终请求参数。
- 串行生成队列、手动重试、连续失败三次暂停、客户端取消请求。
- 图片、模型文字说明、日志、保存路径与每日次数面板。
- 多组 OpenRouter、AiHubMix 和 OpenAI API 预设及受密码保护的控制台；验证后可掩码查看、显隐并复制所选密钥。
- 自动保存图片及 JSON sidecar；API Key 使用 Windows DPAPI CurrentUser 加密。
- 生成和编辑可选择 PNG/JPEG 及 72/96/150/300 DPI，并显示所选尺寸与比例的参考像素尺寸；
  只修改保存容器和 DPI 元数据，不缩放服务商返回的像素。若容器未保留请求 DPI，日志和 JSON sidecar
  会记录真实回读值。
- 模型、尺寸、比例、保存格式、DPI 与标注颜色会自动记住上次选择；队列冻结入队时的参数。
- 图片放大后可在查看模式按住鼠标左键拖动画布。
- OpenRouter 4K 编辑显示上传、服务商生成、结果下载三个阶段，并允许最长 15 分钟后安全超时或手动取消。
- 启动时自动居中并最大化；API 故障区分 HTTP 状态、DNS、TLS、超时和连接错误。
- 单实例运行，避免两个进程并发覆盖设置与凭据。
- 简体中文文案集中在语言目录，可注册其他 locale 并逐项回退中文。

### 模型与发布日期

| AiHubMix 显示名 | OpenRouter 显示名 / 请求 ID | Google 正式发布 | AiHubMix 标注 | OpenRouter 标注 |
|---|---|---|---|---|
| Gemini Nano Banana 3 | `google/gemini-nano-banana-3` | [2026-12-08][g3] | [2026-12-09][ah3] | [2026-12-08][or3] |
| Gemini Nano Banana 2.1 | `google/gemini-nano-banana-2.1` | [2026-10-06][g21] | [2026-10-07][ah21] | [2026-10-06][or21] |
| Gemini 3.1 Flash Image | `google/gemini-3.1-flash-image` | [2026-05-28][gf] | [2026-05-28][ahf] | [2026-06-18][orf] |

日期来自对应的正式版模型页。Google 列是正式发布（GA）日期，另外两列是各平台标注的日期，并非预览版发布日期。AiHubMix 的请求 ID 为表中去掉 `google/` 的部分。

- **AiHubMix：** Nano Banana 3 和 2.1 使用[原生图片接口][ah-images]同步生成和编辑，只返回图片。如果平台返回未完成状态，应用会提示错误，不轮询，也不会自动重发可能计费的请求。3.1 Flash Image 继续使用 Gemini 原生接口，可随图返回文字。
- **AiHubMix 返回 `403 async_not_enabled`？** 这两款 Nano Banana 使用的接口即使同步出图也会创建媒体任务，必须用 **API Key 所属账户**到[异步任务设置][ah-task-settings]开启此功能，再手动重试。改成 `async: false` 不能代替账户授权；已开启仍报错时，请核对当前预设的 Key 属于该账户，再联系 AiHubMix 支持，不要提供密钥。不想开启时，可手动切到 OpenRouter 保留同款模型，或在 AiHubMix 改用走不同接口的 3.1 Flash Image。详见[官方任务权限说明][ah-tasks]。
- **OpenRouter：** 三款模型的 1K/2K 请求使用 Chat Completions，可返回图文；4K 使用[专用图片接口][or-images]，不降分辨率，也不替换为预览版。
- **从旧版本升级：** 原选 3.1 Flash Image 或 Nano Banana 2.1 的继续使用原模型；已移除的选项回到 3.1 Flash Image。预设、API Key 及导出偏好不变。参见 [模型接入与验收](docs/nano-banana-2.1.md)。

### OpenAI Images

在 **控制台 → API 配置 → 添加** 中创建 **OpenAI** 预设，填入从 [OpenAI API Keys][oa-keys] 获取的项目 API Key，再在主界面选用该预设。保存预设不会发起测试请求。请确认项目有权使用所选模型，并在需要时完成 [OpenAI API 组织验证][oa-verify]。API 计费在 OpenAI API 平台单独配置，与 ChatGPT 订阅分开。

| 模型（请求 ID） | 推荐用途 | OpenAI 发布日期 |
|---|---|---|
| [`gpt-image-2.6-flare`][oa-flare] | 默认，适合快速迭代 | [2026-11-04][oa-changelog] |
| [`gpt-image-2.6-sunburst`][oa-sunburst] | 适合细节编辑 | [2026-11-04][oa-changelog] |

两款模型均支持文生图与局部蒙版编辑，直接使用以下固定的官方端点：

- **文生图：** 向 `https://api.openai.com/v1/images/generations` 发送 JSON。
- **局部蒙版编辑：** 向 `https://api.openai.com/v1/images/edits` 发送 `multipart/form-data`，包含提示词、完整的标准化 PNG 源图（小于 50 MB）以及同尺寸的 PNG alpha 蒙版（小于 4 MB）。蒙版中选区像素为透明，不上传彩色标注图。蒙版用于引导编辑，不能保证选区以外的像素不变。

#### 输出尺寸、质量与复杂度

选用 OpenAI 预设后，两款模型在文生图和局部蒙版编辑中共用以下设置。有效选项会显示实际提交的像素宽高（宽 × 高）。OpenRouter 和 AiHubMix 的选项不变。

- **1K：** 保留官方推荐的 1024×1024、1536×1024、1024×1536，另有符合尺寸规则的比例预设。
- **2K：** 在长边不超过 2048 px 的前提下，取能精确保持所选比例的最大有效尺寸。
- **4K：** 在 OpenAI 的边长和总像素上限内，取能精确保持所选比例的最大有效尺寸。例如 16:9 为 3840×2160，9:16 为 2160×3840，1:1 为 2880×2880。
- **自定义：** 直接输入像素宽、高。两边都必须是 16 的正整数倍，且均不超过 3840 px；宽高比须在 1:3 至 3:1 之间，总像素数须在 655,360 至 8,294,400 之间（均含边界）。自定义不限于下列预设比例。

**预设宽高比（宽:高）：** 1:1、3:2、2:3、16:9、9:16、4:3、3:4、5:4、4:5、2:1、1:2、21:9、9:21、3:1、1:3。

- **渲染质量（`quality`）：** `auto`（默认）、`low`、`medium`、`high`、`xhigh`、`max`。
- **规划复杂度（`complexity`）：** `low`、`medium`、`high`（默认）。它控制模型在渲染前用于规划图像的计算量，与渲染质量独立。

两项均作为实际请求字段发送。通用 API 参考中部分描述仍针对旧模型，以上选项以 GPT-Image-2.6 专属规格为准。参见 OpenAI 指南的[尺寸与质量][oa-size-quality]和[图像复杂度][oa-complexity]。

每次 API 调用仍只请求一张静态 PNG。本地 PNG/JPEG 保存和 DPI 选项不改变 API 请求，也不缩放返回的图像；不新增 GIF 等导出格式。OpenAI 结果的 JSON sidecar 另存 `requested_width`、`requested_height`、`requested_quality` 和 `requested_complexity`，与实际结果信息分开。

应用不会自动重试 OpenAI 请求；本构建没有使用真实 OpenAI API 请求进行测试。在客户端取消不保证服务商停止处理或计费。参见 [OpenAI 官方图像生成指南][oa-guide-zh]及[本地数据与隐私说明](<PRIVACY.md>)。

### 开发运行

要求 Windows x64、Python 3.12 或 3.13。

```powershell
python -m pip install -e ".[dev]"
python -m banana_prism
```

测试时使用临时数据目录，禁止读取真实用户设置或发送真实 API 请求：

```powershell
pytest -p no:cacheprovider
```

### 构建

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

输出目录为 `dist\BananaPrism`。便携包未签名；构建脚本会生成 SHA-256 清单。
每次构建还会生成离屏主界面截图并验证便携包启动、版本、单实例锁和隔离设置。

生成结果以“同名结果目录”发布：目录内包含图片与同 stem JSON sidecar；两者先在
隐藏暂存目录完整写入并校验，再一次性发布，避免只留下半份结果。

### 数据位置与旧版迁移

- 新设置：`%APPDATA%\BananaPrism\settings.json`
- 加密凭据：`%APPDATA%\BananaPrism\secrets.v1.dpapi`
- 日志：`%APPDATA%\BananaPrism\logs`
- 默认图片：`%USERPROFILE%\Pictures\BananaPrism`

新版可读取现有设置和加密凭据，缺失的新增字段使用默认值。1.4.0 不识别本版新增的 OpenAI 设置；更早版本也不识别 OpenAI 预设。若以后可能降级（包括回退到 1.4.0），请在升级前备份上述设置和 DPAPI 加密凭据文件。

首次正常启动会检测 `%APPDATA%\NanaBananaStudio\settings.json`。只有在新凭据已加密、
原子写入并成功回读后，才会从旧设置中移除明文 API Key。旧图片和日志不会移动。

### 版本管理

应用遵循 Semantic Versioning：

- `PATCH`：兼容性修复；
- `MINOR`：向后兼容的新功能；
- `MAJOR`：不兼容的行为或数据格式变化。

版本唯一来源为 `pyproject.toml`，正式发布标签格式为 `vMAJOR.MINOR.PATCH`。

---

## English

BananaPrism is a Windows AI image workstation with a Simplified Chinese interface. It connects to Gemini image models through OpenRouter or AiHubMix, or directly to the official OpenAI Images API. It provides text-to-image generation, region-guided editing, a serial task queue, and automatic saving.

**Windows x64 portable build 1.5.0:** [GitHub release][v150-release] · [Download ZIP][v150-zip] · [ZIP SHA-256][v150-sha-txt] · [Extracted file checksums][v150-sha-json]. Extract the entire archive and run `BananaPrism.exe`; no installation is required. Find older builds under [GitHub Releases][releases].

The application version has a single source of truth in `pyproject.toml`. The build process propagates it to the window title, Windows PE resources, and release manifest.

### Features

- OpenRouter and AiHubMix each offer three stable Gemini image models, all with 1K, 2K, 4K and six aspect ratios. Switching between these providers' presets preserves the selected model and updates its provider-specific name and release date.
- Local PNG/JPEG/WEBP/BMP import.
- Rectangle, brush, eraser, and lightweight undo tools. Annotation colors include red, green, magenta, cyan, and yellow; red is the default.
- OpenRouter and AiHubMix edit requests upload exactly two JPEG 95 network copies: the original image and a colored annotation guide. The binary selection mask stays local for generating and validating the guide. Transparent inputs use the same white-background compositing policy for both copies.
- Both JPEG copies always have identical pixel dimensions. If the complete JSON request exceeds 16 MiB, both copies are scaled down by the same factor—including below a 512-pixel narrow edge when necessary—to avoid 413/502 failures while preserving annotation coordinates.
- A preflight dialog reviews the original, selection, images the provider will receive, and final request parameters before sending an edit.
- Serial generation queue, manual retries, automatic pause after three consecutive failures, and client-side request cancellation.
- Image preview, model text response, runtime log, save-path, and daily-count panels.
- Multiple OpenRouter, AiHubMix, and OpenAI API presets and a password-protected console. After authentication, the selected key can be viewed in masked form, revealed, and copied.
- Automatic image and JSON sidecar saving. API keys are encrypted with Windows DPAPI CurrentUser.
- PNG/JPEG output and 72/96/150/300 DPI choices for generation and editing, with reference pixel dimensions for the selected size and aspect ratio. These options change only the saved container and DPI metadata; they do not rescale provider-returned pixels. If a container cannot retain the requested DPI, the actual decoded value is recorded in the log and JSON sidecar.
- The last model, size, ratio, output format, DPI, and annotation color are restored automatically. Queue items freeze their parameters when added.
- When an image is zoomed in, hold the left mouse button in view mode to pan the canvas.
- OpenRouter 4K editing reports upload, provider processing, and download phases, with safe cancellation or a maximum 15-minute timeout.
- The main window starts centered and maximized. API diagnostics distinguish HTTP status errors, DNS failures, TLS failures, timeouts, and connection errors.
- Single-instance operation prevents concurrent processes from overwriting settings or credentials.
- Simplified Chinese strings are centralized in the locale catalog, with registration and per-key fallback support for future languages.

### Models and release dates

| AiHubMix display name | OpenRouter display name / request ID | Google GA | AiHubMix listed date | OpenRouter listed date |
|---|---|---|---|---|
| Gemini Nano Banana 3 | `google/gemini-nano-banana-3` | [2026-12-08][g3] | [2026-12-09][ah3] | [2026-12-08][or3] |
| Gemini Nano Banana 2.1 | `google/gemini-nano-banana-2.1` | [2026-10-06][g21] | [2026-10-07][ah21] | [2026-10-06][or21] |
| Gemini 3.1 Flash Image | `google/gemini-3.1-flash-image` | [2026-05-28][gf] | [2026-05-28][ahf] | [2026-06-18][orf] |

Dates link to the stable model records. Google GA means general availability; the other two columns are the dates published by each platform. None is a preview release date. AiHubMix request IDs omit the `google/` prefix.

- **AiHubMix:** Nano Banana 3 and 2.1 use the [native image endpoint][ah-images] for synchronous generation and editing and return images only. If the platform returns an unfinished task, the app reports it without polling or automatically resubmitting a potentially billable request. Flash Image keeps the native Gemini endpoint, which can return accompanying text.
- **AiHubMix `403 async_not_enabled`:** Even synchronous calls to this endpoint create media tasks. Sign in to the account that owns the preset's API key, enable the feature in [task settings][ah-task-settings], then retry manually. `async: false` does not grant account access. If it is already enabled, verify which account owns the key and contact AiHubMix support without sharing the key. Alternatively, select OpenRouter to keep the same model, or select 3.1 Flash Image on AiHubMix to use a different model and endpoint. See the [task permission guide][ah-tasks].
- **OpenRouter:** All three models use Chat Completions for 1K/2K (image and text) and the [Images API][or-images] for 4K (image only). No resolution downgrade or preview substitution.
- **Upgrading:** Existing 3.1 Flash Image and Nano Banana 2.1 selections are kept; a removed model falls back to Flash Image. Presets, API keys and export preferences are unchanged.

### OpenAI Images

In **Control Console → API Configuration → Add**, create an **OpenAI** preset with a project API key from [OpenAI API Keys][oa-keys], then select the preset in the main window. Saving a preset does not send a test request. Make sure the project has access to the selected model and complete [OpenAI API organization verification][oa-verify] if required. Set up API billing separately on the OpenAI API platform; it is not part of a ChatGPT subscription.

| Model (request ID) | Suggested use | OpenAI release date |
|---|---|---|
| [`gpt-image-2.6-flare`][oa-flare] | Default; quick iterations | [2026-11-04][oa-changelog] |
| [`gpt-image-2.6-sunburst`][oa-sunburst] | Detailed edits | [2026-11-04][oa-changelog] |

Both models support text-to-image generation and masked editing using these fixed official endpoints:

- **Generation:** JSON to `https://api.openai.com/v1/images/generations`.
- **Masked edit:** `multipart/form-data` to `https://api.openai.com/v1/images/edits`, with the prompt, the complete normalized PNG source (under 50 MB), and a same-size PNG alpha mask (under 4 MB). Selected pixels are transparent in the mask; the colored annotation copy is not uploaded. The mask guides the edit but does not guarantee unchanged pixels outside the selection.

#### Size, quality, and complexity

With an OpenAI preset selected, both models share these settings for generation and masked editing. The app displays the exact requested pixel width and height for valid selections. OpenRouter and AiHubMix options are unchanged.

- **1K:** Keeps the three OpenAI-recommended sizes (1024×1024, 1536×1024, and 1024×1536) and adds valid presets for the other ratios.
- **2K:** Uses the largest valid size that preserves the exact ratio with a long edge of at most 2048 px.
- **4K:** Uses the largest valid size that preserves the exact ratio within OpenAI's edge and total pixel limits. For example: 3840×2160 at 16:9, 2160×3840 at 9:16, and 2880×2880 at 1:1.
- **Custom:** Enter the pixel width and height directly. Both must be positive integer multiples of 16 and at most 3840 px. The width-to-height ratio must be between 1:3 and 3:1, and the total pixel count must be between 655,360 and 8,294,400, inclusive. Custom sizes are not limited to the preset ratios.

**Preset aspect ratios (width:height):** 1:1, 3:2, 2:3, 16:9, 9:16, 4:3, 3:4, 5:4, 4:5, 2:1, 1:2, 21:9, 9:21, 3:1, 1:3.

- **Rendering quality (`quality`):** `auto` (default), `low`, `medium`, `high`, `xhigh`, or `max`.
- **Planning complexity (`complexity`):** `low`, `medium`, or `high` (default). It controls how much computation the model spends planning before rendering, independently of rendering quality.

The app sends both as request fields. These options follow the GPT-Image-2.6 specifications where the generic API reference still describes older models. See OpenAI's [size and quality options][oa-size-quality] and [image complexity][oa-complexity].

Each API call requests one static PNG image. Local PNG/JPEG and DPI options do not change the API request or rescale returned pixels; no formats such as GIF were added. OpenAI result JSON sidecars store `requested_width`, `requested_height`, `requested_quality`, and `requested_complexity` separately from the actual result metadata.

The app does not automatically retry OpenAI requests. This build was not tested with a live OpenAI API call. Canceling locally does not guarantee that provider processing or billing stops. See the [official OpenAI image generation guide][oa-guide] and the [local data and privacy notes](<PRIVACY.md>).

### Development

Requires Windows x64 and Python 3.12 or 3.13.

```powershell
python -m pip install -e ".[dev]"
python -m banana_prism
```

Tests use an isolated temporary data directory and must not read real user settings or send real API requests:

```powershell
pytest -p no:cacheprovider
```

### Build

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

The output directory is `dist\BananaPrism`. The portable build is currently unsigned, and the build script generates a SHA-256 manifest. Each build also captures an offscreen UI screenshot and verifies packaged startup, version metadata, the single-instance lock, and isolated settings.

Each generated result is published as a same-named result directory containing the image and a JSON sidecar with the same stem. Both files are fully written and verified in a hidden staging directory before the directory is atomically published, preventing half-written result pairs.

### Data locations and legacy migration

- Settings: `%APPDATA%\BananaPrism\settings.json`
- Encrypted credentials: `%APPDATA%\BananaPrism\secrets.v1.dpapi`
- Logs: `%APPDATA%\BananaPrism\logs`
- Default image directory: `%USERPROFILE%\Pictures\BananaPrism`

This version reads existing settings and encrypted credentials and uses defaults for missing new fields. Version 1.4.0 does not recognize the new OpenAI settings, and earlier versions do not recognize OpenAI presets. If you may downgrade (including to 1.4.0), back up both the settings and the DPAPI-encrypted credentials files listed above before upgrading.

On the first normal launch, BananaPrism checks `%APPDATA%\NanaBananaStudio\settings.json`. Plaintext API keys are removed from the legacy settings only after the new credentials have been encrypted, atomically written, and successfully read back. Existing images and logs are not moved.

### Versioning

BananaPrism follows Semantic Versioning:

- `PATCH`: backward-compatible fixes;
- `MINOR`: backward-compatible features;
- `MAJOR`: incompatible behavior or data-format changes.

`pyproject.toml` is the only version source. Formal release tags use `vMAJOR.MINOR.PATCH`.

[g3]: https://docs.cloud.google.com/gemini/platform/models/gemini/nano-banana-3
[g21]: https://docs.cloud.google.com/gemini/platform/models/gemini/nano-banana-2-1
[gf]: https://docs.cloud.google.com/gemini/platform/models/gemini/3-1-flash-image
[ah3]: https://aihubmix.com/model/gemini-nano-banana-3/llms.txt
[ah21]: https://aihubmix.com/model/gemini-nano-banana-2.1/llms.txt
[ahf]: https://aihubmix.com/model/gemini-3.1-flash-image/llms.txt
[or3]: https://openrouter.ai/google/gemini-nano-banana-3
[or21]: https://openrouter.ai/google/gemini-nano-banana-2.1
[orf]: https://openrouter.ai/google/gemini-3.1-flash-image
[ah-images]: https://docs.aihubmix.com/cn/api/aihubmix-image-generation.md
[ah-tasks]: https://docs.aihubmix.com/cn/api/async-tasks.md
[ah-task-settings]: https://console.aihubmix.com/async-tasks
[or-images]: https://openrouter.ai/docs/api/api-reference/images/generate-an-image
[releases]: https://github.com/doudou03015/BananaPrism/releases
[v150-release]: https://github.com/doudou03015/BananaPrism/releases/tag/v1.5.0
[v150-zip]: https://github.com/doudou03015/BananaPrism/releases/download/v1.5.0/BananaPrism-1.5.0-windows-x64.zip
[v150-sha-txt]: https://github.com/doudou03015/BananaPrism/releases/download/v1.5.0/SHA256SUMS.txt
[v150-sha-json]: https://github.com/doudou03015/BananaPrism/releases/download/v1.5.0/SHA256SUMS.json
[oa-keys]: https://platform.openai.com/api-keys
[oa-verify]: https://help.openai.com/en/articles/10910291-api-organization-verification
[oa-guide-zh]: https://developers.openai.com/zh-Hans/api/docs/guides/image-generation
[oa-guide]: https://developers.openai.com/api/docs/guides/image-generation
[oa-size-quality]: https://developers.openai.com/api/docs/guides/image-generation#size-and-quality-options
[oa-complexity]: https://developers.openai.com/api/docs/guides/image-generation#set-image-complexity
[oa-flare]: https://developers.openai.com/api/docs/models/gpt-image-2.6-flare
[oa-sunburst]: https://developers.openai.com/api/docs/models/gpt-image-2.6-sunburst
[oa-changelog]: https://developers.openai.com/api/docs/changelog
