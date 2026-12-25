# VDC Toolkit

本地处理汽车售后工单和前视路测影像。支持普通 CPU、离线运行和按版本复核。项目处于功能验证阶段，主要使用合成数据及公开素材构造的测试帧。

| 要做的事 | 从这里开始 | 当前边界 |
| --- | --- | --- |
| 在浏览器提交、处理并复核任务 | [本机工作台](docs/workbench.md) | 工单 CSV、前视图片和单路视频。按申请人、业务复核人、合规复核人分配待办，支持退回重提和内部归档 |
| 复现同车两次车机重启 | [工单示例与输入格式](docs/service.md) | 统一车辆代号，按用途删除可选列，回查已知原值，保留故障归属与相对时间 |
| 检查是否多给了字段或记录 | [申请、批准与实际输出核对](docs/scope.md) | 逐列核对处理动作和实物。批准记录有效且通过双人复核后，才可本地导出与复查 |
| 遮盖图片和视频里的人脸与车牌 | [影像输入、补框和检查](docs/media.md) | 本地逐帧定位，可选增强检测与断检补框。候选 PNG 或无声 MP4 仅供内部复核 |
| 检查误遮和漏遮 | [离线复核页](docs/review.md) · [图片车牌误遮](docs/still-plate-regression.md) · [人脸漏遮](docs/face-regression.md) · [车牌漏遮](docs/plate-regression.md) | 对照真实写入的遮盖区域、抽查边缘和临时补框，生成修订清单后重新处理 |
| 核实规则命中与缺失事实 | [OPA 规则与历史回放](docs/policy.md) · [采集台账](docs/ledger.md) | 分开比较原件和副本的结论。未命中不等于满足提供条件 |
| 复现评测 | [影像指标](docs/media-metrics.md) · [验证记录](docs/validation.md) | 区分检测命中、真值覆盖、文件回读和人工复核 |
| 检查点云、轨迹及 MCAP | [专项验证](docs/labs.md) | 仅处理内置合成样例，不接收业务文件 |

## 快速运行

