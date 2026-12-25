"""One vocabulary for the engine, the manual evidence form and Chinese reports."""

from pathlib import Path

from ..files import parse_json, read_file, sha

CRITERIA = Path(__file__).with_name("criteria.json")
_SOURCE = read_file(CRITERIA)
BOOK_DIGEST = sha(_SOURCE)
BOOK = parse_json(_SOURCE)["vdc_catalog"]
MAX_NUMBER = 2**53
GUIDE = "https://www.cac.gov.cn/rootimages/uploadimg/1771851469518097/1771851469518097.pdf"
TRIAL = "https://www.cac.gov.cn/2021-08/20/c_1631049984897667.htm"
OFFICIAL = "https://www.cac.gov.cn/2026-02/03/c_1771851453192164.htm"
GUIDE_TITLE = "《汽车数据出境安全指引（2026版）》"
TRIAL_TITLE = "《汽车数据安全管理若干规定（试行）》"
FAMILIES = {(f["scene"], item): f for f in BOOK["families"] for item in f["items"]}
CODES = {code for f in BOOK["families"] for code in f["rules"]}


def _field(label, owner, question, proof, unit=""):
    kind = "number" if unit == "小时" else "int" if unit else "bool"
    return {
        "label": label,
        "owner": owner,
        "question": question,
        "proof": proof,
        "type": kind,
        "unit": unit,
    }


