# 工单申请、批准与实际输出核对

研发需要核对同一辆车升级前后的故障顺序。三张表里的车辆代号要能对应，故障的相对秒数要保留。如果只申请了这些结构化字段，即使备注中的电话和地址已全部替换，整列备注仍须排除。

**0.6.0 的核对单位是本次任务的一份候选副本。** 申请写在 `job.json`，批准记录由经办人按独立来源核实后提供，程序从磁盘重读实际输出。范围一致、规则判断、人工复核和本地导出分别记录。

## 先看两个合成版本

在仓库根目录使用 Python 3.11 或以上版本。每个 `demo` 目录须为新目录。两个示例使用相同的合成原表和独立工作区，各自分配任务代号，不跨工作区比较代号的字面值。

```sh
python3 -m vdc demo demo/with-description
python3 -m vdc demo demo/essential --minimal
python3 -m vdc reconcile demo/with-description/work/demo-01 --page
python3 -m vdc reconcile demo/with-description/work/demo-01 --scope demo/essential/input/scope.json --page
python3 -m vdc reconcile demo/essential/work/demo-01 --page
```

打开每次返回的 `page` 路径。第二次核对特意试算较窄的范围，预期退出码为 **3**。该命令不会替换原批准文件。最后一次应返回 `MATCH`。仅做机器核对时可省略 `--page`。

| 比较对象 | 车辆表 | 工单表 | 故障表 | 结果 |
| --- | --- | --- | --- | --- |
| 完整版与其约定 | 2 列 | 4 列 | 5 列 | 含车型、替换后的备注和事件代号，等待复核 |
| 同一份完整版与精简约定 | 多出车型 | 多出备注 | 多出事件代号 | 需重新确认申请和批准，按收窄的范围重新生成 |
| 精简版与其约定 | 1 列 | 3 列 | 4 列 | 仍可关联每辆车的两张工单，核对 0、3600、3612 秒的事件顺序 |

两个演示都在生成合成数据前按固定样例设定行数上限，模拟有效期为 7 天。示例记录不能授权处理其他数据。请勿把 `demo` 中的模拟签批字段复制到业务任务。

## 如何约定输出

输入格式见[三张原表](service.md)。下列片段为 `job.json` 中的 `request` 对象，按表声明本次需要的字段，顺序固定。申请方不能在这里声明批准状态或修改脱敏算法。

```json
{
  "scope_id": "sample-scope",
  "activity_version": "restart-v1",
  "outputs": {
    "vehicles": ["vehicle_alias"],
    "orders": ["order_alias", "vehicle_alias", "version"],
    "faults": ["order_alias", "vehicle_alias", "fault_code", "elapsed_seconds"]
  }
}
```

三张表可各自决定是否增加一个可选字段。申请与批准必须完全一致。多给、漏给、重复列、未知列、列顺序错误均不通过。

| 表 | 必需输出 | 可选输出及位置 | 没有申请该列时 |
| --- | --- | --- | --- |
| 车辆 | `vehicle_alias` | 末尾 `model` | 删除车型 |
| 工单 | `order_alias`、`vehicle_alias`、`version` | 末尾 `note` | 整列删除，不识别或替换片段，不接受备注补标 |
| 故障 | `order_alias`、`vehicle_alias`、`fault_code`、`elapsed_seconds` | 第一列 `fault_alias` | 删除事件编号，不为它生成代号 |

原始 VIN、电话、地址等不在输出列中。对这些列声明 `retain` 不能扩大允许范围。源字段别名通过分类后归并成标准名称。`vehicle_id` 可能是 VIN 或内部编号，须结合字段定义、格式和主表关系判断。运行 `python3 -m vdc catalog` 查看词典、歧义字段、默认动作和每个输出项的必要性代码。

### 独立批准记录

经办人核实后把 UTF-8 文件 `scope.json` 放在原任务清单旁，保持文件名固定。可对照合成示例的结构。所有下列字段均必填，未知键、重复键、空的来源编号及不支持的动作均不接受。用户提供的标识应为非个人化的业务代号。

| 字段 | 含义和核对条件 |
| --- | --- |
| `format`、`revision` | 格式固定为整数 1。修订号为正整数，同一任务修改批准文件内容后须递增 |
| `job_id`、`scope_id`、`activity_version` | 任务编号、范围编号和业务版本，分别与任务或 `request` 对应。使用 1 至 64 位字母、数字、短横线或下划线，首位为字母或数字 |
| `purpose`、`recipient`、`authorization_ref` | 用途、接收方代号与授权编号，逐项精确匹配任务声明 |
| `source_ref`、`verified` | 批准来源的可回查编号及经办人是否核实。编号格式同任务号。程序只检查填写形式与核验标记，不认证外部凭据 |
| `status` | `pending` 待批、`rejected` 退回、`revoked` 撤销、`approved` 已批准。仅最后一种且 `verified` 为布尔真值时才继续 |
| `valid_from`、`valid_until` | UTC 整秒时间 `YYYY-MM-DDTHH:MM:SSZ`，起点含、终点不含。使用本机时钟 |
| `tables` | 必须且只能包含 `vehicles`、`orders`、`faults`。每张表包含下列三个键 |

