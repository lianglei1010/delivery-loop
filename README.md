# delivery-loop · 需求即交付助手

delivery-loop 是一个面向 Codex 的本地 Skill。它把需求、代码修改和验收证据放进同一项任务里。你可以从一条需求开始，先检查实施方案和测试用例，再让 Agent 在独立副本中编码、运行测试、分析失败并修复，最终拿到补丁、完整源码或指定本地分支上的提交。

适用于修复缺陷、开发小型组件，以及在 API 迁移中对比新旧实现的行为。当前版本 **v2.2** 由单个 Agent 配合 Python 运行器执行。任务不会在会话结束后自行后台运行。

[下载安装包](dist/delivery-loop-v2.2.zip) · [运行手册](delivery-loop/references/local.md) · [Skill 指令](delivery-loop/SKILL.md) · [分页示例](examples/pagination/) · [早期设计评审稿](docs/design-review.md)

## 快速开始

### 1. 准备环境

- Python 3.9 或更高版本、Git 和 UTF-8 环境。运行器使用 Python 标准库。
- macOS 需要 Command Line Tools 和可用的 `sandbox-exec`。Linux 需要 Bubblewrap、系统 Python 3 和可用的用户命名空间。其他 Unix 环境需要预先配置可信的隔离适配器。
- 按项目准备 JDK、Node.js 或其他本地工具及离线依赖。隔离测试不能从外网下载依赖。

### 2. 安装 Skill

在没有同名安装的机器上执行以下命令。也可以下载上方 ZIP，将其中的 `delivery-loop/` 解压到 `~/.codex/skills/`。

```sh
git clone https://github.com/lianglei1010/delivery-loop.git
cd delivery-loop
mkdir -p "$HOME/.codex/skills"
ln -s "$PWD/delivery-loop" "$HOME/.codex/skills/delivery-loop"
python3 "$HOME/.codex/skills/delivery-loop/scripts/delivery.py" doctor
```

软链接指向仓库内含有 `SKILL.md` 的子目录。若已经安装，请先检查原目录，避免覆盖自己的版本。安装后在 Codex 新会话中使用 `$delivery-loop`。

### 3. 提出需求

可以在仓库根目录用自带的分页示例尝试一次完整交付。

> 使用 $delivery-loop 优化 examples/pagination/source/api.py 的分页逻辑，保持接口契约不变。未传 pageSize 时返回 20 条，传 5 时返回 5 条，并校验订单 ID 顺序。用本地模拟数据对比新旧实现，先给我实施和验证方案。

首次使用会询问本地知识库目录。演示可使用本仓库的 `examples/pagination/docs`，只想临时使用时明确说明“仅本次使用”。正式使用时请指定自己的本地文档目录。同一用户在同一机器上会复用已保存的有效配置。

每个新任务会询问交付方式。已明确指定时直接沿用。

| 方式 | 最终产物 | 对原项目的影响 |
| --- | --- | --- |
| Patch | 代码补丁、测试结果和报告 | 原项目保持不变 |
| Source | 包含 Patch 的内容及验收后的源码副本 | 原项目保持不变 |
| Branch | 指定已有本地分支上的提交及验收证据 | 从该分支已提交版本开始，验收后本地提交，不推送 |

Branch 模式会列出本地分支。目标为当前分支时要求工作区干净，选择其他分支不会切换当前分支。若目标已移动、在其他工作树检出或补丁不一致，会停止提交并保留交付物。没有本地提交时可选择 Patch 或 Source。

## 从方案到交付

### 交付流程图

图中大写英文对应 `state.json` 的 `phase` 字段。中文说明每一步要做什么。每次修复后都从环境预检开始，重新运行全部验收用例。

```mermaid
flowchart TD
    init["初始化任务 · 确认知识库与交付方式"] --> search["预检工具链 · 检索知识与代码"]
    search --> plan["PLANNING · 编写实施与验收方案"]
    plan --> approval{"方案获批？"}
    approval -->|需要调整| plan
    approval -->|是| ready["READY · 可以开始执行"]
    ready --> implement["在独立副本中实现需求"]
    implement --> env["RUNNING · 环境预检"]
    env -->|通过| verify["RUNNING · 执行验收用例"]
    env -->|失败| failure{"分析日志与剩余预算"}
    verify -->|失败| failure
    failure -->|可重试| fix["FIX · 按原因修复"]
    fix --> tools["修复环境或依赖"]
    fix --> harness["修复验收准备脚本"]
    fix --> code["修复业务代码"]
    tools --> env
    harness --> env
    code --> env
    failure -->|环境阻塞| blocked["BLOCKED · 处理外部依赖"]
    failure -->|达到暂停条件| paused["PAUSED · 交接诊断证据"]
    blocked --> resume["解决阻塞并获授权恢复"]
    paused --> resume
    resume --> ready
    verify -->|全量通过| review["核对候选版本、补丁与验收证据"]
    review --> passed["PASSED · 生成交付目录"]
    passed -->|Patch 或 Source| files["交付补丁或源码及报告"]
    passed -->|Branch| branch["复核分支基线并在本地提交"]
    branch -->|提交成功| delivered["DELIVERED · 返回分支与提交哈希"]
    branch -->|分支移动或冲突| stop["保留 PASSED 和补丁，停止提交"]
```

### 各阶段说明

