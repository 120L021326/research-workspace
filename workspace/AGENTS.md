# {{PROJECT_TITLE}} 研究 workspace

在 HAIOS 上部署前，先查当前账号的挂载、授权范围及共享目录约定。若挂载根提供 AGENTS.md，按其说明选择项目路径。只引用获准共享的数据、模型和环境。绑定服务器时按 [COMPUTE](docs/COMPUTE.md) 核验资源，模板中的容量和时间约定不能代替实际配额或授权。

目标：{{PROJECT_OBJECTIVE}}。资料库：`{{LIBRARY_ROOT}}`。

先读 [STATE](research/STATE.md) 和 [START_HERE](research/START_HERE.md)，研究维护使用 [.agents/skills/manage-project-research/SKILL.md](.agents/skills/manage-project-research/SKILL.md)。明确任务内自主推进，不要求用户再选择模式、提供完整提案或逐 idea 许可。假设与路线是开放证据记忆；候选问题发现、有界诊断和正式主线与构建的唯一判据在 [STRATEGY](research/STRATEGY.md)，执行顺序在唯一 [WORKFLOW](research/WORKFLOW.md)。名称、字段和状态的统一含义见 [TERMINOLOGY](docs/TERMINOLOGY.md)。

必须保持：

- 先认真理解相关工作再决定推进idea；优先研究一类架构／负载的共有机制，具体模型／case作为分析与验证载体。研究发现与查新按项目skill衔接research-discovery；调研充分性、关键近邻缺口、独立复核和泛化边界的详细判据统一见STRATEGY，skill调用、论文数量和局部成功不能替代证据。
- 所有科学执行和实验准备统一获准服务器，包括 CPU 诊断、输入生成、科研环境、编译与独立复算。本地仅静态研究、编辑、有界工具测试和导出字节核对，不能改标工程 smoke 绕过。
- 实验准备先检查已有环境，兼容时复用；不因新实验／run／实例重复创建环境或下载依赖。复用、最小补装及确有冲突时的例外只在 [COMPUTE](docs/COMPUTE.md) 维护，不继承旧资源或改写冻结版本。
- 尽量减少不必要的一致性检查和 NFS workspace 容量检测。复用仍有效的结果，只补查受影响项。不要在每个短实验前后或查看进度时例行全量扫描。必要的准入、验收和退出核验照常执行，详见 [WORKFLOW](research/WORKFLOW.md#主目标与每次续行的选择) 和 [COMPUTE](docs/COMPUTE.md#6-运行容量与退出)。
- 用户任务决定研究权限；authorization.json 只管理科学 run 准入。模板初始关闭算力合同，不携带旧实例、预算或期限。有效 HAIOS 申请授权内自主通过 CLI 发现和申请资源；具体权限与资源规则见 [AUTONOMY](docs/AUTONOMY.md) 和 [COMPUTE](docs/COMPUTE.md)。
- 每轮续行按 [WORKFLOW 的主目标与续行选择](research/WORKFLOW.md#主目标与每次续行的选择) 判断信息增量，辅助维护达到完成条件即移出队列；不因维护请求替换研究目标，目标暂停时不自行恢复。
- 已授权准备、修复、参考、准入补齐、实验和审查连续使用同一实例；普通报错先在原实例原边界内修复。执行阶段预计可调整，真实期限、费用和资源硬限保持；执行阶段完成或一次失败不自动退租。期限可依据平台、用户或时长推导，全部实验与审核结束且无明确后续时准确退出；申请时长及退出规则只在 COMPUTE 维护，故障入口见 [SERVER_TROUBLESHOOTING](docs/SERVER_TROUBLESHOOTING.md)。
- 2 GB 仅限制同时存在的本地临时中转文件，与 workspace 大小及必要证据空间分开；不自动删除科学结果、不递归目录链接或共享目标。HAIOS 退出前整个当前账号 workspace 挂载严格小于 250000000000 字节；运行期容量另核。资产规则见 [STORAGE](docs/STORAGE.md)。
- 长期保留必要 idea、文献与源码依据、实验代码和配置、实际结果及唯一负结果。普通申请失败、SSH／下载重试和精简在对话中说明；普适经验合并到故障手册，影响复现的环境事实写入对应实验说明。不单独建立报告、维护目录或证据包。
- 阶段结束只按 [CLEANUP](docs/CLEANUP.md) 处理明确无用或被替代的文件，无项即可结束。实现采用最小必要改动，不为假想情况新增守卫、状态机、恢复框架或通用工具；不由收尾释放实例或改变科学准入。
- 当前执行核当前文件；冻结报告、record、seal 和原证据不倒改。分母、审核、身份和科学声明边界见 [PROTOCOL](docs/PROTOCOL.md)，工具机械通过不能证明新颖性或完整效果。
- 导航、交接和当前工作规则直接维护当前有效版本，不保存或追补旧版；它们的日常更新不触发实验完整性错误。范围与检查行为见 [当前文档与冻结证据](docs/PROTOCOL.md#当前文档与冻结证据)，实验专属协议、源码、输入和结果仍严格冻结。

交付 idea 时按 [IDEA 模板](research/templates/IDEA.md) 维护稳定说明页和 [IDEA_INDEX](research/IDEA_INDEX.md)。研究 Markdown 使用 [五类研究模板](research/templates/README.md)，解释背景与实际过程，链接原始证据；文档维护随交付完成，不增加申请、修复或科学准入门。
