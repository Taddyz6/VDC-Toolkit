# 用 OPA 离线核对规则

`grade` 针对一个场景下的一个数据项核对已整理的事实。输入只包含场景代码、数据项代码、布尔值和数量。请勿传入 VIN 原值、手机号、轨迹、图像、工单正文或本地路径。出现多个场景时分别核对，保留各自结果。

## 运行示例

使用本机可信的 [OPA 1.x 二进制文件](https://github.com/open-policy-agent/opa/releases)，本模块已用 1.23.2 验证。将以下模拟事实保存到 `facts.json`。这里假设通过其他出境信息可以识别个人，年内累计达到 100 万人，尚未核实处理后的 VIN 能否还原。

```json
{
  "scene": "vehicle",
  "item": "pseudonym_vin",
  "linked_person": true,
  "outbound_ytd_people": 1000000,
  "recoverable": null
}
```

在项目根目录运行如下命令。若 OPA 不在 PATH 中，可追加 `--opa /path/to/opa` 指定已验证的程序。

```sh
python3 -m vdc grade facts.json
```

返回结果会列出仍需补证的字段。

```json
{"state":"unknown","hits":[],"missing":["recoverable"]}
```

将 `recoverable` 改为 `true` 会命中 `VIN`。改为 `false` 后，该条件不成立，仍需核查其他适用条款。**所有状态都不授予数据处理或导出的权限。**

| 状态 | 应如何处理 |
| --- | --- |
| `hit` | 至少一项已命中，按 `hits` 查条文。其他分支仍可有待补证字段 |
| `unknown` | 尚未命中且存在影响判断的缺项。若 `missing` 含 `scene_item_review`，先核对场景、数据项及适用范围 |
| `clear_for_tested_rules` | 仅表示该数据项在本模块已实现的条件下没有命中。不能推定为一般数据、已匿名或允许出境 |

## 输入字段与依据

`scene` 和 `item` 使用下表的代码。仅输入该数据项的相关事实。未查明的事实应省略或填 `null`。已核实为否时才填 `false`，确认为零时才填 `0`。数量为非负整数，原始影像时长可用非负小数。类型错误、负数、非有限数以及未定义字段会使调用失败。

| 场景 `scene` | 数据项 `item` | 规则范围 |
| --- | --- | --- |
| `product_test` 研发设计中的产品测试 | 标注场景用 `test_picture`、`test_point_cloud`、`test_video`、`test_multimodal`。仿真场景用 `simulation_road`、`simulation_environment`、`simulation_flow`、`simulation_synthesis`、`simulation_replay`。测试场景文件用 `test_scene_file` | R1 至 R9 |
| `perception` 联网运行中的车路感知 | `camera_picture`、`camera_video`、`lidar_points`、`radar_objects`、`time_position`、`elevation`、`inertial`、`navigation_map`、`coordinate_vectors` | R1 至 R9。车路分析另有条件，当前未实现 |
| `vehicle` 联网运行中的车辆标识 | `raw_vin`、`pseudonym_vin`、`iccid`、`imei`、`imsi`、`msisdn` | VIN，含车联网卡标识码所适用的同一项条件 |
| `domestic_pi` 汽车个人信息规模 | `personal_info` | PI，限试行规定第三条第（五）项 |

### 产品测试与车路感知

下列编号对应《汽车数据出境安全指引（2026版）》[第 5—6 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=5)和[第 12—14 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=12)各自的条件序号。任一项成立即保留命中。输入由数据负责人及相应专业人员核实，模块不从原始数据计算区域、推断结果或规模。

| 规则 | 需要提供的事实及触发条件 |
| --- | --- |
| R1 | 直接涉及规定的重要敏感区域 `area`，或汇聚分析后可推断该区域 `area_inferred` |
| R2 | 汇聚分析可推断涉密或敏感地理信息 `geo_inferred` |
| R3 | 同时属于道路车流、人流、物流等数据 `traffic`，反映地级及以上行政区经济运行情况 `prefecture_economy`，有效累计天数 `days` ≥ 30 |
| R4 | 涉及规定的安保或警情现场、公共安全执法活动及人员等 `law`，或经汇聚分析可推断 `law_inferred` |
| R5 | 车外真实人脸边界框短边最大值 `face_short_px` ≥ 32 像素 |
| R6 | 车外真实汽车号牌边界框短边最大值 `plate_short_px` ≥ 16 像素 |
| R7 | 在境内运行的采集车辆累计去重数 `domestic_vehicles` ≥ 100000 台 |
| R8 | 真实环境原始影像累计时长 `source_real_hours` ≥ 2000 小时，含基于这些素材生成的数据 |
| R9 | 原始图片数 `source_images` ≥ 10000000 张，含基于这些素材生成的数据 |

原始尺寸要在扩边前计算，对每个真实目标取边界框的最小边长，再取同类最大值。未经完整核对时不能用零代替未检出。小于阈值的目标仍需另查保护要求。来源规模沿原始批次追溯，导出片段的时长无法替代源素材时长。[配套问答第 18—22 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=7)说明已处理数据和采集车辆的核对口径。

指引第 12 页注 9 所列含有空间位置坐标的地理信息数据，须另行核实是否采用国家认定的地理信息保密处理技术完成处理。本模块不验证认定材料或审批程序。

### 车辆标识与个人信息规模

- **VIN** 对应原始 VIN、可还原的去标识化 VIN 和表中列举的车联网卡标识码。处理后的 VIN 需 `recoverable` 为真。共同条件是能与其他出境信息结合识别个人身份（`linked_person` 为真），且自当年 1 月 1 日起累计向境外提供的去重自然人数 `outbound_ytd_people` ≥ 1000000。见[指引第 11—12 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=11)及[配套问答第 35 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=11)。
- **PI** 对应个人信息主体人数 `domestic_people` **超过** 100000 人。与采集车辆数、出境人数分开统计。[试行规定第三条](https://www.cac.gov.cn/2021-08/20/c_1631049984897667.htm)还列出含人脸、号牌等信息的车外视频和图像等其他类别，模块未完整实现这些类别。

## 运行边界与复核

[Python 包装器](../vdc/policy.py)将已校验的 JSON 经标准输入传给本地 `opa eval`，仅加载[随包规则](../vdc/policy.rego)。无常驻服务或外部查询。未安装 OPA、调用超时、求值失败或返回格式错误时抛出 `ValueError`，不会返回“未命中”。命令行未自动收集业务台账，输入的准确性、适用性及法定手续仍需复核。

使用 `python3 -m unittest discover -s tests -p test_policy.py -v` 运行[合成单测](../tests/test_policy.py)。未在 PATH 中找到 OPA 时，涉及实际求值的测试会跳过，仅执行包装器测试。

## 回放已保存的判断

规则或程序有变化时，先用同一份历史事实检查影响。回放只读取任务库中登记过的成功版本及其证据，不按新规则改写旧清单。命令使用当前程序随包的本地 Rego 文件，不接受来自任务的规则代码。

```sh
python3 -m vdc replay work/J01
python3 -m vdc replay work/J01 --digest 已成功生成的完整摘要
```

1. 复算所选版本的清单和原件、副本两份事实与结论的摘要。任一份不完整或与登记值不一致，停止回放。
2. 以相同的两份事实分别重算，输出旧规则与当前规则的摘要、原判断、当前判断、增加和消失的命中项、增加和消失的缺项以及补证责任人。结果不输出输入事实的具体取值。
3. 规则摘要或结论变化时返回 `NEEDS_REVIEW`。没有历史规则事实时提示 `not_evaluated`，不假设任何默认值。输入或 OPA 执行错误时停止。

`MATCH` 仅表示规则和结果在该组事实上一致。两次均命中、两次都缺证也可以一致。回放不等于重新识别历史数据，不校验当前授权或批准文件，不会签字、导出或解除 `HOLD`。需要按新版本处理时，仍须重新运行任务并复核。当前仅支持同一事实与结果格式，无法比较需要额外事实或新结果结构的规则包。
