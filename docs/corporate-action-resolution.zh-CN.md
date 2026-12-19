# 公司行动经济事件核定

[English](corporate-action-resolution.md) · [文档](README.zh-CN.md)

厂商事件身份不等于经济事件身份。`corporate_actions` 保留全部厂商记录及 payload，计算统一使用经济事件解析器；同一拆股因不同厂商 ID 重复出现时不能连乘两次。这不改变 T 日收盘信号、下一有效交易日开盘成交、成本规则或券商状态。

## 核定契约

按稳定 `instrument_id`、`ex_date` 和行动家族分组。`split`、`reverse_split`、`stock_dividend` 共用 split 家族，现金分红单独分组。单条有效来源无需人工核定；多条拆股来源必须核定，包括比例冲突及表达不同但等价的比例。不同金额/币种的现金分红保持独立累加；相同现金经济字段触发核定，不自动合并。

不可变的 `corporate_action_resolutions` 记录将完整来源指纹绑定到核定经济事件、来源 ID、核定人和证据。每条当前来源必须恰好属于一个经济事件；同日合法独立事件可分别保留。核定可纠正来源经济字段，同时保留原始 payload。不以最小 ID 判定真伪，不删除原始记录。

指纹包含来源身份、经济字段、日期、厂商 ID 与 payload，不包含同步时间，且与来源排序无关。新增别名、payload 修订、经济字段或组成员变化均须重新核定，旧决定不自动继承。相同清单重试幂等；同一指纹不可覆盖为不同核定内容。

同日有冲突的 `stock_dividend` 比例并有现金时，可能代表互斥的投资者选择。此时**两个家族都必须显式核定**，包括单条或金额不同的现金来源。两份 evidence 必须携带完整共同来源的 `joint_source_fingerprint`、`policy: "cash_election"` 和相同的 ISO `policy_authorized_on` 日期。该政策须由用户明确选择，解析器不代替投资者决定；任意一边来源修订均使两份核定失效。清单须包含双方核定，或引用已存在且匹配的另一方。普通拆股与现金同日、但没有冲突股票分红选项时无需联合审核。发行人仅披露近似权益的，证据须保留该精度限制。

