# 研究运行维护

[English](research-operations.md) | [文档索引](README.zh-CN.md)

## Schema 与启动

仓库没有 Alembic 工作流。`research_schema.py` 默认打印脱敏数据库目标和缺失表；`--sql` 输出仓库中的 `research_topics.sql`。仅在显式 `--apply` 时增量创建八张研究表及已批准方案不可变触发器，不删除字段或用户数据。SQL 文件刻意不使用 `create_` 前缀，Docker schema bootstrap 不会自动执行。

新数据库先初始化 Quant 基础表，再安装研究表，并通过单独审阅的 `remove_agentops_schema.sql` 安装 Topic 外键。已有数据库先停止旧研究生产者，让 native 作业安全结束，检查明确关联、备份、定向清理旧记录、创建增量表，最后显式删除旧身份列。启动流程不会执行破坏性改动；删除身份列的脚本会拒绝非空旧实验。

```bash
make research-schema
make research-schema RESEARCH_SCHEMA_ARGS=--sql
# After target/count/backup review:
make research-schema RESEARCH_SCHEMA_ARGS=--apply
# Separately review/apply backend/utils/remove_agentops_schema.sql after retirement.
PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false make dev-backend
make backtest-worker-manager
make research-worker
```

`make dev` 包含 research worker。Docker Compose 使用独立 `research-worker` 服务，启动前需安装 schema。Web 存活不代表 schema 就绪；Topic API 在缺失研究表时返回结构化 503。AI 不可用不影响 Quant 核心功能。不要对同一数据库启动第二个 research worker，PostgreSQL 所有权锁只允许一个 Controller/生产者进程。`RESEARCH_WORKER_CONCURRENCY` 控制试验提交并发（默认 2），native 执行仍由原 backtest worker manager 管理。过期心跳显示不可用；SIGTERM 等待生产者安全退出，持久作业与任务版本支持重启恢复。

信号中心有独立 worker、存储和控制，不纳入研究重启、清理、上下文或证据。本地研究验证始终显式关闭两个 Paper scheduler 开关。

## 定向退役与恢复

已批准的本地清理目标为回环 PostgreSQL 5432、数据库 `hzy`、schema `public`。应用前必须重新核对，不仅凭旧报告推断。独立退役部署名为 `agentops-postgres`，专属卷为 `docker_agentops-postgres-data`。保留 `coding_agent` 源码、Git 历史和凭据。

`retire_agentops.py` 默认只读，输入为经过审阅的 AgentOps 工具结果回测 ID 与证据位置映射，不按策略来源筛选。脚本核对终态、零活动作业、已知外键和精确影响行数。本次退役要求四张旧实验表均为空，发现新实验行时停止并重新审阅关联。仅锁定受影响 Quant 表，在同一事务内创建/验证压缩恢复备份、检查预检漂移、删除明确关联的明细/回测、清除保留记录的失效来源元数据；通过保留策略和运行的完整行哈希检查非预期变化。

```bash
PYTHONPATH=backend .venv/bin/python backend/utils/retire_agentops.py \
  --database hzy --proof /private/backup/verified-backtest-ids.json \
  --manifest /private/backup/quant-delete-manifest.json
# After review, repeat the exact command with:
# --apply --backup-dir /private/backup
PYTHONPATH=backend .venv/bin/python backend/utils/restore_agentops_backup.py \
  --database quant_ai_retirement_restore_test --backup-dir /private/backup
# Restore is also dry-run unless --apply is supplied.
```

备份包含 SHA-256 清单和完整影响行，包括回测明细，以及恢复所需的保留策略/运行元数据。先在使用保存 schema 初始化的独立本地数据库中验证恢复，再应用实际目标。恢复工具检查校验和、表/列身份及明确本地数据库，不重置 schema；恢复目标需有匹配 schema 和共享依赖。删除特定已停止 AgentOps 容器和专属卷前，保留其逻辑备份与数据卷备份。逐个清理运行目录前核对 workspace manifest、文件归属及软链接；不跟随软链接、不删除源码目录、不批量扫 Docker 卷、不操作远程 PR。归属未确认时停止该部分清理。

## 验证

集成测试要求精确的可丢弃本地数据库名和显式环境变量，运行前安装基础/增量 schema。测试创建合成研究记录，验证并发幂等、审批、提交和 AI 回写，再通过真实 STDIO 客户端调用已安装 native 引擎，不访问数据供应商或券商 API。

```bash
PYTHONPATH=backend:. .venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
RESEARCH_TEST_DATABASE_URL=postgresql+psycopg://localhost:5432/quant_ai_research_test \
  PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_postgres
DATABASE_URL=postgresql+psycopg://localhost:5432/quant_ai_research_test RUN_RESEARCH_STDIO_TEST=1 \
  PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_stdio
```

按根 README 执行前端测试、lint 和隔离 production build。使用实际浏览器验证中英文、审批、等待/受阻状态、证据、来源失效和窄屏。验证日志、删除及恢复清单放在 Git 外。参见[研究行为](research-experiments.zh-CN.md)和 [MCP profile](quant-mcp.zh-CN.md)。
