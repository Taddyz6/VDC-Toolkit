# VDC Toolkit

在本地用三张表复现一辆车的两次车机重启。工具将车辆识别代号（VIN）和内部车辆编号对应到同一个任务代号，移除联系方式，保留软件版本、故障码、相对时间和必要的故障描述。输出先进入人工复核，导出只写入一个新的本地目录。

**当前阶段为离线原型。** 工单处理使用 Python 3.11 及以上版本的标准库。可选的法规条件核对使用本机 Open Policy Agent（OPA）1.x。无需显卡、联网服务或模型训练。当前只用合成样例验证，尚不适用于无人复核的业务交付。

## 运行合成示例

在仓库根目录执行以下命令，无需安装 Python 依赖。每次 `demo` 使用一个新目录。

```sh
python3 -m vdc demo demo/local
python3 -m vdc inspect demo/local/input/job.json
python3 -m vdc verify demo/local/work/demo-01
```

默认生成 3 辆车、6 张工单、9 条故障记录。终端会显示状态 `REVIEW` 和完整版本摘要 `digest`。用 `--vehicles 1000` 可生成 1,000 辆车的合成任务。

| 要核对的内容 | 示例位置 |
| --- | --- |
| 输入清单及三张模拟表 | `demo/local/input/` |
| 字段类别、判断理由、替换次数及待办 | `demo/local/work/demo-01/<digest>/report.md` |
| 三张候选表 | 同版本下的 `candidate/` |
| 来源与输出摘要 | 同版本下的 `manifest.json` |
| 原值和代号的映射、复核记录 | `demo/local/work/demo-01/state.sqlite3`，仅限受控环境 |

**核对示例。** 第一张工单的电话应变为 `[电话]`，第二张工单的交车点应变为 `[地址]`。这两张工单的 `vehicle_alias` 相同，`order_alias` 不同。在故障表里按工单代号分别找到一条和两条事件，相对时间依次为 0、3600、3612 秒。

## 在写入前检查字段和关联

对已获准读取的任务使用 `python3 -m vdc inspect <清单路径>`。命令读取三表，按列序号列出类别、非空数、判断理由与拟执行的动作。结果省略原始表头、注释与样例值。此命令不建映射库、不生成候选文件，也不执行 OPA。

| 输出动作 | 对应的处理 |
| --- | --- |
| `map`、`resolve` | 将唯一键映射为任务代号，或利用内部编号查找对应车辆 |
| `remove`、`redact` | 删除整列，或对备注中的敏感片段做替换 |
| `retain` | 在格式及残留检查通过后保留该列 |
| `review` | 暂停，依据列号补充字段定义或修正来源数据 |

`NEEDS_REVIEW` 会同时列出发现的字段问题，退出码为 3。字段检查通过后再核实表间对应关系，发现断链或错配时定位首个问题。`READY` 只表示本轮字段与关联检查通过，仍需由 `run` 执行文本处理、回查及适用规则核对。两条命令共用同一套字段判断逻辑。

## 导入数据

先看 `demo/local/input/job.json`。任务清单与三个 CSV 放在同一目录，使用 UTF-8、英文逗号和唯一表头。表格中列名可以是以下名称或[词典中已登记的别名](vdc/classify.py)。

| 文件 | 需要提供 | 可选列及处理方法 |
| --- | --- | --- |
| `vehicles.csv` | `vin`，主表中唯一 | `vehicle_id` 为内部编号，非空时唯一。`model` 保留。没有工单的车辆不写入输出 |
| `orders.csv` | `order_id`、`version` 及 `vin` 或 `vehicle_id` | `note` 按片段替换。两种车辆标识均有值时必须对应同一车辆 |
| `faults.csv` | `order_id`、`fault_code`、`elapsed_seconds` | `fault_id` 可映射。可用车辆标识交叉核对归属。未提供时沿工单关联 |

车辆表和工单表的 `phone`、`address`、`owner_name` 列仅用于核对和清理，均从候选表移除。相对时间须由输入方按同一基准准备，工具只检查非负数格式，无法判断数字是否实际为绝对时间。版本和故障码采用英文字母或数字开头的代码，允许点、短横线、下划线和斜线。VIN 只做 17 位字符格式与主表查验。

```json
{
  "job_id": "sample-01",
  "purpose": "restart_reproduction",
  "recipient": "synthetic-test",
  "authorization_ref": "DEMO-ONLY",
  "processing_authorized": true,
  "comments": {"orders": {"contact_col": "回访电话"}}
}
```

