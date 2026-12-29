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
