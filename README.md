# 松果CAM 伪装机器人（飞书服务台）

把 **松果CAM / MaixCAM2** 接进飞书，做成一个「真人接管」的团队服务台机器人：群里有人 @机器人，机器人**不自动回答**，只把消息转发给主人；主人亲手回复后，机器人替主人把话**原样**发到原会话。

> 不是 AI 自动答，而是**真人伪装成机器人**：对外看起来像机器人在回，实际是你在打字。

## 板载图形界面（小飞书 + 软键盘）

启动后设备 640×480 触摸屏上直接出现「小飞书」界面，不需要另一台手机/电脑：

- **会话列表**：群里 @机器人 或私聊机器人后出现会话，带未读红点、最后一条消息、AI 代回标记。
- **聊天页**：左右气泡显示收发消息，▲▼ 翻看历史；右上角 `AI 代回 关/开` 按会话切换。
- **软键盘**：点输入框弹出 QWERTY 键盘（大写 / 删除 / 空格 / 123 数字符号页），另有「短语」页常用中文回复。
- **默认真人回复**：你在板子上输入、点发送，内容**原样**以机器人身份发到飞书，不经过模型。
- **AI 代写**：点一下把 AI 草稿填进输入框，仍需你确认后点发送，不会自动发出去。
- **AI 代回**：只有你打开某个会话的开关，之后该会话的新消息才由 AI 自动回复；关掉立刻回到真人回复。
- 无屏幕/驱动时自动退化为无界面常驻；桌面可用 `python3 main.py --preview out_dir` 生成界面截图。

## 应用介绍

- **板载图形界面（默认）**：消息进入板子上的「小飞书」界面，用软键盘亲手回复，原样以机器人身份发出；
- **真人接管（转发到飞书私聊，可选）**：`forward_to_owner: true` 时也会把消息转发到主人飞书私聊；主人直接回复转发的消息，或发 `/我来说 内容`，机器人原样发到原会话并回复原消息。支持转发图片、主人回图片。
- **模式切换**：`/接管 [分钟]` 暂停自动回复（到期自动恢复）、`/交还`、`/穿马甲`（分身口吻自动答）、`/脱马甲`（服务台官方口吻自动答）。
- **飞书会议/日程**：`今天有什么会` / `明天日程` / `本周日程`，读主日历并带会议链接、地点。
- **云文档**：发飞书 docx / wiki 链接 + 问题，自动读原文并总结；电子表格读取首个工作表转 Markdown。
- **主人的 AI 小工具**（只在私聊回你，不发群）：文字问答、图片理解、OCR、来张自拍/看看周围、板子状态、念给我听（VoxCPM → 喇叭 + 音频文件）。
- **二维码配置**：应用包附带 `qr.html`，填 App ID + App Secret 两栏自动生成二维码；设备上运行 `provision.py` 扫一下就把密钥写进 `.env`。
- **稳定性**：message_id 去重、非主人限流、SQLite 上下文、日志文件 + stdout。

## 应用部署方法

### 1. 飞书后台（一次）

1. 飞书开放平台 → 开发者后台 → 创建**企业自建应用** → 开启**机器人**。
2. 权限管理至少开通：

| 权限 | 用途 |
|---|---|
| `im:message` | 读消息 |
| `im:message:send_as_bot` | 以机器人身份发消息 |
| `im:resource` | 下载/上传图片、文件 |
| `im:message.group_at_msg` | 接收群聊 @ 机器人消息 |
| `calendar:calendar:readonly` | 查主日历日程（会议） |
| `docx:document:readonly` | 读云文档原文 |
| `wiki:wiki:readonly` | 解析知识库链接 |
| `sheets:spreadsheet:readonly` | 读电子表格（可选） |

3. 事件与回调 → 订阅方式选**使用长连接接收事件**（保存时设备上的程序要在线）。
4. 添加事件 `im.message.receive_v1` → 创建版本 → 发布 → 把机器人拉进测试群。
5. 云文档/知识库/表格：把机器人加为文档协作者。

### 2. 首次运行

本应用是 Python 程序。首次启动会把依赖（lark-oapi、requests、PyYAML、python-dotenv、Pillow、tzdata）安装到 `~/.pinecam_feishu_bot/.deps`，**需要联网，约 1-3 分钟**。

运行目录固定为 `~/.pinecam_feishu_bot/`，`.env`、`config.yaml`、`data/`、`logs/` 都在这里，升级应用不会丢配置。

### 3. 写入两个密钥（二维码）

1. 浏览器打开应用包里的 `qr.html`（单文件、离线、手机也能开）。
2. 填入飞书应用的 **App ID** 和 **App Secret**，二维码自动生成。
3. 在设备终端执行（在应用安装目录，通常是 `/maixapp/apps/pinecam_feishu_bot`）：

```bash
cd /maixapp/apps/pinecam_feishu_bot
python3 provision.py            # 打开摄像头，对准二维码扫（默认 40 秒）
# 或：把二维码存成 PNG 后
python3 provision.py --image qr.png
```

