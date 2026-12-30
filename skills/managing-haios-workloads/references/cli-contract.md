# HAIOS CLI v2.5 命令参考

适用版本 `0.1.2+workspace.api-v2.5`。安装后命令为 `haios`。接口变更、源码位置、编译器和回归入口见[本机适配与验证](adapter-maintenance.md)。

## 入口选择与证书

初始默认入口为 `public`。两个入口各有一个会话和一个可选的 Windows 凭据项。命令前缀 `haios --site campus` 或 `haios --site public` 仅选择当次入口。例如 `haios --site campus exp list -o`。没有前缀的业务命令沿用默认入口。客户端不会在请求失败后自动切换。

| 命令 | 作用 |
|---|---|
| `haios site list` | 离线查看默认入口、各入口的会话文件和校园网确认状态。文件存在不代表会话有效。 |
| `haios site configure public URL` | 可选。固定公网 HTTPS 根地址，按 Windows 默认规则验证证书。未固定时沿用 v2.4 已保存的站点或在登录时输入。 |
| `haios site configure campus URL SHA256` | 设置校园网 HTTPS 根地址和预期证书指纹。地址与公网必须不同。已有会话时只能为同一地址更新配置。更换指纹后必须重新确认。 |
| `haios site probe campus`、`haios site probe public` | 匿名检查已配置入口的 `GET /api/v2/auth/csrf/` 是否返回所需 JSON，不携带会话或保存响应 Cookie。公网也可从原会话读取地址。 |
| `haios site trust campus SHA256` | 将独立核实的指纹与本机配置比较，匹配后绑定校园网地址和指纹，允许带身份的请求。 |
| `haios site untrust campus` | 撤销本机确认，保留配置、会话和凭据。若还需远端退出，请先退出再撤销。 |
| `haios site use campus`、`haios site use public` | 更改跨终端默认入口，不会自动登录或复制会话。 |

**首次配置示例**。只填写 HTTPS 根地址，例如 `https://cluster.example.org:8443`，不加 API 路径、用户名或查询参数。请通过学校管理员等独立渠道核实校园网地址及服务器证书的 SHA-256 指纹。探测成功不证明来源可信。以下 PowerShell 代码中，`Read-Host` 的参数是提示语，请在出现提示后输入实际值。

```powershell
$url = Read-Host '校园网 HTTPS 根地址（含端口）'
$sha = Read-Host '已核实的证书 SHA-256 指纹'
haios site configure campus $url $sha
if ($LASTEXITCODE -eq 0) { haios site probe campus }
if ($LASTEXITCODE -eq 0) { haios site trust campus $sha }
if ($LASTEXITCODE -eq 0) { haios --site campus login }
if ($LASTEXITCODE -eq 0) { haios --site campus auth status }
```

校园网校验只作用于配置的 HTTPS 地址和端口，要求叶证书指纹、名称与有效期匹配。证书链须正常，或仅有单张自签名证书的 `UntrustedRoot` 错误。客户端不修改 Windows 根证书库。管理员换证后重新核实并按上述步骤更新，无需改源码。指纹接受 64 个十六进制字符，可带冒号、短横线或空格。

