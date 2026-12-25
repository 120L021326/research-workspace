# {{PROJECT_TITLE}}

研究目标：{{PROJECT_OBJECTIVE}}

从 [研究入口](research/START_HERE.md) 开始；看当前进展读 [STATE](research/STATE.md)，看各项想法读 [idea 总览](research/IDEA_INDEX.md)。本项目保存代码、调研与必要结果，论文原件引用 `{{LIBRARY_ROOT}}` 中的一份。

新项目历史为空，科学资源合同默认关闭。已有用户任务内直接开展研究；需要科学执行或平台申请时按 [当次授权](docs/AUTONOMY.md) 和 [计算资源](docs/COMPUTE.md) 落实真实边界，目录创建不授予算力。所有科学执行及准备在服务器，本地以代码和小型证据为主。期限可用平台值、用户截止或申请时长推导；全部实验与审核完成且无明确后续时核容量后准确退出。

研究判断见 [STRATEGY](research/STRATEGY.md)，执行顺序见唯一 [WORKFLOW](research/WORKFLOW.md)，科学证据见 [PROTOCOL](docs/PROTOCOL.md)，导出与清理见 [STORAGE](docs/STORAGE.md)。研究文档使用 [五类研究模板](research/templates/README.md)；同一 idea 沿新证据更新一篇说明，不复制历史原文。

先认真理解已有工作再决定推进，围绕一类架构／负载共有的问题形成机制，以代表模型／case验证适用边界。具体覆盖服从用户任务；相关研究、关键缺口、独立复核和泛化证据按STRATEGY判断，不由单个可用实现、论文数量或局部成功确立研究主线。

统一名称见 [TERMINOLOGY](docs/TERMINOLOGY.md)：研究阶段、执行阶段、当前进展和机器状态分别记录。阶段结束按 [CLEANUP](docs/CLEANUP.md) 处理明确冗余，无项即可结束，再继续原实例的获准后续。普通运维在对话中说明，普适经验合并到既有手册，不单独生成维护报告或证据包；阶段收束不释放实例或改变科学准入。

~~~text
python -B -X utf8 scripts/research.py --help
python -B -X utf8 scripts/compute.py --help
python -B -X utf8 scripts/research.py search "相关问题"
~~~

空项目或具备完整所需证据的 workspace 可运行 rebuild 和 check；缺原始输入的本地导出镜像仅核导出范围，不能声明完整重跑或全量科学检查通过。
