# v1 数据封存

重做决策里有一条是「旧数据清零封存」。这里写清**封存什么、怎么封、以后怎么找回来**。

## 封存对象

| 对象 | 位置 | 说明 |
| --- | --- | --- |
| 旧服务端库 | Compose 卷 `agent_data`（`/data`） | 会话、消息、目标、任务、记忆、日程、审批 |
| 旧执行器卷 | Compose 卷 `executor_data`（`/data`） | 各 task 的工作区文件 |
| 旧配置 | 仓库根 `.env` | 含 API Key，**不进归档**，单独按敏感配置保管 |

## 怎么封

1. 在旧栈还跑得动的时候打一份一致性备份（脚本已在仓库里，先停写入方再归档）：

   ```sh
   ./scripts/backup.sh                      # POSIX
   pwsh -File scripts/backup.ps1            # Windows
   ```

2. 把生成的 `backups/rana-agent-*.tar.gz` 挪出 NAS，放到离线位置。
3. 停掉旧栈，**不再 `docker compose up`**：

   ```sh
   docker compose down
   ```

4. 新系统（`rana/`）只读自己的三个库，文件名和旧库完全不重叠：

   | 用途 | 文件 | 环境变量 |
   | --- | --- | --- |
   | 会话 | `rana.sqlite` | `RANA_DB` |
   | 记忆 | `rana_memory.sqlite` | `RANA_MEMORY_DB` |
   | 任务/日程 | `rana_tasks.sqlite` | `RANA_TASKS_DB` |

## 不做什么

- **不写迁移脚本**：旧会话结构与新 harness 的 turn 结构不同，硬迁等于把旧结构带进新系统（这是当初的决策理由）。
- **不复用旧表**：`rana/` 里没有任何代码打开旧库；旧库只在新系统回滚时才会被重新挂载。
- **不删除旧代码**：`server/`、`executor/` 保持原样冻结，作为回滚依据和行为参照。

## 回滚

```sh
# 恢复旧卷内容后，用固定镜像版本重新拉起旧栈
./scripts/restore.sh backups/rana-agent-YYYYMMDDTHHMMSSZ.tar.gz
docker compose up -d
```

回滚的前提是 `.env` 还在、旧镜像还能拉到。这两样都不在本次封存范围内，需要单独保证。
