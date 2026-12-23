# 路测图片与视频脱敏

通过本机 CPU 运行 YuNet 人脸检测和 LPD-YuNet 车牌检测，不读出车牌字符，不判断人员身份。只接受已获准处理的前视画面。工具生成受限复核副本，禁止通过工单接口导出。

## 准备模型

使用 Python 3.11 或 3.12 的独立环境。在仓库根目录按 [README](../README.md) 安装 `.[media]` 和权重。`models --fetch` 是唯一主动下载模型的命令。已有文件若不符合指定大小或 SHA-256，会停止且不覆盖。

需要离线安装时，在系统、架构和 Python 版本一致的联网机器上执行以下命令。核对实际分发的二进制包与[许可清单](media-notices.md)。

```sh
python3 -m pip wheel '.[media]' --wheel-dir wheelhouse
python3 -m vdc models --fetch --models offline-models
```

将两个目录转至离线机器，在独立 Python 环境中执行。也可在仓库根目录使用默认模型位置 `.tools/models/`。

```sh
python3 -m pip install --no-index --find-links wheelhouse 'vdc-toolkit[media]'
python3 -m vdc models --models offline-models
python3 -m vdc run data/road/job.json --work-dir work --models offline-models
python3 -m vdc verify work/J01
```

## 准备任务

假设 `data/road/` 内包含 `job.json` 和 `input/front.mp4`。以下为虚构的内部复核示例。使用前核实处理权限，替换编号和来源。`processing_authorized` 必须由操作者按实际授权确认。

```json
{
  "job_id": "J01",
  "purpose": "lane_change_review",
  "processing_authorized": true,
  "recipient": "internal-review",
  "authorization_ref": "AUTH-01",
  "source_batch": "B01",
  "jurisdictions": ["CN"],
  "assessment_mode": "internal_review",
  "scene": "product_test",
  "item": "test_video",
  "inputs": [
    {"asset_id": "V01", "type": "video", "path": "input/front.mp4"}
  ],
  "retain": ["front_video", "relative_time"]
}
```

图片可复制上面的清单，把对应字段换成以下内容。每份清单可列出多份同类影像，单个原件异常就暂停整批。相对路径不能越过清单目录或经过符号链接。编号使用字母、数字、短横线和下划线，以字母或数字开头，最长 64 字符，避免写入原车牌、姓名或 VIN。

```json
{
  "job_id": "J02",
  "item": "test_picture",
  "inputs": [
    {"asset_id": "P01", "type": "image", "path": "input/front.jpg"},
    {"asset_id": "P02", "type": "image", "path": "input/side-of-road.png"}
  ],
  "retain": ["front_image"]
}
```

| 对象 | 输入条件 | 内部候选副本 |
| --- | --- | --- |
| 图片 | 单帧 JPEG、PNG，最多 4000 万像素，按 EXIF 方向还原。透明部分先合成到白底 | 重新生成 RGB PNG，不继承 EXIF、缩略图及文本块 |
| 视频 | MP4、MOV、AVI、MKV 容器，单路视频，固定帧率、尺寸和方向，宽高为偶数，解码器支持相应编码 | 仅从处理后的像素新编码无声 MP4，按源帧顺序、尺寸和帧率重新生成时间线。无原声、字幕、章节、定位轨、封面或源标签 |

宽或高不足 32 像素、旋转不明、时序异常、可变帧率、双路视频、缺少可靠时间戳或解码失败时中止。容器没有可信帧数和时长时，完整解码仍无法独立证明源文件尾部没有缺失。必须保留原声、绝对时标或原有多路同步关系的任务不在当前支持范围内。

## 检测、遮盖与复查

1. **定位。** 每帧执行两类检测。人脸默认阈值 0.65，车牌默认 0.50。车牌使用 320×240 输入，从四角点恢复原图外接框。去重使用同类矩形的交并比。先检查扩边和裁剪前的坐标。车牌建议框的面积大于检测窗口，或同时越过窗口两条相对边时，记入 `oversized_proposals` 并留给人工核查，不据此自动遮盖。真实车牌近景也可能触发，需查原件并手工补框。
2. **扩边。** 各边按目标宽或高的 20% 向外扩展，至少 4 像素，裁至画面内。视频再向外对齐至 16 像素块。人工补框也执行扩边。记录原始目标框和最终黑色填充区域。过度遮挡可能影响车道线、信号灯或车辆动作判断。
3. **断检。** 相邻两侧帧存在重叠的同类目标时，对照中间帧实际遮盖区与估算的中间位置。覆盖不足时提示补框，建议框取前后两个框的外接矩形。默认只提示单帧断检。跨帧辅助遮盖需显式开启。
4. **回读。** 从磁盘重新解码输出，核对尺寸、帧率、帧数、通道和已遮区域。图片要求纯黑。视频有损编码允许各颜色通道最大值为 32，这是内部回归检查值。用同一对模型再检测每帧，疑似残留或断检会暂停复核放行。同一模型也可能重复漏检。

### 两个独立的可选参数

```sh
python3 -m vdc run data/road/job.json --work-dir work --detail --bridge 4
```

