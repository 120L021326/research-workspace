# 科学协议与证据核验

本文件维护实验登记与执行身份、评价分母、审核与封存。研究阶段选择见 [STRATEGY](../research/STRATEGY.md)，服务器准备与资源准入见 [COMPUTE](COMPUTE.md)，资产导出见 [STORAGE](STORAGE.md)，统一名称见 [TERMINOLOGY](TERMINOLOGY.md)。研究阶段和执行阶段不新增 CLI schema 或状态。

## 冻结本轮问题与实际身份

用现有 research/templates/scientific-protocol.json 写协议，experiment-plan.json 写登记计划。问题对应当前用户任务，记录 study、机制、主要干预、竞争解释、匹配对照、数据与模型、评价和继续／调整／停止条件。主要干预与消融用于辨别因果，不禁止必要的架构或表示协同调整。

申请前可以先固定源码、来源／许可／版本、取得计划、预备分母和基线；实例、环境及科学输入的真实身份在服务器准备后补齐冻结，不要求这些申请后事实阻挡平台申请。所有科学与实验准备统一服务器，包括 CPU 诊断和独立科学复算；隔离环境与实际工具链按 COMPUTE 核验。

协议必须绑定实际字节：

- source manifest：本轮运行源码路径、bytes／SHA 与部署身份。
- data manifest：真实输入单位、partition、配对统计单位、数量和输入身份；asset lock 绑定实际模型或算法资产。
- environment／baseline：实际解释器、依赖、原生工具链及匹配对照的证据。
- evaluation／budget：主指标、质量条件来源、计时与完整成本边界、统计方法、资源上限和停止条件。

模板占位符、计划路径、聊天或索引不是冻结证据。当前执行源码、输入和许可只接受当前已核文件，不能由历史包替代；历史引用才可按原路径＋SHA 读取历史原字节。协议字段 `scientific.execution_layout.source_manifest_base` 的字符串取值 `local_workspace_root` 在服务器执行时指已核资源回执绑定的服务器项目根；这不是名为 `local_workspace_root` 的嵌套字段，也不要求原始输入下载回用户电脑。

诊断冻结自身的有限输入与数值参考实现（reference），列明未覆盖项；不要求最终创新或完整正收益事先成立。`claim_scope` 是科学声明范围，使用已有 `engineering_diagnostic`、`feasibility`、`task_quality` 或 `deployment`；`purpose` 是执行用途，科学诊断保持 `research`，不能改标 `engineering_smoke`。研究阶段留在文档中，不向登记计划新增工具不支持的 `study_stage`。

实验登记 ID 使用 `record.id`／`experiment_id`，执行身份使用实际 `execution`／`run_path` 及协议和源码身份，报告 ID 则标识报告目录和 seal；HAIOS `container_id`／`workload_id` 标识平台实例。它们分别记录，不凭空补出独立 `run_id`。现有 `plans` 命令和 `planned:<id>` 检索前缀覆盖全部登记项，不表示当前状态必为 `planned`。

## 冻结评价并保留分母

质量—成本取舍依据当前任务事前确定，不沿用不相关旧阈值，也不为成功事后放宽冻结门槛。合成 fixture、局部微核或必要条件诊断只支持其范围；任务效果或系统加速主张须另有完整工作负载、强基线、公平质量和完整成本。

当前科学运行的逐单位账本必须满足：

~~~text
planned = attempted + skipped
attempted = completed + failed
~~~

失败与跳过保留在原分母，说明实际原因及统计处理。输出、计数和运行身份来自本轮，不能借另一 run 的结果补足完成声明。未测、未执行或控制程序中断如实记录，不能写成机制反证。

## 审核、报告与封存

实际审核记录审核者、读取范围、独立复算方法与输出、未覆盖内容及限制。封存绑定报告和必要结果的真实字节。登记状态 `completed` 表示执行完成，`verified` 表示所列范围证据已审核，不能替代新颖性、强基线公平性、任务质量或目标设备收益判断；单位计数和资源回执中的同名字段按各自对象解释。旧报告不批量升级状态。

