# HAIOS 适配与验证

公开版是独立的 Windows C# 客户端，适用于兼容 HAIOS API v2 的站点。定位问题时记录客户端版本、命令、HTTP 状态和脱敏错误码。不要分享密码、Cookie、CSRF、SSH 私钥、会话文件、未脱敏日志或真实业务回执。

## 在 research-workspace 仓库根目录执行

```powershell
.\haios\Build.ps1
.\build\haios.exe --version
.\build\haios.exe exp create --help
.\haios\Test.ps1
```

需要 Windows x64 和 .NET Framework 4.8 的编译器。Build.ps1 在本地编译，默认写入仓库的 build 目录。Test.ps1 在 build 下创建独立的测试目录。五个回归程序只使用本地测试数据与模拟 HTTP 响应，不登录服务、不申请实例。认证和双入口测试用合成数据读写独立的随机 Windows 凭据项并在 finally 中删除。使用完整桌面用户环境运行。

## 代码入口

| 文件 | 核对内容 |
| --- | --- |
| Haios.cs | 命令入口、交互式登录与内置帮助 |
| HaiosSites.cs、HaiosCampusTls.cs | 入口配置、请求目标限制、校园网证书绑定与确认、匿名探测。公网保留 Windows 默认验证 |
| HaiosApi.cs、HaiosSession.cs、HaiosCredential.cs、HaiosStream.cs | HTTPS、身份校验、DPAPI 会话、续期与可选的自动重登 |
| HaiosLists.cs、HaiosQueries.cs、HaiosLogs.cs | 过滤与分页、节点、镜像、SSH 端口、事件与日志 |
| HaiosCreate.cs、HaiosMutations.cs | 资源单位、快照能力、幂等键、操作回执与状态回读 |
| QueryRegression.cs、MutationRegression.cs、AuthRegression.cs、SiteRegression.cs、CampusTlsRegression.cs | 离线回归与合成数据 |

升级 v2.4 时保留原会话和公网凭据。测试在隔离目录验证旧格式、两个入口同名账号的 Cookie 与凭据隔离、401 重登、单侧退出、换证后重新确认、拒绝跨站请求和错误指纹。真实部署信息只记录在使用者的本机。校园网换证按[入口选择与证书](cli-contract.md#入口选择与证书)核实并更新配置，禁止把本机地址和指纹硬编码到公开源码。

接口变更时，先核对获准访问的服务端说明和原命令，确认故障属于网络、认证、接口字段还是资源规则。保留 HTTPS 证书校验。修改后在离线回归中补充受影响的路径。已有脚本依赖的参数和 JSON 字段一并核对。

需要在线验收时，由用户在自己的交互终端登录，按当次授权做最小只读检查。真实创建、暂停、恢复和释放均需明确的目标与权限。安装前先核对 PATH 指向的程序，保留已有版本及自定义技能，单独验证后再决定替换。详见[命令参考](cli-contract.md)。
