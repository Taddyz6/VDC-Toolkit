# 汽车数据自动分级与人工补证

本模块核对**是否命中已实现的重要数据条件**。先核实业务活动和数据项说明，再按适用条款核对规模、关联关系和汇聚结果。同一份数据用于多个场景时，逐组保留结果。任一组命中，整体显示命中，其他组未核实的事实仍会列出。见[《汽车数据出境安全指引（2026版）》第二部分](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=4)及[配套问答第 11、12 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=5)。

**分级与审批分开。** 本模块不对一般数据或核心数据作兜底定性，不裁定出境路径、豁免条件、匿名化效果或保密处理资质。仅向 `grade` 输入汇总事实，勿提交 VIN 原值、人员明细、密钥、位置、工单正文或文件路径。处理授权、业务口径及专业研判结论须由相应负责人核实。

## 运行示例

在[本机工作台](workbench.md#数据自动分级)点击“数据分级 → 载入分级示例 → 开始分级”，或在项目根目录运行下列命令。查看目录无需规则引擎，求值使用本机可信的 [OPA 1.x 二进制文件](https://github.com/open-policy-agent/opa/releases)，已用 1.23.2 验证。若 OPA 不在 PATH 中，可追加 `--opa /path/to/opa`。

```sh
python3 -m vdc grade --catalog
python3 -m vdc grade --example
```

两组内置合成事实分别演示命中与补证。

| 数据项 | 已核实事实 | 预期判断 |
| --- | --- | --- |
| 产品测试视频 | 车外真实号牌短边最大 20 像素。采集车两批各 6 万，重叠 2 万。追溯原始影像两批 1,200 和 802 小时 | 20 ≥ 16，合计 10 万台、2,002 小时，命中 R6、R7、R8。区域和其他缺项继续保留 |
| 去标识化 VIN | 可还原。当年人数填报 100 万，未提供与其他出境信息结合识别个人的结论 | 待补证。补核关联范围和可识别性，并确认人数与关联范围一致 |

命令行结果中 `hit_cases` 和 `pending_cases` 使用从 1 开始的组号，允许重叠。每组 `basis.rows` 列出条件、判定依据、本次事实和结果。`calculations` 给出汇总过程，`questions` 给出缺项、关联规则、建议责任角色和核查材料。角色由项目建议，不属于法规指定岗位。

### 单项核对

将以下模拟事实保存到 `facts.json`。这里假设通过其他出境信息可以识别个人，年内累计达到 100 万人，尚未核实处理后的 VIN 能否还原。

```json
{
  "scene": "vehicle",
  "item": "pseudonym_vin",
  "linked_person": true,
  "outbound_ytd_people": 1000000,
  "recoverable": null
}
```

第一条保留原有简明输出。第二条附带中文分级依据和补证清单。

```sh
python3 -m vdc grade facts.json
python3 -m vdc grade facts.json --explain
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

对“且”条件，任一必要事实已核实为否即可排除该条。对“或”条件，任一分支成立即可命中该条。只追问仍能改变该条判断的事实。例如已经核实无法结合识别个人时，该 VIN 条件无需再追问人数。其他规则仍独立核对。

### 多场景与汇总台账

将下例保存到 `cases.json` 并运行 `python3 -m vdc grade cases.json`。第一组达到车辆门槛，区域推断仍待核实。第二组确认覆盖完整路口且超过一个月，命中 T3。两组不共用判断事实。

```json
{
  "cases": [
    {
      "scene": "product_test", "item": "test_video",
      "facts": {"area": false},
      "evidence": {
        "domestic_vehicles": {
          "complete": true,
          "batches": [{"value": 60000}, {"value": 60000, "overlap": 20000}]
        },
        "area_inferred": {"complete": true, "batches": [{"associated": true, "result": null}]}
      }
    },
    {
      "scene": "road_analysis", "item": "traffic_metrics",
      "facts": {"full_intersection": true},
      "evidence": {"over_one_month": {"complete": true, "start": "2026-01-01", "end": "2026-02-02"}}
    }
  ]
}
```

每次支持 1 至 12 组，每项台账最多 100 批。已知结论放在 `facts`，需要计算的台账放在 `evidence`。同一事实不允许两处同时填写。以下均为项目采用的核算方法，须先确认统计主体、数据范围、期间及单位。缺失、跨期或无法归并的批次不得作为完整规模。日期用 `YYYY-MM-DD`。

| 台账字段 | 如何填写 | 核算方法与待补证情形 |
| --- | --- | --- |
| `domestic_vehicles`、`served_vehicles`、`affected_vehicles`、`domestic_people` | 每批 `value` 为批内去重数。从第二批起填 `overlap` | 按顺序扣除与**所有前序批次并集**的重叠。不能用与上一批的交集代替。没有重叠依据时待补证。有已授权的车辆主表和采集明细可用 [tally](ledger.md) 实际去重 |
| `outbound_ytd_people` | 同上，另填台账截止日 `as_of` 和每批日期 `on` | 所有批次须在截止日当年 1 月 1 日至截止日内，按自然人去重。超出期间、遗漏日期或未知重叠时不计算完整总量。见[配套问答第 47 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=14) |
| `source_real_hours`、`source_images` | 每批填原始规模 `value`，另以 `traced: true` 确认来源和累计口径 | 按小时或张数分别求和。派生数据须追溯到原始批次。不可直接使用剪辑片长、截图数量或抽帧数 |
| `days` | 每批填 `start`、`end`，段内每天均有效 | 含首尾取日期并集，跨段缺口不补齐。该方法适用于已确认按日统计的资料 |
| `over_one_month` | 在该项直接填 `start`、`end`，不放入 `batches` | 按同一指标范围的已确认日期口径，与起始日的次月对应日比较，恰好相等不满足。次月无对应日或需要更细时间口径时请人工核实 |
| `linked_person`、`area_inferred`、`geo_inferred`、`law_inferred` | 每组填关联关系 `associated` 及专业核查结果 `result` | 有一组确认关联且结论肯定即可保留阳性事实。仅有连接键或共同时间段不足以认定可推断。排除须覆盖完整范围，包括可能跨组形成的组合 |
| `external_fusion` | 每批填是否涉及适用车外数据源 `external` 和是否实际融合 `fused` | 全部适用批次须核实融合情况。已融合与未融合混在同一范围时须拆分，避免把全部车辆数算入融合批次 |

除明确存在的关联阳性事实外，每项应在负责人确认范围完整后填写 `complete: true`。不完整的汇总会给出原因，不将未知按零或否处理。已核实的直接事实由填报人对统计口径负责。

## 输入字段与依据

`scene` 和 `item` 使用下表的代码。仅输入该数据项的相关事实。未查明的事实应省略或填 `null`。已核实为否时才填 `false`，确认为零时才填 `0`。数量为非负整数，原始影像时长可用非负小数。类型错误、负数、非有限数以及未定义字段会使调用失败。

| 场景 `scene` | 数据项 `item` | 规则范围 |
| --- | --- | --- |
| `product_test` 研发设计中的产品测试 | 标注场景用 `test_picture`、`test_point_cloud`、`test_video`、`test_multimodal`。仿真场景用 `simulation_road`、`simulation_environment`、`simulation_flow`、`simulation_synthesis`、`simulation_replay`。测试场景文件用 `test_scene_file` | R1 至 R9 |
| `perception` 联网运行中的车路感知 | `camera_picture`、`camera_video`、`lidar_points`、`radar_objects`、`time_position`、`elevation`、`inertial`、`navigation_map`、`coordinate_vectors` | R1 至 R9，另核第 12 页注 9 |
| `vehicle` 联网运行中的车辆标识 | `raw_vin`、`pseudonym_vin`、`iccid`、`imei`、`imsi`、`msisdn` | VIN，含车联网卡标识码所适用的同一项条件 |
| `vehicle` 车辆密钥、证书和控制指令 | `symmetric_key`、`private_key`、`root_certificate`、`remote_command` | V1 至 V3，仅提供用途和范围事实 |
| `road_analysis` 车路分析 | `pedestrian_flow`、`vehicle_flow`、`object_imaging`，另有 `traffic_metrics` | 前三项 A1 至 A4，交通流指标 T1 至 T3 |
| `driving_automation` 驾驶自动化 | `algorithm_file`、`algorithm_source`、`algorithm_weights` | M1 至 M3 |
| `driving_automation` 决策或运行数据 | `driver_decisions`、`system_decisions`、`operation_set` | F1 至 F5，均有融合关联前提 |
| `driving_automation` 训练或特征数据 | `training_set`、`image_features`、`point_features` | D1 至 D9 |
| `product_development` 产品研发 | `design_bom`、`design_document`、`development_source` | B1 至 B3 |
| `manufacture` 生产制造 | `process_bom`、`cnc_source`、`robot_source` | B1 至 B3 |
| `software_update` 软件升级服务 | `safety_battery_source` | U1 |
| `platform` 车联网平台运营 | `asset_config`、`network_topology`、`charger_location`、`charging_status`、`charging_record`、`threat_record` | 分项核对 P1 至 P7 |
| `other` 其他情形 | `notified_data` | N1，须另查与已列数据项相符的情形 |
| `domestic_pi` 汽车个人信息规模 | `personal_info` | PI，限试行规定第三条第（五）项 |

### 产品测试与车路感知

编号为项目内部编号。产品仿真、场地和实际道路测试对照[第 5—6 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=5)。车辆或路侧设备联网运行中的采集对照[第 12—14 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=12)。这两组的 R1 至 R9 对应各自表内的条件顺序。不能仅按视频扩展名判定采集场景。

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

**地理信息须另行核查。** 依[第 12 页注 9](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=12)，位置轨迹、自动驾驶地图、构图等含空间位置坐标的地理信息数据，应已采用国家认定的地理信息保密处理技术完成处理。请地理信息负责人核实技术认定、适用范围和处理证明。删除元数据、打码或 R2 未命中均不能证明满足该要求。第 5 页注 7 所指向的涉密、敏感地理信息识别也需专业判断。

### 车路分析与驾驶自动化

| 适用数据 | 规则如何组合 | 依据 |
| --- | --- | --- |
| 车路分析中的人员流量、车辆流量、目标物成像 | A1、A2、A3 分别核对区域、地理推断和管控警情执法。A4 同时要求道路流量等数据、反映地级及以上经济运行、有效累计至少 30 天 | [第 14 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=14) |
| 交通流指标 | T1、T2 核对区域及管控警情执法。T3 要求至少一个完整路口 `full_intersection` 且时间跨度**大于**一个月 `over_one_month`。不能直接套用累计 30 天 | [第 15 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=15) |
| 驾驶自动化算法文件、适用的未开源算法源码、算法参数 | M1、M2、M3 分别核对国家项目支持、相关成果获省部级及以上奖励和可能的科技安全或行业竞争力影响。车端预置且无法导出使用的算法参数须先排除 | [第 8 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=8) |
| 训练或验证用决策、预测规划、运行数据集 | 先核 `external_fusion`。已与车外实景影像、雷达数据融合关联，才判断 F1 至 F5，分别对应 R1、R2、R3、R4、R7。仅同时存储或可用 VIN 关联不足以证明实际融合 | [第 9 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=9)与[问答第 26 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=9) |
| 驾驶自动化训练集、图像特征、点云特征 | D1、D2 对应项目支持与奖励。D3 至 D9 依次核对 R1 至 R4、R7 至 R9 对应条件。该组源影像时长和原图张数不作内容去重，不套用人脸、车牌像素阈值 | [第 9—10 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=9)与[问答第 27—29 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=9) |

### 车辆标识与个人信息规模

- **VIN** 对应原始 VIN、可还原的去标识化 VIN 和表中列举的车联网卡标识码。处理后的 VIN 需 `recoverable` 为真。共同条件是能与其他出境信息结合识别个人身份（`linked_person` 为真），且自当年 1 月 1 日起累计向境外提供的去重自然人数 `outbound_ytd_people` ≥ 1000000。见[指引第 11—12 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=11)及[配套问答第 35 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=11)。
- **PI** 对应个人信息主体人数 `domestic_people` **超过** 100000 人。与采集车辆数、出境人数分开统计。[试行规定第三条](https://www.cac.gov.cn/2021-08/20/c_1631049984897667.htm)还列出含人脸、号牌等信息的车外视频和图像等其他类别，模块未完整实现这些类别。

### 其他业务条件

| 规则 | 核对内容 | 依据 |
| --- | --- | --- |
| B1 至 B3 | 研发设计及生产制造的对应资料，分别核对国家重大专项或重点研发计划支持、禁止或限制出口技术控制要点、两用物项管制清单。需主管人员核对具体项目和目录 | [第 4—5 页及第 7 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=4) |
| U1 | 安全驾驶或电池管理升级软件包源码须同时涉及境内运行车辆、排除近场方式的远程控制，以及表中列举的行驶或电池控制功能 | [第 11 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=11) |
| V1、V2、V3 | 密钥或非产线灌装根证书须符合各自列举的用途且涉及至少 10 万台境内运行车辆。远程控制指令另核是否属于适用的非近场控制且涉及境内运行车辆 | [第 12 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=12) |
| P1、P2 | 仅核对平台资产配置和网络拓扑。服务境内运行车辆至少 100 万台，或同时提供在线升级、车辆至少 50 万台、升级涉及动力系统、底盘系统或安全驾驶功能 | [第 15 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=15) |
| P3 至 P7 | 充电设施位置核区域，充电状态监测核境内采集车辆至少 10 万台，充电业务数据核当年累计出境至少 100 万人。未公开威胁信息核高危及以上漏洞或重大及以上网络和数据安全事件 | [第 16 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=16) |
| N1 | 核对有关部门是否已公开或告知属于重要数据。对其他出境业务，若数据项说明与上述规则相符，还应另建对应组核对。无通知不足以排除其他条件 | [第 16 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=16)与[问答第 45 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=13) |

## 运行边界与复核

[Python 包装器](../vdc/policy.py)校验类型和取值范围，[台账核算](../vdc/grading/aggregate.py)生成可核对的汇总事实。引擎通过标准输入调用本地 `opa eval`，加载[随包 Rego](../vdc/policy.rego)和[条件表](../vdc/grading/criteria.json)。不启动 OPA 服务，不下载规则。未安装 OPA、求值异常、规则表更新或返回结构无效时停止，不会返回“未命中”。

### 上传任务如何取得事实

[分类汇总](../vdc/grading/observations.py)只保留类别、计数和识别依据。[数据项匹配](../vdc/grading/automatic.py)将已核验的结果分别交给原有规则求值。分类标签表示数据线索，分级结果取决于该项实际满足的条件。系统不从文件名推断采集活动或出境行为。

| 本批观测 | 分级时如何使用 | 不作的推断 |
| --- | --- | --- |
| 工单车辆键、主表和故障关联 | 原件匹配原始 VIN，副本匹配去标识化 VIN。保留受限反向映射时，副本可还原。适用条款见上文 VIN 条件 | 同车关联、电话与 VIN 共现均不能证明能与其他出境数据结合识别个人 |
| 电话、姓名、地址、邮箱、车牌、证件列中的非空值及备注线索 | 并行核对 PI，按本次处理范围核实主体规模。即使副本移除备注，原件线索仍保留。只在有完整唯一身份依据时提供确认后去重的选项 | 不用工单、电话、车牌或车辆数量估算人数。不以处理范围人数替代年度出境去重人数 |
| 图片数量、视频解码帧数和恒定帧率 | 保留本批图数和按帧率换算的时长。核实覆盖全部适用原始素材后，才作为 R8、R9 的累计来源量。副本沿用原始来源规模 | 视频帧不计入原图张数。车辆入镜数不能代替 R7 的采集车辆去重数。元数据条数不能证明存在或不存在敏感坐标 |
| 原件检测与补框、副本回读 | 每类取扩边前目标框短边的最大值，分别核对 R5、R6。疑似框需复核。命中、缺证都不能签署 | 未检出或仅检出小框不能证明全部目标低于条件。两次核对互不代填 |

本批统计选项默认不勾选。工单仅在各记录具备可核对的身份证号码、格式、日期与校验字符通过且没有额外证件片段等疑点时提供。字符检查参照 [GB 11643 附录](https://zjw.beijing.gov.cn/Portals/0/zhuanti/fazhan/%E8%BA%AB%E4%BB%BD%E8%AF%81GB11643-1999.pdf#page=5)，不验证身份真伪、人员关系或统计范围。影像仅在已追溯且确认整批是全部原始素材时使用。发现完全相同的图片时，保留上传数量并要求核实，不自行去重。确认记录绑定任务、原件摘要和本批计算结果。

原件和候选副本各有独立结果。一组命中不会抹去其他组的缺项。来源规模可以沿用，原件的可识别性、区域推断及像素结论不能直接当作副本证据。[配套问答第 18、21 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=7)说明已处理数据仍须定级。历史回放沿用已封存的各组事实，不按现时模型重新猜测分类。

命令行任务如需按台账核算，在 `rule_facts` 中声明场景、数据项和直接事实，另用 `rule_evidence` 提交上文的 `evidence` 对象。使用台账时也会区分两次核查。旧版任务清单只提供 `rule_facts` 时，共用其中声明的非像素事实，须确认这些事实对两者均适用。需要对副本单独补证时使用工作台。

任务中的 `facts.source.json` 和 `facts.candidate.json` 保存求值事实与影像观测。`decision.source.json` 和 `decision.candidate.json` 保存结论、依据与补证问题。规则摘要覆盖 Rego 与条件表。**规则包变化后，启用过规则核对的历史版本需要按新包重新核对和复核**，历史文件与签署记录保留，旧签署不能转用于新版本。

在项目根目录运行 `python3 -m unittest tests.test_policy tests.test_grading tests.test_grade_cases tests.test_ledger -v` 查看[规则边界](../tests/test_policy.py)、[场景差异](../tests/test_grading.py)、[汇聚核算](../tests/test_grade_cases.py)和[车辆台账](../tests/test_ledger.py)的合成回归。未在 PATH 中找到 OPA 时，实际求值测试会跳过。

### 跨批统计与法规口径

工作台按[历史任务范围](workbench.md#跨批统计与关联)取得可核验的本机记录。[跨批核算](../vdc/grading/cumulative.py)生成候选事实，申请人按统计主体、期间和来源逐项确认，规则引擎核对其他必要条件。账号、范围编号和场景是本机的隔离方式，不能决定法律上的统计范围。其他账号、系统、主体或用途下还有适用记录时，须用完整台账核算。

| 统计项 | 跨批计算 | 可带入的条件及限制 |
| --- | --- | --- |
| 工单车辆 | 三表先用主表解析车辆键，再统一 VIN 大小写。按主表有效 VIN 取并集 | 供核对重复车辆和跨批关联。不能替代境内采集车、平台服务车辆或受升级影响车辆的数量 |
| 个人信息主体 | 用通过格式、日期与校验字符检查的证件号取并集，覆盖不全时只显示已知部分 | [试行规定第三条第五项](https://www.cac.gov.cn/2021-08/20/c_1631049984897667.htm)对应 PI，**超过** 10 万人。此项按适用处理范围核对，不随出境年度清零 |
| 年度出境人数 | 以北京时间的核算日为截止日，仅纳入当年 1 月 1 日以来有实际出境登记的适用批次，按自然人去重 | [指引第 11—12 页](https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf#page=11)与[问答第 35 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=11)说明 VIN 的组合条件。[问答第 47 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=14)说明出境人数的去重口径。人数达到 100 万仍须核实结合其他出境信息识别个人的能力，去标识化 VIN 还要核实可还原性 |
| 境内采集车 | 对已登记在境内运行、承担采集任务的 VIN 取并集。短期运行车辆也计入，量产车、测试车均可计入，不计未来预期 | R7 达到 10 万台。缺少清单、状态未核实或去重标记不可比，均不能采用为完整总量。见[问答第 19 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=7) |
| 视频与图片 | 每段视频按实际解码帧数除以恒定帧率，按分数累加，最后换算为小时。图片按文件计，视频帧不计入图片张数 | 产品测试与车路感知分别核对 R8 的 2,000 小时和 R9 的 1,000 万张。需追溯到原始素材。公开数据、已处理文件也要核对适用性。见[问答第 20、21 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=7) |

**集合与关联。** 本批新增数等于本批去重数减去与全部历史批次并集的交集。假设第一批有 A、B，第二批有 C，第三批有 A、D。第三批只新增 D，累计为 4 台。车与证件的重复组合、一车多证件、一证件多车、重复手机号和邮箱仅供核对。不会根据这些关联自动填报可识别个人、数据融合或敏感区域推断。

**文件重复与采集规模。** 工具保留上传总量并提示同内容数量。同一原件因重传而重复登记，可在确认后按唯一来源计一次。独立采集恰好产生相同字节时，仍按实际采集量核算。若两种情况混杂、剪辑重叠、发生转码或抽帧，须核对源台账，不能仅按文件摘要自动扣减。[问答第 27、28 问](https://www.caict.ac.cn/xwdt/ynxw/202604/P020260408354498646774.pdf#page=9)针对驾驶自动化算法训练数据及特征数据，明确按时长及图片数量核对，无需按内容去重。工作台的文件比对只用于发现可能重复登记的线索。

**记录与复核。** [确认记录](../vdc/grading/confirmed.py)与任务、原件、统计范围和计算结果绑定。归档报告保留当时采用的数值和方法，不把当前汇总追写到旧报告。新批次、日期或证据变化会使尚未提交的选择失效。与直接填报或台账重复的指标不得再次采用。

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