研究结果按 [REPORT 模板](../research/templates/REPORT.md) 写 research/reports/<id>/REPORT.md，使用现有 research-report-v1 record。草稿用真实 draft/unknown 判断与审核范围，files 绑定当前正文 SHA／bytes；尚未审核不 seal，编辑可编辑草稿后同步 record 文件身份并 rebuild，保留未封存警告。文献调研及决定使用对应 [文档模板](../research/templates/README.md)，不把决定页自动注册为一次科学结果。

`report.kind` 是非空文本的报告分类，沿项目已有分类填写；它不是 `purpose`、`claim_scope` 或登记状态的枚举。文档维护进展、执行结果和科学判断分别写明，不因文件名 `REPORT.md` 或封存就称科学运行成功。

冻结后的协议、报告、record、seal 和原证据保留原字节。协议实质修订另存；终态失败 run 的修复重跑用新的 bugfix／replication run 引用原失败，不倒改原完成或结果。当前 STATE 与流程是持续入口，不作为永久冻结的科学输入。工具更新后核当前身份和受影响功能，不要求普通恢复反复封存所有历史。

## 当前文档与冻结证据

导航、交接和当前工作规则以当前有效版本为主，直接原位更新；不要求保存历史版本、制作每日快照或追补旧字节。旧清单中这类文档的 SHA 失配或旧版缺失，不作为实验完整性错误，也不成为后续研究的待办。

此规则按项目根目录下的明确路径生效：`README.md`、`AGENTS.md`、项目研究 skill；research 下的 `STATE.md`、`START_HERE.md`、`IDEA_INDEX.md`、`HYPOTHESES.md`、`USER_CONTEXT.md`、`WORKFLOW.md`、`STRATEGY.md`；`research/ideas/*.md` 的直接说明页；`docs/preallocation/CURRENT_SESSION.md`；docs 下的 `AUTONOMY.md`、`PROTOCOL.md`、`COMPUTE.md`、`STORAGE.md`、`CLEANUP.md`、`TERMINOLOGY.md`、`SERVER_TROUBLESHOOTING.md`，以及 `research/history/relocations.json` 当前位置映射。可选文件不因这份范围说明而必须创建，确切匹配规则在 scripts/evidence_store.py。

新实验和报告清单只冻结复现实验所需的实际证据，导航页使用普通路径链接。旧 record／seal 中已有的导航引用不倒改；历史检查将其标明为 `current_document`、`frozen_identity_verified=false`，不宣称旧 SHA 已通过，也不把当前正文冒充旧版。仅供这类文档使用的旧归档不再是核验依赖。生成器的 creation.json 只是初始复制记录，不要求持续保有导航文档的初始字节。

实验专属协议、源码与输入快照、配置、结果、分母、审核、报告、record／seal 和实际资源回执仍按原字节核验；`authorization.json` 等可执行资源合同也不在豁免范围。规则不按 `.md` 后缀或文件名全局放宽，run 源码快照里的同名文档仍属冻结证据。当前执行／准入及显式按 SHA 读取旧字节继续严格核验；需要冻结的实际实验条件应写入实验专属协议或快照，不依赖可变交接页。

当前交接仍须内容真实、链接有效；当前位置映射仍须可解析，且其中的实验原证据仍须核验。普通维护只更新当前文档和受影响索引，无需重新封存实验或补档；索引过期时 rebuild 即可。

## 完整核验与本地阅读范围

完整源码／输入预检、独立科学复算、封存和科学索引验收在具备完整资产的服务器项目根完成。当前工具会读取原始输入字节。本地导出包（旧称 compact）仅核已取回文件与实际审核范围；缺大资产就声明完整本地重跑／全量核心核验不可用，不删旧引用或将缺资产检查改成通过。阶段结束按 [CLEANUP](CLEANUP.md) 处理本次明确冗余，无项即结束，不要求独立收束记录；导出和历史证据保留规则见 STORAGE。

作者报告、个人推断、数学分析、估算、工程检查、局部实验和完整任务结果分别标注；交付阶段与可行性判断按 STRATEGY。工具核验身份、结构、计数和一致性，不能代替科学判断或远端部署／启动／取回／释放的实际验收。
