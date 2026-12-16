# NOVA AX16 · 20 层 PCIe 加速卡参考设计 / 20-layer PCIe accelerator

**Rev 0.6 · Engineering Review Reference · `production_ready=false` · FAB_HOLD**

[展示站 / Overview](docs/index.html) · **[3D 交互预览 / Interactive 3D](docs/viewer3d.html)** · [20 层透视 / X-ray](docs/layer-viewer-rev06.html) · [交互式 iBOM](docs/ibom_rev06.html) · [GitHub Pages](#pages)

![NOVA AX16 Rev 0.6 正面光追 / Front assembly ray trace](docs/figures/render_top_3d_rev06.png)

NOVA AX16 以 PCIe Gen5 ×16、双 100G QSFP28、四颗 DDR5 ×8 和四相核心供电为目标。六代设计公开 KiCad 源文件、仿真输入和失败记录。**U1 及存储器使用概念球图，暂停制板、装配与上电。**

Explore six KiCad revisions from copper layers to individual pins and channel simulations. **Concept silicon and unverified pin maps block fabrication, assembly and power-up.** Bench validation, protocol qualification and part approval remain open.

[八页原理图 / Schematic](releases/rev06/manufacturing/pcie_accel_20l_rev06_schematics.pdf) · [3D STEP](releases/rev06/mechanical/nova_ax16_20l_rev06.step) · [制造评审包 / ZIP](https://github.com/seteiro/nova-ax16-20l-pcb/releases/download/v0.6.0/nova-ax16-20l-rev06-release.zip) · [SHA-256](releases/SHA256SUMS.txt) · [勘误 / Errata](docs/ERRATA.md)

## 整卡结构与热设计 / Mechanical assembly

[![NOVA AX16 Rev 0.6 爆炸图，挡板、散热器、导热垫和加固背板 / Exploded assembly](docs/figures/mech_exploded_rev06.png)](docs/viewer3d.html#exploded)

[爆炸视图 / Exploded View](docs/viewer3d.html#exploded) · [总装 STEP](releases/rev06/mechanical/nova_ax16_full_assembly_rev06.step) · [结构 GLB](docs/models/nova_ax16_mech_rev06.glb) · [钣金图](releases/rev06/mechanical/BRACKET_DRAWING_rev06.pdf) · [三视图、紧固件及 CNC 图](releases/rev06/mechanical/MECH_ASSEMBLY_DRAWING_rev06.pdf) · [分件 STEP / STL](docs/MECHANICAL_PCIE_CEM.md) · [Python 源码](mech/build_mechanical_assembly.py)

[名义几何审计](audit/mechanical_clearance_rev06.json)检查 524 个位号与三大结构件，共 1,572 组，**0 次体积碰撞**。正面高 32.00 mm，需双槽。背面 2.54 mm，限高余量 0.13 mm。估算总质量 318.51 g。  
**Thermal hold.** At 45 °C inlet and 6 m/s, the 204 W core plus 20 W shared load projects to 143.43 °C. The 200 W class design still needs CFD, wind-tunnel testing and physical fit checks. See the [thermal assumptions and fit limits](docs/MECHANICAL_PCIE_CEM.md).

## 系统架构 / System architecture

![NOVA AX16 Rev 0.6 系统架构，供电树、高速数据、时钟与管理总线 / Power rails, data paths, clocks and control](docs/figures/system_block_diagram.svg)

[放大矢量图 / Full SVG](docs/figures/system_block_diagram.svg) · 速率为设计目标，60 A 和 8 A 为仿真负载。3.3 V 辅助电源由 J1.B10 独立提供。U17 PCA9540B 将两个同址 `0x50` 模块分到两组独立铜网。U18/U19 双监控器与 U20–U22 三级与门依次控制 VDDQ、核心使能与本地复位，D5–D17 提供 13 路 TVS 保护。  
Rates are design targets. Currents are modeled loads. J1.B10 feeds standby directly. The mux at 0x70 selects one optical bus at a time. Two supervisors and three AND gates qualify power and local reset. See the [control nets, truth table and 13 ESD shunts](docs/POWER_SEQUENCING_I2C.md).

| Rev 0.6 入口 / Sources | 内容 / Scope |
|---|---|
| [PCB](hardware/rev06/pcie_accel_20l_rev06.kicad_pcb) · [Project](hardware/rev06/pcie_accel_20l_rev06.kicad_pro) · [Schematic](hardware/rev06/pcie_accel_20l_rev06.kicad_sch) · [Libraries](hardware/rev06/schematics/) | 167.65 × 68.90 × 1.57 mm · 524 位号 / references · 2,461 编号焊盘 / numbered pads |
| [X-ray](docs/layer-viewer-rev06.html) · [iBOM](docs/ibom_rev06.html) · [背面光追 / Rear](docs/figures/render_bottom_3d_rev06.png) | 20 层独立透明度、743 个标点，含 238 个 VDDQ 球。iBOM 试搜 `U17` 或 `C3702980`。 / Toggle copper, inspect review markers and cross-probe parts. Both viewers are self-contained. |
| [制造数据 / CAM](releases/rev06/manufacturing/) · [工艺与阻抗 / Coupons](releases/rev06/manufacturing/IMPEDANCE_COUPON_TABLE.md) | 27 Gerbers + Job · 2 Excellon · [IPC-2581C](releases/rev06/manufacturing/ipc2581/pcie_accel_20l_rev06.xml) · [102 背钻 / cuts](releases/rev06/manufacturing/BACKDRILL_TABLE.csv) · [1,616 VIPPO](releases/rev06/manufacturing/VIPPO_TABLE.csv) |
| [逐对结果 / Serial](releases/rev06/si/channel_summary.csv) · [49 × Touchstone](releases/rev06/si/touchstone/) · [眼图 / Eye](docs/figures/eye_32gt_rev06.png) | 32 条 PCIe 数据通道 + 1 对参考时钟 + 16 对 QSFP / 32 PCIe data pairs, REFCLK and 16 QSFP pairs |
| [VDDQ](releases/rev06/pi/VDDQ_85C.csv) · [Core DC](releases/rev06/pi/U1_85C.csv) · [PDN](releases/rev06/pi/pdn_85C.csv) · [仿真与验证 / JSON](audit/rev06_comparison.json) | 85 °C · VDDQ 8 A / 238 balls · core 60 A / 67 balls · 10 kHz–30 MHz · 12,001 点 / samples |

冻结 PCB / Frozen board SHA-256  
`c4d12155c0fea09c8331923563179463b254e6e4d38de32a03b1f8cdc459c93a`

### 制造与装配评审 / Fabrication and assembly review

参照 CERN / OCP 开放硬件项目的图纸交付方式，按位号、球位和网络交叉核对下列资料。图纸用于评审，未获机构认证或投产放行。  
Use these review files alongside the frozen CAD. They carry no CERN or OCP endorsement or production approval.

| 文件 / File | 核对内容 / What to review |
|---|---|
| [FAB_DRAWING_rev06.pdf](releases/rev06/manufacturing/FAB_DRAWING_rev06.pdf) | 板框、叠层和钻孔要求 / Board dimensions, stackup and drill constraints |
| [ASSEMBLY_DRAWING_rev06.pdf](releases/rev06/manufacturing/ASSEMBLY_DRAWING_rev06.pdf) | 正背面位号、器件位置和装配限制 / Both faces, reference locations and assembly holds |
| [pcie_accel_20l_rev06.d356](releases/rev06/manufacturing/pcie_accel_20l_rev06.d356) | IPC-D-356A 裸板电测网表，供 CAM 比对 / Bare-board electrical test netlist for CAM comparison |
| [PINOUT_NOVA_AX16.csv](docs/PINOUT_NOVA_AX16.csv) | U1 BGA-400 概念球图，逐球查网络和扇出 / Cross-reference all 400 conceptual balls, nets and escapes |

### 自检与仿真入口 / Diagnostics and simulation

- [sw/bringup_selftest.py](sw/bringup_selftest.py) · `python3 sw/bringup_selftest.py --mock` 离线检查 PCIe、SMBus、光口、电源与温度示例数据。参见[概念寄存器表](sw/register_map.yaml)。/ Mock mode uses fixtures without device access. A passing report does not qualify a physical card.
- [sim/export_openems_via.py](sim/export_openems_via.py) · 仅对应 Rev 0.5 的差分过孔模板。/ Rev 0.5 geometry only. Run `python3 sim/export_openems_via.py` followed by `python3 build/openems/openems_via.py --check` to validate port definitions without a field solve.
- [sim/models/nova_ax16_io_reference.ibs](sim/models/nova_ax16_io_reference.ibs) · U1 部分引脚的标称 IBIS 示例，参数未实测。/ Illustrative I/O data for selected pins. Replace with characterized models before sign-off.

## 01 · 六代演进 / Rev 0.1 → Rev 0.6

| 指标 / Metric | [0.1 · A0](audit/audit_report.json) | [0.2](docs/REV02_CHANGELOG.md) | [0.3](docs/REV03_CHANGELOG.md) | [0.4](docs/REV04_CHANGELOG.md) | [0.5](docs/REV05_CHANGELOG.md) | [0.6](docs/REV06_CHANGELOG.md) |
|---|---:|---:|---:|---:|---:|---:|
| 位号 / References | 398 | 408 | 454 | 455 | 467 | **524** |
| 标称板厚 / Thickness (mm) | 1.600 | 1.600 | 1.700 | 1.570 | 1.570 | **1.570** |
| 过孔 / Vias | 1,990 | 2,091 | 2,185 | 2,186 | 2,246 | **2,349** |
| 钻点 / Drill hits | 2,032 | 2,133 | 2,227 | 2,228 | 2,288 | **2,391** |
| 最细线宽 / Minimum track (µm) | 200 | 42 | 76.2 | 78.4 | 78.4 | **78.4** |
| 低于 3 mil / Sub-3 mil segments | 0 | 4,750 | 0 | 0 | 0 | **0** |
| 回流超 1.2 mm / Distant returns | 139 | 0 | 0 | 0 | 0 | **0** |
| 最远地孔 / Max return distance (mm) | 4.34806 | 1.17047 | 1.17047 | 1.17047 | 1.17047 | **1.17047** |
| 镜像残铜最大差 / Copper delta (pp) | 1.27840 | 0.73272 | 0.75891 | 0.60942 | 0.51303 | **0.34879** |
| 原始 / 重铺 DRC 问题数 / Raw & refill | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | **0 / 0** |

位号按 PCB 封装计数，几何取自[六代对照](audit/rev06_comparison.json)的 `summary`。0.2 拆分输入并补回流孔，0.3 恢复 3 mil 线宽下限，0.4 建立八页原理图，0.5 修正反向电容引脚、馈电与背钻。0.6 新增 57 个位号，修整 PCIe 阻抗、扩展 VDDQ 馈电、补齐控制和保护电路。

Revision 0.6 adds 18 reverse-geometry decouplers, six bypass capacitors, two timing capacitors, 12 resistors, six ICs and 13 TVS devices. Two existing positions also changed, C114 and U9. The [delta](releases/rev06/manufacturing/REV06_BOM_DELTA.csv) contains 59 rows. Earlier electrical simulations used different solvers and limits.

![六代板卡光追与镜像残铜差 / Six board renders and copper balance](docs/figures/rev01_to_rev06_evolution.png)

## 02 · 复核结果与待签项 / Review and remaining gates

| 检查 / Check | 0.5 独立复核 | 0.6 冻结模型 | 0.6 复核或边界 / Cross-check or limit |
|---|---:|---:|---|
| PCIe 双窗越限 / TDR misses at −5%, nominal, +5% | 2 / 0 / 20 | **0 / 0 / 0** | 33 pairs · 82–88 Ω |
| QSFP 局部节距 / Parallel neck pitch | 214 µm | **324 µm** | 95.799 Ω nominal |
| VDDQ 8 A 正线 / Worst positive path | 10.590 mV | **8.081 mV** | 8.113 mV independent · ≤ 8.5 mV |
| 核心 60 A 正线 / Worst core path | 17.351 mV | **17.645 mV** | 17.644 mV independent · ≤ 18 mV |
| 核心 PDN 标称 / Nominal | 2.271 mΩ | **2.080 mΩ** | 2.083 mΩ independent |
| C80 L120 | 2.564 mΩ | **2.300 mΩ** | 2.301 mΩ independent |
| C80 L120 + 2× ESR | — | **2.429 mΩ** | 2.429 mΩ independent · < 2.50 mΩ |
| 同面庭院 / Courtyard gap | 0.010 mm | **0.200 mm** | ≥ 0.200 mm · 529 closed outlines |
| 图板一致 / Schematic parity | 467 / 467 | **524 / 524** | 2,461 numbered pads · 292 nets |

- **SI** · [0.5 复核](audit/redteam_si_rev05.json) → [0.6 复核](audit/redteam_si_rev06.json)。两套 TDR 窗口按中位数筛查。19 层介质同步减薄 5% 时，**16/16 对 QSFP 静态加权值为 93.647–94.584 Ω，低于 95 Ω**。标称 QSFP2_RX1 背钻后模型插损 2.3105 dB @ 15.25 GHz。/ Check local impedance, pressed thickness, coupon TDR, fixture loss and DDR5 training on real boards. Passing medians do not establish BER or link compliance.
- **PI** · [0.5 复核](audit/redteam_pi_rev05.json) → [0.6 复核](audit/redteam_pi_rev06.json)。VDDQ 最差点从 U2.F5 移至 U2.D7，核心最差点仍为 U1.P5。独立网格与交付模型略有差异。压力工况同时施加有效容值 −20%、局部电感 +20% 和器件 ESR 翻倍，30 MHz 上沿仅余 0.071 mΩ。/ Both DC models omit ground and package loss. The independent combined-stress extension first samples a violation at 31.040 MHz, outside the 10 kHz–30 MHz gate. Measure before extrapolating.
- **DFM / CAM** · [0.5 复核](audit/redteam_dfm_sch_rev05.json) → [0.6 复核](audit/redteam_dfm_sch_rev06.json)。原始与重铺 DRC、图板一致性和 ERC 均为零违规、零忽略。归一化发布版 IPC-2581C 的 524 个封装引用与 3,183 个实铜 PinRef 一致。/ Check 102 backdrills against 1,616 VIPPO sites, including 56 shared operations. Confirm residual stubs and cap retention by sectioning.
- **系统 / System** · [32 种静态组合](releases/rev06/manufacturing/SEQUENCE_TRUTH_TABLE.csv)中仅全有效时释放本地复位。尚须验证主电源失效、监控延时、掉电、热插拔、ESD 和散热。/ Qualify the selected parts, actual timing, host reset, chassis fit and temperature. See [Errata](docs/ERRATA.md) and the [engineering release record](releases/rev06/verification/qualification.json).

## 03 · 双轨物料 / Sourcing

| 渠道 / Route | 文件 / Files | 单板预算 / One-board model |
|---|---|---|
| LCSC / JLCPCB | [BOM](bom/bom_jlcpcb_rev06.csv) · [CPL](bom/cpl_jlcpcb_rev06.csv) · [iBOM](docs/ibom_rev06.html) | 498 候选，用量 $42.0419，计入起购量 $50.7525 / usage and purchase floors |
| DigiKey / Mouser / Octopart | [全球型号表 / Global BOM](bom/bom_global_mpn.csv) · [来源 / Sources](audit/global_bom_summary.json) | 去掉两项整卷后同型号 469 件 / 469 comparable placements · $67.2224 overseas vs $43.8438 domestic |

74 组共 524 位号。506 个跨渠道目录匹配包含 **8 DNI**（J2/J3、J5、L1–L4、U7），另有 **13 个概念器件**（U1–U6、U8–U14）及 5 个板内特征（J1、H1–H4）。全球目录号仅供评审，JLCPCB 表仅给候选件填订货代码。按两项整卷首档计，海外预算为 $3,923.2624。未批准的剪带替代方案为 $76.5224。详见[成本与坐标](docs/COST_ANALYSIS.md)。

> **装配冲突 / Assembly conflict.** 装配图和 BOM 要求省略 8 件，IPC 仍标为 `populate=true`。除 J5 外，7 件合计保留 92 个正面锡膏开口。须先统一装配变体与钢网。/ IPC still requests population for all eight DNI parts. Seven retain 92 front-paste openings. Resolve the discrepancy before release.

All 524 references reconcile against the [release inventory](releases/rev06/manufacturing/BOM_REVIEW_rev06.csv). Exclude 8 redesign examples, 13 concept devices and 5 PCB features from procurement. The 498 candidates still require qualification. With J5 and L1–L4 on hold, this inventory cannot implement the modeled supply. **Do not upload the complete BOM or CPL for assembly.**

## 04 · 从根目录复现 / Reproduction from the project root

Python 3.9+ 的只读核验会重建两份 BOM、CPL 与 iBOM，核对 400 个 U1 球位、透视标点、内嵌 GLB、冻结清单和 ZIP 全部文件。/ The first command uses the standard library. Run the remaining checks from the project root with a complete checkout.

```sh
python3 -B bom/build_global_bom.py --check
shasum -a 256 -c releases/SHA256SUMS.txt
shasum -a 256 -c releases/rev06/SHA256SUMS
python3 -m pytest -q
```

[发布 ZIP](https://github.com/seteiro/nova-ax16-20l-pcb/releases/download/v0.6.0/nova-ax16-20l-rev06-release.zip)保留 `releases/rev06/` 相对路径，含制造、机械、SI、PI、图像、验证记录及清单共 142 个文件。包内的 [232 项清单](releases/rev06/SHA256SUMS)还覆盖仓库内的 CAD、图像、审计与脚本，只能在完整项目根目录验证。双轨供应链表和互动网页在 ZIP 外单列。  
The ZIP contains the release subtree. The ledger includes additional project sources. The two archive checksums use project-root paths. The 28 repository tests cover the A0 archive and local links. The earlier [independent rebuild](releases/rev06/verification/rebuild.json) compared 206 files before the mechanical kit was added.

**重新生成 / Regenerate in a separate working copy.** 以下操作会写入生成文件。采用 KiCad 10.0.6 与[工程变更记录](docs/REV06_CHANGELOG.md)所列依赖，保留 KiCad 模型库、项目相对目录和 FreeCAD Python。/ Preserve historical inputs. Use a separate working copy for a full rebuild. Run only the last two commands to regenerate and verify the portal files from an existing frozen release.

```sh
python3 sim/apply_rev06_fixes.py --export
python3 sim/eval_rev06_compare.py
python3 -B mech/build_mechanical_assembly.py
python3 -B sim/eval_rev06_compare.py --manifest-only
python3 -B bom/build_global_bom.py --viewer --package
python3 -B bom/build_global_bom.py --viewer --check
```

单独复建结构套件只需执行 `python3 -B mech/build_mechanical_assembly.py`。使用 `requirements.txt` 中的科学计算库和 `reportlab==3.6.13`，无需 CAD 内核。若产物改变，再刷新发布目录清单及 ZIP。

`--viewer` 从临时 PCB 副本导出 20 层与板框，并同步 3D 文件及 HTML 内嵌数据。省略此参数只重建物料输出。`--package` 会先核验发行目录。旧版生成器与 Makefile 可能覆盖 A0 资料、成本页或旧引脚表。/ The [legacy CI workflow](.github/workflows/hardware-ci.yml) retains earlier checks. Use the commands above for Rev 0.6.

## 05 · 系统文档 / Design library

| 文档 / Document | 适用边界 / Scope |
|---|---|
| [REV06_CHANGELOG](docs/REV06_CHANGELOG.md) · [ERRATA](docs/ERRATA.md) | 变更证据与未决工艺 / Rev 0.6 engineering record and open gates |
| [POWER_SEQUENCING_I2C](docs/POWER_SEQUENCING_I2C.md) | 0.6 双监控、三级与门、分段 I²C 与保护 / Supervisors, reset gating, mux and TVS |
| [MECHANICAL_PCIE_CEM](docs/MECHANICAL_PCIE_CEM.md) | 0.6 双槽结构、热阻链与干涉检查，附 0.4 存档 / Dual-slot kit, thermal limits and fit checks |
| [OSHWA_DRAFT](docs/OSHWA_DRAFT.md) | 0.5 裸板申报草稿与三层许可 / 0.5 bare-board draft and license scope |
| [Stackup](docs/STACKUP.md) · [Power](docs/POWER_TREE.md) · [Thermal](docs/THERMAL_MECHANICAL.md) · [Bring-up](docs/BRINGUP_CHECKLIST.md) | A0 历史资料，不能直接用于当前板 / A0 archive, superseded for release decisions |

<a id="pages"></a>

## 06 · GitHub Pages 与离线预览 / Web and offline viewers

| 体验 / View | 发布路径 / Site path | 操作 / Controls |
|---|---|---|
| [概览 / Overview](docs/index.html) | `docs/index.html` | 切换中英文、正背光追，放大架构图 / Switch language and face, open the vector diagram |
| [3D 交互预览 / Interactive 3D](docs/viewer3d.html) | `docs/viewer3d.html` | 勾选结构套件，拖动爆炸滑块分层查看，关闭器件可看裸板 / Toggle hardware, drag the exploded view slider, orbit or pinch to zoom, R to reset |
| [20 层透视 / X-ray](docs/layer-viewer-rev06.html) | `docs/layer-viewer-rev06.html` | 调整各层透明度，定位审核标点 / Blend copper layers and inspect review markers |
| [交互式物料表 / iBOM](docs/ibom_rev06.html) | `docs/ibom_rev06.html` | 从料号或位号定位器件 / Search by reference or part number |

**离线 / Offline.** 直接打开 [docs/index.html](docs/index.html)，或在仓库根目录运行 `python3 -m http.server 8000 --bind 127.0.0.1`，访问 `http://127.0.0.1:8000/docs/`。3D 页内嵌压缩的 [PCB GLB](docs/models/nova_ax16_rev06.glb) 和 [结构 GLB](docs/models/nova_ax16_mech_rev06.glb)，可单独离线使用，无需 CDN。  
The 3D viewer uses WebGL 2 and native gzip decompression. It draws the KiCad mesh with a blue mask and gold pad finish. Toggle components to inspect the bare board. The model includes 70 simplified placements. Use the X-ray viewer for traces and internal copper.

**GitHub Pages.** 在 [Pages 发布设置](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)中配置发布源。按下方步骤生成静态目录，将目录内容发布到站点根路径。发布后在 `https://<owner>.github.io/<repository>/` 后追加表中路径。仅发布 `docs/` 会丢失同级下载文件。  
The links in the table point to repository files. To run the pages in a browser, append the listed paths to the deployed project URL. Publish the contents of `build/pages` at the site root, preserving sibling folders. The same layout works with Codeberg Pages, GitLab Pages or Netlify.

**KiCanvas.** 在 [KiCanvas 在线查看器](https://kicanvas.org/)中打开公开的 [PCB](hardware/rev06/pcie_accel_20l_rev06.kicad_pcb) 或[原理图](hardware/rev06/pcie_accel_20l_rev06.kicad_sch)。如遇层次页或 KiCad 10 兼容问题，请使用本地 KiCad 和完整 [schematics/](hardware/rev06/schematics/) 目录。  
[KiCanvas usage and limitations](https://github.com/theacodes/kicanvas#readme) cover the optional external viewer. The local pages run independently of that service.

<details>
<summary>构建静态目录 / Stage the website locally</summary>

在项目根目录用 Python 生成空白发布目录，复制门户所需资源，保留下载链接的相对路径。历史目录含旧元数据，请勿整库直接对外发布。/ Stage a fresh directory. Keep historical exports outside the published site. This command does not upload files.

```python
from pathlib import Path
from shutil import copy2, copytree
out = Path('build/pages')
out.mkdir(parents=True, exist_ok=False)
for name in ['LICENSES', 'hardware/rev06', 'releases/rev06']:
    copytree(name, out / name)
for pattern in [
    'docs/index.html', 'docs/viewer3d.html', 'docs/*rev06.html',
    'docs/models/nova_ax16*rev06.glb', 'docs/figures/system_block_diagram.svg',
    'docs/MECHANICAL_PCIE_CEM.md', 'audit/mechanical_clearance_rev06.json',
    'mech/build_mechanical_assembly.py',
    'docs/figures/*rev06*.png', 'docs/PINOUT_NOVA_AX16.csv', 'docs/ERRATA.md',
    'docs/POWER_SEQUENCING_I2C.md', 'docs/REV06_CHANGELOG.md', 'docs/COST_ANALYSIS.md',
    'audit/rev06_comparison.json', 'audit/global_bom_summary.json', 'audit/redteam_*_rev06.json',
    'bom/bom_global_mpn.csv', 'bom/*_rev06.csv', 'bom/build_global_bom.py',
    'https://github.com/seteiro/nova-ax16-20l-pcb/releases/download/v0.6.0/nova-ax16-20l-rev06-release.zip',
]:
    for path in Path('.').glob(pattern):
        (out / path.parent).mkdir(parents=True, exist_ok=True)
        copy2(path, out / path)
sums = Path('releases/SHA256SUMS.txt')
(out / sums).write_text(''.join(row for row in sums.read_text().splitlines(True) if 'rev06' in row))
```

</details>

## 07 · 三层许可 / Licensing

| 范围 / Scope | 许可文本 / License |
|---|---|
| 硬件设计与制造源文件 / Hardware design and manufacturing sources | [CERN-OHL-S-2.0](LICENSES/CERN-OHL-S-2.0.txt) · [根许可 / Root copy](LICENSE) |
| 项目脚本与仿真代码 / Project scripts and simulation code | [MIT](LICENSES/MIT.txt) |
| 说明文档与项目原创图解 / Documentation and original diagrams | [CC-BY-4.0](LICENSES/CC-BY-4.0.txt) |

第三方库和模型保留原有许可及署名。[OSHWA 申请草稿](docs/OSHWA_DRAFT.md)尚未提交，项目未获认证。  
Retain upstream notices for third-party assets. The OSHWA worksheet is a draft. No certification has been issued.

[历史引用模板 / Earlier citation template](CITATION.cff) · 评审请注明版本、PCB 哈希、网络、层、坐标、复现命令与证据。 / Include revision, digest, net, layer, coordinates, commands and evidence in reviews.
