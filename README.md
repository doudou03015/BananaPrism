# BananaPrism

[简体中文](#简体中文) | [English](#english)

## 简体中文

BananaPrism 是面向 Windows 的简体中文 AI 图像工作室，可通过 OpenRouter 或
AiHubMix 调用 Gemini 图像模型，完成文生图、局部标注编辑、串行任务队列和自动保存。

当前版本由 `pyproject.toml` 唯一确定，并在构建时同步写入窗口、PE 资源和发布清单。

### 功能

- 两个平台各有三款正式版 Gemini 图像模型；均可选择 1K、2K、4K 和六种宽高比。切换 API 预设时保留所选模型，并显示该平台的名称和发布日期。
- 本地 PNG/JPEG/WEBP/BMP 导入。
- 矩形、笔刷、橡皮擦与轻量撤销；标注颜色可选红、绿、洋红、青、黄，默认红色。
- 编辑请求只发送原图和彩色标注图两张 JPEG 95 网络副本；黑白选区蒙版仅在本地用于生成和校验标注，不上传。透明输入的两张副本会采用完全相同的白色背景合成策略，避免透明像素在 JPEG 化时造成位置或颜色差异。
- 两张网络副本始终使用相同像素尺寸；完整 JSON 超过 16 MiB 时自动按同一比例缩小（包括必要时将极窄边缩到 512 px 以下），避免大图触发 413/502，同时保持标注坐标一致。
- 发送前对原图、彩色标注图、本地蒙版、网络副本策略及最终请求参数进行预检。
- 串行生成队列、失败重试、连续失败三次暂停、请求取消。
- 图片、模型文字说明、日志、保存路径与每日次数面板。
- 多组 OpenRouter/AiHubMix API 预设和受密码保护的控制台；验证后可掩码查看、显隐并复制所选密钥。
- 自动保存图片及 JSON sidecar；API Key 使用 Windows DPAPI CurrentUser 加密。
- 生成和编辑可选择 PNG/JPEG 及 72/96/150/300 DPI，并显示所选 1K/2K/4K 与比例的参考像素尺寸；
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

BananaPrism is a Windows AI image workstation with a Simplified Chinese interface. It connects to Gemini image models through OpenRouter or AiHubMix and provides text-to-image generation, region-guided editing, a serial task queue, and automatic saving.

The application version has a single source of truth in `pyproject.toml`. The build process propagates it to the window title, Windows PE resources, and release manifest.

### Features

- Each provider offers three stable Gemini image models, all with 1K, 2K, 4K and six aspect ratios. Switching presets preserves the selected model and updates its provider-specific name and release date.
- Local PNG/JPEG/WEBP/BMP import.
- Rectangle, brush, eraser, and lightweight undo tools. Annotation colors include red, green, magenta, cyan, and yellow; red is the default.
- Edit requests upload exactly two JPEG 95 network copies: the original image and a colored annotation guide. The binary selection mask remains local for generating and validating the guide and is never uploaded. Transparent inputs use the same white-background compositing policy for both copies.
- Both network copies always have identical pixel dimensions. If the complete JSON request exceeds 16 MiB, both copies are scaled down by the same factor—including below a 512-pixel narrow edge when necessary—to avoid 413/502 failures while preserving annotation coordinates.
- A preflight dialog reviews the original, colored guide, local mask, network-copy policy, and final request parameters before sending.
- Serial generation queue, retry support, automatic pause after three consecutive failures, and request cancellation.
- Image preview, model text response, runtime log, save-path, and daily-count panels.
- Multiple OpenRouter/AiHubMix API presets and a password-protected console. After authentication, the selected key can be viewed in masked form, revealed, and copied.
- Automatic image and JSON sidecar saving. API keys are encrypted with Windows DPAPI CurrentUser.
- PNG/JPEG output and 72/96/150/300 DPI choices for generation and editing, with reference pixel dimensions for the selected 1K/2K/4K size and aspect ratio. These options change only the saved container and DPI metadata; they do not rescale provider-returned pixels. If a container cannot retain the requested DPI, the actual decoded value is recorded in the log and JSON sidecar.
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
