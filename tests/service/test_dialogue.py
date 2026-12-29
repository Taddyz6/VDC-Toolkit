"""Chinese conversational redaction regression; generated data only."""

import unittest

from vdc.service.redact import redact

PHONE = "19900000001"
EMAIL = "qa@example.org"


def dialogue(text, **kwargs):
    return redact(text, {}, profile="cn_dialogue", **kwargs)


class DialogueTests(unittest.TestCase):
    def check(self, text, expected, *terms):
        evidence = []
        result, counts = dialogue(text, evidence=evidence)
        self.assertEqual(result, expected)
        self.assertEqual([text[e["start"] : e["end"]] for e in evidence], list(terms))
        self.assertEqual(sum(counts.values()), len(terms))
        self.assertEqual(dialogue(expected), (expected, {}))

    def test_contact_languages_and_offsets(self):
        for left, right in [
            ("📞 pls contact ", " phone:"),
            ("Help me REACH ", " at "),
            ("请 CC 一下", " 邮箱是"),
            ("转发时请抄送给", "，邮件地址："),
            ("", "的contact info: "),
            ("请通知", "，电话是"),
            ("💬 ", " 的 CONTACT details："),
        ]:
            mail = "邮箱" in right or "邮件" in right
            value, token = (EMAIL, "[邮箱]") if mail else (PHONE, "[电话]")
            with self.subTest(left=left):
                self.check(
                    left + "陈小甲" + right + value + "。",
                    left + "[姓名]" + right + token + "。",
                    "陈小甲",
                    value,
                )

    def test_reverse_contact_and_multiple_speakers(self):
        self.check(f"发到{EMAIL} 是李小甲的，谢谢", "发到[邮箱] 是[姓名]的，谢谢", EMAIL, "李小甲")
        for suffix in ("…", "～", "！", "？", "！谢谢"):
            self.check(
                f"寄给{EMAIL} 是陈乙的{suffix}", f"寄给[邮箱] 是[姓名]的{suffix}", EMAIL, "陈乙"
            )
        self.check(f"cc一下陈乙邮箱是{EMAIL}", "cc一下[姓名]邮箱是[邮箱]", "陈乙", EMAIL)
        self.check(f"{PHONE}属于欧阳小乙。", "[电话]属于[姓名]。", PHONE, "欧阳小乙")
        self.check(
            f"cc一下董乙 邮箱是{EMAIL}。请联系周小丁，电话{PHONE}。",
            "cc一下[姓名] 邮箱是[邮箱]。请联系[姓名]，电话[电话]。",
            "董乙",
            EMAIL,
            "周小丁",
            PHONE,
        )

    def test_other_introductions_and_follow_up_requests(self):
        self.check(
            f"您好，我是陈小甲，想约保养。麻烦抄送魏乙的邮箱{EMAIL}。",
            "您好，我是[姓名]，想约保养。麻烦抄送[姓名]的邮箱[邮箱]。",
            "陈小甲",
            "魏乙",
            EMAIL,
        )
        self.check(
            "李小甲女士，新的送车点在模拟镇北村三组17号。",
            "[姓名]女士，新的送车点在[地址]。",
            "李小甲",
            "模拟镇北村三组17号",
        )
        self.check("我家住北村A栋302室。", "我家住[地址]。", "北村A栋302室")
        self.check("请回访客户许小甲先生。", "请回访客户[姓名]先生。", "许小甲")
        self.check(
            "收件人魏乙，住在北村9号，电话" + PHONE,
            "收件人[姓名]，住在[地址]，电话[电话]",
            "魏乙",
            "北村9号",
            PHONE,
        )

    def test_contact_is_not_truncated_by_refining_address(self):
        text = "送车点：示例村17号 电话" + PHONE
        self.assertEqual(
            redact(text, {text[4:]: "address"}, profile="cn_dialogue")[0], "送车点：[地址]"
        )
        self.assertEqual(dialogue(text + "另有说明")[0], "送车点：[地址]")
        self.assertEqual(
            dialogue(text + "，电话" + PHONE)[0], "送车点：[地址] 电话[电话]，电话[电话]"
        )

    def test_speakers_and_handoffs_without_phone_identifiers(self):
        self.check(
            "服务顾问：谁能接车？\n小陈：我在路上。\n赵小甲：我去。\n小陈：好的。",
            "服务顾问：谁能接车？\n[姓名]：我在路上。\n[姓名]：我去。\n[姓名]：好的。",
            "小陈",
            "赵小甲",
            "小陈",
        )
        for before, name, after in (
            ("随车技师", "王小乙", "已经到了。"),
            ("回访时请联系", "田甲", "，谢谢。"),
            ("刚才跟同事", "佟小甲", "约好取车。"),
            ("这次是我朋友", "阿明", "帮忙送修的。"),
            ("", "李小甲", "说车辆已经到店。"),
            ("昨天和", "欧阳小甲", "一起做了检查。"),
            ("我叫", "小余", " 手机已关机。"),
            ("签收人写的是", "李小丁", "。"),
            ("客服：请问", "丁小乙", "女士，方便通电话吗？"),
            ("请帮忙通知", "小林", "，今晚再来。"),
            ("签收人名字是", "罗小乙", "，请核对。"),
            ("我是", "阿鹏", "，我去取车。"),
            ("您好，这边是", "赵小丁", "工程师。"),
            ("到店问一下", "张", "师傅，谢谢。"),
        ):
            with self.subTest(before=before):
                self.check(before + name + after, before + "[姓名]" + after, name)

    def test_speaker_labels_and_vehicle_language_are_preserved(self):
        for body in (
            "客服：你好。客户：车机黑屏。司机：重启了。",
            "工程师：收到。维修顾问：请明天再来。",
            "高压：正常。电池：低温。故障：冷车异响。",
            "马达：每分钟一千转。方向：正常。方向盘：有异响。",
            "车辆信息：正常。车架号已核验。",
            "上汽：售后回访。长安：诊断。小鹏：新车型上市。",
            "小区：剩余车位不足。小车：暂停通行。明天：暂停营业。",
            "温度：正常，冷却液：补充完毕。",
            "时间：周五，地点：维修站。备注：车辆尚未到店。",
            "速度: 20km/h，CAN: bus off，CPU: idle，USB: OFF。",
            "操作记录：已通知客户，维修技师已联系同事。",
            "我的朋友今天去提车，我的同事明天过去。",
            "请联系售后，和客服一起核查。请联系公司。",
            "请通知我一下，车机显示蓝屏。",
            "我和同事一起去充电。小车说的是小型乘用车。",
            "和小区一起协商增设充电桩。",
            "跟小鹏一起测试高压控制器。",
            "请联系上海服务站。",
            "请联系高德，明早再试。",
            "行驶途中发现车身抖动。我的朋友们说发动机声音异常。",
            "高中同学聚会后，车辆无法启动。",
            "请联系申请人。申请人：我在门口。",
            "张紧力：正常。项目组：等待反馈。",
            "刚才测试包裹已放入后备箱。",
            "康复的过程比较慢，暂不驾驶。",
            "常州去南京，沈阳去大连。",
            "工单已分配给高级工程师。",
            "配置提示：请联系 admin。",
            "请问技师，电话会议什么时候开始？",
            "确认一下这位先生，哪里不方便？",
        ):
            with self.subTest(body=body):
                self.assertEqual(dialogue(body), (body, {}))

    def test_generic_service_terms_are_not_participants(self):
        for term in (
            "高音",
            "安全带",
            "高尔夫",
            "张紧轮",
            "顾客",
            "关门",
            "安装",
            "成功",
            "成员",
            "单元",
            "明晚",
            "高速上",
            "解锁",
        ):
            for message in (f"{term}：我来核实。", f"通知{term}一起处理。", f"请联系{term}。"):
                with self.subTest(term=term):
                    self.assertEqual(dialogue(message), (message, {}))

    def test_only_terminal_address_suffixes_can_be_separated(self):
        for place, ending in (
            ("模拟市东区示例路56号示范花园8栋2单元202室", " 周末再去提车"),
            ("模拟市东区示例街56号示范小区8-2-202", "对吧"),
            ("模拟村１７号", "没错吧"),
        ):
            with self.subTest(place=place):
                self.check("地址是" + place + ending + "？", "地址是[地址]" + ending + "？", place)
        for remainder in ("对面收发室", " 旁边车库", " 四栋601室", " 周末小区1号"):
            self.assertEqual(dialogue("地址是示例村１７号" + remainder)[0], "地址是[地址]")
        self.check("姓名：张小甲先生，已到店。", "姓名：[姓名]先生，已到店。", "张小甲")

    def test_conversation_entities_away_from_labels(self):
        for before, name, after in (
            ("请协助", "徐小甲", "先生检查轮胎。"),
            ("同事", "欧阳小甲", "明天再取车。"),
            ("与同事", "阿勇", "沟通后再来。"),
            ("朋友", "王小乙", "刚到门口。"),
            ("接车人", "John", "已经到了。"),
            ("请联系", "冀小乙", "。"),
            ("", "小江", "你把车开到门口吧。"),
        ):
            with self.subTest(before=before):
                self.check(before + name + after, before + "[姓名]" + after, name)

    def test_segmented_city_locations_and_building_endings(self):
        for before, place, after in (
            ("我在", "示例市临江区星光路三段１２号", "门口。"),
            ("技师：", "虚构城区南新路北段18号甲2号楼2单元3楼东户", " 上楼请回电。"),
            ("快递寄到", "示例区平安街西段8号春晓苑A座7层702室", "，周六送。"),
            ("收件处：", "示范区青松街东段16号院12号楼2单元7楼西户", "。"),
            ("家庭住址均为", "模拟路C座", "，邮编暂缺。"),
            ("收车地点：", "示例市东区模拟大道", "。"),
            ("送到", "松林街A座2单元3室", "，谢谢。"),
            ("居住地为", "演示区东湖路", "附近。"),
        ):
            with self.subTest(before=before, after=after):
                self.check(before + place + after, before + "[地址]" + after, place)
        for text in (
            "车辆在环城路三段5号线入口。",
            "近日测试了北区星光路三段5号车道。",
            "收到反馈，行驶到南区环城路口。",
            "需要重启电路A座连接器。",
            "项目：电路自检。",
            "房东说暂时不需要移车。",
            "陪奶奶去充电。",
            "诊断记录：检查控制线路、继电器及灯光。",
            "目的地：高速公路。",
            "我住在附近，周一再过来。",
            "导航提示前方是星光路，继续直行。",
        ):
            with self.subTest(text=text):
                self.assertEqual(dialogue(text), (text, {}))

    def test_strong_evidence_for_unusual_name_formats(self):
        for before, name, after in (
            ("请联系", "李小阿甲", "，电话" + PHONE),
            ("请联系", "司马小阿甲", "，电话" + PHONE),
            ("抄送一下", "芦小丁", " 邮箱是" + EMAIL),
            ("", "张小甲一", "在长河村18号 电话" + PHONE),
            ("", "朱小甲乙丙", "的contact info: " + PHONE),
            ("参保人", "初李", "，预留联系电话" + PHONE),
            ("签收人：", "文 王", "，工单号已核对。"),
            ("申请人为", "安宁 赵", "，手机号待核。"),
            ("请问", "司马小乙丙", "先生，现在方便回电吗？"),
            ("同乘的", "周小乙", "女士说可以。"),
            ("尊敬的", "小乙 赵", "，请查收。"),
            ("车队负责人", "林小甲乙", "说，请明天上门。"),
            ("李小甲工程师通知", "徐小丙", "女士，到店后再确认。"),
        ):
            with self.subTest(before=before, name=name):
                note = before + name + after
                evidence = []
                masked = dialogue(note, evidence=evidence)[0]
                self.assertNotIn(name, masked)
                self.assertIn(
                    (len(before), len(before) + len(name), "owner_name"),
                    [(e["start"], e["end"], e["label"]) for e in evidence],
                )
                self.assertEqual(dialogue(masked)[0], masked)
        for after in (
            "已确认",
            "待核实",
            "已到店",
            "已回复",
            "暂时不详",
            "未填写",
            "暂无",
            "未知",
            "李先生",
            "仅限本人",
        ):
            note = "申请人" + after + "，联系电话待核。"
            with self.subTest(after=after):
                self.assertEqual(dialogue(note)[0], note.replace("李先生", "[姓名]先生"))
        for value in (
            "高德地图",
            "安全系统",
            "客户服务部",
            "项目经理",
            "售后服务部",
            "张紧轮组",
            "高级技师",
            "高压电池组",
        ):
            note = "cc一下" + value + " 邮箱是" + EMAIL
            with self.subTest(value=value):
                self.assertEqual(dialogue(note)[0], note.replace(EMAIL, "[邮箱]"))
        self.check("我在演示村7号，手机" + PHONE, "我在[地址]，手机[电话]", "演示村7号", PHONE)

    def test_a_location_cannot_swallow_the_name_or_the_field_label(self):
        self.check(
            "王小甲的户籍地址为示例市临江区模拟路15号，电话" + PHONE,
            "[姓名]的户籍地址为[地址]，电话[电话]",
            "王小甲",
            "示例市临江区模拟路15号",
            PHONE,
        )
        for left in ("地址", "地點", "地址是不是", "麻煩到", "新地址", "地址寫"):
            with self.subTest(left=left):
                self.check(
                    left + "示例市北區中山路一段3號4樓。",
                    left + "[地址]。",
                    "示例市北區中山路一段3號4樓",
                )
        for text in (
            "金属异响说的是噪音。",
            "安全气囊说的是故障码。",
            "房东说今天没空。",
            "高架那边据说在修路。",
        ):
            self.assertEqual(dialogue(text)[0], text)

    def test_written_variants_and_gate_codes(self):
        self.check("請通知陳小甲，電話" + PHONE, "請通知[姓名]，電話[电话]", "陳小甲", PHONE)
        self.check("發到" + EMAIL + " 是吳小乙的。", "發到[邮箱] 是[姓名]的。", EMAIL, "吳小乙")
        self.check(
            "取車地點：示例市北區光明路一段23巷5號6樓之2。",
            "取車地點：[地址]。",
            "示例市北區光明路一段23巷5號6樓之2",
        )
        self.check(
            "地址給你 演示市新區松林路38號5樓 明天再去。",
            "地址給你 [地址] 明天再去。",
            "演示市新區松林路38號5樓",
        )
        self.check("小王：早安。阿林：我到了。", "[姓名]：早安。[姓名]：我到了。", "小王", "阿林")
        self.check("鄺小乙說車已送到示例村2號。", "[姓名]說車已送到[地址]。", "鄺小乙", "示例村2號")
        for text in (
            "項目：安全氣囊。",
            "房東說現在不方便。",
            "小米：新車發佈。",
            "大樓門口見。",
            "車況：正常。",
        ):
            self.assertEqual(dialogue(text)[0], text)

    def test_spaced_names_in_bilingual_service_messages(self):
        self.check(
            "Customer: 张 甲\nFrom: 小乙 陈 (Driver)\nTo: 吴 小丁\n预约到店。",
            "Customer: [姓名]\nFrom: [姓名] (Driver)\nTo: [姓名]\n预约到店。",
            "张 甲",
            "小乙 陈",
            "吴 小丁",
        )
        self.check(
            "你好，please call 吴 小乙 at " + PHONE,
            "你好，please call [姓名] at [电话]",
            "吴 小乙",
            PHONE,
        )
        self.check("你好，Mr. 甲 王，今天可以上门。", "你好，Mr. [姓名]，今天可以上门。", "甲 王")
        for text in (
            "From: 北京 To: 上海",
            "Customer: 已到店。",
            "Name: 用户 车机",
            "To: 高压 组",
            "Driver: 安全 带",
            "Owner: 李",
            "Email: 已回复",
            "Agent: 正在处理",
            "Name: John Doe",
        ):
            with self.subTest(text=text):
                self.assertEqual(dialogue(text)[0], text)

    def test_delivery_and_joint_evidence(self):
        for prefix in ("快递寄到", "外卖送到", "地址", "请送至", "收货地址：", "送车点："):
            with self.subTest(prefix=prefix):
                self.check(
                    prefix + "示例镇东村１７号 电话" + PHONE,
                    prefix + "[地址] 电话[电话]",
                    "示例镇东村１７号",
                    PHONE,
                )
        self.check(
            "🤔 罗小甲在示例镇北村七号 电话" + PHONE,
            "🤔 [姓名]在[地址] 电话[电话]",
            "罗小甲",
            "示例镇北村七号",
            PHONE,
        )
        self.check(
            "请寄到示例村31号，王小甲 " + PHONE,
            "请寄到[地址]，[姓名] [电话]",
            "示例村31号",
            "王小甲",
            PHONE,
        )
        self.check("请送到示例花园3号楼2单元201室。", "请送到[地址]。", "示例花园3号楼2单元201室")
        self.check("收件地址为示范村10号附2号。", "收件地址为[地址]。", "示范村10号附2号")

    def test_unrelated_words_do_not_become_names_or_personal_addresses(self):
        for subject in (
            "高压",
            "长安",
            "方向盘",
            "高德",
            "蓝牙",
            "周五",
            "长城",
            "吉利",
            "江淮",
            "安全",
            "金属异响",
            "安全气囊",
            "安全检查",
            "迟到",
            "林肯",
            "金龙",
            "高频",
            "宋代",
            "车机",
        ):
            for prefix, suffix in (
                ("cc一下", " 邮箱是"),
                ("please contact ", " at "),
                ("", "的contact info: "),
            ):
                text = prefix + subject + suffix + EMAIL
                with self.subTest(subject=subject, prefix=prefix):
                    self.assertEqual(dialogue(text)[0], text.replace(EMAIL, "[邮箱]"))
        for text in (
            "车机报错，DTC P0420，10 秒后重启",
            "导航显示北村3号线入口。",
            "请送到北村1号工位。",
            "请联系售后。",
            "我是维修站，现在可以进场。",
            "我是高压，别接错线了。",
            "我是周五，另外一组周六。",
            "我是林肯，配置不同。",
            "我是客服，正在处理。",
            "我是高德，定位测试已完成。",
            "导航指向星光村3号出口。",
            "请送到星光村公交站。",
            "挪车点在模拟村3号车道。",
            "cc一下高德 邮箱是空的",
            "测试车在测试村6号车道，等待中。",
            "我是高压系统的诊断程序。",
            "cc一下张小甲，车辆测试结束。下一通电话" + PHONE,
        ):
            self.assertEqual(dialogue(text)[0], text.replace(PHONE, "[电话]"))

    def test_format_fast_paths_retain_numeric_vins_and_unusual_separators(self):
        self.check("VIN：" + "2" * 17, "VIN：[VIN]", "2" * 17)
        self.check("ＶＩＮ：" + "Ｘ" * 17, "ＶＩＮ：[VIN]", "Ｘ" * 17)
        self.check(
            "请致电张小甲，电话＋８６ １３９ ００００ ０００１",
            "请致电[姓名]，电话[电话]",
            "张小甲",
            "＋８６ １３９ ００００ ０００１",
        )
        for text in ("手机一三八零零零零零零零零", "电话：+43 123456789", "电话：+"):
            with self.assertRaises(ValueError):
                dialogue(text)
        self.assertEqual(dialogue("张小甲在测试区一车道。")[1], {})

    def test_service_names_with_delivery_and_car_possession(self):
        for before, name, after in (
            ("这是", "陈小甲", "的车，麻烦取一下。"),
            ("", "李小乙", "的车钥匙在前台。"),
            ("", "王小丙", "住在测试西路。"),
            ("亲爱的", "刘小丁", "，请确认取车时间。"),
            ("尊敬的 ", "郭 小乙", "，您好。"),
            ("签收人（", "张小乙", "先生）已到店。"),
            ("请致电", "赵小乙", "告知维修进度。"),
            ("麻烦联系", "李小丁", "处理这个订单。"),
            ("保单上的名字是", "陈小甲", "，请核对。"),
            ("请安排送修，由", "王小甲", "签收。"),
            ("我朋友", "欧阳甲", "推荐的这家店。"),
            ("我同事", "黄乙", "会过来拿钥匙。"),
            ("登记的取件人是", "冯小甲", "。"),
            ("负责人的名字叫", "郑小甲", "。"),
            ("请问", "曹甲", "的车辆修好了吗？"),
        ):
            with self.subTest(before=before, after=after):
                tail = "住在[地址]。" if after.startswith("住在") else after
                terms = (name, "测试西路") if after.startswith("住在") else (name,)
                self.check(before + name + after, before + "[姓名]" + tail, *terms)

    def test_home_and_delivery_destinations_with_sections_and_courtyards(self):
        for prefix, address in (
            ("我家在", "示例村五组12号院"),
            ("来信寄至", "示例村16号院2号楼3单元502室"),
            ("目前居住于", "样本镇星河大道"),
            ("我家在", "示例市东区模拟路"),
            ("现住", "样例村三组8号"),
            ("我家在", "示例花园三幢"),
            ("请寄至", "测试村四单元"),
            ("取车地点在", "示例西路一段13号"),
            ("我住在", "测试路三段 １２号五楼"),
            ("快件请寄往", "示例街二段３５号院"),
            ("暂住在", "星河街北段21号3栋201室"),
            ("家庭住址为", "示例路东段"),
            ("住在", "示例新村 9 号院 1 栋 202 室"),
        ):
            with self.subTest(prefix=prefix, address=address):
                self.check(prefix + address + "，谢谢。", prefix + "[地址]，谢谢。", address)

    def test_road_references_and_vehicle_owner_terms_are_not_people_or_homes(self):
        for text in (
            "故障发生在示例东路，靠近隧道入口。",
            "车辆经过示例街北段，车机重启。",
            "我在示例大道，准备回店。",
            "电路接触不良，送到维修站再上路。",
            "系统提示前方道路，等待接管。",
            "这是长安的车，马达需要检修。",
            "请联系售后处理，麻烦联系服务顾问告知结果。",
            "请问公司的车辆是否已检修？",
            "亲爱的客户，您的车已修复。",
            "尊敬的用户，明天见。",
            "高温的车辆需要降温。高压的车载设备待检修。",
            "请安排送修，由门店签收。",
            "我家在附近，车门的线路出现问题。",
            "本次的车机重启发生在示例大道三段。",
        ):
            with self.subTest(text=text):
                self.assertEqual(dialogue(text), (text, {}))

    def test_split_addresses_do_not_leave_a_road_number_or_postal_code(self):
        for prefix, addr, suffix in (
            ("邮寄地址：", "122号，位于测试街道，示例镇", "。"),
            ("我目前居住于", "12号测试街，示例镇", "，请上门。"),
            ("收件地址为", "711，山河路，示例区", "。"),
            ("请寄到", "示例街，门牌号7", "。"),
            ("收货地址是", "复兴路，门牌号12号", "。"),
            ("取车地点在", "示例路东段 301室", "，待核实。"),
            ("我住在", "星河街道 测试路三段12号", "。"),
            ("快递请寄至", "示例村3号，2号楼，3单元，401室", "，谢谢。"),
            ("请寄到", "示例乡测试村东组9号", "，到后请通知。"),
            ("请寄到", "示例街，12号楼 2单元 308室", "，到了给我电话。"),
        ):
            with self.subTest(prefix=prefix, addr=addr):
                self.check(prefix + addr + suffix, prefix + "[地址]" + suffix, addr)
        for suffix in (
            "，2号车道正在维修。",
            "，2号上午取车。",
            "，工单状态未更新。",
            "，2号线停运。",
            "，2次未启动。",
            "，充电线路故障。",
        ):
            with self.subTest(suffix=suffix):
                self.check("请寄到示例村17号" + suffix, "请寄到[地址]" + suffix, "示例村17号")

    def test_person_role_and_follow_up_verbs_are_independent_cues(self):
        for before, name, after in (
            ("请给", "陈小甲", "打电话，让他带上钥匙。"),
            ("师傅说多亏", "杨小丁", "帮忙。"),
            ("接车的是我老婆", "唐小甲", "，我还没到。"),
            ("接车人叫", "姜小甲", "，请安排到店。"),
            ("刚才跟同部门的", "谢小丙", "一起出去了。"),
            ("我同事", "唐甲", "刚联系我了。"),
            ("我有个朋友，叫", "赵小乙", " 她会签收。"),
            ("由", "吴小甲", "统计好之后转交。"),
            ("我朋友", "李小乙", "看完视频后表示没问题。"),
            ("联系行政", "杨乙", "，让他确认。"),
            ("取件人是", "王小丁", "，绑定手机待核实。"),
            ("尊敬的先生 ", "样例 赵", "，请确认。"),
        ):
            with self.subTest(before=before, name=name):
                self.check(before + name + after, before + "[姓名]" + after, name)

    def test_diagnostic_keys_are_not_speakers(self):
        for key in (
            "temperature",
            "Voltage",
            "pressure",
            "Battery",
            "Status",
            "location",
            "Action",
            "Model",
            "Brake",
            "Drive",
            "Vin",
            "motor",
            "DTC",
            "回路",
            "水温",
            "方位",
            "高速公路",
            "工况",
            "雷达",
            "里程",
            "油温",
            "车速",
            "空调",
            "气压",
        ):
            for status in ("正常。", "检测到异常，请检修。", "当前需要保养。"):
                with self.subTest(key=key, status=status):
                    note = key + "：" + status
                    self.assertEqual(dialogue(note), (note, {}))
        self.check(
            "Alice：我去接车。Bob: 好的，一会见。",
            "[姓名]：我去接车。[姓名]: 好的，一会见。",
            "Alice",
            "Bob",
        )
        self.check("Alice：你好。请联系James。", "[姓名]：你好。请联系[姓名]。", "Alice", "James")
        self.check("李小甲：正常。", "[姓名]：正常。", "李小甲")
        # An all-letter value can still be a VIN, even next to a status word.
        self.check("ABCDEFXABCDEFGHJK：正常。", "[VIN]：正常。", "ABCDEFXABCDEFGHJK")

    def test_repeated_latin_speaker_needs_evidence_in_the_same_note(self):
        self.check(
            "Alice：门店尚未确认。\nBob：师傅说可以。\nAlice：我马上到。",
            "[姓名]：门店尚未确认。\n[姓名]：师傅说可以。\n[姓名]：我马上到。",
            "Alice",
            "Bob",
            "Alice",
        )
        for note in ("Alice：门店尚未确认。", "Current：异常。\nCurrent：过流。"):
            self.assertEqual(dialogue(note), (note, {}))

    def test_personal_form_fields_are_not_truncated_at_a_verb_like_character(self):
        for label in ("持卡人", "户主", "名字", "報案人", "申请人", "报案人", "投保人"):
            for sep in ("：", ": ", "\t", " "):
                with self.subTest(label=label, sep=sep):
                    self.check(
                        label + sep + "李小来；已通知。", label + sep + "[姓名]；已通知。", "李小来"
                    )
        self.check(
            "驾驶记录：报案人：张小甲，事故时间待查。",
            "驾驶记录：报案人：[姓名]，事故时间待查。",
            "张小甲",
        )
        self.check(
            "张小甲乙，手机号已改为" + PHONE + "。",
            "[姓名]，手机号已改为[电话]。",
            "张小甲乙",
            PHONE,
        )
        for t in (
            "设备名字：高德。",
            "变量名字：陈列。",
            "报案人：未填写。",
            "户主：已确认。",
            "申请人：待核实。",
            "持卡人：未知。",
            "名字：长安。",
            "电池模块，手机显示正常。",
            "服务站，手机号码" + PHONE,
        ):
            with self.subTest(t=t):
                self.assertEqual(dialogue(t)[0], t.replace(PHONE, "[电话]"))

    def test_weekday_prefix_needs_independent_identity_context(self):
        self.check("持卡人：周一宁，出生日期：待核。", "持卡人：[姓名]，出生日期：待核。", "周一宁")
        self.check("申请人：周三甲，证件号码待核。", "申请人：[姓名]，证件号码待核。", "周三甲")
        for t in (
            "持卡人：周一来，出生日期待查。",
            "请联系周一来取车。",
            "申请人：周二，出生日期：待定。",
            "同事周三来取车。",
            "申请人：周一到，手机号待核。",
            "预约在周五，周末取车。",
        ):
            with self.subTest(t=t):
                self.assertEqual(dialogue(t), (t, {}))

    def test_separate_postal_codes_and_keep_composite_field_labels(self):
        for prefix in ("居住地址为", "常住地址是", "现住地址：", "居住地址：", "暂住地址是"):
            for gap in ("，邮编：", " 邮编 ", "，邮政编码为"):
                address = "示例市东区星光路12号"
                with self.subTest(prefix=prefix, gap=gap):
                    self.check(
                        prefix + address + gap + "000001。",
                        prefix + "[地址]" + gap + "[地址]。",
                        address,
                        "000001",
                    )
        self.check(
            "联系地址：10 号，测试东路，示例区，邮编 000001。",
            "联系地址：[地址]，邮编 [地址]。",
            "10 号，测试东路，示例区",
            "000001",
        )
        for label in ("申请人姓名为", "投保人姓名：", "经办人姓名是", "受托人名字为"):
            with self.subTest(label=label):
                self.check(label + "周乙，工号待确认。", label + "[姓名]，工号待确认。", "周乙")
        # Don't split arbitrary data following a postal code label.
        self.assertEqual(
            dialogue("居住地址为示例市东区星光路12号 邮编 01未知。")[0], "居住地址为[地址]。"
        )

    def test_preposed_postal_code_and_traditional_road_components(self):
        for value in (
            "000 模擬市樣本路三段１２號之３",
            "00001 測試縣樣本街３號５樓",
            "000000 示例市東區試驗巷5號之8",
            "000 示例街道9號",
        ):
            with self.subTest(value=value):
                self.check(
                    "報案人：陳小甲，住" + value + "，已記錄。",
                    "報案人：[姓名]，住[地址]，已記錄。",
                    "陳小甲",
                    value,
                )
        self.assertEqual(dialogue("临时停住，000 样例街，等待拖车。")[1], {})

    def test_split_rows_need_independent_evidence_before_trimming_address(self):
        address = "演示市东区示例路23号"
        cid = "990000199001010017"
        for note, expected, targets in (
            (
                "通讯地址:" + address + " | 电话:" + PHONE,
                "通讯地址:[地址] | 电话:[电话]",
                (address, PHONE),
            ),
            (
                "收货地址 " + address + "  身份证 " + cid,
                "收货地址 [地址]  身份证 [证件号]",
                (address, cid),
            ),
            (
                "通讯地址\t" + address + "\t证件号 " + cid,
                "通讯地址\t[地址]\t证件号 [证件号]",
                (address, cid),
            ),
            (
                "邮件地址：" + EMAIL + " | 户籍地址：" + address,
                "邮件地址：[邮箱] | 户籍地址：[地址]",
                (EMAIL, address),
            ),
            ("邮件地址：" + EMAIL, "邮件地址：[邮箱]", (EMAIL,)),
        ):
            with self.subTest(note=note):
                self.check(note, expected, *targets)
        self.assertEqual(dialogue("地址：" + address + "  身份证 信息不清")[0], "地址：[地址]")
        self.assertEqual(dialogue("地址：" + address + " | 另一个门牌")[0], "地址：[地址]")
        self.assertEqual(dialogue("邮件地址：" + EMAIL + " 还有其他部分")[0], "邮件地址：[地址]")

    def test_spoken_contact_requests_without_literal_phone_or_email(self):
        for left, name, right in (
            ("请给", "赵小甲", "发一封电子邮件，告知取车时间。"),
            ("收到来自", "陈乙", "的邮件了吗？"),
            ("麻烦帮我回复", "孙小甲", "的最新邮件。"),
            ("刚才电话打给", "李小甲", "。"),
            ("把检查单通过邮件发给", "张小乙", "，谢谢。"),
            ("发送一封电子邮件给", "吴小丙", "。"),
            ("转发这条短信给", "周甲", "。"),
            ("请给", "小明", "发条短信。"),
            ("查询一下", "王小甲", "手机号。"),
            ("", "林小乙", "的电话号码是多少？"),
            ("我有", "许小丁", "的新电子邮件吗？"),
            ("帮我查询", "欧阳小甲", "的联系方式。"),
            ("明天与", "赵小丁", "的预约改到三点。"),
            ("下午和", "阿明", "的会议还开吗？"),
            ("请问", "刘乙", "的生日是哪天？"),
            ("帮忙给", "小李", "打个电话。"),
            ("查一下来自", "曾小甲", "的新邮件。"),
            ("给", "陈新", "发邮件吧。"),
            ("", "林云", "发的消息在哪里？"),
            ("今天与", "黄小甲", "会面。"),
        ):
            with self.subTest(left=left, name=name, right=right):
                self.check(left + name + right, left + "[姓名]" + right, name)
        for t in (
            "请给售后发邮件。",
            "麻烦帮我回复门店的邮件。",
            "请给顾问打个电话。",
            "收到来自长安的最新邮件了吗？",
            "请转发这条短信给客户。",
            "高压系统的联系方式。",
            "高德发的消息在哪里？",
            "明天与同事的会议还开吗？",
            "刚收到来自上汽的邮件。",
            "收到来自系统的消息。",
            "查询一下服务站的手机号。",
            "车辆的邮件配置。",
            "明天和朋友的预约。",
            "收到来自小鹏的新邮件。",
            "回复邮箱地址。",
            "我想查看来自平台的通知。",
            "给公司发邮件，联系服务站。",
            "我想查看今天的邮件。",
            "查询一下手机电量。",
            "查询一下高压的状态。",
            "请给大家发条短信。",
            "查一下维修顾问的电话。",
            "发送电子邮件给客服。",
        ):
            with self.subTest(text=t):
                self.assertEqual(dialogue(t), (t, {}))

    def test_addressee_and_meeting_cues_preserve_devices_and_organizational_names(self):
        for before, name, after in (
            ("请向", "陈乙", "发送一封确认邮件。"),
            ("邮件给", "许小丙", "发送一份维修清单。"),
            ("我今天和", "阿明", "有会议吗？"),
            ("我想查看来自", "张小丁", "最近的回复。"),
            ("查看", "李小甲", "发送的最后一封邮件。"),
            ("请给", "约翰", "发送电子邮件。"),
            ("来自", "杰克", "的电子邮件。"),
            ("", "迈克", "的电话号码是多少？"),
            ("请给", "玛丽", "打个电话。"),
            ("帮我找个时间与", "张小甲", "开会。"),
            ("查看", "李小甲", "的聊天记录。"),
            ("", "罗小甲", "回复我了吗？"),
            ("告诉我", "欧阳小甲", "的号码。"),
            ("麻烦查查", "田小乙", "发给我的邮件。"),
        ):
            with self.subTest(before=before, name=name, after=after):
                self.check(before + name + after, before + "[姓名]" + after, name)
        for text in (
            "请向电机发送控制命令。",
            "给车辆发送维修提醒。",
            "给方向盘发送控制指令。",
            "向用户发送确认函。",
            "回复系统发送的消息。",
            "给后台发送数据。",
            "查看来自特斯拉的邮件。",
            "告诉我客服电话。",
            "收到来自奥迪的邮件了吗？",
            "查看来自别克的消息。",
            "查看来自凯迪拉克的回复。",
            "给小程序发送消息。",
            "给同事发消息。",
            "给平台发送一封邮件。",
            "通知客户今天开会。",
        ):
            with self.subTest(text=text):
                self.assertEqual(dialogue(text), (text, {}))

    def test_road_and_lettered_tower_with_delivery_or_arrival(self):
        for before, address, after in (
            ("家庭住址", "示例街A座B座", "，请核对。"),
            ("户籍地址是", "模拟街D座", "，请确认。"),
            ("登记地址是", "晴空小区A栋", "。"),
            ("收件人住在", "晴空街A座607号", "。"),
            ("交车地点", "模拟街A栋6号201室", "，我等你。"),
            ("接车点在", "示例街B座3-216", "。"),
            ("把文件送至", "星河街B座1502室", "。"),
            ("登记地为", "模拟市星河街A座", "，上门前请联系。"),
            ("现住地", "晨晖花园A栋13层", "，请别弄错。"),
            ("小区住址为", "演示路C座001234", "，电话" + PHONE),
            ("安排师傅去", "晴空街B座", "送材料。"),
            ("收货地址为", "演示路B座", "，快递已送达。"),
            ("客户要去", "示例路A座", "取车。"),
            ("收货地址", "示例路B 座3单元506室", "。"),
            ("师傅到了", "模拟市西区示例街 D座", "楼下。"),
            ("交车点在", "示例大厦Ｅ座", "门口。"),
            ("寄到", "演示园区星光街C栋2单元502室", "。"),
            ("请送往", "欢欣路D座2301", "，谢谢。"),
            ("约在", "云朵街B座", "附近等我。"),
            ("居住地址为", "示例巷A座", "，上门前联系。"),
            ("联系地址", "星光路k座", "已登记。"),
            ("我住在", "示例市星光路D座7楼", "，电话" + PHONE),
            ("送到", "青云路B座", "，取件码已发。"),
        ):
            with self.subTest(address=address):
                suffix = after.replace(PHONE, "[电话]")
                self.check(
                    before + address + after,
                    before + "[地址]" + suffix,
                    address,
                    *((PHONE,) if PHONE in after else ()),
                )
        self.check(
            "先到示例路A座，再去星光街B座。", "先到[地址]，再去[地址]。", "示例路A座", "星光街B座"
        )
        self.check(
            "寄到星光路A座，邮编：000001。", "寄到[地址]，邮编：[地址]。", "星光路A座", "000001"
        )

    def test_tower_and_phone_share_a_boundary_but_not_a_digit(self):
        for contact, label in (
            ("199 0000 0001", "[电话]"),
            ("199.0000.0001", "[电话]"),
            ("199-0000-0001", "[电话]"),
            ("010-12345678", "[电话]"),
            ("+86 " + PHONE, "[电话]"),
            (EMAIL, "[邮箱]"),
        ):
            with self.subTest(contact=contact):
                self.check(
                    f"寄到星光路A座{contact}。",
                    f"寄到[地址]{label}。",
                    "星光路A座",
                    contact,
                )
        for sep in ("", " ", "，", " 电话"):
            with self.subTest(sep=sep):
                self.check(
                    f"寄到星光路A座{sep}{PHONE}。",
                    f"寄到[地址]{sep}[电话]。",
                    "星光路A座",
                    PHONE,
                )

    def test_tower_cues_do_not_capture_vehicle_parts_or_road_mentions(self):
        for sentence in (
            "返修后电路A座连接正常。",
            "去检查电路B座，排除接触不良。",
            "停在应急通道A座椅发生异响。",
            "送往高架路A座椅测试点。",
            "请到维修站检查线路B座。",
            "乘员反馈路测时A座椅没有加热。",
            "请去道路A段做碰撞预警复现。",
            "到了高速公路A区，车机再次黑屏。",
            "交车点在服务区，A座椅异响。",
            "我在排查回路A座，插件没有问题。",
            "停在示例路，A座椅不加热。",
            "我在星光路试车，B座椅需要更换。",
            "设备地址总线B座，未接传感器。",
            "安排师傅上门维修。",
            "请安排技师过来。",
            "安排工程师排查。",
            "我到达测试道路B座椅后，发现靠背异响。",
            "转到显示屏排线插座B座。",
            "开车去示例路A座舱体验中心。",
            "故障发生在星光路附近。",
            "送到维修站，检查一号线路A座。",
            "返回时经过示例路A座公交站。",
        ):
            with self.subTest(sentence=sentence):
                self.assertEqual(dialogue(sentence), (sentence, {}))

    def test_handoff_roles_with_a_second_personal_field_do_not_need_a_common_surname(self):
        for role, field, token, final in (
            ("收车人", "，电话", PHONE, "[电话]"),
            ("代办人", "，预留手机号", PHONE, "[电话]"),
            ("咨询人", "，联系方式是", PHONE, "[电话]"),
            ("取货人", "，绑定手机号", PHONE, "[电话]"),
            ("客户：", "，电子邮箱", EMAIL, "[邮箱]"),
            ("驾驶人", "，车架号", "ZZZ99999999999999", "[VIN]"),
        ):
            with self.subTest(role=role):
                self.check(
                    role + "禾小乙" + field + token + "。",
                    role + "[姓名]" + field + final + "。",
                    "禾小乙",
                    token,
                )
        # The existing unresolved reporter form still needs manual review.
        for profile in ("cn_context", "cn_dialogue"):
            with self.assertRaises(ValueError):
                redact("报修人：禾小乙，工作邮箱" + EMAIL, {}, profile=profile)
        self.check(
            "委托人禾小乙的身份证复印件已收到。", "委托人[姓名]的身份证复印件已收到。", "禾小乙"
        )
        self.check(
            "发货人禾小丁的联系方式是" + PHONE, "发货人[姓名]的联系方式是[电话]", "禾小丁", PHONE
        )
        self.check(
            "驾驶人禾甲，登记地址为示例路A座。",
            "驾驶人[姓名]，登记地址为[地址]。",
            "禾甲",
            "示例路A座",
        )
        for profile in ("cn_context", "cn_dialogue"):
            with self.assertRaises(ValueError):
                redact("驾驶员禾甲，登记地址为示例路A座。", {}, profile=profile)

    def test_contact_actions_and_status_are_not_people(self):
        for note in (
            "客户投诉，手机无法连接蓝牙。",
            "客户：抱怨较多，手机卡顿。",
            "咨询人不在，电话一直占线。",
            "驾驶人培训，联系方式见通知。",
            "取货人变更，电话不变。",
            "交车人已到店，电话不用打了。",
            "代办人信息，电话和地址另附。",
            "用户反馈，电子邮箱经常无法登录。",
            "用户：已联系，电子邮箱进行同步。",
            "收车人待定，车牌暂缺。",
            "交车人明天到，电子邮箱另给。",
            "维修人员到店，联系方式不变。",
        ):
            with self.subTest(note=note):
                self.assertEqual(dialogue(note), (note, {}))

    def test_old_tasks_priority_manual_edits_and_holds(self):
        text = "cc一下陈小甲 邮箱是" + EMAIL
        self.assertIn("陈小甲", redact(text, {}, profile="cn_context")[0])
        e = []
        self.assertEqual(
            dialogue(text, manual=[(4, 7, "owner_name")], evidence=e)[0],
            "cc一下[姓名] 邮箱是[邮箱]",
        )
        self.assertEqual(e[0]["origin"], "manual")
        for bad in ([(4, 6, "owner_name")], [(4, 7, "address")]):
            with self.assertRaises(ValueError):
                dialogue(text, manual=bad)
        for note in (
            "客服：你好。车主：车机黑屏。司机：重启了。",
            "收件人名字是罗小乙，请核对。",
            "地址是不是[地址]未核实部分",
            "请回访车主许小甲先生。",
            "收件人魏乙，住在北村9号。",
            "请送到示例小区3号楼2单元201室。",
            "快件请寄往示例街二段３５巷８弄１１号。",
            "驾驶员是王小丁，绑定手机待核实。",
            "居住地示例省新城市中区测试路15号3栋2室",
            "我叫示例甲，故障已复现。",
            "送修人待核人，" + PHONE,
            "联系 user @ example.invalid",
            "护照号码 E12345678",
            "银行卡号：0000000000",
            text + "\u200b",
        ):
            with self.subTest(note=note), self.assertRaises(ValueError):
                dialogue(note)
