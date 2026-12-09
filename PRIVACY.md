# 本地数据与隐私说明

BananaPrism 不提供自有账户或云同步。发起请求时，提示词和请求参数会发送给当前预设的服务商
（OpenRouter、AiHubMix 或 OpenAI）；所选 API Key 用于向该服务商验证身份。

## 发送给服务商的图片

- **OpenRouter 和 AiHubMix：** Gemini 编辑上传原图和彩色标注图的 JPEG 网络副本；选区蒙版仅在本地使用。
- **OpenAI：** 文生图请求不上传源图。局部蒙版编辑会上传完整的标准化 PNG 源图和同尺寸的 PNG alpha 蒙版，
  选区像素透明，不上传彩色标注图。即使只选中一小块区域，整张源图仍会发送给 OpenAI。

远程处理、数据保留和计费遵循所选服务商的条款；使用 OpenAI 时请参阅 [OpenAI API 数据说明](https://developers.openai.com/api/docs/guides/your-data)。
在应用内取消会终止本地请求，但不能保证服务商停止处理已接收的请求或停止计费。

## 本地保存内容

- 包括 OpenAI 项目 API Key 在内的 API 密钥都使用现有的 Windows DPAPI CurrentUser 加密文件保存，
  不写入普通 JSON、日志或图片 sidecar。
- 通过控制台密码验证后，用户可主动显示或复制所选 API Key；复制内容会进入 Windows
  系统剪贴板，应在使用后用其他内容覆盖。
- 控制台密码只保存不可逆验证数据，首次验证旧格式后提升计算成本。
- 日志和结果文件名可能包含提示词片段；日志也可能包含模型、图片路径和错误信息。写入前会执行凭据脱敏。
- 图片的 JSON sidecar 会保存完整的生成提示词或编辑说明（凭据脱敏后），以及适用时的模型文字回复。

使用共享电脑时，应妥善保护 Windows 账户，并定期清理不再需要的日志、图片和
sidecar。DPAPI 防止其他 Windows 用户或离线复制直接读取密钥，但无法防御已在同一
Windows 用户权限下运行的恶意程序。
