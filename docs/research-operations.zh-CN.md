# 研究运行维护

[English](research-operations.md) | [文档索引](README.zh-CN.md)

## Schema 与启动

仓库没有 Alembic 工作流。`research_schema.py` 默认打印脱敏数据库目标和缺失表，`--sql` 输出仓库中的 `research_topics.sql`。仅在显式 `--apply` 时创建缺失表及已批准方案不可变触发器，不删除字段或用户数据。Docker 初始化不会自动执行这个文件。

部署[策略版本](strategy-versions.zh-CN.md)与[证据留存](research-experiments.zh-CN.md)前，先确认策略、运行及实验基础表已存在。启用新版 API 前审阅新增的 `strategy_version_events` 和 `research_retention`。这两张表不会回填历史算法或授予审批。授权执行前停止写入与 worker，确认本机目标及行数影响，私密备份配套的数据库、回放档案和冻结研究文件。在隔离副本演练恢复。回退时恢复同批数据库和文件。

在仓库根目录设置 `PYTHONPATH=backend`，运行 `python -m backend.utils.preview_replay_retention` 盘点原生回放档案。所有现存运行和回放报告均保护其清单与共享文件。清单仅列出无引用文件摘要及字节数。排队、运行或待评审任务会阻断报告。依赖缺失时先恢复再评估。此命令没有删除模式。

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

`make dev` 包含 research worker。Docker Compose 使用独立 `research-worker` 服务，启动前需安装 schema。Web 存活不代表 schema 就绪；Topic API 在缺失研究表时返回结构化 503。AI 不可用不影响 Quant 核心功能。不要对同一数据库启动第二个 research worker，PostgreSQL 所有权锁只允许一个 Controller/生产者进程。`RESEARCH_WORKER_CONCURRENCY` 控制试验提交并发（默认 2），native 执行仍由原 backtest worker manager 管理。SIGTERM 等待生产者安全退出，持久作业与任务版本支持重启恢复。更新执行代码时，先停止新增派发，等待活动作业提交，确认持久回测队列没有 queued/running 作业，再等待按需回测 worker 及其进程池退出后恢复生产者。一个进程池会服务多个作业，新 job ID 不代表加载了新代码；需核对新 worker 身份与保存的输出，不通过重跑完成任务或修改尝试计数部署代码。

控制器每次仅在线程中运行一个 tick，线程独立持有数据库会话。较长的批准输入复检不再阻塞现有两秒心跳循环或信号研究协程。试验数据准备已由试验 worker 的线程边界承载。退出会等待在途控制器事务结束，不重叠或重放该 tick。

信号中心有独立 worker、存储和控制，不纳入研究重启、清理、上下文或证据。本地研究验证始终显式关闭两个 Paper scheduler 开关。

## 信号计算、runner 升级与恢复

独立信号研究复用现有 research worker 下的持久 `ResearchStep`，不新增信号研究服务，也不依赖信号中心。审批要求本机已有完整日线市场日历（含休市日及实际 UTC 开收盘时间）、日线／特征和无歧义基准身份。平台在观察前冻结数据、算法／参数身份与日历边界；全局封存同时检查预热和已声明辅助上下文。候选不下载行情。

已注册 native 观察要求安装的构建、ABI、内核与算法版本和审批一致。自定义观察还要求产物声明 `capabilities=["observe_market"]` 与 `observation_contract=1`，并使用包含固定 `observe` 操作的受信 runner。旧 runner 缺少该操作时，须为新审批更换镜像，不能修改已冻结 wheel 或 manifest。升级验收使用独立镜像标签，并让执行审批的 backend 与执行研发的 engineering worker 使用同一配置：

```bash
docker build -f backend/engineering.Dockerfile -t quant-engineering-runner:signal-observe .
docker image inspect quant-engineering-runner:signal-observe --format '{{.Id}}'
# 验收时将检查得到的不可变 sha256 摘要设为 QUANT_ENGINEERING_IMAGE。
# 启动受监督服务前，核对测试数据库与隔离 Quant profile：
QUANT_ENGINEERING_IMAGE=sha256:REVIEWED_IMAGE_DIGEST \
  PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false make dev
```

使用批准编译器／wheel 支持的 Linux 架构；在 ARM 宿主上从已有 amd64 镜像派生测试镜像时，应明确指定 `--platform linux/amd64`。`make engineering-image` 构建默认 `quant-engineering-runner:1`，不会自动选择另命名的测试镜像。若 Docker 无法解析标签但能检查本地不可变 image ID，应显式配置该已核验 ID。已有审批仍保留原镜像摘要。受信镜像在构建镜像时安装平台依赖，候选构建／测试／观察容器继续禁网且不能新增依赖。

