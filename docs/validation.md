# 离线功能验证记录

本记录对应 0.4.0 版。验证针对可复现的合成场景。没有读取公司工单、车辆轨迹或实际路测视频。

## 验证结论

- **工单**。在独立 Python 3.12 环境从 wheel 安装基础包，生成 1,000 辆车、2,000 张工单、3,000 条故障。核实车辆关联、故障条数、已知原值回查、两个模拟角色的复核及导出摘要。导出目录只含三张候选表和一份清单。代号映射仍可回查。
- **规则**。调用本机 OPA 1.x，分别核对原件与候选副本。测试包含 15 与 16 像素号牌、缺项、人工补框改变初判、来源规模保留、车辆台账去重与规则异常。口径见[规则说明](policy.md)。
- **影像**。两类模型在单张组合图片和 12 帧移动测试片中均检出预设目标。扩大到含小目标、遮挡和模糊的合成短片后，两个模式都出现整段漏遮。两个任务均停在 `HOLD`，当前结果只用于复核。
- **专项**。点云裁剪、行程聚合和 MCAP 消息清点仅验证内置合成案例。详见[验证范围](labs.md)。

## 影像对照

在同一台 Intel Mac 上使用 Python 3.11.4、OpenCV 4.11.0、NumPy 1.26.4、Pillow 13.0.0、PyAV 17.1.0。OpenCV 使用 CPU，线程数设置为 2。检测阈值分别为人脸 0.65、车牌 0.50。对照的两个模式均使用相同的两个模型。

合成短片为 640×384、每秒 12 帧。4 档尺寸分别与正常、压暗、提亮、局部遮挡、水平模糊组合，每种组合 12 帧，每帧含一张人脸和一块车牌。另有 24 帧纯色对照，共 264 帧。所有变体来自同一张人脸照片和一种中国号牌图样。根据预先定义的人脸位置与号牌图样边界同步变换真值坐标。指标不具有独立道路样本的代表性。

| 模式 | 目标 | 匹配目标帧 / 240 | 完整遮盖帧 / 240 | 小目标匹配 | 未匹配框 | 从未检出的轨迹 / 20 | 最长连续漏遮 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 整帧 | 人脸 | 161 | 161 | 52 / 120 | 0 | 2 | 12 帧 |
| 整帧 | 车牌 | 196 | 196 | 44 / 60 | 0 | 2 | 12 帧 |
| 整帧加分块 | 人脸 | 214 | 214 | 94 / 120 | 6 | 1 | 12 帧 |
| 整帧加分块 | 车牌 | 196 | 196 | 44 / 60 | 1 | 2 | 12 帧 |

分块模式额外匹配 53 个人脸目标帧，同时增加未匹配框。车牌匹配数不变。两种模式都未能消除长达 1 秒的连续漏遮。逐帧回读两份 MP4 后，另以真值区域所有通道不超过 32 为检查条件，计数与表中完整遮盖帧数一致。在其他画面中，暗色像素本身不能证明经过处理。

单次本机计时中，整帧模式用时 14.857 秒，约 17.77 帧/秒。分块模式用时 82.212 秒，约 3.21 帧/秒。计时从 `run` 开始，包含加载模型、检测、重新解码与遮盖、编码、回读复检和写入记录。不含生成素材、独立真值评测和人工复核。机器负载会影响结果，不用于承诺实时处理能力。

**解读限制**。本次完整遮盖与匹配数量恰好相同。匹配依据检测框交并比，完整遮盖检查遮盖区域是否覆盖全部真值像素。评测单独统计两者。复检使用相同模型，遗漏可能重复出现。未匹配框包含重复检出和定位偏差。定义见[评测口径](media-metrics.md)。

## 复现步骤

模型及依赖见[影像说明](media.md)。运行前分别核实素材权利并取得原始 PNG，按下表重命名后放在本机 `.tools/fixtures/`。程序固定校验两份素材的 SHA-256，素材和模型不随仓库分发。

| 文件 | 原图和来源说明 |
| --- | --- |
| `astro.png` | [scikit-image 0.23.2 原图](https://raw.githubusercontent.com/scikit-image/scikit-image/v0.23.2/skimage/data/astronaut.png) · [素材说明](https://scikit-image.org/docs/0.23.x/api/skimage.data.html#skimage.data.astronaut) |
| `cplate.png` | [号牌示意图原图](https://upload.wikimedia.org/wikipedia/commons/2/2a/China_license_plate-H%C3%BAb%C4%9Bi_%E9%84%82A_47627.png) · [来源及权利说明](https://commons.wikimedia.org/wiki/File:China_license_plate-H%C3%BAb%C4%9Bi_%E9%84%82A_47627.png) |

在仓库根目录运行以下命令。每个 `media-demo` 使用一个不存在的目录。OPA 位于本机 `PATH` 或 `.tools/opa`。

```sh
export PATH="$PWD/.venv/bin:$PWD/.tools:$PATH"
export VDC_MODEL_DIR="$PWD/.tools/models"
export VDC_FIXTURES="$PWD/.tools/fixtures"
python -m unittest discover -v
opa check --strict vdc/policy.rego
python -m vdc media-demo demo/check-standard --fixtures "$VDC_FIXTURES"
python -m vdc media-demo demo/check-detail --fixtures "$VDC_FIXTURES" --detail
python -m vdc verify demo/check-detail/work/media-demo
```

报告在各自的 `work/media-demo/<digest>/report.md`，评测汇总在 `metrics.json`。原件、真值和处理清单位于 `input/`。查看[生成脚本](../vdc/media/demo.py)可以核实真值坐标计算和计时边界。缺少素材、模型、依赖或 OPA 时，先检查测试输出的跳过项。

实际路况、夜间强光、不同国家号牌、多摄像头和跨帧长时间遮挡仍需独立授权样本。工具没有接入企业身份系统，授权记录和人工复核意见仍需在受控流程中核实。
