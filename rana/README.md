# rana —— 重做后的内核

用 OpenAI Agents SDK 作为进程内 harness，替代原来手搓的 `server/personal_agent/services/agent.py`。
旧的 `server/` 冻结保留，验收通过后再删。

## 已对齐的决策（来自拷问）

| 决策 | 结论 |
| --- | --- |
| 接管边界 | 只交会话（SQLiteSession），记忆仍由我们自己的 FTS5 提供 |
| 运行形态 | 进程内 Python 库，不是独立服务 |
| 工具层 | 循环用 SDK，工具执行仍走独立 `executor/` 容器 |
| 权限 | 主 agent 无手，只派活；**不设人工审批**；边界靠容器 + 工作区根目录 + 主 agent 无手 |
| 子 agent | 临时工，`agent.as_tool()`，不带人设与独立记忆 |
| 语音 | 自研，只消费 `rana.events.TurnEvent`，不认 SDK 内部类型 |
| 任务运行时 | `tasks.py` / `scheduler.py` 保留，只换执行体 |
| 契约 | REST/WS 跟随 harness，App 重写 |
| 验收 | 真实多步任务「派活 → 并行 → 汇总」，连续两次不返工 |

## 结构

```
rana/persona.py      常驻人设：配置加载 + 拼进主 agent 指令（子 agent 不注入）
rana/tasks.py        任务运行时：持久队列 + 租约 + 重试 + cron 日程（执行体 = 一次 Turn）
rana/voice.py        语音层：VoiceScript（事件→台词）+ VoiceClient（MiMo ASR/TTS）
rana/memory.py       SQLite FTS5 记忆（trigram + 二元组 LIKE 兜底 + 最近条目补位）
rana/tests/          记忆层的单元测试
rana/events.py        SDK 事件归一化成 TurnEvent
rana/runtime.py       Turn：外层流 + 子 agent 回调合并成一条事件流，支持 cancel
rana/tools/executor.py  6 个工具直达 executor（list/read/write/delete/shell/browse）
rana/demo.py          派活 + 会话持久化（不需要 executor）
rana/demo_executor.py 子 agent 通过 executor 真实读写文件（需要 executor 在跑）
```

## 跑

```sh
# 1) 起本地 executor（另开一个终端）
$env:EXECUTOR_TOKEN='dev-token'; $env:WORKSPACE_ROOT="$PWD\spike\_ws"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir executor --port 8081

# 2) 演示
python -m rana.demo
python -m rana.demo_executor
```

## App（`app/lib/rana/`）

新界面只画契约里存在的东西：**会话 / 任务 / 记忆 / 设置** 四页，没有登录、没有目标、没有审批。

```
app/lib/rana/contract.dart      TurnEvent / VoiceMessage / TaskInfo 模型（未知 kind 一律忽略）
app/lib/rana/rana_client.dart   REST + ChatSocket/VoiceSocket（接口化，便于测试替身）
app/lib/rana/ui/                四个页面 + 按住说话按钮
app/lib/main.dart               入口，直接跑 RanaApp
```

- `app/lib/features/*` 与 `app/lib/app/*` 是**旧界面**，已不被 `main.dart` 引用，验收后删除；
- `features/voice/data/audio_io.dart` 被新语音按钮复用（采集/播放，不含旧协议）；
- Android SDK 许可未接受，`flutter build apk` 会在 Gradle 阶段失败（环境问题）；
  验证编译用 `flutter build bundle`（产出 `build/flutter_assets/kernel_blob.bin`）。

## 部署（NAS / Compose）

新内核以 `rana` 服务进 Compose，和 executor 共用一套网络；旧的 `server` 服务移到 `legacy` profile，
默认不启动。

```sh
cp .env.example .env          # 填 API Key 与 AGENT_EXECUTOR_TOKEN
docker compose up -d --build  # 起 rana + executor
curl --fail http://127.0.0.1:8088/healthz
```

- 容器内固定监听 `8088`，宿主端口由 `.env` 的 `SERVER_PORT` 决定；
- 数据都在卷 `rana_data:/data`（三个 sqlite：会话 / 记忆 / 任务）；
- 需要回滚旧栈：`docker compose --profile legacy up -d server`（见 docs/FREEZE_V1.md）；
- 镜像依赖来自 `pyproject.toml`，`rana/` 直接拷进 `/app` 由 `PYTHONPATH` 解析。
  实测：全新 venv 里 `pip install .` 后 `python -c "import rana.api"` 成功，
  起 uvicorn 后真实跑通一轮对话（173 个事件），说明镜像里的依赖集合是够的。

## 人设（`rana/persona.py`）

`RANA_PERSONA` 指向一个 JSON（示例见 `persona.example.json`），字段只有四个：`name`（必填）、`tone`、`address`、`taboos`，外加 `voice`。

- 只注入**主 agent**，子 agent 恒为中性——执行层掺角色会让工具调用变得不可预测；
- 两条硬规则写死在块里：不编造个人经历、被问「你是 AI 吗」如实承认；
- 存独立配置，**不进记忆库**（记忆只放用户的事实）；
- 读不到或读坏了就当没有，人设是增强项，不该因为它起不来服务；
- `voice` 若存在，会覆盖 TTS 音色。

实测（`spike/test_persona_live.py`，五句问句）：叫小满 ✅、被问 AI 承认 ✅、问「今天做了什么」答「我没有真实生活…不打卡、不吃饭、不摸鱼」✅、派活建文件照旧 ✅、称呼「老板」一致 ✅。

## 对外契约

规范文档：[docs/CONTRACT.md](../docs/CONTRACT.md)；一致性由 `rana/tests/test_contract.py` 守住。

