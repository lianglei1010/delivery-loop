# 本地运行手册 · v2.2

需要 Python 3.9+、Git 和 UTF-8。macOS 使用 sandbox-exec 及 Command Line Tools，Linux 使用 Bubblewrap、系统 python3 和可用的用户命名空间。其他 Unix 使用预先配置的可信隔离适配器。锁与审批为同一用户下的协作机制，无独立签名。只处理受信任的本地项目。

## 跨设备安装与缓存

只复制 delivery-loop 目录。不要复制任务、缓存、授权记录或外部链接。若当前目录是符号链接，复制解析后的真实内容。放到另一台电脑的 Skill 根目录后，以下示例中的 SKILL 按实际安装位置调整。

~~~sh
SKILL="$HOME/.codex/skills/delivery-loop"
D="$SKILL/scripts/delivery.py"
python3 "$D" kb show
# 首次或路径失效时，先询问用户。KB 是用户给出的目录。
python3 "$D" kb set "$KB"
python3 "$D" targets --source "$PWD"
# 展示可用交付方式并等待用户选择。以下示例假设用户选择 Source。
python3 "$D" doctor
RUN="$HOME/.local/share/delivery-loop/runs/example-001"
task() { python3 "$D" --run "$RUN" "$@"; }
task init --source "$PWD" --requirement "验证分页默认值" --mode standard --output source
task preflight
task search 分页 pageSize
task status
~~~

RUN 必须为项目和知识目录外的新目录。可重复指定 --kb。search 读取不大于 2 MB 的 MD、TXT、JSON、YAML、RST、CSV，最多显示 30 行。源代码在 base 查看。复制源项目包括未提交文件，排除链接、.git、.venv、node_modules、部分临时目录和常见密钥文件。仍需事先确认项目不含敏感材料。

| 配置 | 语义 |
|---|---|
| --stack auto | 探测 Java、Node、Python，找不到时使用 generic。混合项目或特定 JDK 请显式指定 |
| --stack java8 / java17 / java | 在空沙盒编译 Probe.java，运行并核对 JVM 版本。java 不限制主版本。正式构建使用 out 输出目录 |
| --stack python / node / generic | 在沙盒执行最小程序并打印版本，generic 仅检查系统 Python |
| --tool mvn --tool git | 额外检查沙盒 PATH 中的可执行文件。依赖版本、离线仓库和项目构建仍需独立用例 |
| DELIVERY_PROFILE | 可选的本地环境名，例如 office、personal。不同名称绝不混用工具记录 |
| DELIVERY_JAVA_HOME | 可信 JDK 的根目录，优先于 JAVA_HOME、同环境已验证路径和系统 JDK 列表 |
| DELIVERY_NODE | 可信 Node 可执行文件的绝对路径。测试脚本可从同名环境变量读取 |

所有探针都在隔离中运行。切换电脑时只在新机器设置所需环境变量，无需编辑 Skill。工具链路径必须在沙盒内可读，不能从待测项目加载适配器或执行文件。macOS 默认限制用户目录，可使用本机已安装到系统目录的 JDK。Linux 默认只挂载系统工具路径。路径不可用时保留隔离并报告具体依赖。Java 在 macOS 上额外指定当前临时 work/out 作为类搜索路径，避免 Java 8 类加载器无法解析临时路径。

缓存为 ~/.cache/delivery-loop/作用域摘要/probe.json，权限按当前用户创建。作用域来自主机标识、系统版本、CPU、UID、用户名、HOME、环境名、技术栈、沙盒工具和适配器代码摘要。记录本机工具文件摘要、真实路径、版本和时间。每次 preflight 和 verify 都会重新核验文件和运行最小程序。reused=true 仅说明工具摘要匹配。缓存丢失可重新探测。不会把缓存打包到 Skill。任务状态仍含本地路径，不支持直接跨机恢复，换机器请重新 init。

## 本机知识库设置

首次使用时由 Skill 询问用户。以下命令无需 --run，均返回 JSON。配置文件位于 `~/.config/delivery-loop/<用户与机器摘要>/config.json`，kb show 返回实际路径。摘要由系统类型、机器标识、用户 UID 和主目录生成。macOS 读取平台 UUID，Linux 读取 machine-id，无法读取时回退到主机名。不会写入原始机器标识。配置独立于技术栈、环境名、适配器版本、操作系统版本与交付目录。

| 命令 | 效果 |
|---|---|
| kb show | 只读。missing 表示首次使用，invalid 表示配置损坏或目录不可用，ready 表示可以复用 |
| kb set "/目录一" "/目录二" | 校验所有目录后原子替换当前配置，自动去重，保存规范化绝对路径。文件仅当前用户可读写 |
| kb reset | 只清除当前用户在本机的知识库配置，不删除知识文档，也不改变历史任务 |
| init --kb "/其他目录" | 仅本次覆盖，可重复使用。未指定时自动读取已保存的配置 |

直接在交互终端执行 init 且缺少有效配置时，会提示输入一个目录并保存。非交互模式会明确报错并停止，先用 kb set 配置。只接受有读取、进入权限的目录，不允许整个主目录或根目录。知识库仅保存路径，检索读取实时文件。每个任务保存初始化时选定的目录，后续调整只作用于新任务。

## 交付方式选择

新任务必须显式指定 --output。targets 只读取 Git 信息，输出 outputs、root、current 和 branches。交互由 Skill 发起，CLI 不自行选择默认值。继续已有任务使用原策略。

| 用户选择 | init 参数 | 交付行为 |
|---|---|---|
| Patch | --output patch | 使用当前源码快照，提供补丁和报告 |
| Source | --output source | 额外提供完整验收副本，沿用文件排除规则 |
| Branch | --output branch --branch "$BRANCH" | 从选定的本地提交读取快照，记录分支与基线，验收后本地提交 |