- `--detail` 仍会先跑整帧。宽高均不超过 800×600 时多做一轮全图增强。更大画面增加重叠窗口。辅助视图依据灰度梯度尝试沿主方向锐化，或拉伸对比度。人脸辅助输入最多放大到 1.6 倍，长边不超过 1280 像素。增强只用于找框，遮盖始终基于原始画面。去重时优先保留整帧结果。`findings.jsonl` 中的 `pass` 区分 `full` 和 `detail`。增强模式耗时更长，不保证每种场景都获益。
- `--bridge N` 仅对视频生效。默认 0 表示关闭。1 至 6 表示可尝试补齐的最长连续断检帧数。程序按类别、尺寸和位移在真实检测框之间寻找唯一对应关系。若间隔超过一帧或两侧框没有交集，还须有相邻检测支持移动方向。位置按帧号线性插值，写入黑色遮盖，`origin=gap` 记录来源，`anchors` 记录两端帧号。临时补框不参与后续匹配、模型检出统计或原件像素初判。
- 推算框需要人工确认，保留在 `gap_hints` 中，任务暂停。不得用前一帧位置无限延长。两端缺少可靠检测、存在多个候选、整段未检出时不会自动补齐。镜头切换、目标交叉及突然加速可能造成错误对应。对原件逐帧核对后，再按[复核页说明](review.md)补框和重跑。
- `--face-score` 和 `--plate-score` 的取值在 0 与 1 之间。模型、置信阈值、增强模式或程序版本变化会重新检测。单独修改补框上限或人工框时，在原件摘要及已保存的检测证据一致的情况下，可以复用原件扫描。

## 定位问题与人工补框

通过 `verify` 获取当前 `digest`。进入 `work/J01/<digest>/`，先看 `report.md`，再对照以下记录逐帧复核。

| 文件 | 复核方法 |
| --- | --- |
| `inventory.jsonl`、`coverage.jsonl` | 按素材编号取得源摘要、显示尺寸、帧序号、时间戳、时间基准与相对秒数 |
| `issues.jsonl` | `gap` 为待补的断检提示，`assisted_gap` 为已临时补框，`count_drop` 为模型检出数下降，`possible_residual` 为复检命中，`no_mask` 为未执行遮盖，`oversized_proposal` 为异常大框。一个画面可能有多项提示 |
| `findings.jsonl`、`actions.jsonl` | 对照检测器原框、分数、人工补框、实际填色矩形和断检建议。视频帧号从 0 起，图片固定为第 0 帧 |
| `candidate/V01.mp4`、`rechecks.jsonl` | 在实际成片核实遮盖和误遮。另查原件中整段无检测、画面叠字、地址、坐标、倒影及小目标 |

优先用 `python3 -m vdc preview work/J01 --asset-id V01` 生成[本地离线复核页](review.md)。检出数量下降时，按人脸、车牌分别记录下降前的数量和当前数量，直到恢复或满 12 帧。此提示也可能来自目标出画或误检消失。它不代表已经确认漏遮，不会自动加框。报告每类最多列出前 8 个区间，完整提示见 `issues.jsonl`。

也可以直接编辑任务清单的副本。假设确认第 126 帧需要加一个车牌框，将下列字段加入新清单。原件摘要取自 `inventory.jsonl`。帧号含首尾，矩形依次为左、上、右、下，含左上边界，不含右下边界，单位为还原方向后的像素。跨帧补框使用固定矩形，目标移动时应逐帧核对位置。

```json
{
  "corrections": [
    {
      "asset_id": "V01",
      "source_sha256": "换成原文件的64位SHA-256",
      "first_frame": 126, "last_frame": 126,
      "kind": "plate", "box": [820, 410, 900, 430]
    }
  ]
}
```

`kind` 可为 `face`、`plate`、`text` 或 `other`。后两类仅支持手工补框。保持原配置重新执行 `run`。源摘要、素材顺序、程序与模型设置不变，且上次检测记录通过校验时，复用原件检测结果。根据补框从原件重做遮盖、编码、回读和规则核对，旧版结果不能代替新版复核。

## 规则与使用限制

- `internal_review` 默认只做技术处理。附带 `rule_facts` 或指定 `outbound_simulation` 时，对中国场景调用本地 OPA。研发设计中的产品测试使用 `product_test` 与 `test_video` 或 `test_picture`。联网运行中的车路感知使用 `perception` 与 `camera_video` 或 `camera_picture`。其他地区暂停并转专项核实。
- 原件按扩边前的人脸、号牌自动框和已确认的同类人工框提取最大短边作为命中线索。检测到较小目标不能排除其他大目标。副本另行检测，不继承原件像素结论。来源规模等事实保留。缺少可核实的像素或来源证据时，保留补证问题，不能把未检出当成零。详见[规则说明](policy.md)。
- 当前未覆盖国际车牌泛化验证、字幕或叠字自动识别、语音脱敏、地理信息保密处理及大规模视频处理。画面涂黑与删除音轨均无法单独证明整批资料可对外提供。
