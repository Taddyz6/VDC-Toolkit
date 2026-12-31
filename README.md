# VDC Toolkit

**汽车数据智能脱敏**　提交 → 扫描 → 打标签 → 脱敏

VDC Toolkit 用于处理售后工单、业务表格、文本和路测影像。上传文件后，系统定位敏感信息，给出分类分级建议并匹配脱敏策略。核对或修改后，可下载脱敏副本、标签清单和结果摘要。

[快速开始](#快速开始) · [四步处理](#四步处理) · [界面截图](#界面截图) · [操作说明与格式限制](docs/flow.md) · [分类分级依据](docs/flow-rules.md) · [准备影像组件](#准备影像组件) · [回归记录](#验证结果) · [开发与测试](#开发与测试)

![汽车数据智能脱敏首页，可选择文件或拖入上传区域](docs/images/flow-home.png)

## 快速开始

需要 Python 3.11 或更高版本。以下命令适用于 macOS 和 Linux。已有源码时，在仓库根目录从创建虚拟环境开始。

```sh
git clone https://github.com/Taddyz6/VDC-Toolkit.git
cd VDC-Toolkit
python3 -m venv .venv
.venv/bin/python -m pip install '.[web]'
.venv/bin/python -m vdc local --open
```

打开[处理页面](http://127.0.0.1:8765/)，点击 **选择文件** 或将文件拖入上传区域，核对清单后点击 **提交并扫描**。处理图片或视频前需先[准备影像组件](#准备影像组件)。

部分分级判据需要 OPA 1.x。若已安装但未加入 `PATH`，可在启动命令末尾追加 `--opa .tools/opa`。缺少判定条件或规则引擎时，相应结论保留待核实。

## 四步处理

扫描结束后自动打开标签页。点击“扫描结果”可查看首次识别的依据。若查询进度时网络中断，点击“重新获取”即可继续查看原批次。

| 环节 | 系统处理 | 可进行的操作 |
| --- | --- | --- |
| 01 提交 | 接收 CSV、XLSX、JSON、TXT、JPG、JPEG、PNG、MP4，每批最多 12 个文件 | 同批提交需要保持车辆关联的文件。只提交有权处理的数据 |
| 02 扫描 | 综合字段名、内容格式和上下文识别字段或文本片段。影像逐帧定位人脸、车牌 | 查看扫描依据、数量和位置。模型未检出仍需检查画面 |
| 03 打标签 | 按类别、信息属性和适用条件给出分级建议、保护要求及可用策略 | 更正分类、调整保护要求或策略，按提示补充事实。可在原图或指定帧补框 |
| 04 脱敏 | 按确认的标签执行一致映射、替换、泛化、置空或影像遮盖等处理，检查输出 | 预览并下载副本、标签清单和结果摘要。需要修改时可回到标签重新处理 |

## 界面截图

复现车机重启时，可以让工单和故障表中的同一 VIN 使用一致代号，并把电话和地址替换为占位符。下图展示如何修改软件版本的处理策略并下载结果。将 `1.0.1` 和 `1.0.2` 泛化为 `1.0.x` 会丢失补丁版本差异。若需要对比升级前后的故障，建议保留修订号。

| 调整分类与脱敏策略 | 预览和下载处理结果 |
| --- | --- |
| [![将软件版本的脱敏策略改为泛化](docs/images/flow-strategy.png)](docs/images/flow-strategy.png) | [![脱敏完成后下载副本、标签清单及摘要](docs/images/flow-result.png)](docs/images/flow-result.png) |

<details>
<summary>查看扫描结果、分类标签与分级依据</summary>

截图取自浏览器回归测试。合成工单中有 2 个不同 VIN。个人信息主体数由测试另行填入，用于核对人数条件，无法从工单行数或车辆数推算。

![按字段和文本片段查看命中位置、数量和依据](docs/images/flow-scanned.png)

![核对分类标签、信息属性、分级研判、保护级别与脱敏策略](docs/images/flow-tags.png)

</details>

<details>
<summary>查看移动端的上传与下载页面</summary>

| 选择文件 | 下载结果 |
| --- | --- |
| ![移动端文件上传](docs/images/flow-home-mobile.png) | ![移动端脱敏结果](docs/images/flow-result-mobile.png) |

</details>

## 使用边界

- **分类与分级。** 依据中国汽车数据相关法规及标准作初筛。分级研判和工具内的保护档位分别展示。无法判定的字段需指定类别或保护方式。缺少业务事实时可先保护性脱敏，待核实项随摘要导出。详见[判据、适用范围和来源](docs/flow-rules.md)。
- **处理边界。** 同批同类标识使用一致代号，仍有可关联性。影像仅自动检测人脸和车牌，输出视频不保留音轨。下载前后均应检查漏遮、误遮和业务可用性。完成处理不能证明已匿名化或可对外提供。
- **文件保留期限。** 请在受信任的设备上操作。批次空闲 45 分钟后清理，服务正常退出后不可恢复。先保存需要的结果，再清空或按 `Ctrl+C` 结束服务。

如需查看已有的审批、预警、整改、归档或评测记录，请单独启动[复核工作台](docs/review-guide.md)，运行 `.venv/bin/python -m vdc local --review --open`。四步工具中的临时批次不会写入原工作台。

## 准备影像组件

影像处理使用 CPU，建议使用 Python 3.11 或 3.12。先停止服务，在虚拟环境中安装依赖并准备两份 ONNX 权重。只使用影像命令行时，可安装 `.[media]` 并省略启动服务的命令。

```sh
.venv/bin/python -m pip install '.[web,media]'
.venv/bin/python -m vdc models --fetch
.venv/bin/python -m vdc models
.venv/bin/python -m vdc local --open
```

处理过程中不会下载模型，只有 `models --fetch` 会主动下载权重。`models` 核验 `.tools/models/` 下的文件大小与 SHA-256。已有权重文件时跳过下载步骤。

[组件安装与影像清单](docs/media.md) · [模型来源与第三方许可](docs/media-notices.md)

## 验证结果

以下为各版本在**固定合成样本**上的专项回归。这里按同类遮盖区域核对完整遮盖。[效果评测中心](docs/evaluation.md#指标怎样读)的漏遮率按画面全部实际遮盖区域计算，包含跨类别覆盖。同一目标出现在多帧时逐帧计数。结果只用于开发回归，不能据此推算实际道路识别率。

| 专项与版本 | 对比口径 | 修改前 → 修改后 |
| --- | --- | --- |
| [静态图片车牌误遮 · 0.6.3](docs/still-plate-regression.md) | 增强模式下，64 张无牌图片中被误遮的张数 | 2/64 → 0/64，全部 120 张图中的 56 个车牌和 48 个人脸均保持完整遮盖 |
| [视频人脸漏遮 · 0.6.2](docs/face-regression.md) | 增强并补框模式下，完整遮盖的人脸目标帧 | 381/390 → 390/390 |
| [视频车牌漏遮 · 0.6.1](docs/plate-regression.md) | 原三组视频中，增强并补框模式下完整遮盖的车牌目标帧 | 376/392 → 392/392 |

[评测口径](docs/media-metrics.md)与[验证记录](docs/validation.md)列出了样本来源、人工补框与自动结果的区别、CPU 耗时及未覆盖场景。夜间、逆光、长时间遮挡和不同国家车牌仍需独立验证。

## 项目结构

| 入口 | 主要职责 |
| --- | --- |
| [`vdc/flow/`](vdc/flow/) | 默认四步页面、临时批次、文件扫描、标签修订、处理及下载 |
| [`vdc/workbench/`](vdc/workbench/) | 独立复核工作台、角色权限、待办分配、上传、处理队列、审批和界面 |
| [`vdc/evaluation/`](vdc/evaluation/) | 测试集、离线评测、失败定位、同输入对比和公开资料转换 |
| [`vdc/service/`](vdc/service/) | 工单字段识别、关联、假名化、备注脱敏与批准范围核对 |
| [`vdc/media/`](vdc/media/) · [`vdc/review/`](vdc/review/) | 模型调用、逐帧处理、回读、离线复核和补框修订 |
| [命令行](vdc/cli.py) · [任务流程](vdc/workflow.py) · [版本校验](vdc/revisions.py) · [本地导出](vdc/delivery.py) | 从任务清单生成候选、校验版本并记录复核和导出结果 |
| [规则](vdc/policy.rego) · [条件表](vdc/grading/criteria.json) · [汇总与补证](vdc/grading/) · [原件与副本](vdc/assessment.py) · [规则回放](vdc/rule_history.py) · [台账](vdc/ledger.py) | 分场景核对证据、命中及缺项，按批次核算规模，回放历史判断 |
| [`vdc/labs/`](vdc/labs/) · [`tests/`](tests/) · [`docs/`](docs/) | 专项样例、自动化测试、操作手册和评测依据 |

### 开发与测试

```sh
.venv/bin/python -m unittest discover -s tests -t . -v
.venv/bin/python -m vdc benchmark
.venv/bin/python -m vdc benchmark --notes
```

激活已安装项目的虚拟环境后，可用 `vdc` 代替 `python3 -m vdc`。用 `python3 -m vdc catalog` 查看工单字段词典，`python3 -m vdc tally --example` 复现台账去重，`python3 -m vdc labs` 运行专项样例。安装 OPA 1.x 后可用 `opa check --strict vdc/policy.rego` 检查规则。

使用 Node.js 并确保可加载 `playwright-core`，将 `CHROME_BIN` 指向本机 Chrome 后，可运行 `.venv/bin/python -m tests.flow.browser` 验证四步流程。浏览器测试通过独立端口上传合成文件，验证拖放、进度恢复、标签修改、重新脱敏和下载。可用 `VDC_MODEL_DIR`、`VDC_FIXTURES` 指向[模型和素材目录](docs/validation.md#复现步骤)。

如需更新截图，将 `FLOW_CAPTURES` 设为已创建的临时目录后运行浏览器测试。仅将核对过的合成工单截图放入 `docs/images/`。

缺少可选依赖、模型或素材时，部分测试会跳过。完整验证请参阅[多账号浏览器回归](docs/workbench.md#回归验证)和[离线评测步骤](docs/validation.md#复现步骤)。不要提交 `work/`、`demo/`、`release/`、`.tools/` 或任何业务原件、凭据和复核记录。

仓库目前未附项目级许可证。模型权重和第三方依赖各有许可说明，详见[模型与依赖清单](docs/media-notices.md)。