- `processing_authorized` 表示操作人已核实原件处理权限。程序不连接企业授权系统。只有已获授权的输入才能使用。
- `comments` 按表名和源列名补充说明，列名与注释冲突、混合车辆键、未匹配主表、未支持的字段等都会中止。根据提示中的表名和序号核对来源。
- `vehicle_id` 在业务表中可以对应 VIN 或内部编号。没有明确注释时，全列非空值必须唯一匹配同一个主表键域。遇到歧义不自动拼接编号。
- 使用同一任务目录重跑时复用既有映射。输入变化后生成不同的版本，需针对该版本复核。更换接收方或授权范围时使用新任务编号。不要移动正在复核的原件。

```sh
python3 -m vdc run demo/local/input/job.json --work-dir demo/local/work
```

## 规则核对与复核

可在任务清单中加入一个 `rule_facts` 对象，或独立运行 `python3 -m vdc grade facts.json`。字段、示例、适用范围和原始依据见[规则核对说明](docs/policy.md)。可用 `--opa` 指定已验证的本地可执行文件。

带规则事实时，工具将事实交给随包的 Rego 规则求值。命中条件或关键事实未知会进入 `HOLD`。缺少 OPA 或规则求值异常会中止。未附规则事实时仅做工单流程，数据属性及适用依据由合规人员人工确认。程序不自动推断企业累计规模、汇聚推断结果或出境权限。

| 状态 | 含义与后续动作 |
| --- | --- |
| `HOLD` | 规则命中或需要补证，暂不允许复核放行 |
| `REVIEW` | 候选版本已生成，仍需核对用途、接收方、三表关系、未覆盖文本及实际输出 |
| `REJECTED` | 本版本被退回，修订后重新处理。重复执行相同输入不会抹掉退回记录 |
| `REVIEWED` | 两个不同人员代号已分别确认业务和合规复核。可手动执行本地导出 |
| `EXPORTED` | 仅导出三张候选表和输出摘要清单，内部报告、映射库和原件不会随附 |

以下命令仅用于走通合成示例。检查当前报告和候选文件后，将 `DIGEST` 换成该版本的完整摘要。退回时使用 `--decision reject`。

```sh
TASK=demo/local/work/demo-01
DIGEST='替换为已检查的版本摘要'
python3 -m vdc review "$TASK" --digest "$DIGEST" --role business --by reviewer-a --decision approve
python3 -m vdc review "$TASK" --digest "$DIGEST" --role compliance --by reviewer-b --decision approve
python3 -m vdc verify "$TASK"
python3 -m vdc export "$TASK" --digest "$DIGEST" --to demo/local/release
```

复核和导出时重新核对清单、三张原表、候选文件及报告。使用 OPA 时还核对规则摘要。文件损坏、非预期文件或版本不符会停止操作。正常执行返回 0，输入或执行错误返回 2。自动调用方还需读 JSON 状态，命令正常返回只代表已完成该项检查。

## 使用边界

- 本地状态库以明文保存映射。持有映射的人员仍可回查车辆，输出属于假名化副本。请在受控目录保管输入、状态库和报告，避免把业务资料存到代码仓库。
- 只支持已登记的中文备注模板和确定的原值。疑似残留、重叠片段或未经支持的格式可能需要人工处理。陌生姓名、其他语言、地点组合和隐含身份仍可能漏识别。
- 复核人员代号由操作者填写，不具备身份认证或防篡改审计能力。工具不验证授权文件真实性，不向接收方自动发送数据。
- 三表全量读入内存，适用于小批量验证。当前版本没有图像视频脱敏、轨迹、点云或多传感器处理功能。

## 复现字段评测

运行 `python3 -m vdc benchmark` 即可在内存中比较精确列名匹配和联合识别。固定样本涵盖 12 种类别，每类 4 列，另有 8 列仅用于检验歧义处理。结果包含基线词表、样本摘要、计数、分母及小数比例。样例与预设答案见[评测模块](vdc/benchmark.py)。

| 方法 | 正确／48 | 错分／48 | 转复核／48 | 应保护但未自动识别／32 | 歧义列被直接定类／8 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 固定列名逐字匹配，区分大小写 | 17 | 4 | 27 | 17 | 5 |
| 字段别名、注释、格式和主表键判断 | 40 | 0 | 8 | 5 | 0 |

“应保护”包括需做映射、移除或片段检查的字段。未自动识别的 5 列均进入复核，不能推算为输出残留率。此表记录的是固定合成样本上的表现，实际业务需独立标注和复测。

## 开发与测试

```sh
python3 -m unittest discover -v
```

未找到 OPA 时，实际求值用例会标为跳过。准备本机 OPA 后，可额外执行 `opa check --strict vdc/policy.rego`。如需安装为本地命令，可在独立环境执行 `python3 -m pip install .`，构建需要 setuptools。安装后可用 `vdc` 代替 `python3 -m vdc`。
