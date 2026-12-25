# 研究文档模板

长期材料只围绕必要 idea、支撑论证的文献与源码、实验代码和配置、实际结果及必要负结果。模板用于帮助说明问题，按任务需要使用，不为填模板创建文档或空表。统一名称见 [TERMINOLOGY](../../docs/TERMINOLOGY.md)。

## 按研究目的选择模板

| 文档 | 回答什么 | 模板 | 位置与更新 |
|---|---|---|---|
| idea 说明 | 问题、机制、证据与下一步是什么？ | [IDEA](IDEA.md) | research/ideas；一项一页，同页更新 IDEA_INDEX |
| 文献／源码调研 | 已有覆盖与决定性未知是什么？ | [LITERATURE_REVIEW](LITERATURE_REVIEW.md) | literature/notes；记录实际阅读范围与固定来源 |
| 研究结果 | 实际结果、完整分母和限制是什么？ | [REPORT](REPORT.md) | research/reports；按适用 record／seal 保存 |
| 研究决定 | 根据什么继续、调整或停止？ | [DECISION](DECISION.md) | research/decisions；短判断可直接更新对应 idea |
| 准备与执行计划 | 怎样得到可改变判断的信息？ | [PLAN](PLAN.md) | docs/preallocation；仅为实质准备或实验建立 |

普通申请失败、SSH 报错、下载重试和精简过程不单独写 REPORT.md、不新建维护目录或证据包，在对话中说明即可。已验证的普适经验合并到 [SERVER_TROUBLESHOOTING](../../docs/SERVER_TROUBLESHOOTING.md)；影响结果解释或复现的环境问题合并到对应实验说明或来源／环境清单。

## 写作与交付

先解释真实输入、处理、输出、消费者和未知，再说明干预、匹配基线和证据。作者结果、静态推断、准备完成、局部结果与完整效果分别表述；数字给单位、分母、条件和来源，未测写未测，负结果和失败分母保留。

文档长度按问题需要，不用编号、字段或 SHA 代替解释。同一内容放一处，其他入口链接；简单更新直接维护已有 idea、计划或 STATE，不复制正文。科学 JSON 协议、登记状态和 `report.kind` 沿原 schema，不为文字分类新增字段。

历史科研 report／record／seal 绑定原字节保持；导航、交接和 idea 说明维护当前有效版本，不保存或追补旧版，新实验清单不冻结这些当前页，使用普通链接。范围见 [当前文档与冻结证据](../../docs/PROTOCOL.md#当前文档与冻结证据)。交付只检查实际受影响的链接、身份和数字，不重复全量验收。阶段结束按 [CLEANUP](../../docs/CLEANUP.md) 处理明确冗余，无项即结束，不生成精简报告或后续维护阶段。