复权重建和未复权执行路径的持仓数量调整使用同一解析器。缺少 schema、依赖事件未核定、核定过期或经济字段无效均以结构化错误阻塞。厂商导入保留原始记录并报告待核定组，审核报告不阻断原始同步。这不认证行情就绪：维护流程在复权写入前执行请求范围的核定检查，必需的最终质量门禁提供 `corporate_action_resolution_issues`。未解决组仍阻止 `full` 重建与就绪；经过审阅的 `forward_only` 维护可排除已证明的非依赖项，同时保留来源指纹及失败的 `global_full` 报告，详见[维护校验范围](research-experiments.zh-CN.md#维护校验范围)。

## 已存价格序列的归一化锚

美股价格重建以前复权的最新已存报价为锚，后复权以首条已存、已经除权除息的原始报价为锚（该日 `bwd_factor = 1`）。首个已存日的行动没有前一段已存收益区间，因此不进入两套价格因子。这样首日现金分红不再要求不存在的历史前收盘；这不是把无效因子替换为 1。区间内部的分红仍须有有限、正数的前收盘及正数结果因子。来源保留、经济事件审核与原价持仓数量调整各自独立，规则不变。

此处修正了旧的首日后复权归一化方式。必须重建受影响证券的完整历史：首日行动可能使整段 BA 序列按常数重新缩放。跳过首日价格区间不会改变任何 FA 数值，因此该边界修正不改变基于 FA 的特征、信号或成交。另行核定的行动纠正可能改变 FA，须重建对应完整特征历史。T 日收盘信号和下一有效交易日开盘成交时序不变。

## 上市前多股类事件的适用范围

经审核的历史重组可以不属于当前存储的上市证券范围，而不是一项可执行的同证券拆股。这是独立的结构化处置，不使用 1:1 替代事件，也不允许省略来源。仅当 `evidence.applicability` 恰好包含以下字段时，才接受 `canonical_actions: []`：

```json
{
  "kind": "prelisting_multiclass_recapitalization",
  "source_ids": [1756, 1757],
  "instrument_id": 2725,
  "share_class_figi": "BBG00V4VSCS1",
  "cik": "0001595527",
  "security_class": "A",
  "economic_date": "2020-08-05",
  "listed_from": "2020-08-18",
  "old_shares": "9.72",
  "class_a_shares": "1",
  "class_b_shares": "3",
  "economic_reference": "https://www.sec.gov/Archives/edgar/data/1595527/000110465920090723/tm2026540d1_8k.htm",
  "listing_reference": "https://www.sec.gov/Archives/edgar/data/1595527/000159552722000007/ex44nycr-descriptionofsecu.htm"
}
```

普通核定字段、准确完整的来源指纹、审核人、原因与引用仍必填。两条 SEC 链接还须列入 `evidence.references`。处置必须恰好覆盖全部来源 ID，反向拆股与总股数分量须符合审核的多股类条款。[8 月 5 日发行人文件](https://www.sec.gov/Archives/edgar/data/1595527/000110465920090723/tm2026540d1_8k.htm)区分旧普通股换得的一股 A 与三股非上市 B；[最终证券说明](https://ir.americanstrategicinvestment.com/financial-info/sec-filings/content/0001595527-22-000007/ex44nycr-descriptionofsecu.htm)确认 8 月 18 日仅 A 上市，并记录后续 B 转换。买入上市 A 不会获得旧持有人的 B 权益。

清单预检、应用及每次共享解析器读取，均重新读取实际 FIGI／CIK／股类与首条现存行情。经济日期须早于独立审核的上市日期；厂商来源组必须被标在该上市边界，全部现存行情不得早于该边界。不把厂商 `instruments.listed_at` 当作可信边界；不一致保留为 `master_listed_at_conflict`。来源变化、原来源组移日／消失、身份改变、缺少价格上下文或补入上市前行情均阻断处置。原价执行还须提供完整起止日期，开始早于上市日即拒绝。前复权非依赖过滤不能跳过这些核验。

此处审核的事实是：两个分量都不是首条行情日上市 A 的行动。首条已存报价的归一化不能证明该事实，也不授权省略来源审核或旧持仓保护。完整重建使用上述已存价格锚，保留以后适用行动，前复权价格保持不变。`full` 认证当前存储的上市 Class A 范围内两套价格；`unsupported_legacy` 保留明确的支持范围及上市元数据冲突。Class B 估值、旧持仓、零碎股份现金及持有人专属转换仍需独立经济事件／账本模型。本处置不新增列、不改原始来源、不操作券商，也不自动修改就绪状态。

## 经审核的代码复用与其他证券现金事件

`ticker_reuse_wrong_security` 是第二种窄范围处置，仅适用于明确属于另一 OTC 证券、且发生于代码复用边界之前的现金事件。[Nasdaq 的 MCHB 复用公告](https://www.nasdaqtrader.com/TraderNews.aspx?id=dn2025-25)区分旧 OTC Mechanics Bank 与 2025 年 9 月 2 日开始使用 MCHB 的 HomeStreet Nasdaq 证券；[发行人 SEC 文件](https://www.sec.gov/Archives/edgar/data/1518715/000114036125033560/ef20054890_8k.htm)证明 HomeStreet 至 Mechanics Bancorp 的连续身份。旧银行分派仍作为原始观察保留，不向 HomeStreet 生成事件，不改为零金额，也不按合并换股比例缩放。

保留普通核定字段及 `canonical_actions: []`。`evidence.applicability` 必须恰好为以下结构：

```json
{
  "kind": "ticker_reuse_wrong_security",
  "source_ids": [74533],
  "instrument_id": 2342,
  "share_class_figi": "BBG001V190V6",
  "cik": "0001518715",
  "source_ticker": "MCHB",
  "predecessor_ticker": "HMST",
  "successor_ticker": "MCHB",
  "marketplace_effective_on": "2025-09-02",
  "foreign_security_name": "Mechanics Bank",
  "foreign_market": "OTC",
  "supported_domain": "Nasdaq HomeStreet HMST history followed by Mechanics Bancorp MCHB Class A",
  "reuse_reference": "https://www.nasdaqtrader.com/TraderNews.aspx?id=dn2025-25",
  "merger_reference": "https://www.sec.gov/Archives/edgar/data/1518715/000114036125033560/ef20054890_8k.htm",
  "symbol_history_fingerprint": "<reviewed live primary-interval SHA-256>"
}
```

两条引用还须列入 `evidence.references`；复用引用须为 Nasdaq 数据技术公告，SEC 引用须指向审核的 CIK。全部来源 ID 须各归属处置一次，每条 payload ticker 必须等于 `source_ticker`，所有事件须为复用日期之前的正数 USD 现金分派，完整原始来源指纹须一致。本处置不适用于边界后的 MCHB 分红或其他行动家族。

准备核定前，先单独授权并修复错误的历史 primary 代码区间。每次预检、应用及解析器读取，均检查实际 FIGI、CIK、当前 Nasdaq 代码与所有相关 live primary 区间。必须形成审核的前身／后继链：HMST 覆盖来源日期与已存历史起点，止于复用前一天；后继 MCHB 从边界当日开始且无结束日。逐个事件日的 HMST 及复用当日的 MCHB 必须是唯一 primary，并检查其他证券的同名区间。HomeStreet 仍带有旧 primary MCHB 区间时拒绝核定。`symbol_history_fingerprint(intervals)` 对证券、交易所、代码、币种、含首尾的区间边界与 primary 状态求哈希，不含行 ID 或同步时间。区间修复审阅后，才能使用 `load_applicability_context(connection, resolutions)[instrument_id]["symbol_history_fingerprint"]` 取得审核的实时指纹。来源修订／移日、身份改变、区间变化、缺少范围或别名歧义均阻断执行，需要重新审核。

代码复用审核建立边界后，携带其他证券代码的另一组边界前来源，仍须单独审核，即使只有一条来源或日期早于已存行情。它不能继承原来源组的处置，也不能自动进入执行。真正的前身代码事件与边界后的后继事件，继续使用普通核定规则。

审计通过 `reviewed_out_of_scope` 与 `unsupported_legacy` 保存 `ticker_reuse_wrong_security` 原因及支持的 Nasdaq 历史。完整／前复权准备及原价执行共用解析器；原价执行须提供该历史范围内的完整窗口，不引入旧 OTC 权益。价格重建及完整质量门禁仍是独立必需步骤。此处置不删除、挪动或编辑原始观察。

## 显式安装表结构

本仓库无 Alembic 迁移或启动自动 DDL。新增表不改写厂商记录。使用仓库虚拟环境，并保持两个 Paper scheduler 开关为 false。

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --install-schema
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --install-schema --apply --expected-database hzy
```

首条命令报告数据库、schema、服务器地址/端口及来源/核定行数。确认精确目标后再 apply；apply 要求数据库名匹配且 schema 为 `public`。建表幂等，不删除已有表。先安装表结构，再部署消费核定记录的代码，包括研究预检和行情质量检查。其他环境须替换为审阅过的数据库名。

## 审核与证据清单

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --instrument-id 4611
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --require-resolved
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --manifest reviewed-actions.json
```

以上命令只读。存在未解决组或缺表时，`--require-resolved` 非零退出。审核输出包含疑似/已核定组、完整当前来源与精确指纹。根据输出制作清单并独立核实经济含义，不能仅凭字段匹配认定已获核定。以下仅展示格式，不是实际事件的证据：

```json
{
  "target": {"database": "hzy", "schema": "public", "address": "127.0.0.1", "port": 5432},
  "resolutions": [{
    "instrument_id": 4611,
    "ex_date": "2025-06-02",
    "action_family": "split",
    "source_fingerprint": "<exact fingerprint from audit>",
    "canonical_actions": [{
      "source_ids": [293, 297], "action_type": "reverse_split",
      "split_from": "100", "split_to": "1", "currency": "USD"
    }],
    "reviewed_by": "<reviewer>",
    "evidence": {"reason": "<economic interpretation>", "references": ["<verified issuer filing or retained evidence>"]}
  }]
}
```

现金事件使用 `cash_amount` 代替拆股字段，金额/比例使用十进制字符串。独立事件分别列为 canonical action，来源 ID 不得重叠。清单须匹配真实目标和当前完整来源组。

## 受控应用与重建

应用前记录限定证券完整历史影响，确认没有活动回测/研究/扫描，并备份受影响行情表及已有核定记录。工具的定向 JSON 备份不能代替行情数据备份。

在现有官方 `MaintenanceWindow` 及其子进程 owner token 内执行：

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/resolve_corporate_actions.py --manifest reviewed-actions.json --apply --expected-database hzy --backup action-resolution-before.json
```

apply 检查真实维护 owner，锁定来源与核定表，重新校验全部指纹，创建不覆盖文件、权限 0600 的备份，并在单一事务内仅插入新核定记录。相同重试报告 `already_applied`，须使用新的备份文件名；校验失败回滚数据库写入。此命令不自行发布行情就绪或结束维护。

对受影响证券，在同一维护窗口复用现有工具：

```bash
PYTHONPATH=backend:. .venv/bin/python backend/utils/backfill_adjusted_prices.py --instrument-id 4611 --dry-run
PYTHONPATH=backend:. .venv/bin/python backend/utils/backfill_adjusted_prices.py --instrument-id 4611
PYTHONPATH=backend:. .venv/bin/python backend/utils/backfill_daily_features.py --instrument-id 4611 --market US --repair-stale
PYTHONPATH=backend:. .venv/bin/python backend/utils/check_market_data_quality.py --market US --strict --json
```

通过重复 `--instrument-id` 限定多个证券。复权始终比较完整历史，包含导入窗口之外日期；特征修复按复权行情变化的证券重建完整历史。非有限或零复权价格直接失败，不裁剪数值；合法高有限价格不自动判为重复事件。

使用既有维护协调器失效派生缓存/物化，仅在声明范围的质量门禁通过后完成维护。只有 `full` 完成可发布 Signal ready 会话，`forward_only` 不发布。WARN 与 critical 失败分开呈现，失败保持维护阻塞。评估回滚应先恢复到隔离数据库，不得清空或删除原始表。保留旧冻结研究快照作为证据，使用修复后的新快照重试研究。
