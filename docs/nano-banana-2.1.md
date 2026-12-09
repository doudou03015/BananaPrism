# Nano Banana 3 与 2.1：接入与验收

适用于 BananaPrism 1.3.0。要查看旧版接口，请参阅 [v1.2.0 接入说明](https://github.com/doudou03015/BananaPrism/blob/v1.2.0/docs/nano-banana-2.1.md)。

## 平台与请求

| 平台 | Nano Banana 3 / 2.1 请求 ID | 接口 |
| --- | --- | --- |
| OpenRouter | `google/gemini-nano-banana-3` / `google/gemini-nano-banana-2.1` | 1K/2K 用 Chat Completions；4K 用 Images API |
| AiHubMix | `gemini-nano-banana-3` / `gemini-nano-banana-2.1` | `POST https://aihubmix.com/ai/v1/images/generations`，同步等待图片 |

编辑始终按原图、彩色标注图的顺序发送两张等尺寸 JPEG；黑白选区蒙版不上传。两平台的尺寸与宽高比均使用用户选择的值，不自动降级或改用其他模型。OpenRouter 的 Chat Completions 可以随图返回文字；OpenRouter Images API 和 AiHubMix 图片接口只取图片。AiHubMix 的 3.1 Flash Image 仍使用 Gemini 原生流式接口；解析时忽略 `thought: true` 的草图和中间文字。

## AiHubMix 账户权限

即使请求同步出图，Nano Banana 3 和 2.1 使用的图片接口也需要媒体任务权限。如果看到 `403 async_not_enabled`，使用 **API Key 所属账户**打开 [异步任务设置](https://console.aihubmix.com/async-tasks)，启用后回到应用手动重试一次。应用不会重发之前失败的请求，也不轮询未完成任务。已启用仍报错时，请核对当前预设和密钥所属账户，并联系 AiHubMix 支持；不要发送 API Key。

## 实机验收

1. 选择已配置的预设、目标模型、`1K` 与 `1:1`。发送一次生成请求，确认输出图片可以打开，且与同名 JSON sidecar 一起保存；仅 HTTP 200 或仅文字不代表成功。
2. 如需验证编辑，把图片导入局部编辑，标记一个局部并发送一次，确认输出可打开、修改落在预期区域。需要高分辨率时，再单独验证对应尺寸。
3. 发送前确认平台费用。发生错误时记录平台、模型、尺寸与错误码，不要分享 API Key。

## 官方资料

- [AiHubMix 图片生成接口](https://docs.aihubmix.com/cn/api/aihubmix-image-generation.md) · [媒体任务权限](https://docs.aihubmix.com/cn/api/async-tasks.md)
- [OpenRouter Images API](https://openrouter.ai/docs/api/api-reference/images/generate-an-image)
- [README 中的模型与发布日期](../README.md#模型与发布日期)