每张表的 `max_rows` 为正整数，约束这一版实际输出行数。只统计有关联工单的车辆。工单和故障保持原行序，不按上限截断。`fields` 的键为本表核准列，值为词典约定的用途代码。`source_actions` 是标准源字段对应的批准动作，至少覆盖本次出现的全部字段。预先登记的可选源字段若不存在，不会生成虚假的执行记录。

例如以下为只提供必要列、原表含六个字段的一份 `tables.orders` 片段。上限 6 仅为示例约定。

```json
{
  "max_rows": 6,
  "fields": {
    "order_alias": "order_link",
    "vehicle_alias": "same_vehicle",
    "version": "software_change"
  },
  "source_actions": {
    "order_id": "map",
    "vin": "map",
    "phone": "remove",
    "address": "remove",
    "version": "retain",
    "note": "remove"
  }
}
```

若确实需要故障描述，申请在末尾增加 `note`，批准方核实后在 `fields` 中登记 `"note": "symptoms"`，并将批准动作改为 `redact`。只改其中一项会暂停。必要性代码说明工具支持的用途，实际必要性由业务与合规人员确认。

## 从预检到再次取用

1. **预检。** `inspect` 只读检查字段、主外键、用途、批准有效性、列与动作，按真实关联关系计算拟输出行数。`READY` 不代表已复核。缺少明确批准且未提供申请的旧任务仅可内审。已声明申请却缺少批准记录时停止生成。
2. **生成。** `run` 在临时目录生成候选，独立回读文件集合、表头、每行内容和逐格执行证据。源列删除记录不能证明其他位置没有残留，仍要检查副本。检测到差异时不发布该候选。
3. **核对与复核。** `reconcile` 提供可读差异。`verify` 检查当前有效性。两名不同的复核人按[合成示例](service.md)分别确认业务和合规事项。只有已绑定批准范围、状态为 `REVIEWED` 的工单才允许本地导出。
4. **导出与再查。** 导出时核对复核摘要，暂存后再查原件、候选、规则与批准记录。导出目录仅含三张表和 `manifest.json`。清单中的随机回执号用于查受限库内的导出记录，不含接收方、复核人、批准文件或映射。

以下命令针对已经完成双人复核的精简示例。将 `DIGEST` 换成复核过的完整摘要。`export` 可显式核对接收方代号，`reconcile --release` 必须提供该代号才能返回一致。

```sh
TASK=demo/essential/work/demo-01
DIGEST='替换为已复核的完整版本摘要'
python3 -m vdc export "$TASK" --digest "$DIGEST" --recipient synthetic-test --to demo/essential/release
python3 -m vdc reconcile "$TASK" --release demo/essential/release --recipient synthetic-test --page
```

`MATCH` 只表示所查项目相符。原件或候选规则命中、缺证、人工退回都可能使任务不能导出。`NEEDS_REVIEW` 返回 3，输入无效或核验无法执行时返回 2。判断任务能否继续请看 `verify` 与 `review_only`。

## 如何追查差异

| 证据 | 可回答的问题 |
| --- | --- |
| `catalog.json` | 原表第几列对应哪个数据项，格式命中了多少个非空值，哪几列参与了输出关联 |
| `plan.json`、`actions.jsonl` | 哪些列计划保留、映射、排除或替换。逐行记录的类别、动作、字符区间及次数能否与原表重新计算的结果对应 |
| `scope-check.json` | 申请、批准和实有列分别是什么，行数与核准上限是多少。已排除的整行用 `exclude`，没有命中的备注或空键用 `no_match` 单列 |
| `checks.json`、`report.md` | 已知原值回查、每单故障数量、软件版本、同车关系及相对时间是否保持 |
| `state.sqlite3`、`review.json` | 当前复核、历史退回、失效记录和本地导出回执。快照只供阅读，操作时重新核验 |

同一任务变更批准记录应保留范围编号、递增修订号并重新处理。变更接收方、授权编号、范围编号或批准记录所在目录时使用新任务。发现已撤销、已过期、缺失或变化的批准记录后，旧签字和导出记录会失效，仅恢复旧文件不会恢复批准。工具发现证据被改动时也会归档旧的通过意见。再次导出须核对恢复后的版本并重新复核。旧目录不会被远程撤回。

**适用边界。** 仅检查声明的三张输入表和指定的候选或导出目录。行数上限按单份输出核对，不累计跨任务领取量。未实现任意行过滤、聚合、账户认证、线上撤权同步、真实下载确认或防篡改存证。离线程序只能观察运行时读取到的状态。授权来源、系统时钟、映射库及工作区需要独立保护。导出副本仍可经映射回查，不能据此宣称匿名化。