1. **预检与检索**。检查沙盒，在隔离目录运行最小程序，检索知识库与代码快照。支持 Python、Node.js、Java、Java 8 和 Java 17 的预检。
2. **评审方案**。确认业务范围、交付目标、测试输入及预期。审批版本锁定方案与关键断言。
3. **开发与复验**。只在工作副本修改业务代码。每轮记录补丁、日志与候选摘要。失败后按证据分类，针对原因修复并重新执行验收。
4. **交付与追溯**。全量通过后复核候选版本，在 `delivery/` 查看交付说明、测试明细和补丁。分支任务还要完成本地提交，状态才是 `DELIVERED`。

默认使用 `standard`。可以选 `strict` 将准备脚本也纳入审批，或在明确授权后选 `auto` 允许更多局部自动恢复。默认每个审批或人工恢复窗口最多 15 轮、90 分钟。环境和脚本故障与业务失败分开计数。详细规则见[策略与计数](delivery-loop/references/local.md#策略与计数)。

## 目录结构

### 仓库与 Skill 本体

```text
delivery-loop/                         仓库根目录
├── README.md
├── delivery-loop/                     可单独安装的 Skill
│   ├── SKILL.md                       工作流程与授权约束
│   ├── agents/openai.yaml             展示信息及默认提示词
│   ├── assets/templates/
│   │   ├── implementation.md          实施方案模板
│   │   └── verification.md            验证方案模板
│   ├── references/local.md            完整运行手册
│   └── scripts/
│       ├── delivery.py                命令入口、快照、检索和沙盒
│       ├── flow.py                    预检和验收循环
│       ├── policy.py                  错误分类、指纹与预算
│       ├── adapters.py                工具链探测与缓存
│       ├── knowledge_config.py        本机知识库配置
│       ├── targets.py                 Git 分支查询与本地交付
│       └── outputs.py                 测试报告与交付目录
├── docs/design-review.md              早期设计稿，包含未实现的远期设想
├── examples/pagination/
│   ├── source/api.py                  模拟订单接口
│   ├── docs/api.md                    接口契约
│   ├── cases.json                     两条验收用例
│   └── checks/                        对比基线与候选结果的断言
├── tests/
│   ├── test_loop.py                   沙盒、审批和流程
│   ├── test_policy.py                 故障分类、预算和环境隔离
│   ├── test_targets.py                分支交付和冲突保护
│   └── test_knowledge.py              首次配置与跨用户隔离
└── dist/delivery-loop-v2.2.zip         可迁移安装包
```

### 用户配置和运行数据

```text
~/
├── .codex/skills/delivery-loop/               安装入口
├── .config/delivery-loop/<用户与机器摘要>/
│   └── config.json                           知识库路径
├── .cache/delivery-loop/<环境摘要>/
│   └── probe.json                            工具路径、摘要与探测记录
└── .local/share/delivery-loop/
    ├── backups/                              可选的本机备份
    ├── tools/                                可选的本地工具链
    └── runs/<任务ID>/                        推荐的任务存放位置
```

配置只记录知识库路径。换用户或换机器后重新配置，工具链每次预检都会复核。迁移时只安装 Skill，不要复制个人配置、缓存、授权记录和历史任务。

### 单个任务

```text
<任务ID>/
├── state.json、lock                    任务状态和并发锁
├── base/                               原始快照
├── work/                               独立开发副本
├── plan/
│   ├── requirement.md                  原始需求
│   ├── implementation.md               实施方案
│   ├── verification.md                 验证方案
│   ├── policy.json                     任务策略及交付目标
│   ├── cases.json                      用例清单
│   └── checks/                         独立验收断言
├── harness/setup.py                    可选的构建准备脚本
├── attempts/<序号>-<用例ID>/           每次执行的补丁和日志
├── reports/                            测试明细、交付或交接报告
├── changes.patch                       最终补丁
└── delivery/
    ├── 00-交付说明.md
    ├── requirement.md、implementation.md、verification.md
    ├── cases.json、tests.md、tests.json
    ├── changes.md、changes.patch
    ├── evidence/                       最终验收证据
    └── source/                         仅 Source 模式
```

## 常用命令

在仓库根目录执行。知识库配置、环境自检和分支查询不需要任务 ID。

```sh
D="$PWD/delivery-loop/scripts/delivery.py"
python3 "$D" doctor
python3 "$D" kb show
python3 "$D" targets --source "$PWD"

# 仅在需要设置或更换默认知识库时运行
# python3 "$D" kb set "/你的知识库目录"

# 继续已有任务时将 RUN 设为该任务的绝对路径
# python3 "$D" --run "$RUN" status
```

手动运行分页示例时，可将 [cases.json](examples/pagination/cases.json) 与 [checks/](examples/pagination/checks/) 复制到新任务的 `plan/` 下，按[运行手册](delivery-loop/references/local.md)填写两份方案并完成审批。不要在原项目目录直接运行依赖沙盒相对路径的断言脚本。

## 开发与测试

```sh
python3 -B -m unittest discover -s tests -v
```

测试使用临时目录和本地 Git 仓库。需要可用的隔离后端。只对可信项目使用本工具，预先排除密钥和敏感数据。补丁、源码与日志可能包含业务内容，分享前应检查。当前版本不负责远程部署、自动合并或生产发布。