Branch 仅支持以 Git 仓库根目录为源且已有本地分支的项目，原工作区未提交内容不参与。目标分支的已提交源码以 base 为准，跨分支时核对知识库版本。Git 提交身份、签名、钩子沿用本机配置。仅在用户授权的可信本地项目使用。

验收通过并复核后执行以下命令。

~~~sh
task deliver --message "修复分页默认值并补充回归用例"
task status
~~~

运行器检验分支基线、候选摘要和补丁，临时创建独立 Git 工作树应用补丁，对照暂存内容与验收副本，再创建本地提交。当前分支须保持干净且未处于合并等操作中，通过快进更新。其他分支仅在未被其他工作树检出时按原提交校验更新，不切换当前分支。发生冲突、目标移动或校验失败时保留 PASSED 及补丁。成功后状态为 DELIVERED 并记录 commit。不会推送远端或重复提交。执行期间请勿并发切换分支。

## 方案与验证

编辑 plan/implementation.md 和 plan/verification.md。plan/cases.json 是非空数组，每条用例配独立输入、预期和会失败的断言。示例配套 plan/checks/default.py，调用项目的 api.new()，检查默认返回 20。

~~~json
[
  {
    "id":"page-default",
    "name":"省略分页参数",
    "input":{},
    "expected":20,
    "requirement":"REQ-001",
    "source":"plan/checks/default.py",
    "argv":["python3","../checks/default.py"],
    "expectLine":"actual=20",
    "timeout":60
  }
]
~~~

~~~python
import runpy
actual = runpy.run_path("api.py")["new"]()
print("actual=" + str(actual))
if actual != 20:
    raise AssertionError(actual)
~~~

id、name、input、expected、argv 必填。expected 是业务描述，检查脚本必须实际比较并在失败时非零退出。expectLine 可选，提供后再要求测试输出中有完全相同的一行。没有该项时报告只写退出码。日志最多保留末尾 64 KiB。命令不做 shell 展开。每条独立沙盒，从 work 执行，../checks 与 ../base 是批准的断言及基线副本。可选的 harness/setup.py 在每条命令前单独运行，生成编译产物、准备本地依赖，保留 setup.log。不能修改原有源码、基线或检查脚本。准备和测试共享单例时限，默认 60 秒，最大 600 秒。准备过程不能替代验收。外部网络、真实服务与宿主机裸跑均禁止。

~~~sh
task status
task approve "$REVISION"
task verify --change "按批准方案修改分页默认值"
task status
# FIX 状态修复后重新执行
task verify --change "修复默认值并全量复验"
# 仅在获准恢复后
task resume --decision "记录实际授权与解决措施"
~~~

## 策略与计数

| --mode | 方案及准备脚本 | 局部失败达到阈值 |
|---|---|---|
| strict | 全部参与摘要 | 暂停，环境阻塞为 BLOCKED |
| standard（默认） | plan 冻结，允许修复 harness | 环境、准备脚本自动获得新局部预算，业务和未知失败暂停 |
| auto | 同 standard，初始化必须附 --authorization 说明用户授权 | 各类局部预算可自动恢复，仍受总预算限制 |

模式只对当前任务有效，记录在 plan/policy.json。approve 是按 revision 记录决策的命令。自动模式仅在用户明确授权范围内代为确认。模式不自动授权变更业务目标、降低标准、扩权、应用补丁或发布。对已批准计划的任何修改都会触发摘要检查。验收断言放 plan/checks，纯环境和构建适配放 harness。需修改原计划时先 status，再根据授权重新 approve。不要用改计划延长预算。

每次 verify 计一轮，包括预检失败。相同用例、阶段、类别、归一化日志生成错误指纹。连续同指纹的编译或断言失败默认 3 次，环境/依赖/隔离 8 次，准备脚本 4 次，未知/超时 3 次。分类按日志启发式判断，需回读证据。不同指纹重算连续次数，任务累计计数保留。自动恢复只刷新局部计数。默认每个审批或人工恢复窗口最多 15 轮、90 分钟。可在 init 重复使用 --limit code=3 --limit environment=8 --limit harness=4 --limit unknown=3 --limit attempts=15 --limit minutes=90。

status 显示最近三条事件，完整记录在 state.json。FIX 表示尚有预算，PAUSED、BLOCKED、遗留 RUNNING 必须检查并记录恢复授权。resume 刷新本窗口并保留全部历史。verify 成功返回 0，失败以 status 为准。运行器不提供后台守护，Agent 负责按证据修复并继续。

## 交付

reports/tests.json 与 tests.md 保留最近一轮用例结果，未执行为 NOT_RUN。PASSED 后 delivery/ 下提供 00-交付说明.md、方案、用例清单、测试明细、证据、变更清单和 changes.patch。--output patch 不复制全量代码，--output source 同时包含 source/，适用于新组件。补丁在项目根目录用 git apply --check -p2 加补丁绝对路径检查。明确获得应用授权后才运行 git apply -p2。正式交付前核对摘要，补充未覆盖项，注意证据中的业务数据仅限本地。

## 自定义 Unix 隔离

只使用用户预配的 DELIVERY_SANDBOX 绝对路径。调用形式为 TOOL BOX -- COMMAND ARGS，优先于系统后端。工具必须隔离网络和用户目录，限制写入 BOX，工作目录为 BOX/work，保留 ../base、../checks、可选 ../harness 和所需环境变量映射，支持 python3，透传退出码并清理子进程。doctor 仅验证基本能力，不构成完整安全审计。

旧任务未记录 version=2，保留旧的 plan 摘要、三次连续失败、恢复保留旧计数以及 reports 和 changes.patch 路径。新策略只作用于新建任务。
