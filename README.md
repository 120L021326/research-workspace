# Research Workspace

为实验室同学创建独立的科研工作区。输入项目名、标题和研究目标，生成一份带有研究流程、实验登记工具和证据检查的项目。可以先做文献调研，等有了明确的实验计划和算力授权，再接入服务器。

**[下载 v0.1.1 完整源码包](https://github.com/120L021326/research-workspace/releases/download/v0.1.1/research-workspace-v0.1.1.zip)** · [SHA-256 校验文件](https://github.com/120L021326/research-workspace/releases/download/v0.1.1/SHA256SUMS.txt) · [发布说明](https://github.com/120L021326/research-workspace/releases/tag/v0.1.1) · [研究流程](workspace/research/WORKFLOW.md) · [HAIOS 命令](skills/managing-haios-workloads/references/cli-contract.md)

**v0.1.1 新增 HAIOS 双入口支持。** 公网和校园网分别保存登录会话与可选的 Windows 凭据。只用公网的用户可继续沿用 v0.1.0 的登录方式。校园网用户请参阅[配置与登录](#需要-haios-时)。

## 第一次使用

Windows x64 用户准备好 Python 3.10 及以上版本、PowerShell 5.1 及以上版本和 .NET Framework 4.8。推荐 Python 3.12。生成器只用 Python 标准库。HAIOS 客户端在本机从 C# 源码编译，无需下载旧版 CLI、Rust 或额外的 Python 包。

下载上方的 `research-workspace-v0.1.1.zip` 和 `SHA256SUMS.txt` 到同一目录，在该目录用 PowerShell 核对下载内容。校验文件仅对应这个发布包，GitHub 自动生成的 Source code 归档使用不同的封装格式。

```powershell
$zip = 'research-workspace-v0.1.1.zip'
$expected = ((Get-Content -LiteralPath .\SHA256SUMS.txt -Raw).Trim() -split '\s+')[0]
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) { throw 'SHA-256 mismatch' }
Expand-Archive -LiteralPath $zip -DestinationPath .
Set-Location .\research-workspace-v0.1.1
```

也可以用 Git 获取同一个版本。

```powershell
git clone --branch v0.1.1 --depth 1 https://github.com/120L021326/research-workspace.git
cd research-workspace
```

**从 v0.1.0 升级**时，保留已生成的研究项目。在新版源码目录运行 `.\haios\Build.ps1`，再用 `.\build\haios.exe --version` 核对版本。备份旧客户端和自定义技能后，按需替换原安装位置的 `haios.exe` 和 `managing-haios-workloads` 技能。原公网会话可继续使用。

**第一次安装并创建项目**时，在 PowerShell 里执行下面一行。把示例的三个参数换成自己的题目。

```powershell
.\install.ps1 -Name kv-study -Title "长上下文推理研究" -Objective "比较不同上下文长度下 KV 缓存的显存占用与质量损失" -AddToPath
```

脚本会安装两份用户技能，编译 HAIOS CLI，创建与本仓库同级的 `kv-study_workspace`，并运行项目自检。输出中应看到 `"ok": true`、四项计数均为 0 和 `"research_authorized": false`。安装不会登录集群或申请资源。

| 组件 | 安装位置 | 用途 |
| --- | --- | --- |
| [manage-project-research](workspace/.agents/skills/manage-project-research/SKILL.md) | 新项目的 `.agents/skills/` | 接手当前研究、登记实验、检查证据、交接进展 |
| [research-discovery](skills/research-discovery/SKILL.md) | 用户的 `$CODEX_HOME/skills/`，未设置时用 `~/.codex/skills/` | 筛选论文、查新、提出可检验假设、比较强基线 |
| [managing-haios-workloads](skills/managing-haios-workloads/SKILL.md) | 同上 | 管理已授权的 HAIOS 工作负载 |
| [HAIOS CLI](haios/) | `%LOCALAPPDATA%\Programs\research-workspace\bin\haios.exe` | 访问兼容 HAIOS API v2 的站点 |

`-AddToPath` 将 CLI 目录追加到当前 PowerShell 和用户 PATH，省略它可保留原 PATH。若已有同名技能或安装文件，脚本会停止并保留原文件。有其他版本的 `haios` 时，省略 `-AddToPath`，先用绝对路径核对新程序。安装后重启 Codex 并打开**生成的项目目录**。如果新终端还看不到命令，注销并重新登录 Windows 可刷新环境。

### 其他安装方式

- **已有工具，只新建项目**，直接运行生成器。Linux 和 macOS 上可将 `python` 换为 `python3`。Windows CLI 依赖 Windows 凭据管理器和 DPAPI。
- **只做调研，暂时不接 HAIOS**，把安装命令的 `-AddToPath` 换成 `-SkipHaios`，保留研究发现和项目管理两份技能。
- **只安装两个用户技能和 CLI**，运行 `.\install.ps1 -AddToPath`。已有用户技能时加 `-SkipSkills`。
- **指定位置**，可加 `-Target` 和 `-LibraryRoot`，分别指定不存在的新项目和已存在的外部论文库，均用绝对路径。`-Python` 可指定解释器完整路径。`-SkillsDir`、`-BinDir` 可用于独立安装和测试。

```powershell
python -B -X utf8 create_workspace.py --name next-study --title "下一项研究" --objective "复核基线并找出最值得验证的假设"
```

项目名可使用小写英文字母、数字，以及分隔用的短横线和下划线。未指定论文库时，在项目内使用 `literature/`。指定外部论文库后，默认在论文库旁边创建项目。生成器拒绝覆盖已有目录，拒绝把新项目放进模板、指定的资料库、其他工作区或经过目录链接的路径。

## 从一个研究问题开始

在生成项目中打开 [研究入口](workspace/research/START_HERE.md) 和 [当前状态](workspace/research/STATE.md)。第一次可以这样告诉 Codex。

> 使用 $manage-project-research 和 $research-discovery，围绕当前目标找出最接近的工作，比较它们的假设、评价指标和覆盖范围。给出一个能区分竞争解释的最小验证方案。这一轮只做调研，不申请算力。

| 进展 | 该看哪里 | 希望留下什么 |
| --- | --- | --- |
| 筛选方向 | [研究策略](workspace/research/STRATEGY.md)、[想法总览](workspace/research/IDEA_INDEX.md) | 已读证据、竞争解释、关键未知和适用范围 |
| 准备实验 | [五类文档模板](workspace/research/templates/README.md)、[协议](workspace/docs/PROTOCOL.md) | 干预和对照、输入版本、完整分母、判定条件 |
| 使用服务器 | [当次授权](workspace/docs/AUTONOMY.md)、[计算资源](workspace/docs/COMPUTE.md) | 真实授权、预算、实例、截止时间和存储依据 |
| 复核和交接 | [存储与导出](workspace/docs/STORAGE.md)、[阶段收尾](workspace/docs/CLEANUP.md) | 实际结果、失败记录、必要原证据与下一步 |

进入生成的项目后，可以在本地查看工具和核对空项目。

```powershell
cd ..\kv-study_workspace
python -B -X utf8 scripts/research.py check
python -B -X utf8 scripts/research.py search "长上下文"
python -B -X utf8 scripts/compute.py --help
```

本地检查核验当前记录及其引用。它无法证明论文新颖性、实验正确性或服务器已经就绪。生成的项目不依赖本仓库运行，后续修改模板不会更新已有项目。

## 需要 HAIOS 时

独立 Windows 客户端的版本标识为 `0.1.2+workspace.api-v2.5`。初始默认入口为 `public`，兼容原版的公网登录与会话。仓库不预设任何学校的地址或证书。只使用公网时，运行以下命令，在自己的交互终端按提示输入经管理员核实的 HTTPS 根地址、用户名和密码。

```powershell
haios --version
haios site list
haios --site public login
haios --site public auth status
haios --site public exp list --json
```

**校园网入口可选。** 向管理员取得校园网 HTTPS 根地址，并通过独立渠道核对服务器证书的 SHA-256 指纹。以下示例先保存本机配置并匿名探测，成功后确认指纹并进入交互式登录。请在每行提示出现后输入实际值。

```powershell
$campus = Read-Host '校园网 HTTPS 根地址（含端口）'
$pin = Read-Host '已独立核实的服务器证书 SHA-256（64 个十六进制字符）'
haios site configure campus $campus $pin
if ($LASTEXITCODE -eq 0) { haios site probe campus }
if ($LASTEXITCODE -eq 0) { haios site trust campus $pin }
if ($LASTEXITCODE -eq 0) { haios --site campus login }
if ($LASTEXITCODE -eq 0) { haios --site campus auth status }
```

- `--site campus` 或 `--site public` 仅对本条命令生效。运行 `haios site use campus` 持久切换默认入口，运行 `haios site use public` 切回。已有脚本如需固定入口，把 `--site` 放在子命令之前。两个入口不会自动互相重试。
- 两个入口分别保存加密会话和可选的 Windows 凭据。普通登录只保存会话。个人可信设备可选用 `haios --site campus login --remember`。不要将密码发到聊天或写入脚本。详见[入口配置、指纹确认与退出](skills/managing-haios-workloads/references/cli-contract.md)。
- CLI 支持 Task、Job、Experiment。工作区 `compute.py` 目前只接了 HAIOS Experiment 的发现和配置后的只读观察。`exp stop` 请求快照暂停，依赖站点支持。`exp delete` 用于释放资源。
- 新项目科学执行默认关闭，GPU 预算为零。模板规定科学实验与准备在获准服务器上进行。先核验实际挂载、权限、费用和时间边界。模板采用的 2 GB 本地中转预算、250 GB 账号退出门槛和 48 小时申请建议不代表平台承诺。250 GB 门槛还写在校验代码里，迁移到不同规则的站点时须同步适配。
- 远端部署、运行、证据取回和资源释放需要每个项目按实际环境接入验收。安装程序不会代办这些操作。

## 维护和排错

- 若 Windows 阻止执行下载的脚本，请先核对包的 SHA-256 和源码，并遵循所在组织的执行策略。也可直接使用 Python 生成器。
- 若 `python` 指向 Microsoft Store 占位程序，传入 `-Python` 指向实际的 `python.exe`，或用 `py -3` 运行生成器。安装脚本会优先查找 `py.exe`。
- 已有项目或同名工具时，另选目标目录，或只运行所需步骤。若最后一步生成失败，已安装的组件会保留，修正参数后单独运行生成器即可。
- 升级前先比对并备份自己的修改。卸载时只移除本次安装的两个技能目录、CLI 及其许可证和自己添加的 PATH 条目。保留已有研究项目。如需清除保存的会话和凭据，由本人在卸载前分别执行 `haios --site public logout --forget` 和 `haios --site campus logout --forget`。`haios site untrust campus` 可另行撤销指纹确认。
- 分享新项目之前，检查实际路径、项目指令、账号信息、环境配置、日志及实验资产的可公开范围。创建记录含本机绝对路径，默认由生成项目的 `.gitignore` 排除。

### 开发者验证

仓库根目录用 uv 锁定测试依赖。下面的命令在 Windows 上执行，不需要平台账户。安装测试的目标目录须不存在。认证回归会短暂创建随机测试凭据并在结束时删除。详见 [CLI 构建与回归](skills/managing-haios-workloads/references/adapter-maintenance.md)。

```powershell
uv run --locked python -B -X utf8 -m pytest -q
.\haios\Test.ps1
.\tests\Test-Install.ps1 -WorkDir "$PWD\build\install-check" -Python "$PWD\.venv\Scripts\python.exe"
```

## 许可与致谢

原创代码与文档采用 [MIT License](LICENSE)。研究发现技能借鉴了 ARIS 和 Scientific Agent Skills，保留了[固定版本与适配说明](skills/research-discovery/references/upstream-sources.md)及[上游许可证](skills/research-discovery/references/upstream-licenses.txt)。本仓库仅包含客户端实现，不分发原版 HAIOS 可执行文件、服务端软件、平台账户、论文、模型或实验数据。
