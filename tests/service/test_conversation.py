"""Independent checks of the second-generation Chinese service-note rules."""

import unittest

from vdc.service.redact import redact, residuals


def current(text, **kwargs):
    return redact(text, {}, profile="cn_dialogue_v2", **kwargs)


class ConversationTests(unittest.TestCase):
    def check(self, text, expected, *values):
        evidence = []
        result, counts = current(text, evidence=evidence)
        self.assertEqual(result, expected)
        self.assertEqual([text[e["start"] : e["end"]] for e in evidence], list(values))
        self.assertEqual(sum(counts.values()), len(values))
        self.assertEqual(current(result), (result, {}))

    def test_unambiguous_device_intent_and_alias_are_both_required(self):
        for prefix in ("小度", "欧丽", "歐麗", "奥利"):
            for command in ("请给我煮一杯咖啡", "给我做咖啡。", "请说话！", "请帮忙调低音量"):
                with self.subTest(prefix=prefix, command=command):
                    text = prefix + command
                    self.check(text, text)
        self.check("刘甲请说话！", "[姓名]请说话！", "刘甲")
        self.check("刘甲给我做杯咖啡", "[姓名]给我做杯咖啡", "刘甲")

    def test_candidate_wake_word_in_a_service_message_is_a_person(self):
        for left, right in (
            ("", "请给我回电。"),
            ("", "说话"),
            ("", "说话了。"),
            ("", "请说话，我会记录投诉。"),
            ("同事", "请说话"),
            ("客户", "给我煮咖啡"),
            ("", "请给我发一个短信"),
            ("", "请给我做杯咖啡，稍后取车。"),
            ("技师", "请给我回电"),
            ("工单回访：", "请说话"),
            ("", "请告诉我取车地点。"),
        ):
            with self.subTest(left=left, right=right):
                self.check(left + "欧丽" + right, left + "[姓名]" + right, "欧丽")

    def test_operator_names_are_not_wake_words_when_a_person_is_addressed(self):
        for role, name, spoken in (
            ("技师", "欧丽", "请打开车窗"),
            ("技师", "奥利", "请给我关闭车灯"),
            ("同事", "小度", "请播放音乐。"),
            ("驾驶员", "奥利", "给我把音量调小一点。"),
            ("接车人：", "欧丽", "，请调高音量。"),
            ("早班", "奧利", "請給我說話"),
            ("同事 ", "许青", " 请打开车窗。"),
            ("客户", "奥利", "请关一下空调。"),
            ("值班员", "白芷", "请帮我把空调调到26度。"),
            ("技师", "欧丽", "给我说话"),
            ("技师", "许青", "给我说话"),
        ):
            with self.subTest(role=role, name=name, spoken=spoken):
                self.check(role + name + spoken, role + "[姓名]" + spoken, name)
        for phrase in (
            "技师开启车机，欧丽请打开车窗。",
            "技师通知请播放音乐。",
            "驾驶员座椅请打开车窗。",
            "客户反馈请关闭空调。",
            "技师候选人请打开车窗。",
            "技师开关请打开车窗。",
            "客户华为请播放音乐。",
            "同事路虎请打开车窗。",
            "车机请播放音乐。",
            "高德请打开车窗。",
            "小爱请打开阅读灯。",
            "华为请打开空调。",
            "蔚来请打开车窗。",
        ):
            with self.subTest(phrase=phrase):
                self.check(phrase, phrase)

    def test_conversation_out_of_scope_cues_pause_without_returning_identifiers(self):
        number = "0000000000000000"
        for text in (
            "转账到李甲的卡 " + number,
            "请汇到这张卡：" + number,
            "打钱到这个卡" + number,
            "卡号" + number + " 户名李甲",
            "转到王小甲 卡号" + number,
            number + " 李甲的银行卡",
            "護照我發給你了 Ｇ００００００００",
            "护照发你了 E00000000。",
            "护照号码已经传给你了，G00000000",
            "信息核对：王甲/19900000001/000000199001010001/" + number,
            "王甲 19900000001 00000019900101000X " + number,
            "王甲 199 0000 0001 00000019900101000X " + number,
            "王甲/199-0000-0001/00000019900101000X/" + number,
            "王甲/199 00000001/00000019900101000X/" + number,
            "开户行：示例银行，账号-" + number + "，户名王甲",
            "信用卡 0000 0000 0000 0000，户名王甲",
        ):
            evidence, rules = [], []
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "不支持的证件或支付"):
                current(text, evidence=evidence, rules=rules)
            self.assertEqual((evidence, rules), ([], []))
        for t in (
            "车机工单号 " + number,
            "门禁卡号" + number,
            "诊断设备卡号" + number,
            "存储卡" + number,
            "请转到存储卡" + number,
            "转到这台测试设备的内存卡" + number,
            "工单号" + number + "，户名未填写",
            "证件号未填，户名未填写。",
            "护照已寄出，不含证件号码。",
            "升级包版本为 E00000000。",
            "打钱到这个卡，工单将在下周确认。",
            "支付失败，错误代码 000000。",
        ):
            with self.subTest(text=t):
                self.check(t, t)
        # No retroactive change to old inspection and audit replays.
        self.assertEqual(
            redact("护照发你了 E00000000", {}, profile="cn_dialogue"),
            ("护照发你了 E00000000", {}),
        )
        with self.assertRaises(ValueError):
            current("护照发你了 E00000000", manual=[(6, 15, "id_card")])

    def test_command_cannot_override_same_name_in_source_or_manual_annotation(self):
        text = "欧丽请说话"
        self.assertEqual(
            redact(text, {"欧丽": "owner_name"}, profile="cn_dialogue_v2")[0],
            "[姓名]请说话",
        )
        evidence = []
        self.assertEqual(
            current(text, manual=[(0, 2, "owner_name")], evidence=evidence)[0],
            "[姓名]请说话",
        )
        self.assertEqual(
            evidence, [{"start": 0, "end": 2, "label": "owner_name", "origin": "manual"}]
        )
        self.assertEqual(redact(text, {}, profile="cn_dialogue")[0], "[姓名]请说话")
        with self.assertRaises(ValueError):
            current("欧丽请说话，护照号码ABC1234567")

    def test_service_and_residential_addresses_have_bounded_tails(self):
        for start, place, end in (
            ("取车地点位于", "示例县青石路Ａ座Ｂ座", "，请先联系。"),
            ("取车点是", "青石路B座", "吗？"),
            ("我刚去", "星光路F座", "送配件。"),
            ("办公地点位于", "青石路A座", "，到店前确认。"),
            ("目前住址是", "星光街A座", "所属小区。"),
            ("他的现住址是", "星光街A座", "所属小区。"),
            ("户籍地址是", "青石路B座", "，请核对。"),
            ("登记地址是", "青石路B座", "，请核对。"),
            ("登记住址是", "青石路B座", "，请核对。"),
            ("登记宿舍为", "Ｃ座号楼示例路N座", "单元。"),
            ("寄送地址，单子上写了 ", "星光街A座", " 附近。"),
            ("对应房屋为", "示例街N座D 座号", "，送货已签收。"),
            ("现居住地：是", "示例街C座", "吗？"),
            ("家庭住址", "演示路A座模拟县示例市", "，联系店长。"),
            ("记录上的收址地是", "青石路D座", "，所在城市已确认。"),
            ("联系电话无误，记登住为址", "青石街K座星云县", "。"),
            ("参保地为", "模拟市青石路D座", "，已核对。"),
        ):
            with self.subTest(start=start, place=place):
                self.check(start + place + end, start + "[地址]" + end, place)

    def test_postal_digits_do_not_consume_the_next_contact(self):
        for place in ("青石路S座", "星光街T座k座"):
            for code in ("10000O", "o00001", "01O001", "000001"):
                with self.subTest(code=code):
                    text = "回访住址" + place + code + "，请核对。"
                    got, _ = current(text)
                    self.assertNotIn(code, got)
                    self.assertIn("[地址]", got)
                    self.assertNotIn(place, got)
                    self.assertTrue(got.endswith("，请核对。"))
        self.check(
            "停靠地点位于青石路A座Ｂ座19900000001。",
            "停靠地点位于[地址][电话]。",
            "青石路A座Ｂ座",
            "19900000001",
        )
        self.check(
            "维修地点位于青石路A座qa@example.org。",
            "维修地点位于[地址][邮箱]。",
            "青石路A座",
            "qa@example.org",
        )

    def test_technical_anchors_are_not_customer_destinations(self):
        for message in (
            "设备地址指向回路A座，电压正常。",
            "故障地点位于高速公路B座椅检测点。",
            "诊断地点位于车机线路B座，插针接触不良。",
            "我刚去检查回路N座。",
            "故障记录写了电路D座，未复现。",
            "去测试道路A座椅更换点。",
            "青石路A座附近发生事故。",
            "开过青石路A座公交站。",
            "设备更换地址码，备注只写了插座A座。",
            "住址所在区未填，电源回路C座断电。",
            "我刚去维修厂，检查线路S座送电状态。",
            "办公地点位于服务区，座椅A座连接器坏了。",
            "去维修 现场线路B座，接插件松了。",
            "去工单 青森路B座。",
            "去开发区 车机电路B座，线束异常。",
        ):
            with self.subTest(message=message):
                self.check(message, message)

    def test_personnel_record_corroborates_both_name_orders(self):
        for role, person, tail in (
            ("巡检人员", "安夏", "，工号QX-04。"),
            ("车辆检查人员", "青禾柳", "，员工编号AX-112。"),
            ("随车人员", "清泉顾", "，联系电话已核实。"),
            ("当班租客", "小溪杨", "，性别不详。"),
            ("资料中缴款人", "明溪张", "，出生日期另附。"),
            ("款缴人", "清溪王", "，性别未登记。"),
            ("询问患者", "清溪杨", "，住号院已核对。"),
            ("客户本人", "青山刘", "，联系电话待确认。"),
            ("本人", "江小甲", "，联系电话已核对。"),
            ("患儿", "安夏林", "，出生日未填。"),
            ("员工全称为", "青溪郑", "，工号为A29。"),
            ("咨询人是", "青溪周", "，身份证号另附。"),
            ("门诊记录：患者", "天蓝林", "，配药员已签收。"),
            ("客户记录：查询人", "青溪杨", "，身份号证未填。"),
            ("承租方为租客", "青溪章", "，身份证号另附。"),
            ("- 团队负责姓人名：", "夏风林", "\n- 负责人联系电话：另附。"),
            ("接车人是员工号QX-94的", "青溪叶", "，工作电话已登记。"),
            ("订单号为WX208，者", "青山郑", "，性别不详。"),
            ("档案照片里有他的", "张甲", "、2000-01-01及编号。"),
            ("乘客", "青叶李", "，M，年龄待填。"),
        ):
            with self.subTest(role=role):
                self.check(role + person + tail, role + "[姓名]" + tail, person)

    def test_an_existing_hold_is_not_overridden_by_a_role_or_noisy_label(self):
        for text in (
            "经办人培训，联系方式另附。",
            "车主信息已核对。",
            "查验记录，经办人：周明远，分机号为527。",
            "驾驶员更换，联系电话需补充。",
            "工单经办人清泉顾，联系电话已核实。",
            "尊敬的车主林甲，您好！",
            "驾驶员青叶李，M，年龄待填。",
        ):
            for profile in ("cn_dialogue", "cn_dialogue_v2"):
                with self.subTest(text=text, profile=profile), self.assertRaises(ValueError):
                    redact(text, {}, profile=profile)

    def test_repeated_role_suffix_and_field_verb_stay_outside_the_value(self):
        for prefix, value, suffix in (
            ("乘客客叫", "青溪陈", "，联系电话另附。"),
            ("诊疗记录：患儿儿", "晴王", "，出生日期另见附件。"),
            ("随车医师师", "安陈", "，工号已登记。"),
            ("租客客", "晴李", "，身份证号未填。"),
            ("员工全称为", "吴", "，工号为D64。"),
            ("员工全称为", "张燕", "，工号为D64。"),
            ("员工姓名：", "为陈", "，工号另附。"),
            ("医师", "师周", "，工号另附。"),
            ("乘客", "客李", "，联系电话另附。"),
        ):
            with self.subTest(text=prefix, value=value):
                self.check(prefix + value + suffix, prefix + "[姓名]" + suffix, value)
        for phrase in ("乘客工号未填。", "员工全称为主，工号先不写。", "客户档案，记录为空。"):
            with self.subTest(text=phrase):
                self.check(phrase, phrase)

    def test_adjacent_fields_do_not_turn_statuses_and_schedule_words_into_people(self):
        for text in (
            "巡检人员未确认，工号为空。",
            "巡检人员已到店，工号已核对。",
            "缴款人待核实，年龄未知。",
            "维修人员周五到店，工号待定。",
            "维修人员周二下午，工号待定。",
            "巡检人员到齐，联系电话已登记。",
            "随车人员清单，工号见附件。",
            "负责人签收，编号已归档。",
            "接车人同意，电话已记录。",
            "用户分组，工号未填。",
            "客户资料，出生日期缺失。",
            "设备状态正常，编号已登记。",
            "档案照片里有他的车钥匙、2000-01-01以及版本号。",
            "建议检查该车空调系统，车辆编号不变。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_salutations_match_roles_and_independent_right_boundaries(self):
        for head, name, tail in (
            ("尊敬的", "溪林", "2026届毕业生：您好！"),
            ("尊敬的车友", "林甲", "，您好！"),
            ("尊敬的会员", "晴川许", "：您好！"),
            ("亲爱的获奖同学", "芷晴许", "：恭喜您获得本期奖励。"),
            ("同学", "秋叶张", "您好！请查收。"),
            ("亲爱的转学同学学", "文歌陈", "：您好。"),
            ("亲爱的转学同学", "青柳", "：您好！"),
            ("亲爱的转学同学学", "青柳", "：您好！"),
            ("尊敬的的", "亦文朱", "同学：您好！"),
            ("咨询记录：亲爱的校园卡户用", "晨顾", "：您好。"),
            ("各位2026级新生", "小雨梁", "：您好！"),
            ("各位A7级新生", "青溪许", "：您好！"),
            ("尊敬的V2X组员工", "晓周", "，您好！"),
            ("尊敬的试验中心员工", "晴溪任", "，您的接送班车已安排。"),
            ("尊敬的者患", "竹兰黄", "，您在门诊的登记已确认。"),
            ("尊敬患者", "夏叶朱", "，您已完成登记。"),
            ("有位应聘试车岗位的", "翠章", "先生/女士吗？"),
            ("親愛的員工", "夏葉鄭", "，您好！"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)

    def test_possessives_need_a_specific_subject_or_reservation(self):
        for head, name, tail in (
            ("邮件主题：关于", "芷青杨", "的求职材料。"),
            ("关于", "晓涛王", "的兼职设计岗位申请。"),
            ("关于", "冬陈", "的保养预约确认。"),
            ("通知里写的是“", "娟叶", "的下周三上午十点开庭已调整”。"),
            ("短信上写着“", "月陈", "的明天下午两点交车改为周五”。"),
            ("订单号X9382下的", "明月陈", "的预订已取消。"),
            ("订单号X9382下的", "明月陈", "预的订已取消。"),
            ("交车记录：乘客", "夕阳任", "预订了周五的试驾。"),
            ("租客", "溪杜", "额外租赁停车位。"),
            ("同车的客人", "芷兰唐", "将于明天办理退房。"),
            ("接待的客人", "青溪郁", "于将明天办理入住。"),
            ("提醒员工", "晴云苏", "提交了自己的员工编号。"),
            ("提醒顾客", "安宁阚", "的午餐预订已确认。"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)

    def test_no_reversed_surname_guess_without_a_person_cue(self):
        for text in (
            "暖风林已开启，天窗右侧有异响。",
            "外环路负责施工。晴溪任一车道均可通行。",
            "关于变速箱的维修方案。",
            "关于时间表的调整。",
            "关于本周的保养预约。",
            "关于周五上午的试驾预约。",
            "关于明早十点的维修预约。",
            "关于明晨的交车预约。",
            "关于高合的保养预约。",
            "关于哈弗的试驾预约。",
            "关于左前轮的维修预约。",
            "关于丰田的保养预约。",
            "关于下周的试驾安排。",
            "关于今天的预约提醒。",
            "尊敬的员工：您好！",
            "亲爱的各位车友，您好！",
            "亲爱的新同学：您好。",
            "尊敬的维修人员，您好。",
            "同学们您好，车辆已到站。",
            "工单查询：已取消的预订。",
            "客户投诉保养预约失败。",
            "员工名单，您的审批已完成。",
            "车辆编号为AX74，颜色浅蓝，性别未填。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_vehicle_notices_and_staff_handoffs_preserve_local_spelling(self):
        for head, name, tail in (
            ("", "黃清河", "君您好，您的車輛已完成檢修。"),
            ("回訪通知：", "張明川", "君您好，您的車輛已到站。"),
            ("親愛的", "鄭曉雨", "，您的車輛已完成年檢。"),
            ("承辦人 ", "劉曉舟", " 分機 823。"),
            ("查验记录，承办人：", "周明远", "，分机号为527。"),
            ("维修组请假：", "李甲", "（事假半天）"),
            ("班车登记：学生", "陈乙", "这周缺课两次。"),
            ("家長", "張乙", "已繳費。"),
            ("转运记录：病患", "周丙", "於今日上午回診。"),
            ("接车记录：乘客", "赵甲", "今天下午复诊。"),
            ("维护工具的 PR 等", "林甲", " review 完再合。"),
            ("維修記錄 handover 給", "劉甲", "了，他明天值班。"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        self.check("出席：許甲、陳乙", "出席：[姓名]、[姓名]", "許甲", "陳乙")
        self.check("記錄：高甲　主席：陳乙", "記錄：[姓名]　主席：[姓名]", "高甲", "陳乙")

    def test_departments_cars_and_status_descriptions_are_not_addressees(self):
        for text in (
            "親愛的客戶，您的車輛已送修。",
            "尊敬的車主您好，請留意保養通知。",
            "君您好，您的車輛已到站。",
            "长安君您好，车辆已到站。",
            "维修部君您好，系统已恢复。",
            "出席：高压组、车队",
            "出席：运营组、安保组",
            "记录：正常 主席：缺席",
            "承办人暂缺，分机号为523。",
            "请假：周五（事假半天）",
            "家长今天已缴费。",
            "学生本周一这周缺课。",
            "等待平台 review 通过。",
            "handover 给车队了，他们稍后回电。",
            "客户查询这周缺课次数。",
            "乘客今天上午回诊。",
            "乘客座椅今天下午复诊。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_contact_queries_require_a_customer_title_or_a_paired_record(self):
        for head, name, tail in (
            ("您好，请问是", "青禾林", "先生吗？"),
            ("尊敬的", "竹叶高", "女士，您的工单已受理。"),
            ("亲爱的", "亦文朱", "同学：你好！"),
            ("确认一下客户", "青舟柳", "的联系方式。"),
            ("资料：咨询人", "青山张", "，账号已核实。"),
            ("登记入住人", "清雅沈", "，出生日期另附。"),
            ("登记：用户 ", "春溪顾", "，联系邮箱待确认。"),
            ("付款租客", "溪林", "，纳税人识别号另附。"),
            ("授权书：我", "明溪张", "授权银行核对信息。"),
            ("售后回访：你好，我是", "青山丁", "，今年34岁。"),
            ("我预留的账户名是", "小禾李", "，绑定手机号未变。"),
            ("记录：患者", "静顾", "，M，出生日期另附。"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        for message in (
            "请问是售后先生吗？",
            "请问是员工本人吗？",
            "请问是保养先生效，还是维修先生效？",
            "请问是周五先生效吗？",
            "查询客户自己的联系方式。",
            "用户登录，联系邮箱已更新。",
            "咨询人更换，账号需要同步更新。",
            "我同意授权银行查阅文件。",
            "我预留的账户名是公司，绑定手机号未变。",
            "我是销售，今年34岁。",
        ):
            with self.subTest(message=message):
                self.check(message, message)

    def test_repeated_label_characters_stay_outside_the_sensitive_span(self):
        for head, name, tail in (
            ("尊敬的的", "陈晴林", "先生，您好！"),
            ("您好，请问是是", "亦文朱", "女士吗？"),
            ("接诊患者者", "清溪林", "，M，出生日期另附。"),
            ("客人人", "晴舟柳", "的账号未变。"),
            ("顾客名姓", "溪林", "，出生日期另附。"),
            ("各位本期新生生", "溪周", "：您好！"),
            ("交接给员工号EX782的的", "溪周", "，联系电话已核实。"),
            ("预约号WX87下的", "陈晴", "的预预订已取消。"),
            ("我是男", "秦甲乙", "，今年24岁。"),
        ):
            with self.subTest(head=head):
                self.check(head + name + tail, head + "[姓名]" + tail, name)

    def test_standalone_short_names_in_handover_and_quoted_speech(self):
        for head, name, tail in (
            ("跟 ", "晴禾", " 讨论过，这次先检查线束。"),
            ("已經跟 ", "芷安", " 確認過，請安排交車。"),
            ("联系一下 ", "晨羽", "，跟他说车辆已到。"),
            ("我再找 ", "清竹", " 一起核对工单。"),
            ("麻烦 ", "晓舟", " 帮忙回访。"),
            ("请让 ", "青溪", " 跟进这张工单。"),
            ("交给 ", "清竹", " 核实一下记录。"),
            ("麻煩 ", "晨羽", " 跟進進度。"),
            ("请 ", "小溪", " 跟进维修。"),
            ("客户回复：", "晴禾", " 说她明天来取车。"),
            ("", "安晴", " 问一下那台车的维修记录。"),
            ("", "晴禾", " 刚刚在工作群说要过来。"),
            ("疑似接触不良。", "青溪", " 帮忙复查了接口。"),
            ("這個是 ", "芷晴", " 上次值班時發現的。"),
            ("试车方案是 ", "清竹", " 负责的。"),
            ("这部分是 ", "春和", " 整理的，请核对。"),
            ("帮我问一下 ", "小溪", " 那个零件什么时候到。"),
            ("我确认一下 ", "晨羽", " 昨天开的那张维修单。"),
            ("昨天 ", "秋月", " 說他在檢修車機。"),
            ("值班同事 ", "清竹", " 这周负责回访。"),
            ("", "小乔", " 传讯息说车机再次重启。"),
            ("请联系　", "芷晴", "　处理工单。"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        self.check(
            "先跟 晴禾 核对，再请 晓舟 帮忙。",
            "先跟 [姓名] 核对，再请 [姓名] 帮忙。",
            "晴禾",
            "晓舟",
        )

    def test_greetings_and_software_vocabulary_do_not_create_people_or_plates(self):
        for text in (
            "大家好 下周会有临时会议，留意安排。",
            "各位好 这周负责售后工作的是新同事。",
            "早上好 帮忙看一下工单进度。",
            "同事们 已经处理好的工单再核实一次。",
            "请问，方便的话帮忙验证一下吗？",
            "工单已回复，方便的話幫忙確認一下。",
            "这次需要更新 schema，稍后核对日志。",
        ):
            with self.subTest(text=text):
                self.check(text, text)
        for text in ("更新 SCHEMA。", "牌照更新 schema。", "新 schema。"):
            with self.subTest(text=text):
                self.assertIn("[号牌]", current(text)[0])
        self.check("大家好，跟 晓舟 核对过了。", "大家好，跟 [姓名] 核对过了。", "晓舟")

    def test_latin_names_require_personal_cues_in_chinese_service_notes(self):
        for head, name, tail in (
            ("麻烦 ", "Casey", " 帮忙核实交车时间。"),
            ("我已经请 ", "Morgan", " 接手回访。"),
            ("跟 ", "Carmen", " 讨论过车机问题。"),
            ("", "Riley", " 说今天会到店。"),
            ("同事 ", "Nolan", " 负责这单，稍后回电。"),
            ("已经交给 ", "Tina", " 跟进。"),
            ("回访后，", "Nora", " 表示会重新提交。"),
            ("夜班技师 ", "Robin", " 来电，已确认故障。"),
            ("帮我问一下 ", "Alex", " 那个取车时间。"),
            ("", "Julian Park", " 已经回复客户了。"),
            ("嗨", "Elena", "，你昨天说几点交车？"),
            ("", "Tracy", " 上次说她要开回门店。"),
            ("我已经汇报给 ", "Abel", " 了。"),
        ):
            with self.subTest(name=name, tail=tail):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        for phrase in (
            "请 Windows 帮忙诊断。",
            "请 Siri 帮忙打开车窗。",
            "跟 Android 一起测试。",
            "请 Alexa 播放音乐。",
            "请 Alice.exe 帮忙检查。",
            "问一下 CarPlay 那个版本号。",
            "跟 Google Maps 一起测试。",
            "请 Google Assistant 帮忙打开车灯。",
            "车机 Tesla 系统有更新。",
            "请转交给 Service Desk 确认。",
            "Engine: 正常，Status: ready。",
            "Jira 昨天回报故障，系统已处理。",
            "请把工单交给 Support 跟进。",
            "跟 Riley_dev 讨论过。",
            "跟 Riley-qa 讨论过。",
            "跟 MyPlugin 讨论过。",
        ):
            with self.subTest(phrase=phrase):
                self.check(phrase, phrase)
        self.check("联系 Casey@example.invalid", "联系 [邮箱]", "Casey@example.invalid")

    def test_separated_words_need_a_person_context_and_must_not_mask_car_terms(self):
        for text in (
            "跟 系统 确认过，版本一致。",
            "请让 客服 跟进这张工单。",
            "交给 售后 跟进吧。",
            "交给 业务组 核实一下。",
            "让 他们 跟进进度。",
            "请让 车机 播放音乐。",
            "跟 设备 一起测试。",
            "我确认一下 车辆 的型号。",
            "帮我看一下 电池 那个告警。",
            "车机 提示无法联网。",
            "软件 说明文档在这里。",
            "车机 说话声音太小。",
            "车灯 问题又出现了。",
            "通讯 已经重新连接。",
            "早上 刚刚换了电池。",
            "消息 是从客服那里发来的。",
            "今天 下午 请安排取车。",
            "明天 会接手这项任务。",
            "用户 说她明天来取车。",
            "维修 进度 正在处理。",
            "电话 那个分机没人接。",
            "新车 上次检查过了。",
            "显示 这周 正在处理。",
            "昨天 客服 说电话坏了。",
            "这是 测试 负责的模块。",
            "确认一下 上周 那张工单。",
            "跟 之前 对过的数据一致。",
            "跟 供应商 讨论过了。",
            "请 技师 帮忙取件。",
            "请 检修 帮助系统。",
            "小度 请给我打开车灯。",
            "路试 模式 记录开始。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_staff_assignments_need_an_explicit_role_or_action(self):
        for head, name, tail in (
            ("工单 assignee 是 ", "宁舟", "，状态已更新。"),
            ("车机复测，owner 填 ", "晓舟", "。"),
            ("值班名单里，owner 設成 ", "芷安", "，已通知。"),
            ("", "晓舟", " 给我的那个记录要复查。"),
            ("跟上次 ", "芷安", " 修的那台车一样。"),
            ("任务里 ", "晓舟", " 已经在跟进了。"),
            ("幫我確認一下 ", "思禾", " 有沒有拿到資料。"),
            ("把车机故障单给 ", "青溪", " 跟进一下。"),
        ):
            with self.subTest(head=head):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        for text in (
            "您好，我是 负责您这次接车的同事。",
            "应聘者 回复后续问题。",
            "工单 owner 是 后台，暂未分配。",
            "任务 assignee 是 待定。",
            "车机 问题处理记录。",
            "确认一下 故障 那个截图。",
            "工单 反馈时间不对。",
            "空调 反馈异常。",
            "产品 文档 回复格式说明。",
            "车辆 这周要做保养。",
            "先把工单给 一线 处理。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_tower_suffixes_keep_apartment_numbers_but_not_delivery_actions(self):
        for head, place, tail in (
            ("我刚去", "青石 街B座", "送配件。"),
            ("我刚 去去", "青石街C座", "送材料。"),
            ("我在邮件里写明了件地是址", "青石路A座B座室", "，请查收。"),
            ("我在邮件里写明了收货地址是", "青石路D座", "，次日取件。"),
            ("配送地址", "云岭县青 石街石桥路C座D座", "，请签收。"),
            ("配送地址", "春明路B座 D 室", "，请签收。"),
            ("住地址址", "晴川街A座B座号", "，请送车。"),
            ("配送地址", "晴川街A座单元Apt 204", "，车钥匙已寄出。"),
            ("配送地址", "晴川街A座单元APT. 204室", "，车钥匙已寄出。"),
            ("住址为", "晴川街A座B座室", "，请确认。"),
            ("办公地点位于", "模拟市青石路Ａ座2座", "，次日上门。"),
            ("收货地址在", "青石路A座座B座", "，请先联系。"),
            ("售后点地位于", "青石路A座", "，请告知客户。"),
            ("地点为", "演示县青石街A座B座号", "，明天送货。"),
        ):
            with self.subTest(head=head):
                self.check(head + place + tail, head + "[地址]" + tail, place)

    def test_a_declared_surname_is_separate_from_a_subsequent_full_name(self):
        for head, name, tail in (
            ("我姓", "陈", "，请回电。"),
            ("她姓", "劉", "。"),
            ("客户姓", "司马", "，稍后到。"),
            ("本人姓", "周", "，周末到。"),
            ("他姓", "程", "，程总。"),
            ("我姓", "钱", "，钱不够。"),
        ):
            with self.subTest(name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        self.check("我姓秦，秦青。", "我姓[姓名]，[姓名]。", "秦", "秦青")
        self.check(
            "客服：請問怎麼稱呼？\n客戶：我姓許，張小秦。",
            "客服：請問怎麼稱呼？\n客戶：我姓[姓名]，[姓名]。",
            "許",
            "張小秦",
        )
        for text in ("请问他姓什么？", "请问您贵姓？", "她姓氏不详。", "我姓王吗？"):
            self.check(text, text)
        self.assertEqual(redact("我姓陈。", {}, profile="cn_dialogue")[0], "我姓陈。")

    def test_residential_emphasis_and_detached_apartment_in_source_coordinates(self):
        for head, site, bridge, room, tail in (
            ("我们住在**", "演示区云杉路附近的紫竹小区", "，具体是", "3号楼2单元402室", "**。"),
            ("住在__", "松林小区", "__，楼号是", "三号楼", "。"),
            ("收貨地址已為您登記：**", "東城區青石路松林小區", "**，具體是**", "B棟305室", "**。"),
        ):
            with self.subTest(site=site):
                self.check(
                    head + site + bridge + room + tail,
                    head + "[地址]" + bridge + "[地址]" + tail,
                    site,
                    room,
                )
        for head, site, tail in (
            ("住在__", "松柏区静安路19弄", "__。"),
            ("收货地址已登记：**", "松林小区A栋103室", "**。"),
            ("地址已为您登记：**", "云影区青石路27弄（紫竹小区）3号楼201室", "**。"),
            ("上门地址已登记为", "松柏路清泉小区", "北门，请提前电话联系。"),
        ):
            with self.subTest(head=head):
                self.check(head + site + tail, head + "[地址]" + tail, site)
        for text in (
            "我住在这个小区。",
            "住在**小区门口**。",
            "住在**设备区音乐小区**。",
            "收货地址已登记，具体是开机后黑屏。",
            "路过松林小区，请开启车灯。",
        ):
            self.check(text, text)
        self.check(
            "我住在**南城区清泉路桂花小区**，电话13800000000。",
            "我住在**[地址]**，电话[电话]。",
            "南城区清泉路桂花小区",
            "13800000000",
        )

    def test_two_empty_questions_must_not_release_an_actual_value(self):
        for text in (
            "这家店地址是和电话是？",
            "取车点地址是什么呢》附近还有哪些充电站？",
            "地址是在哪里」周边有没有停车场？",
        ):
            self.check(text, text)
        self.check("地址是和田路8号。", "地址是[地址]。", "和田路8号")
        self.check(
            "地址是什么呢》附近有青松路99号吗？",
            "地址是[地址]？",
            "什么呢》附近有青松路99号吗",
        )

    def test_an_address_question_is_not_itself_a_destination(self):
        for text in (
            "请问维修点的地址是哪里？",
            "取车点是在哪儿呀，能再发一下吗？",
            "请问地址是在哪里啊？",
            "酒店的地址是什么，能说具体点吗？",
            "那上门地址是多少呢？",
            "地址是在哪裡？",
            "地址是啥啊？",
            "地址是哪里",
        ):
            with self.subTest(text=text):
                self.check(text, text)
                self.assertFalse(residuals(text, {}, profile="cn_dialogue_v2"))
        self.check(
            "服务点地址是哪里？地址是清河路8号，送到前请联系。",
            "服务点地址是哪里？地址是[地址]，送到前请联系。",
            "清河路8号",
        )
        for value in ("哪吒路8号", "哪里路12号", "什么街10号", "在哪里小区A座"):
            self.check("地址是" + value + "？", "地址是[地址]？", value)
        self.assertEqual(
            redact("地址是哪里？", {"哪里": "address"}, profile="cn_dialogue_v2")[0],
            "地址是[地址]？",
        )
        self.assertEqual(
            redact("地址是哪里？", {}, profile="cn_dialogue")[0],
            "地址是[地址]？",
        )
        self.assertIn("address", residuals("地址是哪里路12号？", {}, profile="cn_dialogue_v2"))

    def test_explicit_destination_requires_physical_address_structure(self):
        for head, place, tail in (
            ("收货地址在", "模拟镇示例村", "。"),
            ("上门地址在", "模拟区青石胡同甲8号", "，客户会签收。"),
            ("取车地点在", "演示市模拟县样例乡青石村", "，安排回访。"),
            ("详细地址在", "示例区秋叶街乙31号院东门", "。"),
            ("请寄到", "演示市模拟县青石路甲12号楼3层", "，请先联系。"),
            ("我住在", "青石胡同8号", "。"),
        ):
            with self.subTest(head=head):
                self.check(head + place + tail, head + "[地址]" + tail, place)
        for text in (
            "我们路过翠谷村，拍摄了路况。",
            "在青石路右转，后视镜有异响。",
            "目的地址在内存区。",
            "交车地点在市区吗？",
            "送到车间。",
            "车辆的地址在数据库里。",
            "请把送货地址在系统中更新。",
            "设备地址在虚拟通道3号。",
            "高速公路A座椅调节失灵。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_technical_compounds_do_not_make_a_plate_from_the_modifier_new(self):
        for text in (
            "版本新增一个新 feature flag，重启后生效。",
            "这个新 feature branch 需要复查。",
            "请核对最新 commit hash 后再检修。",
            "請把最新 commit rebase 到主分支。",
            "那先把那个更新 revert 掉。",
        ):
            with self.subTest(text=text):
                self.check(text, text)
                self.assertFalse(residuals(text, {}, profile="cn_dialogue_v2"))
                self.assertIn("plate", residuals(text, {}))
                self.assertIn("[号牌]", redact(text, {}, profile="cn_dialogue")[0])
        self.check(
            "查看最新 commit message，现场是京A12345。",
            "查看最新 commit message，现场是[号牌]。",
            "京A12345",
        )

    def test_lowercase_spacing_never_exempts_an_actual_or_labelled_plate(self):
        for text in (
            "最新 新A12345",
            "最新 A12345",
            "最新 a12345",
            "最新 abcdef",
            "最新 COMMIT hash",
            "最新 feature",
            "一个新 feature flag99",
            "车牌号是最新 commit hash",
            "最新 commit hash，号牌请核对。",
            "这辆车是新 commit",
        ):
            with self.subTest(text=text):
                self.assertIn("[号牌]", current(text)[0])
                self.assertIn("plate", residuals(text, {}, profile="cn_dialogue_v2"))
        with self.assertRaises(ValueError):
            current("最新 feature2 flag")
        text = "最新 commit hash"
        for plate in ("新 commit", "新COMMIT"):
            with self.subTest(plate=plate):
                self.assertIn("[号牌]", redact(text, {plate: "plate"}, profile="cn_dialogue_v2")[0])
                self.assertIn("plate", residuals(text, {plate: "plate"}, profile="cn_dialogue_v2"))
        self.assertIn("[号牌]", current(text, manual=[(1, 9, "plate")])[0])
        self.assertIn("[号牌]", current("更新一个新 feature flag，实车新A12345。")[0])

    def test_label_noise_and_sign_off_are_local_to_the_field(self):
        for head, name, tail in (
            ("参保 人", "青禾杜", "，预留联系电话待补。"),
            ("取货货人", "宁溪方", "，绑定手机号已更新。"),
            ("接车人", "青禾林", "，联系 电话另附。"),
            ("申请人人", "晴禾沈", "，员工工 号另附。"),
            ("巡检人员", "晴禾林", "，工工号为WX-09。"),
            ("资料已核对。询咨人", "青山许", "，号账另附。"),
            ("记录：委托人", "亦文唐", "，身份证复印件已收。"),
            ("承租人", "静顾", "，定绑手机号已更新。"),
            ("服务公司员工", "晓舟杨", "，您的年检材料已收到。"),
            ("接车通知：乘客 ", "清禾徐", "预定了明天的试车。"),
            ("预约的顾客", "静云季", "的试驾订预已经确认。"),
            ("技师签名： ", "晓禾林", "。"),
            ("检验员 签名：", "秋月王", ""),
            ("您好，我是负责您", "青山周", "女士车辆保养的技师。"),
            ("回访通知：亲爱的员 工", "清禾徐", "，您好！"),
        ):
            with self.subTest(head=head):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        for text in (
            "签名：校验成功。",
            "软件签名：更新完毕。",
            "数字签名：东方系统",
            "检验员 签名：待核对。",
            "技师签名：服务部。",
            "申请人培训，工工号已发放。",
            "取货人到店，联系 电话已核实。",
            "参保 人更换，预留联系电话变更。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_voice_commands_normalize_spacing_and_vehicle_controls_only_when_complete(self):
        for text in (
            "　欧丽请说话。  ",
            "你好，欧丽请给我做杯咖啡。",
            "喂，欧丽给我打开车窗。",
            "欧丽给我把音量调低一点。",
            "欧丽请帮忙把空调调到23度。",
            "欧丽给我打开前排阅读灯",
            "欧丽给我关一下车窗",
            "歐麗請給我打開車燈！",
            "奧利請幫忙關閉空調。",
            "小度 请把音量调大一点。",
            "欧丽给我再来杯咖啡。",
        ):
            with self.subTest(text=text):
                self.check(text, text)
        for text in (
            "欧丽给我关一下车窗，记得回电。",
            "客户欧丽请帮忙把空调调到23度。",
            "早班欧丽给我打开前排阅读灯。",
            "欧丽给我开车。",
            "欧丽给我打开客户信息。",
            "欧丽给我打开工单。",
            "欧丽给我把打印件放到车里。",
            "欧丽请给我做杯咖啡，然后等我来取车。",
        ):
            with self.subTest(text=text):
                self.check(text, text.replace("欧丽", "[姓名]"), "欧丽")

    def test_script_variants_cannot_override_a_known_wake_word_name(self):
        for alias, known in (("歐麗", "欧丽"), ("欧丽", "歐麗"), ("奧利", "奥利")):
            text = "你好，" + alias + "请给我做杯咖啡。"
            evidence = []
            result = redact(
                text, {known: "owner_name"}, profile="cn_dialogue_v2", evidence=evidence
            )
            self.assertEqual(result[0], "你好，[姓名]请给我做杯咖啡。")
            self.assertEqual([(e["start"], e["end"]) for e in evidence], [(3, 5)])
