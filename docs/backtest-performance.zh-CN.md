# 回测性能与 Worker 运维

[English](backtest-performance.md)

## 批量精确回测与设备核验

[研究实验](research-experiments.zh-CN.md)中的精确模式覆盖美股和 A 股九类策略，适用固定和动态股票池。每项研究只用一个市场。保持原有复权信号、成交价格、拆股调整和费用规则。T 日收盘生成信号，在下一市场交易时段开盘先卖后买，缺开盘价时按原生逻辑跳过。沿用 CPU 的 A 股交易假设，未新增整手、涨跌停排队和差异印花税规则。

`verify` 复用正式任务队列，按实验、样本、窗口和策略分组，上限受 Worker 可用并发数约束。每个账户独立保留资金、仓位、参数、成本和事务。同组逐块核对输入摘要。CPU 维护历史状态、股票池成员、事件日历、公司行动和订单优先级，生成暂算信号与审计账本。CUDA 在交易日和输入分块之间以 FP64 保留现金、按证券编号排序的持仓、成本、最近估值、净值峰值和最大回撤。逐日处理拆股、退市、合并结算及开盘成交费用，再按收盘行情计算市值、净值和回撤。无订单日也估值。收盘价不参与开盘决策。CUDA 每个线程按时间顺序重算一个账户。GPU 核验上一段时，主机可依据原生暂算成交推进下一段。两组暂存缓冲区合计按 64 MiB 估算，每段至少一个交易日。带控制回调的核验账户仍逐段同步执行。每个输入分块的尾段均须核验完毕。新的账户批次重新初始化设备状态。

输入只读且不含冻结支撑阻力几何读取器时，独立的完整 CPU 回测与设备核验可并行执行。可写输入和绑定线程的几何读取器保持串行。各任务线程保留自己的数据库会话和取消检查，释放输入前须等核验结束，取消时也一样。信号、成交、拒单、余额、每日估值和最终账本均须完全一致。需要交叉核验时使用 `{"mode":"exact","backend":"verify"}`。核验会额外回放一次，测速时应同时对照旧版核验和当前纯 CPU 路径。

同一批次在显存中保留一个输入分块的 9 列整数和 35 列双精度数值，含证券标识、日期、OHLCV、ATR、均线、前值、收益率和 Z 分数，每行 352 字节。各账户和结算块共用一份。同一设备实例再次使用同一对只读数组时可直接复用，更换分块或可写数组时重新上传。账户状态跨块延续。只读数组在使用期间须保持不变。显存不足时核验回退到 CPU，不截断股票池或时间窗口。

趋势、均值回归和动量突破由 CUDA 读取当前行情、指标及暂算持仓，判定买卖与持有。岛形反转、双底、头肩底、圆弧底、V 形反转由 CPU 识别形态阶段与结构失效条件，支撑阻力由 CPU 维护区域、合格候选和投影止损位。CUDA 使用这些条件检查退出，以原始分项重新计算强度，按强度和区间标识选择支撑阻力候选。九类策略均在设备上应用事件与股票池限制、最低强度、执行配置排序和证券编号破同分。每个账户、交易日、证券都严格比较方向（含无信号）、强度、是否通过、买入名次、候选序号和排序分。先验证信号，再验证暂算信号产生的订单。任一字段不符时整组沿用独立 CPU 结果。此路径仅用于精确搜索核验，不改变预筛、日线指标入库、模拟交易或订单提交。

离线报告中 `market_bytes` 是当前分块大小，`market_uploads` 和 `market_hits` 是上传和复用次数，`market_ms` 包含准备和传输。`signal_rows` 含无信号行，`signal_blocks` 是核验块数。`signal_ms` 包含回调内的传输和等待，`decision_ms`、`rank_ms` 是其中两段设备计时，均不含主机历史状态构建及账本比较。累计值包含预热，端到端中位数排除预热。`resident_bytes` 只统计账户，`peak_bytes` 包含行情、账户及工作区，显卡整卡占用请查监测 CSV。

原生账本按结果集中分配 JSON 存储空间，同一笔交易的持仓快照共享不可变入场信息。写入数据库前释放核验账本。账户分组受 Worker 并发上限约束，根据可用内存、窗口长度和股票池宽度调整。动态股票池在领取任务时按 5,000 只估算，只用于分批，保留全部证券和候选。离线回放还根据已观察的最大单账户账本文本量调整下一批。两套结果合计按最多 512 MiB 估算，且最多使用预留 8 GiB 后剩余可用内存的一半。实际内存可能超过估算，尤其是单个大型账户。

同批账户共享只读交易日和证券行索引。关闭单场多线程时，混合回放最多用四个账户线程。各任务直接比较原生结果列与独立 CPU 回测账本，避免整批字符串转为 Python 对象。发现差异时逐字段定位。所有任务等整批核对完成后才报告核验结论。冻结支撑阻力缓存的任务单独分组，避免写锁与同批等待互相阻塞。单场手动回测及正式发布保持 CPU。保存级别 `summary`、`trades`、`full` 保持原意。

任务返回的 `exact_execution` 包含 `requested`、`actual`、`accounts`、`reason`，有设备记录时还返回 `orders` 和 `settlement_ms`。后两项为整批累计值，不可按任务相加。`hybrid_verified` 表示同批有待处理订单且完整账本逐字段相等。`archive` 表示复用归档。输入不同、无订单、设备不可用、同批中断或账本差异时显示 `cpu` 及原因。分配或扩充缓冲区前按 2 GiB 或整卡显存的 15% 取较大值预留空间。Windows 同时查询 CUDA 预算和 NVIDIA 驱动 NVML 对同一 PCI 设备报告的整卡空闲显存，以较小值为准。NVML 不可用时核验回退到 CPU。其他应用仍可能在检查后申请显存。仅在当前结算块尚未发出任何计算且工作区显存不足时允许对半拆批一次。发出计算后如失败，丢弃设备批次，避免重复扣款。差异记录首个字段，保留 CPU 结果。原生二进制不符时停止任务。取消和数据门禁仍然有效。使用原有租约恢复及完整输入重算，不复用未核验的中间设备状态。故障时在新方案选择 `cpu`。无需改表或启动交易服务。

### 安装与只读复现

在仓库虚拟环境重建 `python -m pip install --no-build-isolation --no-deps -e backend/native`，待活跃任务结束后重启 API 和回测 Worker。核验环境另装 `python -m pip install -r backend/requirements-gpu.txt`。Windows 下 NVRTC 找不到头文件时使用纯 ASCII 环境路径。设置 `PYTHONPATH` 包含仓库根目录与 `backend`。使用[研究实验指南](research-experiments.zh-CN.md)中的冻结快照，先确认窗口和股票数足够。监控 CSV 必须使用新文件名。

```text
python -m backend.utils.benchmark_monitor exact.csv exact_batch .venv/us25 --symbols 150 --sessions 60 --count 64 --workers 4
python -m backend.utils.benchmark_exact_batch .venv/us25 --symbols 150 --sessions 60 --count 64 --batch-size 16 --block-sessions 1
python -m backend.utils.benchmark_exact_batch .venv/us25 --strategy all --symbols 150 --sessions 60 --count 12 --selection
```

离线工具不写入数据库。CUDA 不可用时直接报错。计时默认预热 2 次、有效重复 5 次，使用 4 个账户线程，每批自适应安排 1 至 128 个账户。CUDA 默认每块最多 16 个交易日，输入较宽时缩短，暂存空间目标为 64 MiB。计时可用 `--batch-size` 固定每批 1 至 10,000 个账户，或用 `--block-sessions` 固定每块 1 至 64 个交易日。设为 1 可复测逐日同步。这两项不改变选拔核对与正式队列配置。固定批量会跳过自适应内存估算，应先从小批量测试。用 `--stress` 切换成本，`--threads` 设置单场线程，`--workers` 设置 1 至 16 个 CPU 账户和账本比较线程，`--streams` 取 1、2、4。`count` 是总负载，`unique` 是去重参数数，重复仅用于压测。`--selection` 独立比较两档成本的全量资格和排名，使用固定模板基线、冻结基准收盘价和正式选择函数，不含归档排除。跨年时分块，否则在窗口中点切分。

`speedup` 为 CPU 与混合回放耗时中位数之比，`verified_speedup` 的分母还包含全量 CPU 对照、差异检测和结果释放。CPU 计时使用原生多账户回放。先用 `--threads 1 --workers 4 --streams 1`，固定总数后调整 `--batch-size`。单场线程数大于 1 时按账户串行回放，避免嵌套并发。分别比较 `median` 下的 `cpu`、`hybrid`、`compare`、`release` 和 `total`，单位为秒。`batch_sizes` 列出每轮有效计时的各批账户数。`peak_ledger_text` 为单份账本存储的 JSON 总字节数峰值。设备计数含预热。`settlement_blocks` 为主机与设备交互的块数，`trading_sessions` 为各账户批次覆盖的交易日数之和。多流或拆批重试可能让一次交互执行多次内核。`resident_bytes` 是末批账户常驻字节数，`peak_bytes` 是该设备实例的账户和工作区分配峰值，`kernel_ms` 不含传输，`settlement_ms` 包含所有交易日的传输和同步。两项加速比均不含正式落库。设备事件耗时可跨流重叠。采样中的 CPU 和显卡利用率为整机和整卡，进程树 RSS 可能重复计算共享内存。只有真实成交、跨窗口一致性及含复核落库的端到端速度均达标，才考虑开启自动路由。

## 成交和核账