## 接口一览（`rana/api.py`）

```
POST /api/v1/chat          {conversation_id, text} → {reply, events:[TurnEvent…]}
POST /api/v1/voice/turn    {conversation_id, audio_base64, format, sample_rate} → {transcript, reply, utterances[]}
WS   /ws/chat?conversation_id=…   收 {"type":"text","text":…} / {"type":"cancel"}，发 TurnEvent
WS   /ws/voice?conversation_id=…  二进制 PCM16 帧 + {"type":"end"} / {"type":"cancel"}
POST /api/v1/tasks        {prompt, conversation_id?, priority?, max_attempts?, idempotency_key?}
GET  /api/v1/tasks        任务列表（status/result/last_error）
POST /api/v1/tasks/{id}/cancel
POST /api/v1/schedules    {title, prompt, cron, timezone?}
GET  /api/v1/schedules
GET  /healthz
```

- `conversation_id` 就是隔离边界，对应一个 `SQLiteSession`。
- 一条 WS 连接内可连续多轮；同一时刻只跑一轮，后续输入排队。
- `cancel` **必须由读循环直接处理**——放进队列会被“这一轮跑完”之后才读到，等于没打断
  （实测：先排队后处理时，12 秒的工具照跑完；改成读循环内直接 cancel 后，立刻停止）。

## 实测事实（别忘）

- **子 agent 的进度默认不透出**，必须在 `as_tool(on_stream=...)` 上挂回调；`Turn` 已经把两路合并。
- **`cancel()` 是硬中断**：正在跑的工具协程会被当场掐掉（实测 2.64s 掐断一个 4s 的工具）。
  因此写文件要走原子写，长命令交给 executor 并在取消时同步收尾。
- **工具并行执行**：模型在同一轮发出的多个工具调用会并发跑。依赖顺序的调用（先写后读）
  会因此竞争——`write_file` 与 `list_files` 同时发就会读到旧状态。
- **`needs_approval` 在带 `session` 的 `run_streamed` 里会被静默跳过**（实测同一个工具：
  无 session 时 interruptions=1，有 session 时=0 且工具直接执行）。既然已决定不审批，这条记录备查。
- **`shell` 是直接 exec，不经过解释器**：`&&`、`|`、`>`、`$VAR` 都不成立，已在工具层显式拒绝并给出替代建议。
- Windows 上没有 `ls/pwd`，模型会自行退到 `cmd /c dir`；NAS 上与 Compose 里不用管。
- **打断必须一路打到 executor**：断开 HTTP 连接不会停掉容器里的子进程（实测留下孤儿 ping）。
  已加 `POST /api/v1/cancel {task_id}`，`Turn.cancel()` 之后由 API 层触发；Windows 上必须按
  进程树杀（`taskkill /F /T`），否则 `cmd /c …` 的孙进程会残留。
- **`turn_cancelled` 要自己记账**：SDK 的 `streamed` 上没有可靠的 `cancel_requested` 属性
  （实测读取返回 `?`/缺失），`Turn` 内部用标志位判断是否被打断。
- **记忆召回是词面的**：`trigram` 只认 3 字以上连续片段，`饮食禁忌` 召不回 `花生过敏`。
  因此召回 = 整句 + 按标点分段各查一次 + 最近条目补位；同义改写仍靠模型自己判断。
- **别用 PowerShell 的 `Set-Content -Encoding utf8` 改源文件**：会写入 BOM，
  `pyproject.toml` 直接解析失败，`.py` 虽能跑但脏。要么用 `write`/`edit` 工具，要么显式
  用 `UTF8Encoding($false)` 写。
- **TTS 的音频在 `choices[0].delta.audio.data`**（SSE 每行一个 chunk，base64）。只按顶层
  `audio`/`data` 找会拿到 0 字节——实测第一版就是这样静默返回空音频。
- **外层事件的 `text_delta` 不带 agent 名**，只有子 agent 回调带。不做归属追踪的话，
  语音层会把主 agent 的话当成“别人的话”而全部跳过（实测：只念了进度语，没念答案）。
  `Turn` 现在记住当前 agent 名并标注到每个事件上。
- **ASR 只收 wav/mp3**：裸 PCM16 必须先封 WAV 且把 `format` 改成 `wav`，否则 400。
- **语音通道必须单独限长**：同一条回复在聊天里合适、念出来就是折磨。实测同一问题：
  改造前「工作区目前是空的——没有任何文件、子目录或隐藏文件（路径：`F:\dev\…`）。」
  = 537 KB / 11.2 秒，还念了绝对路径；改造后（语音通道 40 字预算 + 台词清洗）三次实测
  14 / 20 / 25 字，音频 4.2 / 5.4 / 6.7 秒（含“好，我去办”这句进度语）。
- **TTS 每条尾部约 0.4 秒静音**，`trim_silence` 会掐掉；两句就省近 1 秒。
- **中文 TTS 语速约 5~6 字/秒**，排时间预算按这个折算。
- **任务 = 一次 Turn**：`TaskRunner` 认领任务后直接跑 harness 会话，产出写回 `tasks.result`。
  实测一条“建文件+确认内容”的任务 15 秒完成，attempts=1。
- **所有会话共用一个 executor 工作区（task_id=`main`）**：沙箱边界是工作区根目录，不是每次对话。
  旧设计是按 task_id 隔离，现在收成一个家目录——个人 agent 只该有一个工作区。
- **幂等靠唯一索引而不是先查后插**：并发投递同一个 key 时先查会漏，直接让 INSERT 撞唯一约束再回读。