FIELDS = {
    "area": _field(
        "直接涉及重要敏感区域",
        "采集负责人",
        "是否涉及军事管理区、国防科工单位或县级以上党政机关等重要敏感区域？",
        "采集范围与敏感区域核查记录，不填写位置原值",
    ),
    "area_inferred": _field(
        "汇聚可推断重要敏感区域",
        "数据分析负责人",
        "结合可关联批次后能否推断规定的重要敏感区域？",
        "关联批次清单、空间覆盖与专业研判结论",
    ),
    "geo_inferred": _field(
        "汇聚可推断涉密或敏感地理信息",
        "地理信息负责人",
        "汇聚分析能否推断涉密或敏感地理信息？",
        "核对《指引》第 5 页注 7 所引规范，提供组合分析结论",
    ),
    "traffic": _field(
        "涉及道路车流、人流或物流等",
        "业务负责人",
        "是否为道路车辆、人员流量或物流等数据？",
        "数据项说明与流量统计对象",
    ),
    "prefecture_economy": _field(
        "反映地级及以上行政区经济运行",
        "业务负责人",
        "这些流量数据能否反映地级及以上行政区的经济运行？",
        "行政区层级、指标说明及代表性分析",
    ),
    "days": _field(
        "有效累计时间",
        "数据台账负责人",
        "按适用统计范围，已经核实的有效累计天数是多少？",
        "有效采集日清单与重叠核算，不能只用首尾日期相减",
        "天",
    ),
    "law": _field(
        "直接涉及管控、警情或执法",
        "采集负责人",
        "是否涉及大型活动安保等管控现场、突发案事件警情现场或公共安全执法活动和人员？",
        "现场范围及业务核查记录",
    ),
    "law_inferred": _field(
        "汇聚可推断管控、警情或执法",
        "数据分析负责人",
        "汇聚后能否推断相关管控、警情现场或公共安全执法活动和人员？",
        "批次关联关系、时间空间覆盖和组合分析结论",
    ),
    "face_short_px": _field(
        "车外真实人脸最大短边",
        "影像复核人",
        "完整核对后，车外真实人脸各框最小边长中的最大值是多少？",
        "扩边前原始尺度的边界框与复核范围，未检出不能直接填零",
        "像素",
    ),
    "plate_short_px": _field(
        "车外真实汽车号牌最大短边",
        "影像复核人",
        "完整核对后，车外真实汽车号牌各框最小边长中的最大值是多少？",
        "扩边前原始尺度的边界框与复核范围，无须先读出字符",
        "像素",
    ),
    "domestic_vehicles": _field(
        "境内采集车累计去重数",
        "车辆台账负责人",
        "境内实际运行的采集车辆累计去重后有多少台？",
        "已发生的采集台账、主键映射及跨批去重记录，排除预期数与途经车辆",
        "台",
    ),
    "source_real_hours": _field(
        "真实环境原始影像累计时长",
        "采集批次负责人",
        "追溯至真实环境原始影像，累计有多少小时？",
        "源批次、派生关系与时长口径，不用裁剪后片长替代",
        "小时",
    ),
    "source_images": _field(
        "原始图片累计量",
        "采集批次负责人",
        "追溯至来源批次，原始图片累计有多少张？",
        "源批次和派生关系，不把视频帧数当作原图张数",
        "张",
    ),
    "linked_person": _field(
        "结合其他出境信息可识别自然人",
        "合规复核人",
        "与其他出境信息结合后能否识别个人身份？",
        "同一统计范围的出境数据项、关联键与可识别性核查记录，表间连通本身不够",
    ),
    "recoverable": _field(
        "可还原为原始 VIN",
        "映射管理人",
        "去标识化后的 VIN 能否还原？",
        "受限映射或还原条件核查记录，不提交映射表",
    ),
    "outbound_ytd_people": _field(
        "当年累计出境去重人数",
        "出境台账负责人",
        "自当年 1 月 1 日起，适用范围内向境外提供的数据累计涉及多少名去重自然人？",
        "核对主体、年度与去重口径。车辆标识项只统计关联后可识别的人数，不用工单或车辆数替代",
        "人",
    ),
    "domestic_people": _field(
        "个人信息主体去重数",
        "数据台账负责人",
        "该统计范围内的个人信息主体去重后有多少人？",
        "处理范围及主体去重记录，与出境人数分开核算",
        "人",
    ),
    "full_intersection": _field(
        "覆盖至少一个完整路口",
        "车路协同负责人",
        "是否至少覆盖一个完整路口？",
        "路口完整性核查材料，多个不完整路口不能拼成一个",
    ),
    "over_one_month": _field(
        "时间跨度严格大于 1 个月",
        "数据台账负责人",
        "该指标的时间跨度是否超过 1 个月？",
        "核实同一指标范围的完整路口与覆盖期间，恰好一个月不满足，不能用累计 30 天替代",
    ),
    "external_fusion": _field(
        "与车外实景影像、雷达数据融合关联",
        "算法数据负责人",
        "训练或验证用决策、规划或运行数据是否已与车外实景影像、雷达数据融合关联？",
        "训练集血缘和融合关系，只有可连接字段或同时存放不代表已融合",
    ),
    "national_project": _field(
        "国家重大专项或重点研发计划支持",
        "研发项目负责人",
        "相关资料是否受国家重大专项或国家重点研发计划支持？",
        "项目任务书及数据与成果的对应关系",
    ),
    "controlled_technology": _field(
        "符合限制或禁止出口技术控制要点",
        "技术合规负责人",
        "是否符合《中国禁止出口限制出口技术目录》的相关控制要点？",
        "适用目录版本与专业比对意见",
    ),
    "dual_use_item": _field(
        "涉及两用物项管制清单",
        "技术合规负责人",
        "是否涉及《中华人民共和国两用物项出口管制清单》相关物项？",
        "适用清单版本与专业比对意见",
    ),
    "provincial_award": _field(
        "相关成果获省部级及以上奖励",
        "研发项目负责人",
        "车联网网络与数据安全、驾驶自动化功能相关成果是否获省部级及以上奖励？",
        "获奖资料与本数据集关联说明",
    ),
    "strategic_impact": _field(
        "可能影响国家科技安全或行业竞争力等",
        "技术合规负责人",
        "是否可能影响国家科技安全或行业竞争力等？",
        "技术影响专项评估意见",
    ),
    "remote_not_near": _field(
        "涉及非近场远程控制",
        "车辆功能负责人",
        "是否涉及远程控制功能或指令，且排除了近场控制？",
        "功能、控制链路与指令内容说明。仅有内部信号或不可还原状态的日志需另核范围",
    ),
    "listed_function": _field(
        "涉及列举的行驶或电池控制功能",
        "车辆功能负责人",
        "是否涉及启动行驶、动力丢失、紧急制动、巡航、车道保持、充放电或电池温度控制之一？",
        "升级源代码与所涉功能的映射说明，不提供源代码",
    ),
    "operates_in_cn": _field(
        "涉及境内运行车辆",
        "车辆业务负责人",
        "相关升级或远程指令是否涉及境内运行的车辆？",
        "适用车辆及其运行区域依据",
    ),
    "key_use": _field(
        "用于远程启动、诊断、更新或通信",
        "车云安全负责人",
        "此类密钥是否用于远程启动、诊断、更新或通信过程？",
        "密钥类别与用途清单，禁止填写密钥内容",
    ),
    "root_use": _field(
        "非产线根证书用于远程诊断、更新或通信",
        "车云安全负责人",
        "是否为非产线灌装且用于远程诊断、更新或通信的根证书？",
        "证书类别及用途说明，禁止提交证书或私钥",
    ),
    "affected_vehicles": _field(
        "对应用途涉及的境内运行车辆数",
        "车辆台账负责人",
        "对应密钥或根证书的适用用途涉及多少台境内运行车辆？",
        "适用车辆清单及去重口径，不能直接套用平台总量",
        "台",
    ),
    "served_vehicles": _field(
        "平台服务的境内运行车辆数",
        "平台运营负责人",
        "该平台服务的境内运行车辆有多少台？",
        "本平台实际服务车辆统计及去重依据",
        "台",
    ),
    "online_update": _field(
        "提供在线升级服务", "平台运营负责人", "平台是否提供在线升级服务？", "服务能力及适用范围记录"
    ),
    "update_safety_system": _field(
        "涉及动力、底盘或安全驾驶升级",
        "车辆功能负责人",
        "升级内容是否涉及动力系统、底盘系统或安全驾驶功能？",
        "升级范围与功能清单",
    ),
    "high_vulnerability": _field(
        "涉及高危及以上漏洞",
        "安全负责人",
        "是否涉及经确认的高危及以上安全漏洞？",
        "提供已核定级别，不提供漏洞内容",
    ),
    "severe_incident": _field(
        "涉及重大及以上安全事件",
        "安全负责人",
        "是否涉及重大及以上网络或数据安全事件？",
        "提供已核定的事件等级，不提供事件明细",
    ),
    "notified": _field(
        "主管部门已公开或告知属于重要数据",
        "合规负责人",
        "相应数据经识别、申报后，主管部门是否已公开或告知属于重要数据？",
        "适用目录、通知范围及数据项对应记录",
    ),
}
SCOPE_QUESTION = {
    "label": "适用场景和数据项",
    "owner": "合规复核人",
    "question": "实际业务场景和数据项是什么，现有规则是否覆盖？",
    "proof": "业务来源、采集方式、使用目的及数据项说明。多场景分别核对，不根据文件后缀推断",
    "type": None,
    "unit": "",
}


def prompt(key):
    return FIELDS.get(key, SCOPE_QUESTION)


def lookup(facts):
    return FAMILIES.get((facts.get("scene"), facts.get("item")))


def fields_for(family):
    fields = [family["gate"]] if "gate" in family else []
    for condition in family["rules"].values():
        fields.extend(BOOK["tests"][condition][2])
    return list(dict.fromkeys(fields))


def reference(family):
    pages = family["pages"]
    if not pages:
        return TRIAL_TITLE + family["section"], TRIAL
    return (
        f"{GUIDE_TITLE} {family['section']} · 第 {pages} 页",
        GUIDE + "#page=" + pages.split("—")[0],
    )