如需浏览器界面，请按[工作台说明](docs/workbench.md)准备可选组件后运行 `python3 -m vdc local --open`。启动后会打开只供测试管理员使用的本机角色入口，可在三个标签页分别办理申请、业务复核与合规复核。工作台仅监听 [本机地址](http://127.0.0.1:8765/)，不会连接正式网站。影像任务需要另行准备本地权重。

在仓库根目录使用 Python 3.11 或更高版本。下列命令只需要标准库，`demo` 创建新目录。

```sh
python3 -m vdc demo demo/local
python3 -m vdc inspect demo/local/input/job.json --notes
python3 -m vdc verify demo/local/work/demo-01
python3 -m vdc reconcile demo/local/work/demo-01 --page
python3 -m vdc catalog
python3 -m vdc benchmark
python3 -m vdc benchmark --notes
python3 -m vdc labs
```

打开 `reconcile` 返回的 `page` 路径，在浏览器中离线查看申请、批准、实际列、处置记录与复现条件。对比[精简版与完整版](docs/scope.md)时，可以看到为什么已经遮掉电话的备注仍可能超出用途。

工单使用 Python 标准库的[正则表达式](vdc/service/patterns.py)查找 VIN、电话等文本片段，并结合[字段词典](vdc/service/classify.py)、注释、样例和主表关系判断列的含义。`inspect --notes` 显示规则名、区间和待核对行，不打印备注原文。中国常见车牌文字、证件号码和邮箱可按[备注规则说明](docs/service.md)显式启用扩展处理。影像中的人脸和车牌由视觉模型定位。

影像处理单独安装依赖。下面前 3 行用于联网准备。断网机器可直接使用已核对的离线包和权重，见[模型来源与许可](docs/media-notices.md)。程序处理原件时不会下载模型。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install '.[media]'
.venv/bin/python -m vdc models --fetch
.venv/bin/python -m vdc models
.venv/bin/python -m vdc run data/road/job.json --work-dir work
.venv/bin/python -m vdc verify work/J01
.venv/bin/python -m vdc preview work/J01 --asset-id V01 --frames 48
```

`data/road/job.json` 请按[影像任务示例](docs/media.md)准备。处理后先看 `work/J01/<digest>/report.md` 和 `issues.jsonl`，再对照原件检查 `candidate/`。`HOLD` 表示需要补证或处理疑点。`REVIEW` 表示等待人工复核。命令执行成功只代表检查完成。即使两个角色均通过，影像也不能由 `export` 导出。

**静态图片车牌误遮。** 0.6.3 会复查单侧越界的大框和形似车牌的成对格栅，疑点在复核页用虚线标出。原有 120 张合成图片中，64 张没有车牌。增强模式把背景当作车牌遮盖的图片从 2 张降至 0 张。两种模式都完整遮盖了 56 个车牌和 48 个人脸。详见[前后对比与复现步骤](docs/still-plate-regression.md)。

**人脸漏遮。** 从 0.6.2 起，默认对小人脸做局部复检。低分候选只定位，确认分数仍须达到原阈值。整帧、增强视图和局部窗口分别复用推理实例，原片和输出视频仍逐帧检查。基准视频原先漏遮的 9 个人脸目标帧均已在当帧遮全。详见[逐帧分析、CPU 耗时与验证边界](docs/face-regression.md)。

**车牌漏遮。** 小车牌、短时遮挡和部分暗光画面默认复检，并沿连续底色补遮车牌侧边。规则条纹可能与车牌混淆，复核页会标出疑点。详见[车牌专项验证](docs/plate-regression.md)。

视频 `run` 可增加 `--detail --bridge 4`，启用增强检测与最多 4 帧的跨帧辅助遮盖。该组合会增加计算量，推算框须人工复核。图片不能借用邻帧。升级后旧任务保留原记录，用原件生成新候选再复核。

## 项目结构

```text
vdc/
  cli.py                 命令行入口
  workflow.py            任务、版本、复核与有限导出
  revisions.py           版本完整性、复核有效性及变更归档
  delivery.py            本地导出记录与导出目录核对
  storage.py             SQLite 事务、复核历史和文件发布
  files.py               输入校验、摘要与读写
  audit.py  report.py    处理证据与 Markdown 报告
  assessment.py          原件和副本的规则事实、补证问题
  ledger.py              跨批次车辆去重
  policy.py  policy.rego 本地 OPA 调用及规则
  rule_history.py        按版本回放已保存的规则事实
  service/               车辆与工单识别、批准范围、脱敏、逐行核对与合成评测
  media/                 影像输入约束、模型、检测、视频、遮盖及评测
  review/                工单核对页、影像复核页、补框清单与修订校验
  workbench/             账号权限、个人待办、上传、CPU 队列、审批与复核页面
  labs/                  点云、轨迹、MCAP 基础验证
tests/                   共用流程测试，service/、media/ 对应业务模块
docs/                    操作说明、规则依据、评测与第三方授权
```

`.tools/` 存放本机模型、测试素材和可选 OPA 程序。`demo/`、`work/` 和 `release/` 分别用于演示、受限复核和工单输出。这些目录不随仓库分发。业务原件和工作区应放在独立受控位置，禁止把映射库、真实影像或报告提交到公开仓库。

## 版本与复核

升级程序后，请保留原件和历史工作区，用新版本重新运行原任务并复核。每个任务按 `工作区/任务号/版本摘要/` 保存结果。摘要绑定原件、任务清单、实际输出、识别配置、规则和处理证据。补框或补标后从原件重新生成。`verify` 对比原件与候选文件，核对报告、处理记录和适用规则。文件变化会阻断复核及导出。

| 文件 | 需要核对的内容 |
| --- | --- |
| `inventory.jsonl`、`coverage.jsonl` | 原件摘要、数据行或帧是否完整，哪些范围未命中 |
| `findings.jsonl`、`plan.json`、`actions.jsonl` | 命中位置、拟处理范围、实际执行动作与补标 |
| `catalog.json`、`scope-check.json` | 工单源列分类、输出字段来源、必要性、实际行数与批准上限 |
| `media-scope.json` | 影像输入与输出通道、未复制项及仍需人工核对的对象 |
| `facts.source.json`、`decision.source.json` | 原件事实、规则命中和补证责任人 |
| `candidate/`、`checks.json` | 候选副本和回读结果。影像另附 `rechecks.jsonl` 和 `issues.jsonl` |
| `facts.candidate.json`、`decision.candidate.json` | 副本重新核对的结果与未决事项 |
| `manifest.json`、`report.md` | 版本清单、摘要及复核重点 |

离线复核页位于受限任务目录 `previews/`。工单核对页不展示原始记录。影像复核页默认只嵌入候选画面，仍须防止漏遮内容外泄。使用 `--include-original` 的页面按原件保护。复核页和下载的补框清单都不随产品分发。

从 0.6.0 起，未关联独立批准记录的旧工单只供内审。升级后须重新生成候选，并在导出前完成[范围核对](docs/scope.md)和双人复核。示例中的批准记录为模拟数据，不能用作实际授权。

任务目录下的 `state.sqlite3` 和 `review.json` 仅限内部查看。SQLite 以明文保存工单映射，持有映射仍能回查。命令行复核使用手填代号，工作台按登录会话和人员指派控制权限。两者都未接入企业身份系统。工具不能代替审批、匿名化认定或地理信息保密处理。

## 开发与验证

```sh
python3 -m unittest discover -v
opa check --strict vdc/policy.rego
```

未安装 OPA、影像依赖或本地测试素材时，对应用例会明确跳过。完整回归命令和验证边界见[验证记录](docs/validation.md)。安装项目后可用 `vdc` 代替 `python3 -m vdc`。
