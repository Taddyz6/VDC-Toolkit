# 影像模块的模型与依赖

本仓库只提供调用代码，预训练权重和第三方二进制文件单独准备。离线使用前，在可联网的环境下载下列文件，核对文件名、大小与 SHA-256 后再转入离线环境。Git LFS 指针是短文本，不能用于推理。

## 模型来源

两个浮点版 ONNX 文件均取自 [OpenCV Zoo 固定提交](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models)。文件摘要已与该提交的 Git LFS 记录核对。

| 下载文件 | 字节数 | SHA-256 |
| --- | ---: | --- |
| [face_detection_yunet_2023mar.onnx](https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/face_detection_yunet_2023mar.onnx) | 232589 | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| [license_plate_detection_lpd_yunet_2023mar.onnx](https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/license_plate_detection_yunet/license_plate_detection_lpd_yunet_2023mar.onnx) | 4146213 | `6d4978a7b6d25514d5e24811b82bfb511d166bdd8ca3b03aa63c1623d4d039c7` |

- **人脸定位。** [YuNet 模型说明](https://github.com/opencv/opencv_zoo/blob/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/README.md)将目录内文件列为 [MIT](https://github.com/opencv/opencv_zoo/blob/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/LICENSE)。随产品复制或分发时保留版权和许可声明。该版模型采用固定输入形状，切换推理引擎或其他版本须重新核对输入和输出。
- **号牌定位。** [LPD-YuNet 模型说明](https://github.com/opencv/opencv_zoo/blob/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/license_plate_detection_yunet/README.md)将目录内文件列为 [Apache-2.0](https://github.com/opencv/opencv_zoo/blob/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/license_plate_detection_yunet/LICENSE)。再分发时附许可并保留适用声明，标注修改，按条款传递适用的 NOTICE。模型使用中国号牌训练，其他地区及特殊样式需要单独验证。

车牌输出的四个顶点和评分计算参照同一版本的 [OpenCV Zoo 解码实现](https://github.com/opencv/opencv_zoo/blob/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/license_plate_detection_yunet/lpd_yunet.py)。本工具对角点取外接矩形，自行处理越界检查、候选去重、画面增强与跨帧提示。

检测结果仅用于定位遮盖区域，不做身份比对或号牌读号。小目标、侧脸、遮挡、反光及模糊画面仍需逐帧复核。许可及摘要均针对上述具体文件，不能沿用到其他来源的量化版、转换件或微调权重。

## Python 依赖与视频编解码

下表列出开发环境核查的版本。实际分发时应按目标平台、所选 wheel 或自行编译的产物另行核实。

| 依赖 | 许可与需另查的内容 |
| --- | --- |
| [opencv-python-headless 4.11.0.86](https://pypi.org/project/opencv-python-headless/4.11.0.86/) | [打包脚本](https://github.com/opencv/opencv-python/blob/86/LICENSE.txt)为 MIT，OpenCV 核心为 Apache-2.0。无界面发行包仍包含 FFmpeg，核对[第三方许可清单](https://github.com/opencv/opencv-python/blob/86/LICENSE-3RD-PARTY.txt) |
| [PyAV 17.1.0](https://pypi.org/project/av/17.1.0/) | Python 绑定为 [BSD-3-Clause](https://github.com/PyAV-Org/PyAV/blob/v17.1.0/LICENSE.txt)。其链接的 FFmpeg 与编码器须独立核查 |
| [Pillow 13.0.0](https://pypi.org/project/pillow/13.0.0/) | [MIT-CMU](https://github.com/python-pillow/Pillow/blob/13.0.0/LICENSE)。另查随包的图片编解码库 |
| [NumPy 1.26.4](https://pypi.org/project/numpy/1.26.4/) | [BSD-3-Clause](https://github.com/numpy/numpy/blob/v1.26.4/LICENSE.txt)。另查随包的数值库 |

向客户提供安装包、容器或离线环境时，逐项保存实际文件的来源、版本、摘要、许可、修改和所需声明。按 [FFmpeg 许可说明](https://ffmpeg.org/legal.html)核查构建选项、链接方式和对应源码提供义务。启用 GPL 组件会影响适用条款，启用 `--enable-nonfree` 的构建产物不可再分发。编解码专利、输入素材授权和数据提供条件需另行确认。