backend、engineering 与 research worker 的 `QUANT_ENGINEERING_ROOT` 必须一致。其 `signal-studies/{step_id}` 目录保存冻结数组、sidecar、payload 和已发布 `result.json`，应与数据库证据一起保留。候选观察容器仅读取截至 T 的批准前缀，不能读取完整未来标签数据。容器返回后平台校验输出身份并计算标签。发布 JSON 上限为 128 MiB；证据接口核对准确课题／步骤归属、完成状态、已开放窗口、受管路径和 SHA-256，每页最多返回 100 个事件，不返回宿主路径。

每次领取执行预留完整前缀和统计单元预算，派发前记录调用数、推断前记录统计量。恢复仅接受 attempt ID、冻结 payload／数据身份、阶段和窗口全部一致的原子完成回执；否则进入状态不明并保留预留，重启不会自动重放。浏览器显式重试先对账旧容器，将状态不明的上次尝试按全额预留计费，再要求剩余预算能够覆盖新尝试，并保留未开放留出的预留。明确失败保留实际记录用量，取消保留已发布证据。不能删除回执、修改计数或手工重置运行状态绕过对账。扩大范围或预算需要新的批准修订。

定向测试仅使用临时文件和内存数据库，不使用应用数据库、模型或 Docker daemon；显式启用的容器测试会实际构建自定义 native 类别，并在物理前缀上观察和比对：

```bash
PYTHONPATH=backend:. PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false \
  .venv/bin/python -m unittest backend.tests.test_signal_research backend.tests.test_signal_jobs
QUANT_RUN_ENGINEERING_DOCKER=1 QUANT_ENGINEERING_IMAGE=sha256:REVIEWED_IMAGE_DIGEST \
  PYTHONPATH=backend:. PAPER_TRADING_SCHEDULER_ENABLED=false PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false \
  .venv/bin/python -m unittest backend.tests.test_engineering_container.EngineeringContainerAcceptance.test_unregistered_observation_build_and_physical_prefix_parity
```

