"""Street, block and door boundaries for home and delivery locations."""

from .dialogue_cases import EMAIL, PHONE, DialogueCase, dialogue


class DestinationTests(DialogueCase):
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