**本机保存位置**。目录相对 `%USERPROFILE%\.haios\`。默认入口保存在 `active-site`，可选的公网地址保存在 `public-origin`，校园网配置和确认分别保存在 `campus\endpoint` 和 `campus\confirmed-endpoint`。如与其他兼容客户端共用目录，默认入口和会话可能共享。不同版本的证书确认记录不可互相替代。

| 入口 | 会话文件 | Windows 凭据项 |
|---|---|---|
| `public` | `v2-session.dpapi`，沿用 v2.4 | `HAIOS.CLI/v2/remembered-login` |
| `campus` | `campus\v2-session.dpapi` | `HAIOS.CLI/v2/remembered-login/campus` |

## 登录与查询

不带 `--site` 的 `haios login` 会提示输入 HTTPS 地址或已配置的入口名，交互选择不同入口且登录成功后会将其设为默认值。只想单独登录时用 `haios --site campus login` 或 `haios --site public login`。

首次登录需向平台管理员核对 HTTPS 站点根地址，不填 API 路径。登录时在本机交互终端确认 HTTPS 站点和用户名并输入密码。CLI 通过 `site/bootstrap/` 核对账号，使用当前 Windows 用户的 DPAPI 加密会话，跨终端和项目复用。平台登录与实例 OpenSSH 公钥登录相互独立。

| 命令 | 行为 |
|---|---|
| `haios login` | 只保存会话，本次关闭自动重登。已有的 Windows 凭据保留。 |
| `haios login --remember` | 在交互终端验证身份后启用自动重登。再次记住仅替换当前入口的凭据。自动使用时必须精确匹配 HTTPS 站点和账号。 |
| `haios auth status` | 在线核对身份并显示当前会话的自动登录设置和 Cookie 期限。无会话、401 或核验错误时退出码非零。不会用保存的密码登录。 |
| `haios auth status --local` | 只查已保存的会话，不访问服务器或读取密码。时间为本机时区下最早的非 CSRF Cookie 到期时间，仅供参考。显示 enabled 代表已选择自动重登，无法证明凭据仍有效。 |
| `haios logout` | 清除当前入口的本地会话、停止其自动登录并尝试服务端登出。Windows 凭据保留。 |
| `haios logout --forget` | 同时删除该入口的 Windows 凭据，即使先前已经登出也可用。离线或校园网确认已撤销时仍先清除本地数据，服务端登出可能未完成。 |

**自动续期。** 正常请求收到变更的 Cookie 时更新本地会话，兼容旧版会话。服务器决定有效期和续期时机，空闲期间没有后台请求，不靠修改本地到期时间续期。

**自动重登。** 已启用时，业务请求明确返回 HTTP 401 才尝试恢复一次，先复用同账号并发更新的会话。仅读取请求和已有幂等键及原请求时间的工作负载写请求可重试。网络超时、403、429、5xx 不触发重登。保存的凭据缺失或不匹配、自动认证收到 4xx 或身份不符时，本次会话会关闭自动登录。需要恢复时由用户对同一入口重新运行 `login --remember`。不要循环提交密码，也不要为解决认证问题重新申请实例。

| 要查看的内容 | 命令 | 范围或返回值 |
|---|---|---|
| 资源概览、节点、节点用量 | `haios dashboard`、`haios node list`、`haios node usage [NAME]` | 节点表给出可用量和总量。用量按本账号可见的运行记录统计。 |
| 镜像 | `haios image list -t temp`、`-t user`、`-t public` | 依次为快照镜像、本人容器镜像和公共容器镜像。默认 `temp`。 |
| Task | `haios task list [--all \| --pending \| --done] [--json]` | 默认只列 `running`；`--pending` 包含 `queued` 和 `starting`；`--all` 合并活动与历史。 |
| Job | `haios job list [--done] [--json]` | 默认列活动的分布式工作负载。 |
| Experiment | `haios exp list [-t active\|paused\|done] [-o] [--json]` | `-o`／`--oport` 显示外部 SSH 端口。连接信息取自运行中的具体 run，未暴露时端口可为空。 |
| 日志、事件 | `haios task log ID [--download]`、`haios job log ID`、`haios exp log ID`、`haios task events ID` | 运行中读取日志流，结束后读取可用历史。Task 下载写入当前目录的 `container-<数字ID>.log`。 |

列表的 `--json` 输出数组。脚本可按 `uid` 定位，按 `kind` 区分 `task`、`distributed`、`experiment`，按 `api_status` 查看服务端原始状态。`container_id`、`lab_name`、`status` 等兼容字段继续提供。支持 ID 的日志、事件和生命周期命令可使用数字 ID 或完整 workload UID。

## 创建

三类命令都需要 `--name` 和一个镜像选择器：`--image NAME:TAG` 或 `--image-id ID`。镜像须为 `ready` 且可用，名称有多个匹配时改用 ID。多个可见集群时用 `--cluster-id ID`。Task 和 Job 还需要 `--command`。

| 命令 | 资源参数及默认值 | 专有选项 |
|---|---|---|
| `haios task create` | `--gpu 1 --cpu 4 --memory 32 --shm 1 --hour 8` | `--command` |
| `haios job create` | `--workers 1 --gpu-per-worker 1 --cpu-per-worker 4 --memory-per-worker 32 --shm-per-worker 1 --hour 8` | `--command`；`--launch-mode centralized` 为默认值，也支持 `distributed`。每 worker 的资源另加协调进程。 |
| `haios exp create` | `--gpu 1 --cpu 4 --memory 32 --shm 1 --hour 8` | `--outer-ssh` 显式请求外部 SSH；省略时沿用平台设置。`--snapshot` 在支持的集群启用托管快照。 |

- GPU 数量大于零时，`--gpu-type` 须唯一匹配所选集群已启用的 GPU 配置，并符合该配置的数量范围和步长。带 `vgpu` 标签的配置另外用 `--gpu-memory` 指定匹配的 MiB 数。CPU-only 用 `--gpu 0`（Job 用 `--gpu-per-worker 0`），同时省略 GPU 类型和显存。
- 内存、共享内存用 GiB 数字，`--hour` 用小时并须能换算为整分钟。例如 `--memory 1 --shm 0 --hour 0.1` 表示 1 GiB、0 额外共享内存、6 分钟。普通工作目录为 `/workspace`。三类命令均接受 `--use-ib`，快照模式另有限制。
- 集中式 Job 使用一条协调命令；分布式 Job 的 `--command` 用 `;;` 隔开每个 worker 的非空命令，段数等于 `--workers`。在 PowerShell 里把整段放在一对引号中。
- 新实例的 OpenSSH 使用网页个人 SSH 设置中保存的公钥。`exp create --password` 会报错。需要外部连接信息时查询 `haios exp list -o`。

以下是 PowerShell 写法示例，仅在创建已获授权、名称和镜像配置已确认时执行。`$imageId`、`$gpuType` 和各名称变量取自当前请求与目录。第二行演示两段 worker 命令，实际数量受账户策略约束。

```powershell
haios task create --name $taskName --image-id $imageId --gpu-type $gpuType --command 'python train.py'
haios job create --name $jobName --image-id $imageId --gpu-per-worker 0 --workers 2 --launch-mode distributed --command 'python worker.py --rank 0;;python worker.py --rank 1'
haios exp create --name $expName --image-id $imageId --gpu 0 --cpu 2 --memory 1 --shm 0 --hour 0.1
```

## 暂停、恢复与释放

| 用户意图 | 命令 | v2 行为与核验 |
|---|---|---|
| 暂停并保留可恢复状态 | `haios exp stop ID` | 对启用了快照的 Experiment 调用 `checkpoint/`，检查 `can_checkpoint` 并带上当前 `expected_revision`。随后查 `exp list -t paused`。 |
| 恢复 | `haios exp start ID` | 检查 `can_restore` 后调用 `restore/`，再核对同一 UID 返回活动状态。 |
| 释放活动工作负载 | `haios task delete ID`、`haios job delete ID`、`haios exp delete ID` | 查询详情并核对身份和 `capabilities.stop`，随后调用 `stop/`。`terminating` 表示释放中；最终核对同一 UID 的 `completed` 和 `desired_state=stopped`，以及活动列表退出。 |
| 原地重启、清除单条历史 | `haios exp restart ID`；Task／Job 的 `delete ID --record` | 此版本会报告服务不支持。历史记录由服务端保留；Experiment 没有 `--record` 用法。原版 `exp save` 也未迁移。 |

快照须在创建时用 `--snapshot` 启用，集群须在 `GET /api/v2/workloads/snapshot-capabilities/` 返回的可用列表内。快照 Experiment 的工作目录为 `/`，共享内存为 0，不使用 IB，可用 CPU 或一张整卡 DRA GPU。能力以当前站点查询为准。快照不可用时，保留现有实例并告知用户。

## 回执与重试

入口地址参与幂等键的查找。两个入口可能连接同一后端，跨入口重复提交可能产生第二个工作负载。结果不明时先在原入口核对状态。

写请求有请求 ID；`Accepted` 回执给出 workload UID 和 operation UID。读回只说明当时的状态。需要确认启动时查看 `running` 或运行记录，需要确认释放时查看终态和活动列表。若创建后已失败，检查 `result`、`result_reason` 和事件。

网络超时或回执丢失后，先按类型、名称和已有 UID 查活动、暂停及历史记录。仍需重试时保持同一账号、站点、动作和参数；对相同待确认请求，客户端会从 `%USERPROFILE%\.haios\pending-v2` 复用幂等键。更改参数可形成新请求。区分“服务器已受理”“工作负载已运行”和“资源已释放”三种结果。