扫描成功后自动写入 `~/.pinecam_feishu_bot/.env` 的 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`。也可以手动编辑 `.env` 填写。

### 4. 填写配置并启动

```bash
nano ~/.pinecam_feishu_bot/.env
```

- `OWNER_OPEN_ID`：先留空启动，用你自己的飞书号**私聊机器人**发句话，机器人会回复你的 open_id；填回 `.env` 后重启。
- `MODEL_API_BASE`、`MODEL_API_KEY`、`MODEL_TEXT`、`MODEL_VLM`、`MODEL_OCR`、`MODEL_TTS`：面壁 MAP API（platform.modelbest.cn 控制台），接口 OpenAI 兼容，模型名以控制台实际可用的为准。

启动：

```bash
python3 main.py
```

也可以从 MaixHub 应用商店点「启动」。查看日志：`tail -f ~/.pinecam_feishu_bot/logs/bot.log`。

## 应用使用方法

### 真人接管流程

1. 群成员 @机器人：`明天下午三点开会吗？`
2. 机器人不回复群，只私聊转发给主人（含会话 ID、发送者、内容，图片也会转发）。
3. 主人**直接回复那条转发消息**：`开，三点见`
4. 机器人以自己账号在群里回复原消息：`开，三点见`（原文，不改写），并私聊回主人 `✓ 已发到 oc_xxx`。

### 主人指令（仅 OWNER_OPEN_ID 有效）

| 指令 / 操作 | 作用 |
|---|---|
| 回复机器人转发的消息 | 你打的字原样发到原会话 |
| 回复转发消息时发图片 | 图片发到原会话 |
| `/我来说 内容` | 原样发到当前目标会话（不过模型） |
| `/去 oc_xxx` | 切换目标会话；不带参数查看当前目标 |
| `/群` | 列出最近活跃会话（chat_id + 最后一条消息） |
| `/接管 [分钟]` | 暂停该会话自动回复，改真人接管（默认 30 分钟，到期恢复） |
| `/交还` | 结束接管，恢复之前的自动回复模式 |
| `/穿马甲`（或 `/自动`） | 切到分身口吻自动回复（`config.yaml` 的 `persona`） |
| `/脱马甲` | 切到服务台官方口吻自动回复（`official_persona`） |
| 私聊直接发文字/图片/文档链接 | 主人的 AI 私人助理，只回私聊、不发群 |

> 指令在群里由主人发出时作用于当前群；私聊里作用于 `/去` 指定的群，没指定就用最近转发过消息的会话。

### 主人私聊 AI 小工具示例

- `状态` → 内存、磁盘、负载、温度、Wi-Fi/IP、运行时长
- `来张自拍` / `看看周围` → 板载摄像头抓帧 → VLM 描述 → 回文字 + 图片
- `明天有什么会` / `本周日程` → 主日历日程（带会议链接）
- `总结一下 https://xxx.feishu.cn/docx/xxx` → 读云文档并总结
- 发图片 + `读一下这张纸` → OCR 转 Markdown
- `念给我听 今天下午三点开会` → VoxCPM 合成 → 喇叭播放 + 音频文件

## 原理和实现介绍

- **飞书接入**：`lark-oapi` 长连接（WebSocket）接收 `im.message.receive_v1`，不需要公网 IP / 内网穿透；REST 接口用 tenant_access_token 调用。
- **真人接管**：收到消息 → 去重 → 按 `chat_mode`/默认模式判定 → `human` 模式转发给主人并记录 `forward_msg_id → 原会话/原消息` 映射；主人回复转发消息时用 `parent_id` 查映射，调用回复接口原样发出。
- **AI 模式**：`auto` 用分身 `persona`（带 `max_chars`、`banned` 约束，命中重试一次并清理）；`unmasked` 用官方口吻；`/接管` 到期自动恢复之前的模式。
- **模型**：OpenAI 兼容 `/chat/completions`（文本 / VLM / OCR，图片用 base64 data URL）和 `/audio/speech`（VoxCPM），超时 30 秒、失败重试 1 次，记录 token 用量。
- **会议/文档**：主日历 `POST /calendar/v4/calendars/primary` + 事件列表；docx `raw_content`、wiki `get_node`、sheets v3 工作表查询 + v2 范围读取。
- **外设**：摄像头依次尝试 MaixPy → OpenCV → ffmpeg(v4l2)；喇叭依次尝试 aplay → paplay → ffplay → mpv → cvlc。
- **存储**：SQLite（去重、限流、上下文、模式、转发映射、会话列表），WAL 模式。
- **代码结构**：`main.py` 入口与依赖引导；`app.py` 启动；`handlers.py` 业务；`router.py` 路由与指令；`feishu_api.py` REST；`feishu_longconn.py` 长连接；`model_client.py` 模型；`camera.py` / `speaker.py` / `system_status.py`；`provision.py` 扫码写入 `.env`；`qr.html` 二维码工具。

## 注意事项

- 应用包**不包含任何密钥**，需要自备飞书企业自建应用（App ID / App Secret）和面壁 MAP API Key。
- 首次运行需要联网安装依赖；如果设备没有 pip，请先手动 `pip install -r requirements.txt`。
- 群聊里必须 @机器人 才会收到消息；云文档/知识库需把机器人加为协作者。
- 默认 `mode: human`（真人接管）。AI 自动回复只在你发 `/穿马甲`、`/脱马甲` 或 `/交还` 后启用。
- 机器人是真人接管工具：不冒充他人做承诺、不伪造身份骗人，仅用于团队内部服务台场景。
