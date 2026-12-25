# 采集车辆台账核算

`tally` 单独核算在境内运行的**采集车辆**。适用于[条件表](policy.md)中使用 `domestic_vehicles` 的数据项，包括产品测试、车路感知、驾驶自动化中的决策或运行数据集、训练或特征数据，以及车辆充电状态监测。不能代替平台服务车辆数、密钥涉及的车辆数、途经车辆数或自然人数。

## 无需准备文件的边界示例

```sh
python3 -m vdc tally --example
python3 -m vdc tally --example --evaluate
```

第一条只执行本地计数。第二条需本机有 OPA，可追加 `--opa /path/to/opa`。合成主表有 10 万辆车，第一批按 VIN 引用第 1 至 60,000 辆，第二批按内部编号引用第 40,001 至 100,000 辆。两批交集 20,000 辆，合并后为 100,000 辆。OPA 在此模拟场景命中 R7。其他未提供事实保留在 `rule_check.missing` 中。

## 从文件读取

把三个文件放到同一个受控目录。程序先校验清单和处理授权声明，再读取表格。示例用 A、B 标识两批源数据。每个文件的列名及顺序固定，CSV 使用 UTF-8。

**ledger.json** 记录统计范围。`coverage_confirmed` 表示台账负责人已核实本次适用范围、统计口径和来源批次的完整性。没有依据时填 `false`。`rule_facts` 中禁止手填 `domestic_vehicles`。

```json
{
  "processing_authorized": true,
  "authorization_ref": "DEMO-ONLY",
  "coverage_confirmed": true,
  "expected_batches": ["A", "B"],
  "rule_facts": {"scene": "product_test", "item": "test_video"}
}
```

**master.csv** 是可信对照表。VIN 只做字符格式校验，去除首尾空白后转大写。内部编号区分大小写，保留前导零。每行两个键均须非空，主表中分别唯一。

```csv
vin,vehicle_id
ZZZ90000000000001,007
ZZZ90000000000002,7
ZZZ90000000000003,V003
```

**collection.csv** 每行是一条采集来源记录。`operated_in_cn` 使用 `yes`、`no` 或 `unknown`。同一批次只能使用一种车辆标识。每个非空值都须与主表中的一种标识唯一匹配。程序对境内运行记录按车辆求并集。

```csv
batch_id,vehicle_id,operated_in_cn
A,ZZZ90000000000001,yes
A,ZZZ90000000000002,yes
B,007,yes
B,V003,no
```

在文件所在目录运行已安装的 `vdc tally ledger.json`，或在项目根目录运行 `python3 -m vdc tally /path/to/ledger.json`。如需同时核对已提供的规则条件，追加 `--evaluate`。上例共有 4 条记录，2 辆车计入。批次 B 中的 `007` 与 A 中的第一辆车相同，`V003` 不计入。

## 如何解释结果

- `COUNTED` 表示已得到所列台账的去重数。启用 `--evaluate` 后，`rule_check` 给出简明结果，`grading` 列出条款、来源、阈值、已知事实和待核查事项。决策或运行数据集还须核实实际融合关联，车辆数不能单独决定分级。计数成功不会授予任何导出权限。
- `NEEDS_REVIEW` 表示缺少批次、主表映射存在歧义、键混用、运行状态未知或覆盖范围未确认等。返回码为 3，`domestic_vehicles` 为 `null`。其他已明确命中的条件仍会保留。各批次的部分统计不能充当总量。
- 只返回批次位置、数量、判断和来源摘要，不输出原始 VIN、内部编号或行内容。命令只读，不修改工单映射库。
- 统计以传入资料为限。工具无法核实台账之外是否还有遗漏，也未处理历史换号、多个主系统共用同一内部编号或车辆关系变更。须先核实适用期间和主表的唯一性。
