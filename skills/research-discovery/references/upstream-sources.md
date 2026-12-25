# 上游来源与适配范围

核验日期：2026-11-02。此 skill 是项目衔接适配版；引用以下固定版本的方法指导，不运行或声称安装了上游整包。许可证原文保存在 [upstream-licenses.txt](upstream-licenses.txt)。

## ARIS：主要研究发现流程

仓库：[wanshuiyin/Auto-claude-code-research-in-sleep](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/tree/c485faa59a68e51c6575dea67ca57abc7a6a2b9c)。固定 commit：`c485faa59a68e51c6575dea67ca57abc7a6a2b9c`。

实际读取以下 Codex 适配文件；每个链接均固定到上述 commit：

| 文件 | 采用的方法 |
|---|---|
| [idea-discovery](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/c485faa59a68e51c6575dea67ca57abc7a6a2b9c/skills/skills-codex/idea-discovery/SKILL.md) | 文献→候选→查新→批判→深化的组合顺序 |
| [research-lit](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/c485faa59a68e51c6575dea67ca57abc7a6a2b9c/skills/skills-codex/research-lit/SKILL.md) | 从本地证据与多来源搜索形成研究地图 |
| [idea-creator](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/c485faa59a68e51c6575dea67ca57abc7a6a2b9c/skills/skills-codex/idea-creator/SKILL.md) | 候选生成、可行性与机制差异的反复比较 |
| [novelty-check](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/c485faa59a68e51c6575dea67ca57abc7a6a2b9c/skills/skills-codex/novelty-check/SKILL.md) | 主张分解、最近工作与可核实差异；区分邻近与直接覆盖 |
| [research-review](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/c485faa59a68e51c6575dea67ca57abc7a6a2b9c/skills/skills-codex/research-review/SKILL.md) | 独立批判与反对意见反馈 |
| [research-refine](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/c485faa59a68e51c6575dea67ca57abc7a6a2b9c/skills/skills-codex/research-refine/SKILL.md) | 锚定用户实际问题，依据反馈深化方法与诊断 |

本地适配：候选数按信息价值决定；日期使用滚动范围；关键近邻深入相关全文与必要源码；评审继承当前模型和配置；实验进入当前项目 skill。上游固定分数、GPU pilot 预算、模型／评审服务、辅助程序、wiki、输出目录及工作流状态机未引入，不设置自动更新。

## Scientific Agent Skills：选择性方法补充

仓库：[K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills/tree/a25cf9ec00e2745d03f8704acf6f6919694ccd9a)。固定 commit：`a25cf9ec00e2745d03f8704acf6f6919694ccd9a`。

| 文件 | 采用的方法 |
|---|---|
| [literature-review](https://github.com/K-Dense-AI/scientific-agent-skills/blob/a25cf9ec00e2745d03f8704acf6f6919694ccd9a/skills/literature-review/SKILL.md) | 检索与筛选可追溯、全文质量评估、版本关联、来源与主张核验 |
| [hypothesis-generation](https://github.com/K-Dense-AI/scientific-agent-skills/blob/a25cf9ec00e2745d03f8704acf6f6919694ccd9a/skills/hypothesis-generation/SKILL.md) | 观察、假设、预测与证据分开；竞争解释、可区分预测、证伪与不确定结果 |
| [scientific-critical-thinking](https://github.com/K-Dense-AI/scientific-agent-skills/blob/a25cf9ec00e2745d03f8704acf6f6919694ccd9a/skills/scientific-critical-thinking/SKILL.md) | 实验单位、分母、混杂、主张范围与可追溯批判 |

本地适配：只提取适用于项目的研究方法；临床评估框架不直接套作硬件论文评分；不引入其专属脚本、JSON 模板、外部 API、付费生成或通用人工签核流程。研究选择、科学执行及资源权限仍取自用户当前任务与项目规则。

## 验证范围

固定版本和许可核验只证明本次来源可定位。skill 结构检查与合成情景行为验证不证明真实检索召回率、idea 新颖性、科学正确性或实验收益；这些需在实际研究任务中根据一手来源和实验判断。
