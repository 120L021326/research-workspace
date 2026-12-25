# 研究入口

导航与交接按当前有效版本阅读和更新，不要求历史备份；旧版缺失或旧 SHA 失配不作为实验完整性错误。范围见 [PROTOCOL](../docs/PROTOCOL.md#当前文档与冻结证据)。

先读 [STATE](STATE.md) 了解真实任务、进展与下一步。已有用户目标就按范围继续静态调研；初始化空账本或关闭的科学资源合同不是等待用户重述任务的理由。

阅读已获得的想法，从 [IDEA_INDEX](IDEA_INDEX.md) 到各项稳定说明页，再按带解释的链接查原调研、决定和结果。新项目初始没有 idea；交付说明使用 [IDEA 模板](templates/IDEA.md)。索引不限制 agent 发现新问题。

| 当前要做的事 | 阅读位置 |
|---|---|
| 区分研究阶段、执行阶段、当前进展、登记状态与实例身份 | [TERMINOLOGY](../docs/TERMINOLOGY.md) |
| 发现或比较问题、选择最小诊断或正式主线 | [STRATEGY](STRATEGY.md)、[HYPOTHESES](HYPOTHESES.md) |
| 准备一次研究并跟踪闭环 | 唯一 [WORKFLOW](WORKFLOW.md) |
| 确认用户允许的研究、平台申请和科学资源合同 | [AUTONOMY](../docs/AUTONOMY.md) |
| 申请、环境与输入准备、运行、原地修复和退出 | [COMPUTE](../docs/COMPUTE.md) |
| 冻结协议、核分母、独立审核和封存 | [PROTOCOL](../docs/PROTOCOL.md) |
| 选择本地证据、导出、记录重跑范围或清理 | [STORAGE](../docs/STORAGE.md) |
| 每个执行阶段结束后收束精简并交接下一工作 | [CLEANUP](../docs/CLEANUP.md) |
| 编写 idea、调研、结果、决定或必要计划 | [文档规范与模板](templates/README.md) |

工具帮助：`python -B -X utf8 scripts/research.py --help`、`python -B -X utf8 scripts/compute.py --help`。research/runtime-manifest.json 绑定当前工具；代码维护验收后更新它，不改旧冻结报告中的身份。
