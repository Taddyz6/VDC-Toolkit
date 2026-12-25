# VDC Toolkit

**汽车数据脱敏与复核工具链** · Python 3.11+ · 本机 CPU · 功能验证阶段

VDC Toolkit 在本机处理售后工单和前视路测影像。它为同一辆车分配一致的代号，保留工单与故障的关联，替换备注中的电话、地址等敏感片段。对图片和视频，它会定位并遮盖人脸和车牌。处理后，工具重新读取并检查输出文件，供业务和合规人员按版本复核。

[快速开始](#快速开始) · [审批演练](#审批演练) · [处理能力](#处理能力) · [命令行](#命令行示例) · [验证结果](#验证结果) · [开发文档](#项目结构)

![业务复核人的本机工作台，左侧为三笔合成任务，右侧为工单脱敏副本、核查项和审批意见](docs/images/workbench-review.png)

*合成示例中，前两张工单属于同一辆车。车辆代号相同，工单代号不同，软件版本从 `1.0.1` 变为 `1.0.2`。备注中的电话和地址已替换。*

## 快速开始

先用内置合成工单体验审批流程，无需准备业务数据、模型或规则引擎。下例在 macOS 或 Linux 终端中运行，需要 Git 和 Python 3.11 或更高版本。已有源码时，在仓库根目录从创建虚拟环境开始。

```sh
git clone https://github.com/Taddyz6/VDC-Toolkit.git
cd VDC-Toolkit
python3 -m venv .venv
.venv/bin/python -m pip install '.[web]'
.venv/bin/python -m vdc local --open
```

启动后，在**本机角色入口**分别点击三个账号，用三个标签页操作同一笔任务。若浏览器未自动打开，请打开终端提示的 `work/workbench/本机角色入口.html`。按 `Ctrl+C` 停止服务。

> **入口文件含全部测试账号的登录码，请勿分享。** 单个账号可凭自己的登录码访问 [本机登录页](http://127.0.0.1:8765/)。服务重启后登录码更新。工作台只监听本机回环地址，未接入企业身份系统。

也可以[仅用 Python 标准库运行工单示例](#命令行示例)，或[准备影像组件](#准备影像组件)后处理图片和视频。依赖与权重就绪后可离线运行。

## 审批演练

以“车机重启复现”为例，网页样例包含 2 辆车、3 张工单和 2 条故障。

1. **申请人 `apply01` 提交申请。** 选择“新建任务 → 售后工单 → 载入样例”，确认本机处理权限。可先点[检查字段](docs/workbench.md#提交前检查字段)查看识别依据和处理建议。核对保留范围和两位复核人，点击“提交预检”。
2. **业务复核人 `biz01` 确认范围。** 在“我的待办”核对用途、保留字段和处理动作，勾选确认项后点击“确认并处理”。工作台开始脱敏并回读结果。
3. **业务复核人 `biz01` 检查可用性。** 打开“脱敏结果”，对照工单、车辆和故障三张表，核对同车关联、软件版本和故障顺序。点击“下一处未载入”可跳到尚未打开的内容。三表合计载入 7 行并逐项确认后，点击“通过业务复核”。
4. **合规复核人 `audit01` 检查风险。** 业务通过后接收待办，核对敏感残留及保留范围，必要时查看原件。逐项确认后点击“通过合规复核”。
5. **申请人 `apply01` 归档。** 双人复核通过后点击“完成归档”并确认。页面关闭原件和副本预览。可在“复核摘要”[下载 Markdown 内审报告](docs/workbench.md#下载内审报告)，在“操作记录”查看各轮经办人、时间和意见。

**试一次退回。** 在第 4 步改选“退回整改”，说明复现故障无需保留备注。申请人选择“收窄范围并重提”，移除备注。业务复核人重新确认范围后，工作台生成新版副本。工单表从 4 列变为 3 列，同车关联保持不变。旧版意见保留在历史中，新版须重新完成双人复核。

同一角色可有多个账号，待办按指定人员和当前环节分配。两位复核人的载入进度按账号和版本分开记录。通过前须载入本轮全部副本，发现问题时可直接指定行号、图片或帧号退回。业务复核人看不到原件。详见[账号名册与待办权限](docs/workbench.md#账号权限与我的待办)。

## 处理能力

```mermaid
flowchart LR
    A["售后工单"] --> B["字段识别"] --> C["假名化与脱敏"] --> D["核对字段与关联"]
    E["前视影像"] --> F["目标检测"] --> G["遮盖与重编码"] --> H["回读帧与通道"]
    D --> I["清单与报告"]
    H --> I
    classDef input fill:#eaf1ff,stroke:#4772cf,color:#163b80
    classDef action fill:#f3f6fb,stroke:#8293ad,color:#233c61
    classDef check fill:#e4f5f1,stroke:#268578,color:#10564e
    classDef output fill:#f1ecff,stroke:#8464cc,color:#49318b
    class A,E input
    class B,C,F,G action
    class D,H check
    class I output
```

以下限制适用于本机工作台。上传前请核对[文件大小、图像尺寸和必填字段](docs/workbench.md#允许的输入和输出)。

| 输入格式 | 处理与输出 | 复核重点 |
| --- | --- | --- |
| [工单](docs/service.md) UTF-8 CSV | 支持合并表或车辆、工单、故障三张表。替换车辆和工单标识，删除非必要列，按片段处理备注 | 字段歧义、关联错配、备注残留和超出用途的列 |
| [图片](docs/media.md) JPEG、PNG | 实心遮盖人脸和车牌，生成 PNG。每批最多 50 张 | 贴边车牌、小目标、反光、误遮和路牌文字 |
| [视频](docs/review.md) MP4、MOV、AVI、MKV | 单路恒定帧率，最多 18,000 帧。逐帧检测，可对不超过 4 帧的断检区间辅助补遮，生成无声 MP4 | 连续帧漏遮、运动模糊和推算框。可按帧段补框后重跑 |

- **字段识别**结合[字段词典](vdc/service/classify.py)、注释、格式、样例值和主表关系。工单中的 `vehicle_id` 可能指 VIN，也可能指内部编号。三表模式逐值匹配车辆主表。合并表里仅符合 VIN 格式的歧义列，需申请人按来源定义声明、业务复核人单独核对。
- **备注处理**用[正则表达式](vdc/service/patterns.py)匹配电话、车辆识别代号（VIN）等片段。工作台默认启用[中文扩展规则](docs/service.md#备注识别与正则表达式)，覆盖部分中国车牌文字、证件号码和邮箱。命令行需在任务中显式启用该规则集。
- **影像检测**使用 YuNet 与 LPD-YuNet 定位遮盖区域，不判断人员身份或读取车牌字符。回读时使用相同的模型，可能再次漏掉同一目标。
- **数据自动分级**使用本机 [Open Policy Agent（OPA）](docs/policy.md) 按业务场景、规模、关联和汇聚结果核对重要数据条件。[采集台账](docs/ledger.md)可通过车辆主表跨批去重。
- **点云、行驶轨迹与 MCAP** 仅用[内置合成样例](docs/labs.md)验证区域裁剪、行程聚合和记录清点，暂不接收业务文件。

### 试用数据自动分级

安装本机 OPA 1.x 后，打开工作台右上角的 **数据分级 → 载入分级示例 → 开始分级**。三个角色都能独立核对汇总事实，无需上传业务文件。页面按场景列出《汽车数据出境安全指引（2026版）》对应页码、判定条件、本次事实和待补材料，可下载 Markdown 记录。

示例中，两批各 6 万台采集车，扣除重复的 2 万台后共 10 万台，命中该场景的车辆规模条件。另一组去标识化 VIN 即使填报了年度人数，仍需确认能否与其他出境信息结合识别个人。

```sh
python3 -m vdc grade --catalog
python3 -m vdc grade --example
```

第一条只查看条件和补证词典，无需 OPA。第二条运行与页面相同的合成示例。也可在[工单或影像任务中启用分级](docs/workbench.md#数据自动分级)。原件与副本分别判断，任一命中或缺证都会暂停审批。**未命中只限于所查条件，不能据此认定允许出境。** 详见[场景范围、输入示例与条款依据](docs/policy.md)。

### 准备影像组件

影像环境建议使用 Python 3.11 或 3.12。先停止工作台，在虚拟环境中安装依赖并准备两份 ONNX 权重。只使用影像命令行时，可安装 `.[media]` 并省略启动工作台的命令。

```sh
.venv/bin/python -m pip install '.[web,media]'
.venv/bin/python -m vdc models --fetch
.venv/bin/python -m vdc models
.venv/bin/python -m vdc local --open
```

处理过程中不会下载模型，只有 `models --fetch` 会主动下载权重。`models` 核验 `.tools/models/` 下的文件大小与 SHA-256。已有离线文件时跳过下载。**影像样例还需要两份独立素材**，没有样例时仍可上传已获授权的测试影像。

[离线安装与影像清单](docs/media.md) · [模型来源与第三方许可](docs/media-notices.md) · [合成素材与复现步骤](docs/validation.md#复现步骤)

## 命令行示例

### 仅用标准库复现车机重启

在仓库根目录执行。`demo` 会生成三张合成表和一份模拟批准记录，并执行一次处理。重复运行请换一个尚不存在的目录。

```sh
python3 -m vdc demo demo/first-run
python3 -m vdc inspect demo/first-run/input/job.json --notes
python3 -m vdc verify demo/first-run/work/demo-01
python3 -m vdc reconcile demo/first-run/work/demo-01 --page
```

命令行样例有 **3 辆车、6 张工单和 9 条故障**。打开最后一条命令返回的 `page` 路径，核对申请、模拟批准和实际输出。第一辆车的两张工单关联了三条故障，距起点分别为 0、3600 和 3612 秒。

| 命令输出 | 如何理解 |
| --- | --- |
| `inspect` → `READY` | 字段和关联预检通过。`--notes` 给出备注命中区间与规则，不打印原文 |
| `verify` → `REVIEW` | 当前副本通过版本核验，等待人工复核。遇到 `HOLD` 时先核查风险或补证 |
| `reconcile` → `MATCH` | 申请、批准和实际输出范围一致。`review_state` 仍可为 `REVIEW`，需要另行完成复核 |

### 复核前视视频

准备好影像组件，再按[视频清单示例](docs/media.md#准备任务)放置 `data/road/job.json` 和 `data/road/input/front.mp4`。以下命令使用示例中的任务号 `J01` 和影像编号 `V01`。

```sh
.venv/bin/python -m vdc run data/road/job.json \
  --work-dir work --detail --bridge 4
.venv/bin/python -m vdc verify work/J01
.venv/bin/python -m vdc preview work/J01 \
  --asset-id V01 --frames 48
```

`--detail` 启用增强检测，`--bridge 4` 允许跨帧辅助遮盖。`preview` 返回[离线复核页](docs/review.md)路径，本次最多展示前 48 帧。默认只嵌入处理后的画面。加上 `--include-original` 会嵌入未遮盖画面，须按原件保护。

## 版本与复核

- **工作台**默认使用 `work/workbench/`，可在页面查看“范围对账”和“操作记录”。
- **命令行**将处理结果写入 `工作区/任务号/版本摘要/`。先读 `report.md`，再按下表核查对应文件。
- **复核意见绑定到具体版本**。补标、补证或收窄范围后会生成新版本。原件、候选文件或适用规则发生变化时，旧版签署不能沿用。

| 要回答的问题 | 主要文件 |
| --- | --- |
| 输入是否完整，哪些行或帧未命中？ | `inventory.jsonl`、`coverage.jsonl` |
| 哪些内容被识别、计划处理并实际改写？ | `findings.jsonl`、`plan.json`、`actions.jsonl` |
| 输出是否符合范围？ | 工单查看 `catalog.json`、`scope-check.json`，影像查看 `media-scope.json` |
| 原件与副本的规则判断有何差异？ | `facts.source.json`、`decision.source.json`、`facts.candidate.json`、`decision.candidate.json` |
| 怎样检查处理结果和残留？ | `candidate/`、`checks.json`，影像另有 `rechecks.jsonl`、`issues.jsonl` |
| 本轮复核对应哪个版本？ | `manifest.json`、`report.md`，任务目录另存 `review.json` |

**内部归档与导出权限分开管理。** 工作台仅供内部复核，可下载汇总报告，不能通过页面导出业务副本。影像也不支持命令行导出。命令行仅允许将具备独立批准记录、范围核验通过且完成双人复核的当前工单版本写入独立本地目录。详见[申请、批准与实际输出核对](docs/scope.md)。

**保护工作目录。** `state.sqlite3` 以明文保存可回查的工单映射。请按受限数据管理原件、候选、映射和复核页。工作台归档不会自动删除这些文件。命令行使用手填复核代号，请勿与工作台混用同一任务。工具无法替代实际授权、匿名化认定或地理信息保密处理。

## 验证结果

以下为各版本在**固定合成样本**上的前后对比。完整遮盖按实际写入的同类遮盖区域是否覆盖整个标注框计算。同一目标出现在多帧时逐帧计数。结果只用于开发回归，不能据此推算实际道路识别率。

| 专项与版本 | 对比口径 | 修改前 → 修改后 |
| --- | --- | --- |
| [静态图片车牌误遮 · 0.6.3](docs/still-plate-regression.md) | 增强模式下，64 张无牌图片中被误遮的张数 | 2/64 → 0/64，全部 120 张图中的 56 个车牌和 48 个人脸均保持完整遮盖 |
| [视频人脸漏遮 · 0.6.2](docs/face-regression.md) | 增强并补框模式下，完整遮盖的人脸目标帧 | 381/390 → 390/390 |
| [视频车牌漏遮 · 0.6.1](docs/plate-regression.md) | 原三组视频中，增强并补框模式下完整遮盖的车牌目标帧 | 376/392 → 392/392 |

[评测口径](docs/media-metrics.md)与[验证记录](docs/validation.md)列出了样本来源、人工补框与自动结果的区别、CPU 耗时及未覆盖场景。夜间、逆光、长时间遮挡和不同国家车牌仍需独立验证。

## 项目结构

| 入口 | 主要职责 |
| --- | --- |
| [`vdc/workbench/`](vdc/workbench/) | 本机会话、角色权限、待办分配、上传、处理队列、审批和界面 |
| [`vdc/service/`](vdc/service/) | 工单字段识别、关联、假名化、备注脱敏与批准范围核对 |
| [`vdc/media/`](vdc/media/) · [`vdc/review/`](vdc/review/) | 模型调用、逐帧处理、回读、离线复核和补框修订 |
| [命令行](vdc/cli.py) · [任务流程](vdc/workflow.py) · [版本校验](vdc/revisions.py) · [本地导出](vdc/delivery.py) | 从任务清单生成候选、校验版本并记录复核和导出结果 |
| [规则](vdc/policy.rego) · [条件表](vdc/grading/criteria.json) · [汇总与补证](vdc/grading/) · [原件与副本](vdc/assessment.py) · [规则回放](vdc/rule_history.py) · [台账](vdc/ledger.py) | 分场景核对证据、命中及缺项，按批次核算规模，回放历史判断 |
| [`vdc/labs/`](vdc/labs/) · [`tests/`](tests/) · [`docs/`](docs/) | 专项样例、自动化测试、操作手册和评测依据 |

### 开发与测试

```sh
.venv/bin/python -m unittest discover -s tests -t . -v
.venv/bin/python -m vdc benchmark
.venv/bin/python -m vdc benchmark --notes
```

激活已安装项目的虚拟环境后，可用 `vdc` 代替 `python3 -m vdc`。用 `python3 -m vdc catalog` 查看工单字段词典，`python3 -m vdc tally --example` 复现台账去重，`python3 -m vdc labs` 运行专项样例。安装 OPA 1.x 后可用 `opa check --strict vdc/policy.rego` 检查规则。

缺少可选依赖、模型或素材时，部分测试会跳过。完整验证请参阅[多账号浏览器回归](docs/workbench.md#回归验证)和[离线评测步骤](docs/validation.md#复现步骤)。不要提交 `work/`、`demo/`、`release/`、`.tools/` 或任何业务原件、凭据和复核记录。

仓库目前未附项目级许可证。模型权重和第三方依赖各有许可说明，详见[模型与依赖清单](docs/media-notices.md)。
