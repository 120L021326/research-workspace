---
name: managing-haios-workloads
description: 在本机通过 haios CLI 处理 HAIOS 登录、会话续期、Windows 凭据与查询，管理 Task、Job、Experiment 的创建、快照启停与释放，以及在服务器 API 更新后维护 Windows 适配客户端、构建并验证原命令。
---

# HAIOS 工作负载与本机 CLI

此技能配合 research-workspace 的 Windows CLI 使用。先用 `(Get-Command haios -CommandType Application).Source` 和 `haios --version` 确认实际客户端。公开版版本号为 `0.1.2+workspace.api-v2.4`，首次登录由使用者指定可信的 HTTPS 站点。

- **日常操作**　查[CLI 命令参考](references/cli-contract.md)。其中列明查询范围、CPU/GPU 参数、个人 SSH 设置、快照暂停与资源释放的区别。
- **维护与离线验证**　查[适配与验证](references/adapter-maintenance.md)。源码在仓库的 `haios/` 目录。使用者明确要求适配时，先核对实际出错命令和服务器契约。

## 会话与自动登录

- 日常直接执行获准的业务命令。CLI 自动保存服务器下发的续期，不在每条命令前检查登录，不安排后台保活。需要诊断时用 `haios auth status` 在线核对或用 `haios auth status --local` 查看本地信息，两者都不触发密码重登。
- 用户可在本机交互终端运行 `haios login --remember`，经本人输入密码并验证身份后启用 Windows 凭据管理器。已启用的业务请求遇到 HTTP 401 时会自动尝试一次恢复。诊断命令显示 401 时，先用一条已授权的只读业务命令验证恢复。403、网络故障和服务器错误分别排查，避免反复登录。
- 首次登录或自动认证失败时，由用户在终端输入密码。普通 `haios login` 只保存会话。不要索取、回显或通过聊天、命令参数、管道、配置文件转交密码。仅在用户要求时执行 `haios logout` 退出，或 `haios logout --forget` 退出并删除保存的 HAIOS 凭据。详见[登录与查询](references/cli-contract.md#登录与查询)。

## 执行工作负载操作

1. 按本次请求选择查询或写操作。创建时按需要查看节点、可用镜像和集群，解析镜像 ID、GPU 配置及资源。对会改变目标或资源分配的歧义，先向用户确认。
2. 启停或释放前，匹配类型、名称、所有者、数字 ID 或 UID 和当前状态。`exp stop` 请求可恢复的暂停，`exp delete` 释放资源；快照不可用时向用户说明。
3. 收到 `Accepted` 后，用回执中的 workload UID 回读相应列表或详情。创建要看实际运行状态；释放要看退出活动列表及完成状态。超时或回执不完整时先查原对象，再决定是否重试。详见[回执与重试](references/cli-contract.md#回执与重试)。

既往测试实例和创建权限属于当时的请求。后续维护可先完成本地构建、离线回归和已授权的只读检查；需要实机创建时，以当前请求授权的范围为准。