真实模型验收须另外明确隔离数据库、可用模型／推理配置、已审阅基准 commit 和小规模工程／信号预算，保留日常记录与原 runner 标签。小型合成样本验证模型／构建／观察／证据流程，不证明信号显著性；预期的推断证据不足是有效结果。分别报告模拟测试、已安装 native 计算、真实容器执行与真实模型调用。统计与收益规则见[独立信号研究](research-development.zh-CN.md#独立信号研究)。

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

- [平台 Codex 对话、模型选择与自动分析](codex-chat.zh-CN.md)

## 研究项目结构升级

项目功能新增 `research_projects`、`research_project_summaries`，为课题增加归属与创建上下文，并将聊天配置、调用和事件的 `topic_id` 改为引用会话的 `conversation_id`。会话显式保存唯一的项目或课题归属；调用增加背景与证据清单。摘要版本禁止原地更新，当前摘要通过项目指针选择。没有 Alembic，也不会在启动时修改结构。

```bash
make project-schema                         # 只读：目标、行数、活动调用和预期影响
make project-schema PROJECT_SCHEMA_ARGS=--sql
# 核对备份和恢复演练，停止 Codex worker 及其守护循环后：
make project-schema PROJECT_SCHEMA_ARGS=--apply
```

全新安装先执行已有的 `research-schema` 和 `codex-schema` 流程，再执行 `project-schema`。已有安装使用项目升级工具，不能仅重新执行建表 SQL。`--apply` 在一个事务中锁定相关表及 worker 所有权；活动调用或锁冲突会中止。它可重复执行，保留已有记录、主键、配置、消息、事件和远端 thread ID，不删除课题、行情或回测。结构变更后必须同步运行新 backend 和 Codex worker，旧代码不能继续使用改名前的列。

部署前核对实际数据库和 Schema、相关表行数、研究和 AI 活动、Paper 调度关闭状态，并备份 Schema 与研究／聊天数据。将备份恢复到新建的隔离数据库，按 pre-data、data、post-data 顺序恢复，验证升级两次以及原字段逐项一致；避免循环外键阻止 data-only 恢复。工作台只读 `GET /api/research/projects` 与课题列表应正常返回。数据及身份备份不包含平台登录凭据，必须另外保留现有隔离 `QUANT_CODEX_HOME`。

当前部署目标由 dry-run 输出确定，不从文档推断。部署验收应保存实际目标、备份路径和校验结果。恢复优先在独立数据库还原备份并配合旧代码验证；替换当前数据库前必须重新明确授权，不对原库直接执行破坏性还原。启动验收服务显式设置 `PAPER_TRADING_SCHEDULER_ENABLED=false` 和 `PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false`。

并发验证可使用 `PROJECT_TEST_DATABASE_URL=postgresql+psycopg://localhost:5432/quant_projects_upgrade_<suffix>` 运行 `backend.tests.test_project_postgres`，仅接受本机专用升级测试库。该测试只创建隔离记录，不派发真实 AI。真实 AI 验收必须另外验证项目讨论、课题创建和摘要保存，并确认没有新增实验或回测作业。

## 策略版本与双路径研究升级

完成基础研究、Codex 和项目结构部署后再执行本升级。它新增不可变策略谱系与算法身份、每族唯一当前版本、显式研究类型与基线快照、基线候选标记，以及工程任务、运行产物、验证和成果表。Codex 单次调用超时允许留空，已有超时值保留。数据库触发器保护已批准的工程规格和运行产物内容；产物没有自动有效期，状态仍可修改以明确撤销。

```bash
make research-upgrade RESEARCH_UPGRADE_ARGS=--dry-run
make research-upgrade RESEARCH_UPGRADE_ARGS=--sql
# 核对实际目标和活动后，停止 backend 和 worker 守护循环。
# 将库名、Schema 和新的备份路径替换为已核对的值：
make research-upgrade RESEARCH_UPGRADE_ARGS='--apply --expected-database DB_NAME --expected-schema public --backup /private/backup/research-upgrade.dump'
```

默认和 `--dry-run` 均只读，报告实际服务端／数据库／Schema、受影响行数、待处理或不确定任务、worker 所有权和预期变更。应用时拒绝目标不匹配或活动任务，获取 worker 所有权与表锁，先生成仅当前用户可读的 custom-format `pg_dump`，通过 `pg_restore --list` 校验并写入 SHA-256 JSON 清单，再在事务内执行 DDL。必须安装这两个 PostgreSQL 客户端工具。提交前核对原有表行数，每次应用使用新的备份路径。不删除记录，行情、券商状态和已保存参数保持不变。

首次引入当前标记时，空值填为 `FALSE`，新记录默认也为 `FALSE`。保留已有明确选择、UUID 引用和证据。历史算法身份缺失时保持 `NULL`。历史规则可读，执行需要已知且可用的算法。没有当前版本的家族须先完成正式验证、人工准入和发布。现有研究契约要求课题归属和类型非空，废弃的历史测试研究可按下文显式清理流程处理。

维护的 `research_dual_path.sql` 与 `--sql` 一致，刻意不进入自动建库流程。已有安装使用升级命令，不重新执行建表 SQL。结构升级后同步部署 backend、worker 和前端；没有启动自动迁移，也没有 Alembic。正式部署前在隔离库演练升级和恢复，包括不可变规则触发器及第二次升级。范围备份包含变更表，恢复时使用保留其他基础依赖的隔离副本。保留备份和清单，先用旧代码检查恢复副本，再为替换原库取得明确授权。备份目录校验与行数比较不能替代恢复演练。

`backend.tests.test_research_dual_path_postgres` 仅在 `DATABASE_URL` 与 `RESEARCH_DUAL_PATH_TEST_DATABASE_URL` 同时指向本机已部署结构的 `quant_ai_research_upgrade_<suffix>` 专用库时启用。它追加合成记录，验证 PostgreSQL 触发器和并发版本选择，并执行 13 次真实 native 计算，覆盖基线、候选、holdout、完整验证与幂等采纳。使用单个确定性标的及完整工作日日线／特征，不调用真实 AI、行情供应商或券商。测试不重置或删除数据库；结果证明流程与可复现性，不代表投资表现。

## 课题归属约束与显式测试数据清理

每个课题都有存储归属和研究类型。独立对话使用专属的内部项目。下列历史清理操作与对话导航升级无关。新建 SQL 包含非空约束；现有可丢弃研究工作台通过明确授权的清理命令，在同一事务中删除研究记录并施加两项约束。没有启动迁移、历史课题转换或 Alembic 流程。

```bash
make research-project-reset > /tmp/research-cleanup-manifest.json
# 先停止后端写入及 research/Codex/engineering/backtest worker 的守护进程。
make research-project-reset RESEARCH_PROJECT_RESET_ARGS="--apply --manifest /tmp/research-cleanup-manifest.json --backup /absolute/private/path/research-before-cleanup.dump"
```

默认只读，报告准确数据库/schema、记录 ID/数量及指纹、活动任务和 worker 锁。应用前核对清单及删除范围。执行要求 worker 空闲，获取所有权和表锁，重新核对清单，再生成私有 custom-format 备份、SHA-256 清单，并用 `pg_restore --list` 校验。研究回测复用既有终态删除服务，显式清理交易明细；其他运行、策略、股票池、账号和交易配置比较指纹并保留。原始行情、共享 SR 物化数据、账号/会话文件及已有报告不删除。发现未知外部引用、已采纳策略引用、活动调用或记录变化时停止。失败回滚；重新生成空库预检后再次执行不会额外删除。

备份包含全部受影响表及结构。仅在具备匹配共享依赖的独立数据库中恢复并核验行记录，是否恢复业务库另行决定。保留备份与清单。成功后重启后端和 worker，保持 `PAPER_TRADING_SCHEDULER_ENABLED=false`、`PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false`。创建流程验收使用隔离数据库，避免向已清空的日常工作台留下测试数据。

清理集成测试通过 `RESEARCH_PROJECT_RESET_TEST_DATABASE_URL` 显式选择空的本机 `quant_research_project_reset_*` 数据库，覆盖回滚、保留数据、重复执行及记录变化/引用拒绝。

## 对话研究任务草案升级

在研究、Codex、项目和双路径结构就绪后，显式新增 `research_task_drafts`。草案使用固定的初始会话入口，保存准确入口来源、任务卡修订、生成调用及自动建立课题／首次规划调用的引用。现有聊天表和执行状态不另建一套。没有 Alembic 或启动迁移。

```bash
make research-task-draft-schema
make research-task-draft-schema RESEARCH_TASK_DRAFT_SCHEMA_ARGS=--sql
# 停止空闲 Codex worker 及其守护循环，核对准确数据库和 public schema 后：
make research-task-draft-schema RESEARCH_TASK_DRAFT_SCHEMA_ARGS='--apply --expected-database DB_NAME --backup /private/backup/task-drafts-before.dump'
```

默认只读，报告准确目标、项目／课题／聊天表行数、缺失表及活动调用。应用要求无排队、运行或不确定调用，获取 Codex 所有权锁及项目范围锁，锁定相关表，生成权限 0600 的 custom-format 备份并以 `pg_restore --list` 和 SHA-256 清单核验。事务只新增所需表，提交前检查原行数未变；重复运行不创建额外记录。每次应用使用新的备份路径。恢复先在具备匹配依赖的隔离库验证，不能直接覆盖当前库。

同步部署后端、Codex worker 和前端，保留平台登录目录。开始与聊天写入保留本机会话、CSRF、幂等和归属校验：`POST /api/research/projects/start` 保存首句与草案，任务工作区接口恢复该草案专属对话。受限 AI 调用保存结构化卡片，在目的与对象明确后自动建立课题，不再提供人工 `/confirm` 操作。自动建立课题不批准计算。`research-project-reset` 清单仍包含草案，删除仍须单独授权准确范围。

验收使用独立隔离数据库。仅验证入口的真实模型验收结束于未批准方案，停止 research/engineering/backtest worker，两个 Paper scheduler 开关均为 false；另行批准的工程验收使用前述信号 runner 流程。分别报告真实调用、数据库事务和拦截浏览器夹具结果，不向日常研究库写入验收记录。

可选的入口事务测试使用 `RESEARCH_INTAKE_TEST_DATABASE_URL`，指向具有当前结构的独立本地 `quant_research_chat_*` 数据库。执行 `PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_task_drafts.TaskDraftPostgresTests`，覆盖并发首次发送、不同请求键自动建立课题及排队失败回滚。测试期间关闭该库的 Codex worker，避免合成排队记录调用模型。
## 对话查询与归属升级

1. 先停止相关写入和 worker，关闭两个 Paper 调度开关。运行 `make project-schema` 和 `make research-task-draft-schema` 只读预检。记录实际数据库、schema、现有列、项目、草案、课题、聊天与审批数量，确认活动调用为零。用上文的 `--sql` 命令审阅两个脚本，留意旧版列重命名、约束替换及移除字段。
2. 确认目标与影响并取得部署授权，在隔离库验证备份可恢复后，按项目、任务草案顺序使用上文的显式应用命令。无需重置。没有 Alembic 或启动自动升级。既有项目的 `research_projects.is_independent` 默认为 `false`，草案的 `research_task_drafts.assigned_project_id` 默认为空，外键引用普通项目。建题后以课题归属为准。
3. 重跑预检确认不再缺列，核对记录数及抽样历史和审批。同步发布 API、worker 与前端后再恢复服务。缺列返回 503 和 `research_schema_missing`，页面不会自动建表。提交前出错回滚事务，提交后有问题则停止写入，用已验证的备份和匹配版本的程序恢复。

浏览器会话访问 `GET /api/research/conversations?q=双底&independent_only=true`。可改用 `project_id` 指定项目，两者互斥。归档需显式传 `include_archived=true`。关键词最多 200 字符，分页最多 20 条。最近列表按 `entry_ids=draft:<UUID>&entry_ids=topic:<UUID>` 批量读取，每批最多 20 个，不混用搜索词、非默认状态或偏移。结果的 `current_project_id` 在独立时为 `null`，`intake_project_id` 指向原草案入口，`snippet` 仅用于命中的可见正文。

首发省略 `project_id` 即创建独立对话。继续研究另传 `source_topic_id`，项目内继续时保留同一项目。移动讨论调用 `PATCH /api/research/projects/{project_id}/drafts/{draft_id}/project`，建题后调用 `PATCH /api/research/topics/{topic_id}/project`。两个请求都需要浏览器会话、CSRF 和幂等键，正文传 `previous_project_id`（当前实际归属 ID）和 `project_id`（目标项目 ID）。遇到 409 时先刷新归属，确认项目可用且没有活动调用。

## 对话上下文与可编辑产物

安装当前后端依赖，显式完成上下文升级后，同步部署后端、Codex worker 和前端。新增 `research_context_files`、`research_contexts`、`research_documents`、`research_document_revisions`、`research_turn_artifacts`、`research_approved_contexts` 六张表。文档修订和已批准上下文快照禁止原地更新。既有消息和业务报告保留；升级不清空研究数据，也不在启动时自动执行。仓库没有 Alembic 流程。

```bash
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_schema
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_schema --sql
# 停止后端写入及空闲 Codex/worker 守护进程，核对准确目标和行数。
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_schema --apply --expected-database DB_NAME --backup /private/backup/context-before.dump
```

应用要求匹配已审阅数据库及 `public` schema，存在排队、运行或状态不明的 Codex 调用时拒绝执行，并锁定 worker 所有权及受影响表。增量 DDL 提交前检查原行数不变。每次应用使用新的备份路径。缺少上下文表时返回明确的结构未就绪错误；启动应用不会自动安装。

### 私有存储与备份

`RESEARCH_CONTEXT_FILES_DIR` 指定附件私有目录，默认是仓库下的 `data/research-context`。后端和 Codex worker 使用同一目录，worker 将路径传给受限 MCP 进程。每个隔离验收库使用独立临时目录。上传文件名不决定磁盘路径；UUID 目录存放原文件、解析结果和选中页的渲染图。浏览器预览和下载保留本机会话及 Origin 检查，写入另需 CSRF 和幂等键。有效会话刷新保留临时上传归属。单独上传不会创建项目或调用模型。

升级生成私有 custom-format 数据库备份，用 `pg_restore --list` 核验，并将 SHA-256 清单保存为 `context-before.dump.json`。同时生成 `context-before.dump.files.tar.gz`，只收录数据库记录对应的 UUID 文件目录及内嵌文件／哈希／大小清单。文件备份先核对原文件哈希，再读取归档中的每个原文件，复核哈希和大小。命令结果包含文件备份路径、归档 SHA-256、文件数和原始字节总量；将结果与两份备份一起保留。既有研究清理命令也包含新增表及配套文件备份，磁盘私有文件保留到另行审阅的孤儿清理。

恢复先在具有匹配共享依赖的隔离数据库及独立私有文件目录验证。核对数据库备份清单、文件归档校验值和内嵌原文件哈希后，只恢复预期的 UUID 路径。数据库和文件快照应成对恢复，并检查历史消息引用和产物修订。不要覆盖运行中的目录，也不要解压异常路径。备份不包含账号凭据或隔离的 `QUANT_CODEX_HOME`，账号资料继续按既有账号备份流程单独保留。

### 文件处理限制

| 资源 | 限制与行为 |
|---|---|
| 原始上传 | 单文件 25 MiB；单研究保留的原文件合计 200 MiB，包括已从当前上下文移除的文件 |
| 文档与表格 | PDF 最多 300 页；CSV/XLSX 最多 100 万单元格；XLSX ZIP 解压总量最多 128 MiB、条目最多 10,000 个 |
| 图片 | PNG/JPEG/WebP 静态图片最多 4000 万像素；选中页渲染图长边最多 2048px |
| 模型图片输入 | 每回合最多 8 张选中图片／PDF 页；明确只支持文字的模型拒绝图片输入，未知模态不静默替换模型 |
| 解析进程 | 墙钟／CPU 时间最多 60 秒、内存预算 512 MiB、输出有界；Linux 使用地址空间／数据硬限制，macOS 不支持该限制，父进程每 50ms 检查 RSS 并终止超限进程 |
| 内容读取 | 单次最多 100 行及 64 KiB；选区过大明确报错，不静默截断 |

解析在精简环境、受资源限制的独立子进程执行，不等同于工程研发的 Docker 沙箱。不会执行上传代码、公式、宏或工作簿外部链接。公式单元格使用已保存的缓存值，缺少缓存明确标记缺失。上传扫描 PDF 不自动 OCR，也不调用模型；用户选择页面后才进行视觉阅读。解析失败保留原文件、展示具体原因，并允许显式幂等重试。此流程不涉及回退到宿主执行候选代码。

移除附件只停止后续主动附加，历史消息快照与文档来源继续保留，不会清除远端对话已经见过的内容。外部文件标记为用户提供的参考材料，不作为已验证的平台证据。新增附件不扩大批准的执行对象、数据或预算。用户／AI 编辑产物时生成新修订并拒绝过期基础版本；已批准方案和正式报告继续沿用原修订与审批约束。

### 临时与孤儿文件清理

未绑定上传保留 24 小时；已绑定文件即使从当前上下文移除也继续保留。上传事务回滚或另行授权的研究清理可能留下孤儿 UUID 目录，仅数据库无对应记录且超过 24 小时的目录符合清理条件。该命令不在启动或定时任务中自动运行。

```bash
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_file_cleanup > /tmp/research-files-manifest.json
# 先核对目标数据库、schema、storage_root 及全部过期／孤儿 ID。
PYTHONPATH=backend:. .venv/bin/python -m backend.utils.research_context_file_cleanup --apply --manifest /tmp/research-files-manifest.json --expected-database DB_NAME
```

默认预检不修改记录或文件。应用加锁后重新核对准确目标及 ID／哈希／大小清单，内容变化则停止。先提交数据库删除，再删除物理文件，避免文件系统失败破坏仍保留的数据库引用。残留孤儿文件需要重新生成并审阅清单。已绑定文件、归属未知或身份不安全的目录不会被批量扫除。

### 上下文验收

运行 `PYTHONPATH=backend:. .venv/bin/python -m unittest backend.tests.test_research_context_files backend.tests.test_research_context backend.tests.test_context_chat` 验证文件、上下文与聊天链路。仅将 `RESEARCH_CONTEXT_TEST_DATABASE_URL` 指向专用本机测试／升级库，以执行 PostgreSQL 并发、修订和回滚检查；测试自行创建和清理隔离 schema。真实模型验收使用独立文件目录，最多四次用户触发回合，不批准实验或研发。真实调用与拦截式浏览器夹具分别报告，日常库不留下验收记录。启动验收后端前始终设置 `PAPER_TRADING_SCHEDULER_ENABLED=false`、`PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false`。附件和产物交互详见[研究指南](research-experiments.zh-CN.md)。

## 研究所需的核定行情恢复

重建复权前先使用[公司行动核定流程](corporate-action-resolution.zh-CN.md)。厂商原始记录保留，修正表现为不可变、绑定来源指纹的经济事件核定。每次重新核对实际本机数据库/schema、活动任务、准确证券身份和受影响行数；历史报告不是 apply 清单。保持两个 Paper 开关关闭。先在独立本机数据库安装并验证核定结构、[就绪范围字段](../backend/utils/market_data_readiness_scope.sql)与 [SR 数值域 DDL](../backend/utils/support_resistance_numeric_domain.sql)，保留权限受限的定向备份及哈希。停止写入后先显式安装就绪字段，再启动新版 ORM 消费方或 `MaintenanceWindow`；其余已审阅 DDL 和重建在官方维护窗口内执行。没有 Alembic 或启动自动迁移。考虑恢复原库前，先把备份恢复到隔离数据库演练。

SR 价格、ATR、斜率和事件价格列使用无固定整数位上限的 PostgreSQL `NUMERIC`。持久化仍量化到十位小数，拒绝非有限值、非正价格及顺序错误的几何；审计版本 3 阻止复用旧物化。评分和残差保留原数值域。经核实的极端复权价格能够保存，不截断、不移除证券。

历史美股日历必须来自官方有界日历 API，涵盖临时休市与提前收盘。`backend.utils.signal_market_state.historical_us_calendar(start, end)` 只读取和验证数据；受保护维护流程调用 `sync_us_calendar(database_url, start=start, end=end)` 才写入。必须同时给出两个边界，且处于厂商支持的 1970–2029 年区间。已有 upcoming-holiday 路径不能证明历史会话完整。交易日期使用 `America/New_York`，开收盘时间保留时区。日历请求不会提交或修改券商订单。

复权 dry-run 重算选定证券完整历史，仅报告发生变化的行。现金分派无法产生有限正复权因子时失败，不静默替换成 1。特征重建保留原全历史算法；日志给出预计证券数、输入/输出行数及读取、计算、持久化和总体实测耗时。每个维护子进程输出完成或失败状态与耗时。这些测量不代表已实现增量特征算法。

复权、每日维护和只读质量工具默认使用 `--validation-scope full`。显式 `--validation-scope forward_only` 仅重算前复权 OHLC 与 `fwd_factor`，不修改或认证后复权字段；它使用通用首个观测依赖规则，不按股票代码特判。报告同时展示所选范围状态与原样保留的 `global_full` 结果，包括被排除源行及其来源指纹。将完整的 `check_market_data_quality.py --validation-scope forward_only --json` 输出保存为审计证据；所选范围通过可与 `global_full.status=FAIL` 并存。

维护成功须提供与请求范围匹配的通过报告。单例仅保存紧凑摘要（问题、警告和排除项分别最多 20 条样例，附截断计数）；完整审计输出另行保留。`MaintenanceWindow(database_url, market="US", validation_scope="forward_only").succeed(validation_scope="forward_only", quality_report=report)` 仅在正常排空、锁定和检查后认证该范围，此类运行不会发布 Signal ready。其他工作流继续要求完整门禁。美国历史／flat-file 导入及中国市场导入现在也须通过完整质量检查后才完成维护；仅导入原始行情可能保持阻塞，直到复权和特征修复。任何工具都不手工重置就绪状态绕过失败报告。

受影响复权与特征重建后，失效派生缓存，重新运行正式数据检查、准确研究范围预检及结构完整性检查。区分全库质量问题与经过证明的指定价格口径非依赖项；存在不支持的价格口径时明确披露，不能宣布整库已修复。保留旧失败实验，通过新方案和新冻结输入恢复，同时展示此次分配与课题历次累计次数。保存方案、成功读取页面或旧覆盖日期都不是审批/启动门禁已通过的证据。

若留出步骤在创建任何实验前仅因 `sealed_holdout` 阻塞，修复封存缺陷后可使用浏览器现有 `POST /api/research/topics/{topic_id}/steps/{step_id}/retry` 操作。它要求当前已批准方案、原截止时间未过期且留出预留仍可用；存在技术性试验失败的方案拒绝重试。原错误保留在 `output_manifest.blocked_attempts`，随后由控制器重复正常预检与冠军冻结。此操作不追加预算，也不重试已完成试验。替代方案仍是草稿时，各课题最新已批准方案的封存继续生效；只有新批准方案才能替代旧封存，其他课题的有效封存仍然生效。

## 修正旧版不可用指标

在实现独立反事实模拟前，`delisting_last_close_sensitivity` 为不可用（`null`，原因 `counterfactual_not_simulated`）。native 的退市归零金额不是最后收盘价回收资金后的重投资模拟。此修正不改变交易规则、权益、排名目标或冻结数据身份。

对经审阅、曾保存固定零值的历史运行，使用[限定范围修正工具](../backend/utils/repair_delisting_sensitivity.py)。明确实验及每个已完成回测 ID；失败、运行中或无关回测会被拒绝。默认只读，输出 JSON 即审阅清单：

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_delisting_sensitivity.py --experiment-id EXPERIMENT_UUID --run-id RUN_UUID > reviewed-sensitivity.json
# 审阅准确目标和行数后，使用新的私有备份文件名：
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_delisting_sensitivity.py --manifest reviewed-sensitivity.json --apply --expected-database DB_NAME --backup /private/backup/sensitivity-before.json
```

apply 在行锁内重新核对目标和完整指标值，创建不覆盖旧文件、权限 0600、含完整前后 JSON 与 SHA-256 的备份，再于单一事务修正 run、关联 trial 及相关 candidate 副本。不同非零值或意外的 experiment/round 报告副本会阻止修正。其他指标、排名、参数、原始行情表及失败证据保持不变，不启动计算。发生漂移后须重新生成并审阅 dry-run 清单；成功后再次 dry-run 为零变化。回滚须核对当前 after-hash，仅在经过审阅的事务内恢复记录的 before-metrics；备份不授权删除行或替换整库。

## 冻结支撑／压力审计身份

经审阅、已经完成的 native 研究回测，如果审计元数据误用了实时股票池或整个开发区间，可使用 [repair_frozen_research_identity.py](../backend/utils/repair_frozen_research_identity.py)。工具从现有环境或仓库 `.env` 读取 `DATABASE_URL`；须明确期望数据库、已批准方案、实验及每个受影响回测 ID。默认 dry-run 只读取冻结整数／日期／代码列，不读取价格或封存留出，报告拟修改元数据及全部关联 zone、regime、event 行集哈希。

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_frozen_research_identity.py --expected-database DB_NAME --plan-id PLAN_ID --experiment-id EXPERIMENT_UUID --run-id RUN_UUID --run-id OTHER_RUN_UUID > reviewed-frozen-identity.json
# 排空受影响计算、审阅完整清单后，使用新的私有备份路径：
PYTHONPATH=backend:. .venv/bin/python backend/utils/repair_frozen_research_identity.py --expected-database DB_NAME --manifest reviewed-frozen-identity.json --apply --backup /private/backup/frozen-identity-before.json
```

apply 会拒绝活动计算、外部或未经审阅的关联回测、不一致的冻结哈希／窗口、超出修正范围的审计几何、缓存键冲突及审阅后漂移。它以五秒锁超时锁定受影响元数据／审计表，重验完整清单，创建不覆盖旧文件、权限 0600、含完整 before 行及拟改字段的备份，再仅修正 run／trial 的股票池与缓存元数据、物化身份与覆盖范围。提交前审计行集哈希必须一致；收益、交易、参数、排名及行情数据保持不变。只在计算排空窗口执行，表锁可能暂时阻止其他写入。无需结构变更，也不重算。成功后重新 dry-run 为零变化。恢复时核对备份 SHA-256 和当前拟改字段，再在另行审阅的事务中仅从完整 before 行恢复这些字段，不覆盖其他后续编辑。

## 自动分析 Token 预算结构升级

本次结构变更为 `codex_configurations.max_auto_tokens BIGINT NULL` 及正数约束。已有配置留空，原配置行、消息、方案、行情及回测记录保留。筛选规则与决定写入现有方案和步骤 JSON 字段。仓库没有 Alembic 工作流，启动和页面读取不会自动执行升级。

先停止将部署到该库的 Codex worker，核对脱敏目标、schema、配置行数和缺少字段，再备份配置表及相关聊天记录。默认命令只读，`--sql` 输出所需 SQL：

```bash
PYTHONPATH=backend .venv/bin/python backend/utils/codex_schema.py
PYTHONPATH=backend .venv/bin/python backend/utils/codex_schema.py --sql
```

取得准确数据库目标和预期影响的授权后，使用同一部署入口的 `--apply` 应用。已有聊天库使用 [codex_token_budget.sql](../backend/utils/codex_token_budget.sql) 中的幂等新增列与约束。随后核对字段、约束、已有配置 null 值和隔离测试结果，再启动同步版本的后端、前端与 worker。

恢复时使用部署前的数据与结构备份在隔离数据库演练，再按已核实目标恢复应用和数据库。预算列可以随结构保留；不要删除历史用量或将未知值补成零。限额是后续自动派发的准入检查，正在运行的回合仍可完成并产生超额。参见[平台聊天](codex-chat.zh-CN.md)。

## 项目中心与知识库升级

[项目中心](project-center.zh-CN.md)新增版本关联、Portfolio 项目归属与 draft，以及独立知识持久化。先使用 `make project-center-schema` 只读核对准确数据库、schema、端口及行数，再审阅 `make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--sql`。停止相关 worker，完成备份与恢复验证并取得本次结构升级授权后，才执行 `make project-center-schema PROJECT_CENTER_SCHEMA_ARGS=--apply`。`DATABASE_URL` 是此命令的连接来源。静态 SQL 为 [project_center.sql](../backend/utils/project_center.sql)。

升级保留旧配置与组合状态，旧项目归属留空，不回填历史收益，不发布私人附件。新建 Portfolio 仅为 draft，其 allocation 为 draft 且关闭自动运行。页面读取不访问券商，激活仍使用明确的独立授权动作。结构不匹配显示需要升级；仓库没有自动启动迁移或 Alembic 流程。恢复先在隔离库验证备份，不通过删除原始行情或直接改知识正文回滚。