单策略卖出按扣除滑点后的股票成交额封顶，实扣多少就记录多少。卖出额 0.25 美元、最低佣金 1 美元时，实收 0.25 美元，净回款为零。并购固定现金部分免佣。[组合回测](portfolio-backtests.zh-CN.md)还支持全额收费、费用应付、部分减仓与内部转仓。期末权益非正时，年化收益不可用。报告按 America/New_York 划分交易日。

股数调整在生效交易日换算持股数量、最近有效估值、形态历史、待执行形态及缺报价沿用值，原始信号保留发出时的单位。头肩底算法第 4 版排除投影价格非正的颈线，绑定旧版本的配置需用现行模板重新创建后运行。SR 压力边界包含相等情形。EA 按每股 210 美元模拟在 2026-08-05 收盘到账，当天开盘不可用。入账日期是基于[交易所公告](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-545)和[交易披露](https://www.sec.gov/Archives/edgar/data/712515/000114036126031415/xslSCHEDULE_13D_X02/primary_doc.xml)的研究约定。

## SR 时序与复测检查

使用动态股票池运行 SR 时，传入快照必须覆盖测试期内解析出的全部证券身份，包括已失效证券。多窗口快照可以覆盖更宽的范围。预热和每日准入分开计算，缺少成员会阻止执行。新结果入库前，系统检查最后一个拐点早于确认日、区域在纽约交易日信号收盘时已经生效、普通成交与已发出的信号匹配且发生在下一交易日。经核验的并购结算和场外市场（OTC）卖出使用独立时序。

SR 有效性报告采用信号、成交与权益快照所属的纽约交易日。先把存储的时间戳转换到 `America/New_York`，再确定事件日期、离场后的观察窗口和图表标签。例如，周一美东标准时间 20:00 的日线对应周二 UTC 01:00。若周二有行情，事件研究从周二开盘价开始计算。仅凭日线时间戳无法确定数据何时可用或订单何时成交。本次修订不改变下单、撮合及已存时间戳。对照前需重新生成受影响的报告。

空仓启动的研究预检和回测可将已复核上市前事件的最早可能持仓日限定为首根行情日。已有持仓和历史成交导入仍执行严格检查。[JNPR](https://www.sec.gov/Archives/edgar/data/1645590/000114036125024519/ef20051378_8k.htm) 按现金结算，[ANSS](https://www.sec.gov/Archives/edgar/data/883241/000114036125026139/ef20051970_8k.htm) 按现金和 SNPS 股票混合结算。对价按原证券最后收盘价的复权与未复权比率换算。继承证券使用生效日未复权开盘价，仅股票部分产生费用和换手，现金在收盘时可用。未核实的事件会阻止执行。

在 `/research/explorations`，历史 SRLab 排除记录标为需复核。完整股票池复测、截断一致和滚动样本外各自代表不同检查。`backend/utils/sr_validation.py` 核对覆盖范围，比较截止日内的每日账本、信号和成交，仅用前几个完整年度选参。在仓库根目录执行 `python -m unittest backend.tests.test_sr_validation`。本机研究使用 `D:/Quant/SRLab/sr-pit-01/walk.py` 和冻结输入，用 `verify.ps1` 核查导出记录，不自动发布。按前三年双倍成本下的收益排序，限制最大回撤为 10%，下一年用独立账户验证。衔接收益按年末市值计算，未另扣清仓费用。此前已看过的历史和行情修订会影响结论，截断检查无法验证数据供应商的历史版本。

原生回测的预热和正式历史、研究预检、信号研究及 Paper 输入统一按登记上市日划界。按证券身份从上市日当天累计有效交易日，上市日缺失时沿用可用历史。此前记录可计入股票池排除统计，不能提供前值、形态、支撑点、信号或成交。预备缓存 v6 和新版原生构建需重新生成数据集及支撑结构。不会重算既有日特征，这些检查不下单。SRLab 复跑记录通过审计链接将原记录标为过期并保留历史指标。本机复核流程见 `D:/Quant/SRLab/sr-rebound-01/README.zh-CN.md`。

### 复核缺失上市日和证券更名

美股维护命令读取离线证据目录。`scope.json` 的 `ids` 保存唯一证券编号，`sessions` 保存按时间排序的 ISO 交易日。`observations.jsonl` 每行对应一次 Massive 历史查询，包含 `symbol`、`date`、`status`、`ticker`、`share_class_figi`、`composite_figi`、`cik`、`list_date` 和 `primary_exchange`。使用已授权的本机数据库环境。写入前核对证据以及输出的数据库、主机和端口。

```text
python backend/utils/repair_dated_identity.py evidence --cutoff 2026-12-18 --preview review.json
python backend/utils/repair_dated_identity.py evidence --cutoff 2026-12-18 --preview review.json --apply PLAN_SHA256 --backup before.json
```

首次执行只读。将 `PLAN_SHA256` 替换为预检摘要。填补缺失上市日需两个不同查询日，股份类别一致，发行人或综合标识相符，且唯一上市日不晚于首根存储行情。发行人编号冲突时拒绝匹配。同市场重复代码需早期证据。更名需两端及变更前一交易日证据，且不能与其他归属重叠。存疑记录保留待核。

写入要求全量验证就绪和新的备份路径。系统在维护锁内复核计划，使预备缓存和 SR 物化数据失效，事务内更新元数据，通过全量质量检查后恢复美股信号就绪状态。另行检查告警。失败时先核对维护状态和备份，再决定是否重试。按留存的编号、原始区间和事件状态复核恢复方案。不会改写原始行情、既有冻结结果、表结构或券商订单。受影响研究需重新生成输入。`D:/Quant/SRLab/sr-quality-02` 的逐日身份证据准入和 AABA 已支付清算分配仅用于本机研究，平台执行规则保持不变。

重新编译的原生模块、服务和界面应一起部署。无需迁移表结构或操作券商账户。保留原始证据，使用独立键发布复测。

## 原生执行边界

对未复权价格，拆股或合股时按比例调整股数，并将平均成本与上次留存估值单价同时除以该比例。开盘或收盘缺少报价时，沿用的市值因此保持可比。有新报价时改用新报价。跨数据分块和退市核销前也使用这一口径。全复权价格不重复调整股数。已存历史指标保持原样，需重新运行才会得到新版结果。

九个已注册日线多头策略统一使用一个进程内 C++20 内核完成完整回测和 Paper Trading 日信号评估。信号规则、T 日收盘决策、下一有效交易日（T+1）开盘成交、先卖后买、共享现金、成本、公司行动、动态股票池、持仓上限和确定性排序仍是不变量。Python 负责数据访问、durable queue、数据库事务、进度/取消、券商副作用和结果持久化。

系统不再提供运行时引擎选择、job 级 engine version 或 Python 执行回退。新回测摘要写入 `kernel.version=cpp-v1`、ABI、build ID、PreparedDataset schema `v6` 和策略算法 revision；历史记录继续可读。运维回滚是重新部署上一个已验证的应用/wheel 构建，不是在当前进程内选择旧引擎。

### 回测中已核定的并购结算与场外卖出

原生账本在模拟结算日处理待执行的策略订单前，一次性结清原持仓。[已核定条款](../backend/src/services/merger_settlement_service.py)按历史主交易代码、股份类别 FIGI 和美元计价币种核验证券身份。收购方可以在策略股票池之外。将每股对价或场外开盘价乘以原证券最后一个场内交易日的 `close_fa / close_u`，即可换算为原持仓价格口径。缺少前复权收盘价时系数取 1。

| 证券与条款 | 模拟结算日的回测处理 |
| --- | --- |
| [CY，每股 23.85 美元](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2020-64) | 最后交易日为 2020-04-15，2020-04-16 将应收现金计入权益，收盘后可用。 |
| [TECD，每股 145 美元](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2020-31) | 最后交易日为 2020-06-29，模拟现金于 2020-06-30 收盘到账。 |
| [MXIM，每股换 0.63 股 ADI](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2021-172) | 按 ADI 在 2021-08-26 的未复权开盘价模拟卖出，扣除佣金和滑点。 |
| [CERE，每股 45 美元](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2024-358) | 最后交易日为 2024-07-31，模拟现金于合并生效日 2024-08-01 收盘到账。 |
| [HMSY，每股 37 美元](https://nasdaqtrader.com/TraderNews.aspx?id=ECA2021-50) | 2021-04-01 开盘时确认应收款，立即计入权益，收盘后才可用于买入。现金结算不收佣金、不计滑点，也不计入换手。 |
| [RPAI，每股换 0.623 股 KRG](https://www.sec.gov/Archives/edgar/data/1222840/000110465921128999/tm2130475d5_8k.htm) | 2021-10-22 按 KRG 当日未复权开盘价（`open_u`）模拟卖出全部换得股份，包含碎股，并按本次回测设置扣除滑点和佣金。卖出计入换手，净款可用于当日买入。 |
| [FRC，同一股份转至场外以 FRCB 交易](https://infomemo.theocc.com/infomemos?number=52352) | 2023-05-03 按 [FRCB 首个场外未复权开盘价 0.396 美元](https://query1.finance.yahoo.com/v8/finance/chart/FRCB?period1=1682899200&period2=1683331200&interval=1d)模拟卖出，使用 FRC 在 2023-04-28 的复权系数，按本次回测的股票卖出规则计入滑点、佣金和换手。该报价仅用于 `kind=otc` 的退出估值。回测不计收购对价，实际也未必能按此价成交。 |
| [SUM，A 类普通股每股 52.50 美元](https://www.sec.gov/Archives/edgar/data/876661/000087666125000075/ruleprovisionnotice.htm) | 并购于 2025-02-10 完成。2025-02-11 纽交所停牌时按上述现金规则结算，使用 SUM 在 2025-02-10 的收盘价计算复权系数。 |
| [IPG，每股换 0.344 股 OMC](https://www.sec.gov/Archives/edgar/data/51644/000119312525300704/d89931d8k.htm) | 并购于 2025-11-26 完成。[2025-11-28 换股](https://www.sec.gov/Archives/edgar/data/51644/000087666125000918/ruleprovisionnotice.htm)时按上述换股卖出规则结算，使用 OMC 当日未复权开盘价和 IPG 在 2025-11-26 的收盘价。实际并购向碎股持有人支付现金，回测按同一开盘价模拟卖出碎股。 |
| [Dayforce，每股 70 美元](https://www.sec.gov/Archives/edgar/data/1725057/000114036126003628/ef20064744_8k.htm) | 公司已[更名为 DAY](https://www.dayforce.com/au/who-we-are/newsroom/ceridian-to-change-ticker-symbol-to-day-on-nyse-and-tsx-effective-february-1)，本地行情截至最后交易日 2026-02-03 仍使用 CDAY。核对股类 FIGI `BBG005D7PF43` 后在[合并生效和停牌日 2026-02-04](https://www.sec.gov/Archives/edgar/data/1725057/000087666126000087/ruleprovisionnotice.htm)结算。实际券商入账时间可能不同。 |
| [CFLT，每股 31 美元](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-164) | 最后交易日为 2026-03-16。并购于 2026-03-17 开盘前完成，当日按上述现金规则结算。 |
| [TERN，每股 53 美元](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-286) | 最后交易日为 2026-05-04。并购于 2026-05-05 开盘前完成，当日按上述现金规则结算。 |
| [AVB，每股换 2.793 股 Vivmark](https://www.sec.gov/Archives/edgar/data/915912/000110465926097833/tm2623381d1_8k.htm) | 使用 AVB 在 2026-08-14 的复权系数，按 EQR 在 2026-08-17 的未复权开盘价模拟卖出换得股份。继承证券从 2026-08-18 起以 VMRK 交易。 |
| [SYY，每股换一股同代码新股](https://www.sec.gov/Archives/edgar/data/2134688/000110465926137625/tm2631345d27_8k12b.htm) | 并购于 2026-12-16 完成，新股预计 12 月 17 日开始交易。供应商将截至 12 月 18 日的行情归到旧股类。回测使用 12 月 21 日新 SYY 身份下的首个未复权开盘价。这一估值假设会推迟平仓，可能影响后续交易。 |

[核定清单](../backend/src/services/merger_settlement_service.py)覆盖 2022–2026 年的多起交易，包括 [X](https://www.sec.gov/Archives/edgar/data/1163302/000110465925060674/tm2517314d1_8k.htm)、[WBD](https://www.sec.gov/Archives/edgar/data/2041610/000110465926113913/tm2626659d7_ex99-1.htm) 和 [KVUE](https://www.sec.gov/Archives/edgar/data/55785/000110465926120990/tm2628636d1_8k.htm)。XOM 采用仅适用于这次供应商证券身份切换的估值假设。旧股类 `BBG001S69V32` 于 2026-06-22 结束，模拟在 6 月 23 日按新股类 `BBG023CY9NL0` 的首个未复权开盘价平仓。[法定一比一重组](https://www.sec.gov/Archives/edgar/data/2115436/000119312526292620/d159056ds8pos.htm)于 7 月 1 日生效。这一估算会提前结束持仓并计入交易成本，不能推广到其他代码复用场景。

以上退出均计入 `trade_count`，净款归入原证券的损益。使用 `trades` 或 `full` 持久化时，原证券的等效 `SELL` 记录标记为 `source=corporate_action`、`signal_ts=null`，原因为 `merger_cash_settlement`、`merger_stock_liquidation` 或 `otc_stock_liquidation`。这些记录不产生策略信号或券商订单。券商实际到账日期和碎股折现价格可能与模拟值不同。

仅处理模拟结算日落在请求回测区间内（含首尾日）的事件，预热期不触发结算。供应商标记的 `merger` 未经核定、证券身份冲突、缺少必要价格，或原证券在模拟结算日及以后仍有行情时，回测会阻断。若仍持有原证券却缺少结算交易日，即使行情缺口一直延伸到窗口末尾，回测也会中止。对于未核定退出方式的其他退市证券，若持仓在退市日期之后缺少行情，仍按零值冲销。

研究预检通过 `merger_settlements` 字段将并购和场外卖出一并纳入范围指纹。冻结数据块的附属文件保存条款和价格，并参与哈希校验。重放时仅使用试验窗口内的事件。后端和重新构建的原生 wheel 需配套部署。旧快照若缺少该字段或适用条款，需重新审批并冻结新输入，再重跑回测以评估后续现金、持仓和收益变化。保留原快照和报告。此改动无需迁移数据库，历史结果保持原样。

## 持久化级别

- `summary`：精确指标和最多 600 个确定性 min/max bucket 权益快照及其持仓数量等汇总计数；不保存 run signals、transactions 或每日逐股 positions。
- `trades`：summary 加 transactions；不保存 signals 和每日完整 positions。
- `full`：保存 signals、transactions、每日 positions/snapshots 和 Support/Resistance run 审计事件。

手动请求默认 `full`。原生自适应研究方案使用 `persist_level=summary|trades|full`，默认 `summary`；批准值透传为实验 `persistLevel` 并冻结到每个作业。原生留出及候选验证运行继续使用 `full`。工程运行产物方案只接受 `summary`，包括留出在内沿用独立 NPZ 证据路径，不产生原生个股生命周期明细。客户端使用 `persist_level` 与 `available_details` 区分“没有持久化”和真实零记录，禁止把缺失明细显示成零信号或零交易。概览读取已保存的 `trade_count`（成交笔数），不会在 summary 省略明细时用已落库的成交行数代替。成交笔数不是独立的完整交易样本数。美股权益曲线、比较曲线及成交标记按时间戳的纽约交易日对齐，不能因 PostgreSQL 返回太平洋时区偏移而错移到前一天；最后快照标签显示交易日。蜡烛图的显式市场日期不变。

手动回测表单始终显式提交选择值，并提供“完整审计 full”“成交分析 trades”“快速摘要 summary”三个中英文选项。改变持久化级别只改变保存的明细，不改变信号、成交、权益或摘要指标的计算。

当前未批准的自适应方案提供相同三档选择。保存会产生新方案版本，其他规则、窗口、成本及预算保持不变；批准仍是独立操作。已批准方案与历史预览只读。完整研究保存逐笔成交与信号上下文，可用于个股买入前、卖出后的生命周期图形复盘，但写入耗时和磁盘占用更高。full 冻结信号、成交、持仓与 SR 区域审计证据；生命周期的背景 K 线仍读取本地行情 API，后续行情修订可能改变背景，并非不可变的回测 K 线快照。改级别不能补回旧摘要运行省略的明细。经明确授权的复现创建新运行 UUID 并保留原报告；比较经济结果前须核对同一冻结数据、算法、参数、成本及窗口。该字段存于既有 JSON 记录，无需数据库结构升级。

signals、transactions、snapshots、支撑/压力 zone/regime 版本、共享生命周期事件与运行决策事件，统一使用当前 SQLAlchemy Session 的 `postgresql+psycopg` connection，以每批 5,000 行执行 `COPY FROM STDIN`。原生审计输出直接提供 typed 查询列和每个事件唯一生成的 canonical JSON；Python 只做一次严格边界校验，再把原 JSON 交给 COPY。批次不会独立提交；校验、COPY、取消、物化、链接或摘要失败都会回滚该运行的完整结果。审计格式 v3 把 `touch`、`invalidation`、`phase_ended`、`regime_transition`、`entry_channel_started` 和 `entry_channel_ended` 按物化只保存一次。缓存命中跳过 zone、regime 与共享事件的遍历/校验，只写运行决策事件。旧物化继续服务历史运行，但不能命中新版缓存。

候选 promotion 会先创建 OOS/base-cost `full` verification job。job 以相对和绝对 `1e-10` 容差比较数值摘要指标；指标不一致会记录 verification 失败并阻止 promotion。verification run ID 同时写入 candidate metrics 和晋升策略 lineage。

### 独立复现单次归档回测

手动回测可在策略版本历史中选择**独立复现**。已批准的研究试验或验证可在已完成回测详情的研究上下文中执行同一操作。浏览器使用本地会话、Origin、`X-Research-CSRF`、新的 `Idempotency-Key` 及 `{"run_id":"<UUID>"}` 调用 `POST /api/strategies/{strategy_id}/replay` 或 `POST /api/research/topics/{topic_id}/replays`。使用同一键重试同一请求返回原复现报告。证据必须仍可见且未封存。独立复现也会核对归档行情覆盖期、辅助行情来源区间及各基准窗口，任何一段与当前封存期重叠就停止。手动正式验证另用 `POST /api/strategies/{strategy_id}/verify`，并检查当前构建。单独复现不会批准、发布或切换策略，不修改实验，也不访问券商。

新的原生回测保存实际二进制、运行环境标识、策略参数、线程数、费用、窗口、行情清单和基准，并在计算前逐块保存实际输入矩阵及附属数据。相同内容按 SHA-256 去重。独立进程核验原构建和摘要，以只读内存映射逐块重算，即使原回测只保存摘要也会重新计算账本。复权与未复权输入、T 日信号和下一交易日开盘成交规则保持不变。缺失输入不能用当前行情或缓存试验结果代替。下文的运维复现流程也会跳过试验结果复用。 Windows 隔离回放在 WMI 查询超时时可通过两个处理器架构变量识别本机架构。仍须核对归档架构及内核版本，一致后才可回放。

报告返回 `replay_id`、`source_run_id`、`algorithm_revision`、`binary_sha256`、`matched` 和可为空的 `first_difference`。逐项精确比对原生信号、成交、持仓、权益、股票池成员及摘要，对应位置的 NaN 视为一致。应用使用归档复权收盘价和新权益重算基准指标。差异可定位到列及从零开始的行号，例如 `trades.fee[0]`。独立 JSON 报告和 NPZ 账本写入 `native-replays/reports`。保留原报告，不补写原先缺失的页面明细或历史图表背景行情。

数据库、`BACKTEST_PREPARED_DATASET_DIR`（默认 `data/backtest_prepared`）下完整的 `native-replays` 目录和可信运行环境须一同备份及恢复。清理缓存时排除此归档。归档引用写入已有运行 JSON，无需另加字段。缺少完整归档的历史运行无法还原。请另存每个原始 Python 环境，包括完全匹配的 Python、NumPy、原生包及平台依赖库。

在宿主机复现时，若当前运行环境与归档一致，系统直接使用当前解释器。否则管理员须预装与归档匹配的依赖，并将 `QUANT_REPLAY_PYTHON` 设为可信解释器的绝对路径。多套构建并存时，可配置优先级更高的 `QUANT_REPLAY_PYTHON_<SHA256>`。将 `<SHA256>` 整段替换为原生二进制文件 SHA-256 摘要的 64 个大写十六进制字符。宿主机使用隔离模式的 Python 子进程，环境变量仅保留必要项，并拦截 Python 的套接字和子进程审计事件。宿主机不会安装归档代码，此方式要求信任已安装模块。若需操作系统级隔离，在归档和复现时均将 `QUANT_REPLAY_IMAGE` 设为包含完全一致环境的已批准本地 Docker 镜像 ID（`sha256:` 加 64 位小写十六进制数字）。容器禁用网络、镜像拉取及输入挂载写入。依赖缺失、环境不符或文件损坏均阻止复现。

安装原生包后，在仓库根目录运行 `python -m unittest backend.tests.test_native_replay`，以合成数据独立复现每个已注册算法。

### 使用冻结输入重新运行研究

内部[冻结回放服务](../backend/src/research/frozen_replay.py)从已完成、已批准的自适应原生实验派生新方案。当前范围严格限定为一个候选的四个已完成单元：原样本内、样本外两个窗口，分别交叉原来的两档成本。目标须为同项目内尚未规划的 `new_strategy` 新课题，并引用同一准确策略版本；不支持运行时工件、事件风控、封存留出集、选择策略或额外基线策略。用户须授权本次准确的试验集合和计算预算。新方案预留五次计算：四场回放和一次未使用的验证预留，仅一轮搜索，保存级别固定为 `full`；不会运行额外候选，也不消耗源实验的剩余预算。新方案、实验及运行保留来源链接与原报告，自动知识提炼关闭。

回放先核对已保存清单和每个冻结文件。运维调用方须将相同输入快照安装到新实验独占的受管理数据集目录，调用 `prepared_for_experiment` 验证后，再提交新记录；仅创建方案不会安装输入。候选参数、成本、窗口、股票池成员和基准输入均来自选定的源试验。信号、成交和权益由当前原生内核重新计算，不复制旧结果，策略算法修订号仍须与源实验相同。日常库历史数据或其 as-of 元数据后来变化，不应导致重建或覆盖已批准的源快照。使用当前数据的普通研究与明确指定冻结输入的回放，是不同操作。

回放先检查来源实验是否仍可见。批准回放、装载副本和授权执行时，系统会按当前封存规则重新检查冻结清单中的行情覆盖期、辅助行情来源区间及各基准窗口。任一区间重叠即阻止回放，即使冻结时该区间仍可用。当前证据权限与封存窗口、行情维护就绪状态、策略可执行身份和本次回放预算仍须通过门禁。冻结输入缺失、损坏或不兼容时停止执行，不回退到当前行情或旧引擎。宣称复现一致前，应记录来源与当前原生身份，核对准确输入、归一化参数、成本、窗口、经济指标、每日权益及可用成交明细。选择 `full` 会保存新复盘明细，但不会让生命周期图读取的当前背景 K 线变为不可变快照。

未启用事件风控的基线回放不是事件风控对照，也不能证明历史事件覆盖合格。新增[事件风控](event-risk.zh-CN.md)必须具备独立批准范围和完整的已审核覆盖。回放不采纳策略、不修改 Paper 配置，也不访问券商。此多窗口运维流程与浏览器单次复现独立。

### 连续碎股精度

原生回测允许正数连续碎股，数量可能小于 `1e-8`。因此 `transactions.qty` 使用不固定小数位的 `NUMERIC`，保留原生成交结果，避免把极小正数舍入成零；`qty > 0` 约束继续保留。这次存储修正不改变仓位计算、信号与成交时序、成本或内核计算，也不代表券商的数量规则。既有已保存数值和结果保持不变。生命周期 FIFO 匹配纳入每笔正数成交，不设置绝对最小股数；减法尾差按匹配数量的相对精度处理，独立的极小成交继续保留。小于 `1e-4` 的数量使用最多 17 位有效数字的科学计数法，不显示成零；普通数量格式不变。

原生买入执行同时处理 `cash -= cash_out` 的 binary64 减法尾差：残余现金落在 `4 * epsilon * max(abs(cash_before), abs(cash_out))` 的相对误差边界内时归零，其中 `epsilon` 为 binary64 机器精度；超过该边界的真实现金不足仍拒绝买入。这避免后续订单花掉数值残差，生成占用持仓名额的幽灵微仓位。执行不设固定最小股数或最小金额，合法的小资金、高股价碎股买入仍可执行。这项执行修正可能改变新运行后续的持仓路径和指标；原报告继续保留，在界面隐藏旧微量成交不能修复历史执行路径。

买入预算预留实际应付佣金。最低佣金高于按比例计算的佣金时，先预留最低佣金，再计算可买金额，避免订单超出现金。

旧库若使用 `NUMERIC(20,8)`，须显式升级；应用启动不会自动迁移，仓库也没有 Alembic 工作流。[数量结构工具](../backend/utils/transaction_quantity_schema.py) 读取仓库 `.env`，已有 `DATABASE_URL` 环境变量优先。先运行只读预检，核对报告中的实际数据库、地址、端口及 `public.transactions` 行影响，停写并备份已确认的数据库；在隔离库演练恢复并比较全部成交行后，再应用到日常库。以下以已确认的本机 `hzy` 库为例：

```bash
.venv/bin/python backend/utils/transaction_quantity_schema.py --expected-database hzy
# 取得明确授权、停止写入并验证备份与恢复之后：
.venv/bin/python backend/utils/transaction_quantity_schema.py --expected-database hzy --apply
```

默认预检使用只读事务。应用时以五秒锁超时获取表排他锁，仅修改数量类型，不增删数据行，也不改行情数据。同一事务在提交前核对行数、最小值、最大值、总和及约束；运维还应将全部已保存成交内容与备份比较。类型已正确时重复应用不再修改。恢复应使用已验证的备份，不要在写入新成交后缩回八位小数，以免丢失碎股或触发 `qty > 0` 约束。结构升级不会自动重试失败运行，也不能补回省略的明细。

## 按需持久化 Worker

路由流量前先显式应用附加 schema：

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/utils/create_zzzzzz_support_resistance.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/utils/create_zzzzzzz_backtest_performance.sql
make backtest-worker-manager
```

API 在同一事务创建 `strategy_runs` 与 `backtest_jobs`，即使自动执行不可用也返回 HTTP 201。轻量 manager 常驻，每 2 秒轮询并恢复过期 lease；它持有 PostgreSQL advisory lock，保证只有一个 leader 能启动 worker 组。存在 eligible queued 任务时，leader 启动 `backtest_worker --once --concurrency N`；worker 协调进程通过 multiprocessing `spawn` 上下文创建 `ProcessPoolExecutor`，连续清空队列、等待全部 active job 后退出。每个子进程都会重新导入应用并创建自己的 SQLAlchemy engine/session 状态，不继承协调进程的数据库连接。普通任务异常只影响对应 job；进程池损坏会让 worker 非零退出，再由 manager 现有的 1/2/5/10/30 秒封顶退避和过期 lease 恢复接管。

`BACKTEST_WORKER_CONCURRENCY` 接受 `1` 至 `4` 的整数，默认 `2`。手动指定 worker 的 `--concurrency` 时，子进程也会按此值计算线程预算。设为 `1` 或 `2` 时，worker 直接使用配置的容量。设为 `3` 或 `4` 时，worker 在领取任务前读取 `psutil.virtual_memory().available` 返回的可用内存，按 `min(配置并发数, max(1, floor((可用 GiB - 8) / 8)))` 估算容量。估算时为系统留出 8 GiB，每场回测按 8 GiB 计算，同时至少允许一场回测执行。该估算仅限制新任务的领取，不强制限制内存占用。即使容量下降，运行中的任务仍占用槽位并可继续完成。`GET /api/backtests/worker-status` 返回的 `available_slots` 为扣除运行中任务后的可用槽位，最低为 `0`。例如，配置并发数为 `4`、可用内存为 24 GiB、已有一场回测运行时，还能领取一场。

`BACKTEST_INTRA_RUN_THREADS` 接受 `1` 至 `16` 的整数，默认 `4`。设为 `2` 可试用每场两线程，设为 `1` 则单场串行。工作进程的线程预算为 `min(配置线程数, max(1, 可用 CPU 数 // 配置并发数))`。Linux 优先使用 affinity/cgroup 可见 CPU 集，其他平台回退到 `os.cpu_count()`。非整数或越界值会让启动明确失败。Docker Compose 会把两个设置同时注入 backend 与 manager，Make 目标继承当前 shell 环境变量。配置只在进程启动时读取，不支持热更新，因此修改后必须同时重启 backend 和 manager。状态接口除进程容量外，还返回 `intra_run_execution_model=thread`、配置线程数和有效线程数。

工作进程状态显示受 CPU 限制的线程预算。以实际加载的数据清单为准，若标的数不超过 512，平台对 `trend`、`mean_reversion`、`momentum_breakout` 和 `v_reversal` 每场使用一个线程。小股票池逐日同步的耗时可能超过并行计算信号节省的时间。其余回测沿用工作进程预算。每场选定的上限保存在 `run_options.intra_run_threads`，实际使用数量保存在 `performance.intra_run_threads`。直接调用内核和隔离复现均沿用传入的线程数。

原生内核复用固定信号配置，数字格式保持原有精度。形态检测先检查确认时点、成交量等必要条件，再执行高成本拟合，并保留会影响后续决策的历史突破。支撑阻力减少重复价格投影与拟合。只有冻结输入和探测条件一致时才能共享区域计算。每场独立计算信号、成交、现金、持仓与净值。新二进制性能对照应固定成本、日期、标的 ID 和输入哈希，计入冷缓存创建开销，并比较完整账本和支撑阻力事件。计时和构建标识会随二进制变化。

每个回测统一占用一个进程槽。单个 run 内交易日之间保持串行，但原生内核通过一个可复用的 C++20 固定线程池并行评估同日不同标的。公司行动、退市、上一日信号成交、SELL-first、共享现金、持仓上限、确定性 BUY 排名、审计序列化和权益计算仍为串行。当日少于 `64 × 有效线程数` 行时自动串行；如果 warmup 与正式交易日都未达到阈值，则完全不创建工作线程。全市场或长周期回测的内存占用可能超过 8 GiB 估算值。应观测峰值 RSS 与 CPU 饱和度。CPU 繁忙时可降低 `BACKTEST_INTRA_RUN_THREADS`，内存紧张时可把进程并发数降到 `1`。全局只应由 advisory-lock leader manager 启动这一组 worker；自动 manager 运行时不要额外执行 `make backtest-worker` 或其他诊断 worker，否则会突破配置的全局槽位数。

`backtest_worker_managers` 中的 manager 每 5 秒心跳。leader 心跳超过 15 秒即视为自动执行不可用。空队列时，只要 manager 健康，即使没有 worker 子进程，平台仍为 ready。`make dev`、`make dev-agent-safe` 和 `make backtest-worker-manager` 会监管 manager，并在意外退出 2 秒后自动重启；`make dev-agent-all` 与 Docker Compose 使用各自的进程监管。所有完整启动路径都会强制关闭两项 paper scheduler 配置。`make dev-backend`、`make dev-frontend` 和直接运行 `uvicorn` 属于部分启动方式，不保证自动消费队列。`make backtest-worker` 仍保留为显式诊断/运维命令。

worker 使用 `FOR UPDATE SKIP LOCKED` claim，维护 heartbeat/lease，每个交易日检查取消，重试前只清理当前 run 的未完成明细，并在重试耗尽时同步结束关联 research trial。

## 统一任务中心

任务进入终态后，历史取消请求不再计入活跃任务。首页和任务中心的实验链接直达 `/research/experiments/{experiment_id}`。回测目录中，只要实验还有排队或运行中的子任务，该组保持运行中并刷新，完成数只统计成功的子任务。

`/backtest-tasks` 是现有研究调度、`strategy_runs`、`backtest_jobs` 和 verification candidate 的只读投影。`GET /api/backtests/tasks` 合并手动回测、每个研究 trial（包括尚未进入回测队列的 trial）和候选验证任务；已经关联 run/job 的 trial 仍只出现一行。活动任务排在终态历史之前，来源/阶段筛选和 25/50/100 条分页均由服务端执行。

页面有意并列展示两层健康状态。`GET /api/research/worker-status` 解释 trial 是否仍在等待研究调度；`GET /api/backtests/worker-status` 解释已经入队的 run 是否具备执行容量。仅当当前结果页含有非终态任务时，任务列表才每 4 秒轮询。取消继续使用现有协作式回测安全边界。失败的普通回测或验证回测可通过 `POST /api/backtests/{runId}/retry` 重试一次；重试会依据相同的 durable payload 创建新 run/job，并保留原失败记录用于审计。普通回测的 completed、failed 和 cancelled 终态任务可通过现有 `DELETE /api/backtests/{runId}` 边界逐条删除，删除不会沿重试链级联。研究 trial 与验证证据仍由所属实验工作流管理，只能从实验页删除。任务中心不会创建第二套队列，也不改变信号、成交、成本或持久化语义。

任务中心同时请求列表和两项 worker 状态。三项请求结束后，如果页面可见且当前页仍有未完成任务，等待 4 秒再刷新。切换分页或筛选以新请求为准。隐藏页面会停止自动刷新，已完成的列表也可以手动刷新。

## 进度语义

进度阶段固定为 `queued`（0%）、`preparing`（0%）、`running`（已完成交易日映射到 0–85%）、`finalizing`（85–99%）以及终态 `completed`、`failed`、`cancelled`。preparing 进一步报告 `input_validation`、`input_loading` 或 `warmup`；finalizing 会进一步报告 `zone_versions`、`regime_versions`、`materialization_events`、`run_events`、`backtest_details` 或 `committing`；按条目执行的阶段同时返回 `completed_items` 与 `total_items`。只有最终数据库提交成功后才到 100%。失败或取消保留最后百分比；重试会增加 `attempt` 并把进度归零。running 最多每 5 秒落库一次，同一 finalizing 子阶段最多每秒一次，子阶段变化立即写入。历史 progress 由 API 自动归一化，不需要迁移数据。

## 增量 API

若保留 2027 年做最终盲测，请在 API、研究与回测工作进程及独立脚本的运行环境中统一设置 `QUANT_BLIND_YEAR=2027`，并重启已运行的相关进程。该设置封存 2027 年 1 月 1 日至 12 月 31 日，含首尾两日，开启课题的留出窗口也不会解除此限制。未配置时没有额外的年度封存。

已批准且尚未开启的留出窗口同时约束已有结果和新研究。回测列表、目录和任务中心在分页前排除重叠证据。样本、冻结数据覆盖期、辅助行情区间、试验或验证与封存窗口重叠时，隐藏对应实验及关联试验运行、验证重试。直接读取封存结果时返回 HTTP 403 和 `sealed_holdout`，涵盖摘要、净值、对照曲线、信号、成交、事件风险及支撑压力详情。研究引用与证据卡片使用同一口径。封存只改变可见性，不删除记录。

- `GET /api/backtests/{id}/summary`
- `GET /api/backtests/tasks`
- `GET /api/backtests/worker-status`
- `GET /api/backtests/{id}/equity?max_points=1500&shape=chart`
- `GET /api/backtests/{id}/comparison-curves?max_points=1500`
- `GET /api/backtests/{id}/signals?limit=100&cursor=...&symbol=...`
- `GET /api/backtests/{id}/transactions?limit=100&cursor=...&symbol=...`
- `POST /api/backtests/{id}/cancel`

`shape` 默认为 `snapshot`，保持旧调用方兼容，并保留原有全行读取/Python 降采样路径作为回滚选项。`shape=chart` 只返回 `ts`、`trading_day`（降采样前从 1 开始的交易日序号）、`equity`、`drawdown` 和可空 benchmark 值，不传输 positions 或完整 metrics 文档。对于紧凑形态，PostgreSQL 在返回前按现有的确定性 first/last 加 bucket min/max 规则选点，包括奇数、偶数和极小 `max_points`。比较曲线接口返回与市场匹配的缓存点；A 股回测使用上证指数和深证成指，其他回测使用 SPY 和 QQQ。旧 run 缺失曲线时，从快照与复权历史行情只读重建，不提交数据库改动，并使用同样保留首尾点的数量上限。快照持久化内容和默认 `max_points=1500` 不变。

旧详情接口保留一个迁移周期。列表接口只返回标量指标。Signal 使用 `(ts, symbol, id)` 升序，transaction 使用 `(ts, id)` 降序；cursor 是不透明值。

## 图表加载与渲染

信号强度排名加载全部已保存的信号页并核对总数。时间按纽约交易日展示，成交匹配使用证券身份和同一时刻，允许等价的时区偏移。数据不完整时显示加载或错误状态。盈亏与持仓生命周期按证券身份关联更名前后的交易，同名代码对应多只证券时不合并。代码无法唯一匹配行情时，省略背景 K 线。

**生命周期**页签展示已平仓批次（`closed_batch_count`）、胜率（`win_rate`）和净获利因子（`profit_factor`）。采用 `summary` 持久化时，页面直接读取已保存的指标，跳过成交请求，缺失指标保持未提供状态。采用 `trades` 或 `full` 时，页面加载全部成交后独立复算。筛选或翻页不改变这些指标。研究运行明细将这三项指标放在同一列。

- 胜率为盈利批次数除以全部已平仓批次数，分母包括持平批次。分批建仓时每笔买入分别计算，部分卖出时页面按先进先出匹配并按股数分摊费用。净获利因子为各盈利批次的净利润之和除以各亏损批次的净亏损绝对值之和。例如两批分别盈利 25.40、亏损 13.40，胜率为 50%，净获利因子为 1.896。
- 无平仓时两项比率均不可用（`no_closed_trades`）。全部持平时胜率为 0%，获利因子不可用（`all_closed_trades_flat`）。有盈利且无亏损时显示“无亏损”（`no_losing_trades`）。只有亏损时获利因子为 0.000。
- **未匹配卖出** 统计仍有股数未与卖出成交匹配的买入批次，可能包括期末持仓和未产生成交的核销。实际持仓以期末快照为准。这些批次不计入胜率和净获利因子。有期末标记价时，持有天数计算至快照日。既无卖出成交又无期末标记价时，持有天数未知，排除在平均持有天数之外，生命周期盈亏显示“估值不完整”。
- 页面采用已包含成本的 `meta.net_cash_flow`，包括净回款为零的情况。仅当净现金流不可用时才用成交价和分摊手续费计算。原生回测全部卖出时，从最后一笔加仓开始倒序分摊净回款，分摊比例取该笔买入股数占当时买入后持仓的比例。每步先按比例计算较小一侧的金额，再用剩余金额分配给另一侧，以保留极小批次。批次盈亏的绝对值不超过 `8 × binary64 机器精度 × max(abs(入场成本), abs(净回款))` 时计为持平。
- 同一证券在两笔成交间拆股或并股时，按上笔成交的 `position_quantity_after` 和下笔成交的 `position_quantity_before` 换算股数。末次成交后的股数变动采用期末快照中的正持股量。表格将变化的股数显示为“入场 → 卖出或估值时”。个股盈亏保留移动平均成本口径。上述计算保留原始成本、配置的价格口径及 T 日收盘发信号、T+1 日开盘成交的时序。查看结果不会写入订单或账户数据。

权益、信号和基准请求各自完成后立即展示结果。生命周期列表等待共享成交流全部加载及首批信号，但不等待基准曲线；基准仍在加载时显示独立提示，策略曲线已经可以查看。基准数据晚到和语言切换均保留当前图表视窗；若本地已保存权益图的缩放范围，重新打开时会恢复该范围。没有保存范围或主动点击“还原”时显示完整区间。

基准重建和生命周期蜡烛图共用历史行情读取：先由当前代码及与请求日期重叠的历史代码生成物化候选证券集合，再利用现有 `(instrument_id, dt_ny)` 主键读取 `eod_bars`。逐日历史代码关联、包含两端的日期边界、复权价格回退、排序和去重规则保持不变。无需数据库迁移、新建索引、缓存回填或业务数据写入。

回归检查包括 `frontend/tests/backtest-loading.browser.cjs`（拦截 API）和 `backend/tests/test_historical_data_postgres.py`。设置 `MARKET_DATA_TEST_DATABASE_URL` 为本地 PostgreSQL 连接 URL 后运行后者；它仅创建连接内临时表，关闭连接时回滚。性能验收使用相同股票和日期，核对完整有序结果，并交替执行新旧查询各五次；SQL、HTTP 和页面渲染耗时分别记录。

列表页每 4 秒轮询 active run，并显示复用的无障碍百分比进度条。进行中的回测详情在后台处理提示旁复用阶段进度条，分别标明输入校验、读取和策略预热；分母未知时显示“进行中”，不显示百分比。回测概览以四个紧凑指标块展示总收益、最大回撤、信号数和交易数：桌面四列、移动端两列，标签在数值上方且左对齐，不显示问号帮助按钮；指标来源、格式与计算保持不变。状态标签、运行身份、策略、区间、股票池、资金和耗时信息默认收进“回测详情”，可用原生键盘操作展开；区域缓存详情及最新快照保持独立。“最新快照”默认收起，展开后显示时间、现金、权益和回撤。详情页在 queued/running 时只轮询 summary 和 worker status，不请求权益、比较曲线、信号或交易；只有进入 `completed` 后才独立加载这些 payload，并分别保留 error 状态。比较曲线加载失败时仍保留策略曲线，并显示非阻断警告。failed/cancelled 会停止轮询并保留终态进度。manager 自动执行不可用时，列表和详情会优先提示“仍可排队，但执行暂停”；可用时则显示 active/configured 进程数、可用槽位和排队任务数。

对已完成且保存成交明细的回测，详情页先读取最新 100 笔成交，随后沿不透明 transaction cursor 每批最多读取 500 笔，直到总览图与个股盈亏覆盖整个 run。页面显示“已加载/总数”，尾部分页失败时保留已有标记，并可从失败 cursor 继续。权益图中的信号与成交标记继续保留形状、颜色、筛选、计数和悬浮详情，但绘图区不再重复显示 `BUY`/`SELL` 文字。

全部成交加载完毕且笔数与接口总数一致后，页面才展示交易明细、个股盈亏和生命周期明细。笔数不符时，点击「继续加载」会从第一页重新读取成交。股票代码筛选、列筛选和排序作用于全量成交，表格默认每页 50 笔。生命周期按整段历史做 FIFO 匹配，每次显示 12 段。翻页和展开只影响显示范围。

浏览器按工作区和回测记录保存栏目、各栏目滚动位置、交易筛选与排序、页码与每页笔数，以及生命周期的盈亏筛选、排序、已展开条目和显示行数。在同一面板直接切换回测时优先保留当前栏目。研究分屏按课题分别记住打开的回测和最大化状态。左侧按研究栏目或实验恢复位置，右侧按回测恢复位置和分屏比例。

生命周期表头保持单行，窄屏通过表格横向滚动查看。展开后的图表头部显示标题和状态标签，不再额外显示日期范围及说明句；下方仍提供显示范围控件和图表证据说明。

权益、生命周期和全局股票图表统一使用固定版本 `lightweight-charts@5.2.1` 的客户端模块。模块仅在图表可见时动态加载，不进入 shared 首屏 chunk。平移、滚轮及触控缩放、十字光标和 resize 使用原生 Canvas 交互。Canvas primitives 保留岛形缺口、双底、支撑/压力区域、连接线及标签避让。面板关闭或切换时会销毁图表实例和附加 primitive。TradingView 内置 attribution logo 保持开启。

权益曲线与蜡烛图默认未选中，滚轮和触摸手势用于滚动页面。点击或轻触图表，或聚焦后按 Enter 或空格，即可启用图表平移与缩放；选中的图表显示边框。按 Esc、点击或聚焦图表外部，或浏览器窗口失焦时退出该模式，退出后保留当前视口。权益图未选中时，显式缩放与还原按钮仍可使用。

生命周期成交箭头尖端使用已保存成交价，信号圆点使用已保存的信号日收盘价。避让只移动文字与引线，不把价格点移到日高/日低或上下边栏。信号收盘价缺失时显示未知，不用下一交易日成交价代替。图表不为底部文字预留价格空间，避免出现人为负价格空白。证据补全或切换语言保持用户缩放和平移；切换生命周期、显示窗口或主动还原才重新适配数据。

SR 止损/目标仅标注已保存的入场、离场信号决策时点。两点间逐日轨迹未知，不使用当前参数重算、不连线、不延伸。止损仍为收盘判定、下一有效交易日开盘成交，不能保证按止损价成交。关联区域失效说明有效截止日及已保存原因，包括 `zone_conflict`。持仓期间最大绝对开盘跳空按前一有效交易日收盘至当日开盘计算。来源说明区分可能修订的当前本地背景 K 线（优先复权、缺失回退原始价）与本次回测已保存的信号、成交及 SR 审计证据。

渲染层变化不改变回测计算、下一有效交易日（T+1）开盘成交、费用、公司行动、持仓、指标、快照持久化、paper trading 或 worker/scheduler 行为。

## 数据库上线与恢复

项目没有 Alembic。apply 前必须确认并记录准确目标数据库，执行数据库原生备份，检查已有约束/索引，并通过 `ON_ERROR_STOP` 执行 SQL。`create_zzzzzz_support_resistance.sql` 增加审计格式版本与 `support_resistance_materialization_events`；既有物化标记为版本 1，不改写历史事件，新计算使用版本 2。新安装由 `create_zzzzzzz_backtest_performance.sql` 创建 `market_data_maintenance_state`；现有安装使用已审阅的增量脚本 `backend/utils/remove_market_data_fingerprints.sql`，它会移除指纹字段和 `data_changed`、统一失效现有支撑/压力物化但保留历史链接，并创建“当前记录”部分唯一索引。SQL 永远不会自动应用。脚本不会预先增加 signals/transactions cursor 索引，也不会重写历史运行明细。

如果上线失败，先停止新 job 生产者和 backtest worker，再重新部署上一个已验证的应用和原生 wheel。应用回滚期间保留附加对象。若以后确实需要删除 schema，必须先证明所有应用版本都不再引用，并在任何完整性异常时从备份恢复；正常发布不执行破坏性回滚。

## 指标与验收

已完成回测的 summary/detail 接口在 `summary_metrics.performance` 返回墙钟毫秒。新读取链路使用下列不重叠的准备阶段；不要把旧版 `sql_fetch_ms` 与新分片阶段直接作逐项等价比较。

| 字段 | 计时范围 |
| --- | --- |
| `sql_read_ms` | instrument/symbol 元数据和公司行动查询；不含分片 COPY。 |
| `shard_load_ms` | 所有分片读取/构建的并行墙钟时间，含 COPY、临时文件、NumPy 解码、分片数组刷盘与发布；不是线程时间之和，也不是网络耗时。 |
| `row_conversion_ms` | 原字典转换指标；新列式路径为零，解码计入分片阶段。 |
| `array_write_ms` | 最终数组分配、分片拼装、按日排序、字典重映射、sidecar 和刷盘。 |
| `first_chunk_ready_ms` / `chunk_load_ms` / `chunk_compute_ms` | 行情管线首个可用年度块就绪时间、逐块加载耗时和原生会话逐块处理耗时。 |
| `frozen_input_verify_ms` | 仅用于冻结研究输入。记录加载前检查快照元数据、试验范围和文件摘要的耗时。即使 `warm` 命中也需要校验，返回的每个块还会单独计量映射、筛选和整理数据的 `load_ms`。 |
| `native_kernel_ms` / `native_finish_ms` | 原生会话逐块处理与收尾的总墙钟耗时，包含回调。收尾已计入总时间。另行执行的 Python 支撑阻力历史更新与输入归档均不计入。 |
| `replay_archive_consume_ms` / `replay_archive_finish_ms` | 逐块归档输入的累计耗时，以及封存账本和运行清单的耗时。两者均计入 `engine_total_ms`，摘要级回测也会记录。 |
| `producer_wait_ms` / `consumer_wait_ms` / `pipeline_overlap_ms` | 深度 1 队列的生产者背压、消费者等待，以及加载与计算区间的实际交叠。 |
| `signal_persist_ms` / `transaction_persist_ms` / `snapshot_persist_ms` | 既有 typed 普通明细表的独立写入时间。 |
| `support_resistance_materialization_events` / `support_resistance_run_events` | 新物化创建的共享事件行和本次运行写入的动态事件行。 |
| `native_warmup_ms` | 请求日期之前的策略状态预热；也包含在 `native_kernel_ms` 内，不可重复相加。 |
| `universe_resolution_ms` | 股票池标准化和稳定 instrument identity 解析；独立于上述取数阶段。 |

未单列归档计时的旧报告可能将输入归档计入 `native_kernel_ms`，并把冻结块加载耗时记为零。与这些运行比较时请使用端到端墙钟耗时或 `engine_total_ms`。既有结果保持不变。

直接命中最终缓存时跳过行情数组的构建和拼装，`shard_load_ms` 和分片计数可以缺省。行情流水线仍会解析请求窗口内的并购条款和价格。股票池解析、锁等待和部分最终元数据工作仍不在上述阶段内。分片数量通过 `shards_hit` / `shards_built` 返回。原生计算线程、执行时序、成本、P&L 和持久化级别不变。

区间价格沿用十位小数的 half-up 舍入。绝对值不超过 100,000 的有限价格，若缩放误差界足以排除半值边界，内核直接按整数舍入。接近半值的价格和更大的数值走最短十进制转换，两条路径都保留零的正负号。

### 研究回测复用冻结的 SR 几何结果

回测 worker 默认启用冻结几何复用。设置 `BACKTEST_FROZEN_SR_GEOMETRY_CACHE_ENABLED=false` 并重启 worker，可让每项试验独立计算。已批准的原生 SR 试验可以读取相同冻结输入的区间确认和市场状态转换。每个候选仍独立计算信号、订单、成交、费用、止损、持仓和净值。回放在原生生命周期里按原交易日应用状态变化，重现触碰、阶段变动和失效事件。回放保留各有效交易日的日期和收盘价，以及上一根完整日线，供入场、离场、投影止损和保本止损使用。

原生 SR 内核按需复制行情阶段证据，复用区域投影，仅为有效区域计算标识哈希。内核在一次遍历中选出入场通道的最优支撑和压力，并直接在 C++ 中格式化审计记录的数字和日期。交易规则和策略修订号保持不变。原生二进制变更会改变缓存键，下次符合条件的回测会重建时间线。无需迁移数据库或缓存。

读取前，worker 核对运行中试验与回测 UUID 的绑定、课题当前批准的方案、冻结行情、参数、试验窗口和封存窗口。缓存键包含冻结清单与内容指纹、回测与预热日期、归一化检测参数、算法修订号、原生二进制和格式版本。共享审计物化也记录该缓存键。两个课题分别获准使用相同输入后，可跨进程复用。手动回测和 Paper 沿用各自的计算流程。

在回测概览中展开**支撑 / 压力区域缓存**，可查看 `summary_metrics.performance.sr_geometry_cache`。状态为 `built`（本次构建）、`hit`（已复用）或 `bypassed`（旁路）。`wait_ms`、`build_ms`、`read_ms` 和 `bytes` 分别表示等锁时间、时间线序列化时间、校验与读取时间、压缩文件大小。原生检测耗时计入内核指标。较早的报告可能没有该字段。

Compose 中 API、研究 worker 和回测管理器通过现有的 `./data` 挂载共享 `/app/data/engineering`。如果原部署在容器内保存了冻结研究资料，请在重建容器前备份工程目录，将所需数据集复制到共享目录。调整 Compose 环境中的复用开关后，重建 worker 使配置生效。

worker 使用独占构建锁、内容校验和原子重命名，将文件发布到 `QUANT_ENGINEERING_ROOT/frozen-sr-geometry`。读取者持有共享锁。Windows 通过 `pywin32` 打开并验证锁文件，拒绝重解析点，并用 `LockFileEx` 实现共享锁和排他锁。Linux 使用 `flock`。中断或损坏后可从批准的快照重建。使用与 worker 相同的工程根目录配置，在仓库根目录运行以下命令，可预览将派生几何文件收至 1 GiB 预算的清理范围。

```bash
PYTHONPATH=backend .venv/bin/python -m src.services.frozen_sr_geometry --max-bytes 1073741824
```

加入 `--apply` 执行清理。输出显示可清理、已移除和使用中的字节数，正在读取或构建的条目会跳过。

## 列式读取与分片缓存

手动、研究和验证回测共用单一 COPY 读取实现，输出原生 ABI 3 接受的 v6 Fortran-order int64/float64 数据块。manifest 使用 `read_path_revision=binary-shards-4`，旧缓存不匹配新请求，也不会自动删除。完整的前复权 OHLC 已包含拆股类公司行动，因此账本不会再次调整股数；全程未复权的序列仍由原生账本调整股数和平均成本。若公司行动前混用复权与未复权 OHLC，数据准备会失败，因为两种账本处理都无法保持单一价格口径。 加载器在释放数据时会区分内存映射和普通数组。若历史主代码和当前规范代码都缺失，会用证券 ID 生成独立标签，避免不同证券共用同一空代码。

生产者按裁剪后的日历年为完整解析 instrument 集合生成数据块，并送入深度为 1 的队列。首个非空块就绪后消费者立即开始原生计算，同时生产者准备下一块。所有冷块导入同一个 PostgreSQL 导出快照，并继续持有现有行情维护读锁。完成的数据块原子发布并可复用；失败或取消时删除尚未发布的临时目录。空年份不送入原生会话。每块计算后立即解除大数组映射；支撑/压力仅保留持久化校验所需的 instrument、symbol 与 session 日期紧凑列。

读取按稳定的 `instrument_id // 256` 桶和完整日历年分片；分片键含实际 instrument 集合、年份、schema 和读取修订，不含策略或精确请求日期。增加一只股票只改变所属桶各年份的键，同年移动结束日期可直接复用分片。完整年份可能多读窗口外行情，但只按原 coverage 范围拼装输入；每个 instrument 的 LAG 精确补入年初之前最后一条 feature，且在关联 bars 之前计算，缺失 bar 不会跳过 feature 前值。策略日线价格仍优先前复权，缺失浮点为 NaN，符号区间使用包含边界和 valid_from/id 的原有优先级。

COPY 使用固定 int8/float8 列，显式校验二进制头、列数、长度和结束标记。流式写入临时文件后按实际行数一次分配数组，不执行 COUNT 预飞，不预填全量 NaN，也不截断已分配的 Fortran 数组。NumPy 批量解码后物理重排为 session/instrument 顺序并校验同日身份冲突，再交给未修改的 C++ 内核；date_offsets 只作元数据。

`BACKTEST_READ_WORKERS` 默认 4（1–4），`BACKTEST_READ_WORK_MEM_MB` 默认 128（4–512），按回测冷建读取。并行连接导入同一个 PostgreSQL snapshot，元数据解析使用导出连接；主回测保持现有行情维护共享锁。work_mem 是每节点/每进程预算，Hash 还受 hash_mem_multiplier 影响；多回测并发时应降低读取线程或内存预算，不按连接数简单计算上限。缺少 psycopg3 时沿用启动门禁拒绝执行，不回退旧 loader。

无历史需求的三个无状态 descriptor 在固定股票池下不再加载 400 天原始历史；prev 指标仍由精确边界种子提供。状态策略以及 point-in-time 股票池继续保持 400 个日历日，不能把 descriptor 的交易日数直接当日历日数下调。原计划 C-1 的任意逐策略缩短尚未通过完整状态等价性验证，未开放不安全的热身开关。

最终缓存和分片都在文件锁内原子发布。读取失败只移除本次未发布临时文件；空分片也可缓存。最终缓存 cleanup 仍保护 active lease，共享分片保留给其他窗口复用；每日排他行情维护会一并失效最终缓存和 shards。禁止绕过维护窗口直接更新源数据。此改动不重置数据库、不改 broker 状态；回滚使用此前代码提交，重新构建派生缓存即可。

查询观察使用：

```bash
make explain-feature-query
# 单个真实 instrument 桶/年份，重复 3 次，输出 EXPLAIN JSON 与 COPY+临时文件墙钟
```

该命令只查询源表并生成本地报告，不创建回测。EXPLAIN 与 COPY 的时间分别报告，不相减推断传输成本，不声称 shared read 等于物理冷盘。性能回归必须固定策略、股票池、成本、覆盖窗口、代码版本及数据输入，前后都使用独立空目录；原生 golden 之外还需真实旧/新数组和 sidecar 差分，以及停牌、缺失 bar、改名、首日 NULL 的 PostgreSQL 契约测试。

## 排他行情维护

每日 20:15 行情更新必须通过 `run_daily_market_backfill.py` 执行。写入运行会把单例状态从 `ready` 切到 `draining`，以 HTTP 409 `market_data_maintenance` 拒绝新的普通回测、重试、研究和验证，并等待所有 queued/running job 及全部非终态研究实验结束；已有 job 继续执行。进入 draining 后不再启动新的 Paper 策略计算，已经持有共享 advisory lock 的工作可安全完成。

排空后，更新器取得 PostgreSQL 排他 advisory lock，把所有当前支撑/压力物化标记为失效，删除生成的 PreparedDataset 文件，再开始写源表。子脚本接收 `MARKET_DATA_MAINTENANCE_OWNER`，属于同一个父维护窗口。只有流水线和质量门禁都成功后才恢复 `ready`；任何失败都会进入 `failed`，之后回测、研究、验证和 Paper 计算持续阻塞，直到下一次维护重跑成功。绕过协调器直接写源表或单独运行写入子脚本属于不支持的操作，因为可能留下陈旧派生缓存。

原生包使用 C++20、`pybind11==3.1.0`、`-O3`、`-DNDEBUG` 和平台标准线程编译/链接参数构建，并明确禁用 fast-math。ABI 要求为 `3`，`KERNEL_VERSION` 仍为 `cpp-v1`，因为并行执行没有改变交易算法或结果语义。本地开发执行 `.venv/bin/pip install -e backend/native`；Docker 在 Linux builder stage 生成 wheel，runtime stage 只安装该 wheel。应用启动时会拒绝 ABI 不匹配的 wheel。

原生 `run_backtest(dataset, strategy, options, control_callback)` 覆盖 Trend、Mean Reversion、Momentum Breakout、Island Reversal、Double Bottom、Head-and-Shoulders Bottom、Rounded Bottom、V Reversal 和 Support/Resistance。内部 `options.thread_count` 对直接原生调用方默认 `1`。单次调用只是有状态 `BacktestSession` 的单块包装；`consume(chunk)` 跨块保留现金、持仓、最后价格、下一有效交易日待执行信号、历史计数、形态与支撑/压力状态及全局 session index，`finish()` 统一输出最终账本。它零拷贝读取 PreparedDataset v6 NumPy buffer，在 warmup 与正式 session 复用同一个固定线程池，并在日期之间设置 barrier；每个正式 session 只调用一次 Python control callback；`start_date` 之前的行只预热有界历史、形态/支撑压力状态和动态股票池计数，不生成 signal、trade、equity 行或回调。Pattern 与 Support/Resistance 状态在线程启动前按 instrument 初始化，每个线程只修改自己标的的状态并写入独立结果槽；多行异常按最低输入行确定性重抛。typed `KernelResult` 为 signals、trades、equity/positions、universe diagnostics 和支撑/压力审计 vector 提供只读 NumPy view 与 canonical JSON 列，并提供只读线程/session/耗时性能数据。共享原生账本保留 T 日收盘/T+1 开盘、SELL-first、共享现金、确定性强度排序与阈值、仓位上限、分阶段目标、最低佣金、不利滑点、公司行动、稳定 identity、缺失开盘、动态股票池 exit-only、已核定并购结算及其他退市冲销。

Paper 日信号会把有界历史和当前组合状态转换为内存 v6 列式视图，再调用 `evaluate_day(dataset_day, strategy, portfolio_state)`。回归测试要求其 action、顺序、reason、score 和 canonical metadata 与对应原生回测 session 完全一致。

冻结 golden fixture 保存九个策略切换前的 oracle 和纯 STL 重构前完整账本结果。`native_nine_strategy_golden.json` 对固定 `20 symbols × 120 sessions` 矩阵中的全部 typed signals/trades/equity/positions/audit vector 计算指纹，并记录用于恢复 oracle 的准确 base commit 与 diff digest。原生测试还按 `1e-10` 数值容差覆盖逐日排序、原因、metadata、分阶段审计和支撑/压力生命周期证据；Paper 测试会在全部 mock Alpaca 的前提下比较日评估与同日回测信号契约。这些检查是语义回归证据，不等于数据库规模性能门槛。

支撑/压力使用不包含 Python 头文件的 `support_resistance_core.hpp/.cpp` 纯 STL 状态机实现 cache identity、完整 Pivot zone identity、`1e-10` half-up 价格规范化、确定性加权 Theil-Sen 拟合、冻结几何、四状态演进、pending outcome、posterior 证据、入场通道、退出和 typed 审计。`support_resistance_kernel.cpp` 只在释放 GIL 前转换 Python 边界 DTO，并在计算结束后转换 typed 结果。Python 只查询并锁定缓存表、hydrate 原生输入，并把最终 typed vector 适配为持久化行；不存在另一套 detector 或交易状态机。`run_backtest` 的 S/R warmup 和正式 session 计算全程无 GIL，唯一计算期获取点是每个正式 session 一次的 control callback。

### 支撑/压力审计收尾

仅用于输出的事件在每个标的/交易日计算后序列化并释放对象树，保留全部事件及原有 instrument/顺序。JSON 对象编码按引用读取，不再深复制对象。最终审计导出和状态释放均释放 GIL；内部可选的 `finalizing_callback(completed_instruments, total_instruments)` 在标的之间检查取消，不额外调用日级 control callback。心跳线程可以在导出期间继续运行。

原生审计输出提供 typed 事件、日期、zone、score、价格列、物化事件标志，以及每行唯一生成的只读 canonical JSON。持久化只校验被选择的行一次，并把原 JSON 通过现有每批 5,000 行 COPY 流程写入。缓存复用时，原生标志直接选出动态行，不遍历或解码共享生命周期 payload。几何、身份、严格 JSON 校验及事务回滚保持不变。

沿用已有进度结构：原生导出为 85–88%，明细准备为 88%，区域/状态/事件持久化为 90–98%，提交为 99%。导出计数单位是标的，持久化计数单位是该阶段组内的行。写入批次前检查取消。当前持久化审计契约为 v3：价格字段采用不限整数位的 NUMERIC 并保留十位小数量化。附加 DDL 按文档的备份与预检流程执行；旧物化不能满足 v3 缓存契约。使用 `.venv/bin/pip install --no-build-isolation --no-deps -e backend/native` 重编译本地 wheel，待活动任务停止后重启回测 manager。已取消的运行保持取消，重编译不会重试它们。为验收启动后端时继续关闭两个 paper scheduler 开关。

只读基准预检：

```bash
make benchmark-backtests BENCHMARK_ARGS="plan"
```

`plan` 会报告目标数据库、原生 ABI/build、case、服务状态和完整写入授权范围，但不创建 `StrategyRun`。固定完整矩阵包含 1 个 benchmark-only Draft Strategy、105 个冻结 Python baseline run 和 159 个 native correctness/performance run（合计 264 个 `StrategyRun`）；`currentlyRunnableNativeRunCount` 会另外暴露缺失策略 fixture，不能因缺失 fixture 静默缩小授权范围。correctness、screening 和 confirmation 必须显式增加 `--apply`，且工作区干净、无 queued/running job、`RESEARCH_WORKER_ENABLED=false`、两项 paper scheduler 配置为 `false`、`BACKTEST_WORKER_CONCURRENCY=1`。screening 和 confirmation 还必须提供 `--baseline /path/to/frozen-python-report.json`；命令会计算每项速度与 RSS 门槛，缺少任一 baseline case 都会阻断验收。每个测量 case 先预热一次，再正式运行五次，并保留每个 run ID。在报告准确数据库、服务状态和预计 run 数并取得明确授权前，不得执行写入模式。

screening 覆盖九策略 `500 symbols × 1 year` warm `summary`，要求原生中位速度至少为冻结 Python 基线的 `5×`。confirmation 覆盖 Trend、Double Bottom 和 Support/Resistance `3,640 symbols × 5 years`：cold `summary ≥3×`、warm `summary ≥5×`、warm `full ≥2×`，且峰值 RSS 不高于基线。cold 包含数据库读取与 v6 缓存构建，warm 从相同结构缓存开始。若 cold 未达到 `3×`，下一实现步骤是 PostgreSQL COPY 流式构建列式缓存，不能降低门槛。

不能凭单元测试或 synthetic smoke 宣称通过性能门槛。只有另行授权的数据库规模矩阵全部达标，候选才可部署。索引或 SQL 查询改动仍必须有真实 `EXPLAIN ANALYZE` 证据，不能从 synthetic 测试推断改善。

当前内核无需 Numba。把进程并发数提高到 `4` 以上、修改 SQL 或索引、引入环形缓冲区及进一步优化形态策略，都需要对照本文门槛提供实测证据并另立改动。

图表发布需记录生产构建的 shared 与回测详情 First Load JS，并确认 Lightweight Charts 使用独立 chunk。固定 fixture 使用 1,500/5,000 个权益点、200 个事件以及 500 根 K 线/100 个 marker；在同一生产 Chromium 连续测量 5 次，要求数据就绪到 chart-ready 中位数不超过 100 ms、平移缩放平均不低于 55 FPS，且图表主线程任务不超过 50 ms。
