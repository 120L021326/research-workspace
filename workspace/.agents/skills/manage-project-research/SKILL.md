---
name: manage-project-research
description: 在独立研究 workspace 围绕用户研究目标开展调研，选择有界诊断并保存必要结果。
---

# 管理项目研究

读 AGENTS、[START_HERE](../../../research/START_HERE.md) 和 STATE，以用户完整目标选择下一步。问题和主线判据见 [STRATEGY](../../../research/STRATEGY.md)，续行、路径重评和暂停处理见 [WORKFLOW](../../../research/WORKFLOW.md#主目标与每次续行的选择)。科学权限与资源分别见 [AUTONOMY](../../../docs/AUTONOMY.md)、[COMPUTE](../../../docs/COMPUTE.md)，科学身份和分母见 [PROTOCOL](../../../docs/PROTOCOL.md)。

**研究发现与实验衔接。**

需要前沿论文筛选、idea 发现、查新或机制深化时，使用全局 `$research-discovery`，并传入当前项目和具体问题。先从当前可用 skill 按名称定位；未列出时查 `CODEX_HOME/skills/research-discovery/SKILL.md`（CODEX_HOME 未设置则为 `~/.codex/skills/research-discovery/SKILL.md`）。未安装时说明缺口，仍可按本 skill 与项目既有规则开展研究。

按STRATEGY先认真理解直接近邻、机制来源和强替代，再决定推进；不以调用skill、来源数量或单个可用实现代替调研充分性。围绕一类架构／负载的共有问题说明机制与边界，具体模型／case作为验证载体。记录实际阅读范围、关键缺口及独立复核身份；关键候选交接实验前按research-discovery复核最近工作、竞争解释与诊断判别力，实质修正只重核受影响部分。

收到已有 idea／诊断计划的实验交接时，消费已有调研、机制对照与复核依据，直接接管准备、实验与结果复核，不重做未受影响的研究发现循环；新发现可能改变判断的关键文献缺口先补清，结果再更新同一 idea。授权、服务器与科学准入全部沿本项目规则，全局 skill 不提供旧项目预算或资源身份。

保存必要 idea、文献与源码依据、实验代码和配置、实际结果及唯一负结果，使用 [五类研究模板](../../../research/templates/README.md)。idea 同页更新并维护 IDEA_INDEX，普通申请失败、SSH／下载重试和精简只在对话说明，不建立独立报告、维护目录或证据包。已验证的普适经验合并到 [服务器故障手册](../../../docs/SERVER_TROUBLESHOOTING.md)，影响复现的环境事实写入对应实验说明或清单。

实现采用最小必要改动，只检查真实受影响范围，不为假想情况增加防御框架。阶段结束按 [CLEANUP](../../../docs/CLEANUP.md) 处理明确冗余，无项即结束；实例期限依据平台值、用户截止或时长推导，全部实验与审核结束且无明确后续时按 COMPUTE 退出；不由收尾派生新阶段、释放实例或改变科学准入。资产预算与必要导出见 [STORAGE](../../../docs/STORAGE.md)，旧科研冻结字节保持。

idea 交付按 [IDEA 模板](../../../research/templates/IDEA.md) 更新稳定说明页和 IDEA_INDEX。

导航、交接和当前工作规则只维护当前有效版本，不保存或追补旧版，不把日常更新或缺失旧 SHA 当作实验完整性错误；新实验清单改用普通链接引用这些页。具体范围及实际科研证据的严格核验见 [当前文档与冻结证据](../../../docs/PROTOCOL.md#当前文档与冻结证据)。
