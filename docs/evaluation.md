# 效果评测中心

用同一份标注核对不同算法或策略的输出。评测只在本机运行，不生成业务任务，不计入企业累计规模，不改变审批、预警或归档记录。

## 第一次操作

1. 按[启动说明](workbench.md#启动)使用 `local --review` 进入复核工作台。用合规复核人账号打开 **效果评测**。每个账号在自己的授权范围内管理测试集和评测历史。
2. 选择 **工单字段与敏感文本**，先用“多证据分类 · 对话增强”运行一次，再选“多证据分类 · 对话增强 2”重跑。两者使用同一套字段分类，便于单看备注规则的变化。可以切换测试集、返回工作台或取消，重新进入可查看进度。
3. 在 **版本对比** 中核对两次记录。对话增强 2 优先显示同一程序下的上一代策略，也可选择升级前按原策略保存的记录。点击“已修复”“新增失败”或“持续失败”。**失败回查** 可按原因、类别和编号筛选。文本看字符位置，影像看帧号、标注和遮盖位置。评测样本编号从 1 开始，帧号和字符偏移从 0 开始，与标注文件一致。用原标注核实，不在评测界面打开原稿。
4. 通过 **导出指标摘要** 保存 Markdown。更换代码、规则或模型后，使用同一工作目录，打开原测试集重跑。无需导入旧程序或向网页上传代码。

| 内置测试集 | 核对内容 | 前提 |
| --- | --- | --- |
| 工单字段与敏感文本 | 65 个字段样例及 52 条合成文本。核对类别、歧义、字符区间、文本替换和保留 | Python 标准库和本机工作台 |
| 三表关联与最小化 | 6 辆模拟车、12 张工单、12 条故障。混用 VIN 和内部车号，真实生成、回读并核对副本 | 同上 |
| 分级条件边界 | 32 项指定条件。覆盖临界值、年度、重叠、追溯、关联与融合条件 | 本机 [OPA 及随包规则](policy.md) |
| 路测图片、路测视频 | 分别选 12 张合成图、28 帧合成视频。对比基础检测与细节增强，视频增强同时启用短缺口补遮 | [本机影像组件](../README.md#准备影像组件)和[固定素材](validation.md#复现步骤) |

内置影像复用公开素材，正样本的身份、背景和形态有限。短视频由不同片段组成，不可据此估计真实道路漏遮率。评测入口不自动下载文件，不训练模型。外部公开数据的准备方法见下文。

## 建立与保管测试集

“导入”时填写非敏感名称、版本号、来源类型和授权确认。每次导入创建独立快照，编辑原文件不会改动已登记版本。重复内容或同名同版本会被拒绝。修订标注请使用新版本，重跑对照组。归档可恢复，清理已归档测试集会同时删除其历史。也可单独清理一次已结束的评测。

- 每个账号及授权范围最多保留 48 份导入集，合计 256 MiB，最多 128 份运行记录。同一范围一次只运行一项，重复启动同一项返回原记录。中断和失败不生成可比较结果。
- 本机工作目录的 `.evaluations/records.sqlite3` 会保存**原始评测输入、标注和结果**。仅限获准使用的本地样本。目录权限和账号权限不能替代磁盘加密，勿同步此目录、角色入口、评测原件或登录码。
- 查询接口不返回原始字段名、字段值、备注或图像像素。导出的摘要含类别、数量、运行环境和摘要值，仍按内部记录管理。两个合规复核账号之间不共享导入集。企业授权变更可能使旧结果不再可见。

### 字段和文本

可下载页面模板。标注 JSON 不超过 6 MiB，`fields` 与 `notes` 合计 1 至 5,000 条，可只提交其中一类。每列最多 128 个样例值。每条文本最多 2,048 个字符、32 个不重叠标注。以下均为合成值。

```json
{
  "format": "vdc.eval.v1",
  "fields": [
    {"table":"orders","header":"vehicle_id","comment":"车辆识别代号","values":["ZZZ90000000000001"],"gold":"vin"},
    {"table":"orders","header":"vehicle_id","values":["ZZZ90000000000001"],"gold":null}
  ],
  "notes": [
    {"text":"回访电话：19900000001。","expect":"redact","spans":[[5,16,"phone"]]},
    {"text":"升级后车机重启。","expect":"keep","spans":[]}
  ]
}
```

- 字段测试是单列探针。`table` 用 `vehicles`、`orders` 或 `faults`，`gold` 使用[字段类别](../vdc/service/schema.py)或 `null`（必须复核）。可用 `vin_keys`、`id_keys` 提供已核实的主表键集合。空白、混用或同时匹配两种键是不同的反例。
- `spans` 每项为起点、终点、类别。按原文 Unicode 字符从 0 开始，左闭右开，按位置升序排列。类别包括 `phone`、`email`、`id_card`、`plate`、`owner_name`、`address`、`vin`、`vehicle_id`、`order_id`、`fault_id`。
- `redact` 要求整条完整标注。`observe` 只计指定实体，适用于只有部分标签可用的外部语料。`keep` 表示整条保持不变，`review` 表示应拦截，后两类使用空数组。禁止通过删除难例或把未知标注当成阴性抬高分数。

### 三表与分级

三表用独立 JSON 提供 2 至 200 个车型名称。每个条目生成一辆模拟车、两次维修和对应故障，不导入真实 VIN 或人员信息。可观察同车两次维修使用不同版本号时，泛化是否影响复现。

```json
{"format":"vdc.eval.v1","models":["Demo-A","Demo-A","Demo-B"]}
```

分级单独提交 1 至 100 条。`case` 与[分级台账](policy.md#多场景与汇总台账)使用同一结构。`code` 是要检查的条件。`expected` 为 `true`、`false` 或 `null`，`missing` 为影响该条件的缺项，按键排序去重。只查指定条件，其他条款仍可能命中或缺证。

```json
{
  "format": "vdc.eval.v1",
  "cases": [
    {"case":{"scene":"product_test","item":"test_video","facts":{"plate_short_px":16}},"code":"R6","expected":true,"missing":[]},
    {"case":{"scene":"product_test","item":"test_video","evidence":{"source_real_hours":{"measure":"distance","batches":[{"value":500}]}}},"code":"R8","expected":null,"missing":["source_real_hours"]}
  ]
}
```

### 影像

每份导入集配一张 PNG/JPEG 或一段 MP4/MOV/MKV/AVI，最大 32 MiB、600 帧。视频还须满足[解码与时序要求](workbench.md#允许的输入和输出)。另附 UTF-8 JSONL 标注。每行一帧，从第 0 帧连续提交，空帧必须写 `"objects":[]`。图片只交第 0 帧。示意行中的摘要须换为原文件完整的小写 SHA-256。

```json
{"asset_id":"A01","source_sha256":"替换为原件摘要","frame":0,"objects":[{"kind":"plate","track_id":"P1","box":[56,32,96,48]}]}
```

`kind` 可为 `face` 或 `plate`。同一目标跨帧沿用相同的非敏感 `track_id`，同帧同类别不重号。坐标按原图左、上、右、下排列，右下边界不含。每帧最多 64 个目标。导入检查摘要和标注结构，运行再校验画面尺寸和实际帧数。缺帧、越界或解码失败整次不计分。漏标目标会影响误遮统计。

## 指标怎样读

对比姓名和地址时，先看两个版本按类别自动输出的实体总数和转人工情况。未全遮和边界多遮可能同时发生，失败回查的“含误遮字符”可以跨失败原因筛选。历史记录未计算误遮时显示缺项，须用同一标注集重跑才可比较。

指标同时给出计数和分母。分母为零时显示“—”。失败以样本编号分组，同一帧或同一条文本包含多个错误时，失败样本数可以小于失败实体数。

| 指标 | 判定口径 |
| --- | --- |
| 分类准确率、敏感字段漏识别率 | 明确标签中类别完全相同的列数 / 明确标签列数。转复核不算分类正确。保护字段未识别为任何保护类别计漏识别，错分到另一保护类只计分类错误。应复核列另计正确拦截比例 |
| 敏感信息漏识别率 | 类别或字符区间未精确匹配的标注数 / 正样本标注总数。整条转人工时，这一条的全部指定实体都计未自动识别。单列“其中转人工” |
| 自动输出实体错漏率、未全遮实体率 | 仅在自动返回文本中计算。前者严格匹配类型和区间，后者统计至少有一个原字符未落入替换区间并集的标注。遮盖偏宽可能只影响前者。区间比对不能发现标注本身的遗漏 |
| 文本误遮率 | 至少多遮一个字符的条数 / 自动返回的完整标注文本条数。只计 `redact` 和 `keep`，排除仅核对指定实体的 `observe`、应拦截文本和实际转人工的行 |
| 非敏感字符误遮率 | 替换区间并集中超出全部标注的字符数 / 同批完整标注自动输出原文中未标注的字符总数。整段落在标注外计整段误遮，部分越界计边界多遮。仅类别不符且区间相同不算多遮 |
| 文本脱敏成功率 | 完整替换结果、类别和所有区间均正确的条数 / 要求整条脱敏的条数。单独列出保留、拦截和转复核数量。全部拦截时，自动输出残留率无分母 |
| 结构化脱敏成功率 | 按工单核对直接标识、备注、车型、版本、同车代号与故障关联，全部符合该策略才计成功。三表需回读并独立对账。细粒度保留与泛化策略采用各自预期 |
| 分级命中与补证 | 条件结果与预期一致、补证缺项集合与预期一致，分别计算。界面可逐项核对法规依据、组合条件和已核实事实 |
| 人脸、车牌漏遮率 | 当帧所有实际遮盖框的并集未覆盖整个标注框的目标帧数 / 该类标注目标帧总数。计入跨类遮盖，漏一部分也算漏遮。检出按同类框交并比至少 0.5 一对一匹配，另列小目标与最长连续漏遮 |
| 误遮率 | 与同类标注完全不相交的遮盖框数 / 实际遮盖框数。空帧误遮率按无标注帧计。该指标不能单独反映外扩过大导致的可用面积损失 |
| CPU 与效率 | 本次评测进程、原生线程及已结束的规则子进程 CPU 时间之和。单位 CPU 时间为毫秒 / 样本、工单、条件、图片或帧。吞吐按实际经过时间计算，包含本次处理、核验和评分，不含排队或上传 |

仅对同一测试集、同一输入摘要及同口径结果显示差值。程序摘要、规则包或权重变化与策略切换分别标明。同一版本复跑不能说明算法升级。历史对比统计按样本编号计算，不能通过“已修复”数量推断所有子指标都提升。CPU 并行、缓存、编码与系统负载会影响单次耗时。

参考实现见[评分器](../vdc/evaluation/score.py)、[影像计分](../vdc/evaluation/media.py)、[三表核对](../vdc/evaluation/structured.py)与[可比性校验](../vdc/evaluation/compare.py)。

## 公开样本来源与复核

代码仓库不含下载的公开语料、原件和本机评测库。下列资料用于离线验证。公开可访问不代表能用于任意商业用途，使用和再分发前应核对来源条款。字段预期和法规场景映射由本项目制定，不是数据提供方的合规结论。

| 本地文件 | 公开来源与取样方法 | 用途与限制 |
| --- | --- | --- |
| `wa-meta.json`、`wa.json` | 华盛顿州许可部门发布的[电动车登记数据](https://data.wa.gov/Transportation/Electric-Vehicle-Population-Data/f6w7-q2d2)，仅取[字段定义](https://data.wa.gov/api/views/f6w7-q2d2)和[四个车型属性的 40 条样本](https://data.wa.gov/resource/f6w7-q2d2.json?%24select=make%2Cmodel%2Cmodel_year%2Cev_type&%24limit=40) | [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)。读取车型、年款、车型类别与品牌，部分 VIN 和内部编号仅用定义。模拟 VIN、电话、工单与故障由本地构造 |
| `handbook.pdf`、`recalls.json` | 美国国家公路交通安全管理局（NHTSA）[厂商手册](https://vpic.nhtsa.dot.gov/documents/ManufacturerHandbook.pdf)的 PDF 第 18、35 页及[召回公开接口](https://api.nhtsa.gov/recalls/recallsByVehicle?make=tesla&model=model%203&modelYear=2020) | 两个教学 VIN 示例、21 条召回记录的少量字段。结合州数据形成 11 个来源字段和 9 个受控变体。20 个样例不代表 20 辆独立车辆 |
| `vss.csv` | COVESA [车辆信号规范 v6.1](https://github.com/COVESA/vehicle_signal_specification/releases/tag/v6.1)的 [CSV](https://github.com/COVESA/vehicle_signal_specification/releases/download/v6.1/vss.csv)，核对[发布摘要](https://api.github.com/repos/COVESA/vehicle_signal_specification/releases/tags/v6.1)与[项目许可](https://github.com/COVESA/vehicle_signal_specification/blob/v6.1/LICENSE) | 车辆标识分支 21 项、车牌灯状态和诊断信号 4 项，分别保留与移除说明形成 50 个探针。VIN 和车型的值来自上两项，无真实号牌值。仅支持预设完整路径 |
| `bj.html` | [北京市市场监督管理局自动驾驶通报](https://scjgj.beijing.gov.cn/zwxx/scjgdt/202403/t20240328_3603267.html) | 取获测试资质车辆、行驶里程、服务人次三个下界作口径反例。不当作本企业事实，也不推断已满足或未满足阈值 |
| `pii.jsonl`、`chat.jsonl` | [PII Bench ZH 数据卡](https://huggingface.co/datasets/wan9yu/pii-bench-zh)，固定版本的[书面样本](https://huggingface.co/datasets/wan9yu/pii-bench-zh/blob/c350b94897af668517ff5de237d89f2ce2eaa6f0/data/pii_bench_zh.jsonl)及[口语样本](https://huggingface.co/datasets/wan9yu/pii-bench-zh/blob/c350b94897af668517ff5de237d89f2ce2eaa6f0/data/pii_bench_zh_chat.jsonl) | 数据卡标注 Apache-2.0，并明确限定研究和评估。按此范围使用，未训练模型。完整排除包含银行卡或护照类别的 1,325/5,000 条及 764/3,000 条，不从句中单独删难例。保留姓名、地址、电话、证件号、车牌、邮箱标注 |
| `other-test_llm.jsonl`、`other-test_rule_zh.jsonl` | [CheezOne 合成语料数据卡](https://huggingface.co/datasets/CheezOne/pii-synthetic-chinese-japanese-korean-english)，固定版本的[多语测试集](https://huggingface.co/datasets/CheezOne/pii-synthetic-chinese-japanese-korean-english/blob/6aaac27b845637b231b5025b7869d1464aa6ea02/test_llm.jsonl)与[中文表单](https://huggingface.co/datasets/CheezOne/pii-synthetic-chinese-japanese-korean-english/blob/6aaac27b845637b231b5025b7869d1464aa6ea02/test_rule_zh.jsonl) | 数据卡标注 Apache-2.0。只核对中文电话、邮箱、证件号及相邻姓和名组合。未对齐标签仍留在文本中，所以采用 `observe`，不评整条成功率 |

在隔离的评测环境准备上述本地文件。仅转换手册时需要额外安装 `pypdf`。转换器本身不联网，不在处理服务中解析外部 PDF。输出目录须不存在。

```sh
python -m vdc.evaluation.public /path/to/authorized-snapshots /path/to/new-sets
```

导入输出的 `fields.json`、`signals.json`、`models.json`、`cases.json`、`notes.json`、`chat.json`、`independent.json` 或 `forms.json`。`manifest.json` 是来源索引，勿作为测试集导入。`T0001` 对应相应索引数组的第一项，该值为原始 JSONL 行号。`vss_csv_records` 从表头后的第一条记录起算，重复编号代表有无说明的同一信号。车型顺序与州数据样本一致。

[转换器](../vdc/evaluation/public.py)核验固定文件摘要及样本结构。动态接口可能更新，须与留存索引中的 `sources` 和 `sets` 摘要逐一比较。不同快照应作为新数据集，不做跨样本差值。用于发现问题、调整表达式或制定拦截条件的语料应列为调试或回归集。异源数据也可能参与诊断，不能当作从未查看过的独立盲测。

### 用同一批车型演练字段识别、分级和脱敏

只需上表四个属性的 `wa.json`，也可用已核实的 `models.json`。无需语料、PDF 或额外依赖。以下命令把车型名单转成一组可以在本机工作台上传的模拟工单。目录须不存在。

```sh
python -m vdc.evaluation.public --work-orders /path/to/wa.json work/order-exercise
```

- **输入边界。** 接受 2 至 200 条四列记录或同规模的车型列表。仅沿用车型名，每条对应一辆模拟车、两张工单和两条故障。车辆标识、电话、地址、软件版本及维修内容均在本机构造。车辆数、工单数和个人信息主体数不可互相替代。
- **检查分类。** 使用隔离的演练工作目录，选择“标准工单 · 三张表”，按表上传 `vehicles.csv`、`orders.csv`、`faults.csv`。先检查一次，工单表第 5 列 `c01` 应提示补充字段定义。展开“来源字段注释”并读取 `来源字段注释.csv`，再检查。工单表 `vehicle_id` 唯一匹配 VIN，车辆表和故障表同名列为内部编号。两次维修分别用不同标识关联同一辆车。
- **检查分级与策略。** 勾选自动分类并分级后，任务将分别核对来源和副本。缺少去重人数、年度范围或可识别性证据时按页面提示核实。选择版本泛化，查看合并补丁的影响。把低频车型门槛设为 2 辆，检查只有一辆车的车型是否置空。同车两张工单不能让车辆数变为两辆。
- **核对评测。** 输出中的 `models.json` 可单独导入评测中心。若已登记，直接选择已有快照。评测使用相同的数据单元和标准列名，工作台演练另设歧义列名和字段注释，检验来源解释。`manifest.json` 记录来源摘要、对应测试集摘要和各文件摘要。**演练任务会进入所在工作目录的任务统计**，不要在生产或已有业务记录的目录中提交。

## 本机验证

```sh
python -m unittest discover -s tests/evaluation -t . -v
python -m tests.workbench.browser --evaluation
```

浏览器回归按[工作台验证说明](workbench.md#回归验证)准备 Chrome、Playwright、模型和素材。完整回归应同时检查已有业务流程。
