# Redis Hash 分批写入复验

对应 [优化提案 #511](https://github.com/xw19980224/a02-boot-scaffold/issues/511) 和 [PR #512](https://github.com/xw19980224/a02-boot-scaffold/pull/512)。本目录只在复验分支提供。待合并的改动为 [875714e](https://github.com/wlgljh/a02-boot-scaffold/commit/875714e6e6678d2cc85e0a62078b458383ffce9f)，只给 `RedisUtils.setCacheMap` 增加一个重载。

要看的是每条命令最多写多少个字段。只比对最终内容无法识别一次写完、分错批或重复写入。这里独立检查三件事。

- Java 按项目原有的 `RedisAutoConfiguration` 初始化编解码，用独立 JVM 调用工具类。逐组读回整个 Hash，比较所有键和值。
- Python 在测试进程启动的一次性 Redis 上检查 `SLOWLOG`。根据参数个数还原每条 `HMSET` 的字段数，逐批比较顺序和余数。日志被截断时停止。
- 故意让后一批编码失败，检查前两项已经写入。这种导入允许部分可见，没有跨批回滚保证。大字段仍须单独控制字节数。

## 复验步骤

在本分支的仓库根目录执行。使用 JDK 17、Maven 3.9.9、Python 3.12 和本地可执行的 `redis-server`。不需要正在运行的 Redis、Redis 密码或新的项目依赖。首次 Maven 构建需要下载项目现有的依赖。请在自己的临时开发环境中运行。

```sh
mvn -B -ntp -pl :a02-spring-boot-starter-redis -am -Dtest=RedisAutoConfigurationTest -Dsurefire.failIfNoSpecifiedTests=false clean verify
python3 -B qa_redis/test_check.py
python3 -B qa_redis/check.py
```

Windows 上可将 `python3` 换成 `py -3.12`。PowerShell 中给两个 `-D` 参数分别加单引号。如果服务端可执行文件不在 PATH，在最后一条命令末尾加 `--redis-server "完整可执行文件路径"`。若复验脚本与已构建的仓库分开存放，给最后一条命令加 `--project "已构建的仓库根目录"`。

运行器从本次 Maven 生成的 Surefire 报告读取测试类路径。它在 127.0.0.1 的临时端口启动独立 Redis 进程，检查进程号、空库和随机键名前缀。关闭持久化，测试结束时终止子进程。源码不会连接现有业务实例，也不会修改项目配置。

## 如何判断通过

1. 先运行的 8 项自检使用内存中的命令记录。错误余批、未分批、顺序颠倒、缺失、重复、日志容量耗尽和进程号不匹配都应被拒绝。
2. Java 检查空输入、非法批量、覆盖、保留未传字段、中文、空字符串、原 Map、TTL 和部分失败。再组合 8 种批量与 15 种长度，覆盖恰好整批、多个完整批次和余批。
3. 每个大样本包含 2,503 个值，每值 4,096 个 ASCII 字符。五轮中交替改变执行次序。每轮原方法一条命令，分批方法 25 条各 100 个字段，末条 3 个字段。

```text
PASS readback for 120 size/width pairs
PASS readback for 5 alternating large pairs
PASS 130 writes verified against 1171 HMSET commands
PASS original [2503], batched [100] x 25 + [3] on all five pairs
```

1,171 只统计这 130 个样本的写命令，不含初始化、边界检查中的其他命令或读操作。以上验证以项目当前的 Redisson 3.52.0 和单机 Redis 为准。不同版本若改变了写入指令，须先复核检查器。未覆盖集群、自定义 MapWriter 和跨机网络延迟，不承诺吞吐提升。

## 本次实测

| 环境 | Redis | 仅运行 RedisAutoConfigurationTest | 复验脚本自检 | Redis 写入和完整读回 |
|---|---|---:|---:|---|
| Windows，JDK 17 | 5.0.14.1 | 8/8 | 8/8 | 130 组通过，核对 1,171 条 HMSET |
| Debian 12 容器，Temurin 17.0.21.1 | 7.4.12 | 8/8 | 8/8 | 130 组通过，核对 1,171 条 HMSET |

Linux 在 WSL 的隔离容器内执行，Maven 使用离线依赖。另从 Git 分别导出基线和本次代码，在测试失败后继续跑完全部用例并逐项比对 Surefire 报告。

| 源码 | 通过 | 失败 |
|---|---:|---:|
| dev 的 `f45d060` | 117 | 3 |
| PR 的 `875714e` | 117 | 3 |

同样的三个失败都在 `TreeUtilsTest`，分别为 `selfParentIsARootAndKeepsItsRealChildren`、`explicitRootMarkerExcludesSelfParentWithoutCreatingACycle` 和 `defaultRootsKeepInputOrder`。仅排除这个类、恢复对其余测试的严格失败检查，改动分支的 22 个模块构建成功。以上是独立复验记录，仓库 CI 状态以 PR 页面为准。

由账号持有人授权 OpenAI Codex 编写并执行复验。
