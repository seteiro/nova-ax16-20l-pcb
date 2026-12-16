# NOVA AX16 · Rev 0.6 | 设计修订记录 / Engineering change record

**2026-12-16 · 工程评审版，暂停制造、装配和上电。** 本版完成 CAD 与指定模型检查。仍有 8 个暂不装配位号和 13 个概念器件，必须完成器件、结构和实测签核后再决定是否投产。

**Engineering hold.** The CAD and specified numerical checks pass. Fabrication, assembly and power-up remain on hold pending component selection, mechanical integration, prototypes and qualification. The review BOM identifies 8 do-not-install references and 13 concept devices.

[PCB](../hardware/rev06/pcie_accel_20l_rev06.kicad_pcb) · [KiCad 工程 / Project](../hardware/rev06/pcie_accel_20l_rev06.kicad_pro) · [原理图 / Schematic](../hardware/rev06/pcie_accel_20l_rev06.kicad_sch) · [8 页 PDF](../releases/rev06/manufacturing/pcie_accel_20l_rev06_schematics.pdf) · [审计 / Audit](../audit/rev06_comparison.json) · [校验清单 / Checksums](../releases/rev06/SHA256SUMS)

![六代顶面实导光追和镜像铜面积差 / Top-side ray traces and mirror-layer copper balance](figures/rev01_to_rev06_evolution.png)

## 01　验收基线 / Acceptance basis

与冻结的 Rev 0.5 比较。前版压降和阻抗压力数据取自[独立 PI 复审](../audit/redteam_pi_rev05.json)，三角落取自[独立 SI 复审](../audit/redteam_si_rev05.json)，庭院与坐标取自[制造复审](../audit/redteam_dfm_sch_rev05.json)。复算的网格与边界条件有差别，表中保留独立复审值。All values are CAD measurements or estimates. The Rev 0.5 reference uses the independent reviews, including their endpoint and mesh choices.

| 项目 / Measure | Rev 0.5 | Rev 0.6 | 门槛 / Gate |
|---|---:|---:|---|
| PCIe 双窗越界对数 / TDR misses, −5%, nominal, +5% | 2, 0, 20 | **0, 0, 0** | Each of 33 within 82–88 Ω |
| QSFP 局部节距 / Neck pitch | 214 µm | 324 µm | No 214 µm section |
| QSFP 局部标称 / Local nominal | 92.606 Ω | **95.799 Ω** | 95–105 Ω |
| QSFP2_RX1 背钻后 / Post-cut loss at 15.25 GHz | 2.3105 dB | 2.3105 dB | ≤ 2.4 dB |
| 高速回流超距 / Ground returns beyond 1.2 mm | 0 / 332 | 0 / 332 | Maximum 1.17047 mm |
| VDDQ 热态正线 / Full positive path, 8 A | 10.590 mV | **8.081 mV** | ≤ 8.5 mV |
| 核心热态正线 / Full positive path, 60 A | 17.351 mV | **17.645 mV** | ≤ 18 mV |
| 核心 PDN 标称 / Nominal peak | 2.271 mΩ | **2.080 mΩ** | < 2.50 mΩ |
| 有效电容 80%、局部电感 120% / C80 L120 | 2.564 mΩ | **2.300 mΩ** | < 2.50 mΩ |
| C80 L120 加器件 ESR 翻倍 / Combined stress | — | **2.429 mΩ** | < 2.50 mΩ |
| 最大镜像层残铜差 / Mirror copper difference | 0.51303 pp | **0.34879 pp** | ≤ 0.60 pp |
| 同面庭院最小间距 / Courtyard minimum | 0.010 mm | **0.200 mm** | ≥ 0.20 mm |
| 封装、编号焊盘、过孔 / Parts, contacts, vias | 467 / 2,324 / 2,246 | 524 / 2,461 / 2,349 | CAD and netlist match |

## 02　阻抗、损耗与眼图 / Impedance, loss and eye opening

保留原串行通道的过孔与等长拓扑。以每条导体累计长度的 19%、36%、65%、82% 为分界，按对修整线宽。外层宽 132–164 µm，内层宽 87.28–110.32 µm。模型采用 10 µm 保形阻焊、阻焊 Dk 3.5、基材 Dk 3.34 和 Df 0.0037。全 19 层介质同步缩放，铜厚和阻焊固定，各角落按实压层位重设背钻深度。

Each PCIe leg uses five width intervals with unchanged via launches. The 33 nominal PCIe means are 84.784 Ω for length-weighted planar sections, **85.088 Ω for the route-relative TDR median** and 85.767 Ω for the fixed time window. A 15 ps step is evaluated over 20–80% of round trip and separately at 200–700 ps. These statistics do not constrain every local section.

| 介质 / Dielectric | 板厚 / Board mm | PCIe 线长加权 / Static Ω | 固定窗 / Fixed Ω | 相对窗 / Relative Ω | QSFP 相对窗 / Relative Ω |
|---|---:|---:|---:|---:|---:|
| −5% | 1.5184 | 82.120–82.307 | 82.634–87.095 | 82.388–82.911 | 98.080–98.421 |
| 标称 / Nominal | 1.5700 | 84.694–84.872 | 85.087–87.138 | 84.868–85.371 | 100.810–101.064 |
| +5% | 1.6216 | 87.179–87.348 | 86.177–87.805 | 87.241–87.750 | 103.435–103.613 |

QSFP 以 45° 转折放宽 8 段，共 43.360 mm，线宽 78.4 µm，边隙 245.6 µm。标称下 16 对的静态加权值为 96.314–97.326 Ω，双窗均通过。**介质减薄 5% 时有额外风险**，16 对静态值落到 93.647–94.584 Ω，局部截面 93.221 Ω，双窗仍通过。需要板厂做同层测试条与实际切片。PCIe −5% 时静态下沿余量只有 0.120 Ω，不能由此推算良率。

All 16 QSFP pairs pass nominal static and dual-window checks. All three TDR corners pass, but the −5% static estimate is low on 16 of 16 pairs, including 93.221 Ω at the widened neck. The PCIe minimum static margin is only 0.120 Ω. Validate conductor tolerances, actual mask, weave and foil with the [coupon plan](../releases/rev06/manufacturing/IMPEDANCE_COUPON_TABLE.md). No manufacturing yield is inferred.

[49 条通道数据 / Channel summary](../releases/rev06/si/channel_summary.csv) · [四端口网络 / S4P](../releases/rev06/si/touchstone/) · [三角落逐对结果 / Per-pair data](../releases/rev06/si/model.json)

![PCIE_RX14 快速眼图 / 32 GT/s simulated PRBS15 receiver eye](figures/eye_32gt_rev06.png)

PCIE_RX14 的开口从 477.1 mV、0.891 UI 提高至 644.2 mV、0.906 UI。49 份四端口文件均经无源性与重新导入检查。端口 1、2 为连接器 P、N，3、4 为 ASIC P、N。PCIe 使用 42.5 Ω 单端参考，QSFP 使用 50 Ω。

The simulated 32 GT/s receiver uses one PRBS15 period, 800 mVpp launch, 6 mV RMS noise, 0.6 ps RMS jitter, CTLE and five DFE taps. The symmetric modal model excludes vendor package and connector data. Eye percentiles do not establish BER or PCI-SIG compliance. The QSFP channels use this rate for comparison only.

## 03　直流和去耦 / Rail losses and decoupling

U9 的四个输出焊盘共增加 8 个 0.20 mm 盘中孔，邻近输出再加 8 个 0.25 mm 过孔。扩展顶层汇流区和 In9 供电面，VDDQ 共 185 个过孔。85 °C 取 46.2 MS/m、20 µm 孔壁。F/In9/B 联合求解，238 个负载球均分 8 A，最差 U2.D7 为 8.081 mV，平均 7.279 mV。[逐球电压 / Ball voltages](../releases/rev06/pi/VDDQ_85C.csv)

The complete positive path starts at U9.8, .9, .17 and .18. The 60 A core solve joins F/In8/In11/B across 263 plated posts and distributes equal current to all 67 U1 core balls. The worst core drop increased by about 0.295 mV to 17.645 mV at U1.P5. The remaining margin is 0.355 mV. Capacitors have no DC injection. Both solves check current conservation and exclude ground return, package and contact loss. [Core ball voltages](../releases/rev06/pi/U1_85C.csv)

新增 C475–C492，共 12 颗 1 µF 和 6 颗 470 nF 反向端接 0306。C114 改为 1 µF 0402。173 个核心电容全部按实际焊盘、供电和地过孔建模。复审中的 2.564 mΩ 对应有效电容降低 20%、局部总电感增加 20%，该工况保留原器件 ESR。另算 ESR 压力并叠加两项偏差。

The impedance target applies to **the core PDN**. The 12,001-point sweep spans 10 kHz–30 MHz, with 0.35 mΩ and 0.85 nH at the source. Nominal peak is 2.080 mΩ at 122.4 kHz. Polymer ESR at 30 mΩ gives 2.204 mΩ. Doubling all device ESR gives 2.206 mΩ. Combining doubled ESR with C80 and L120 gives 2.429 mΩ at the upper band edge. Extend the sweep with measured capacitor, regulator and package models before qualification. [Sweep CSV](../releases/rev06/pi/pdn_85C.csv) · [Model results](../releases/rev06/pi/model.json)

## 04　控制电路 / Control circuits

### 双路模块总线 / Dual module buses

采用 [NXP PCA9540BDP,118](https://www.nxp.com/docs/en/data-sheet/PCA9540B.pdf) 单选多路器 U17。U1.H1 / K1 和 U8.21 / 22 保留在上游，J2.11 / 12 和 J3.11 / 12 各有独立的 SCL、SDA 铜网。R25–R28 为四个下游 2.2 kΩ 上拉。上电后两路均关，向 7 位地址 0x70 写控制字并发出 STOP 后再访问模块。

The mux can physically select only one module at a time. Serialize the mux write and subsequent transfer under one bus lock, including hot-plug handling. Confirm U8's final address, combined pull-up current and bus capacitance. Clock stretching, a stuck-low module and reset recovery require system testing.

| 写入 U17 / Write | 接通通道 / Selection | 模块事务 / Module transaction |
|---|---|---|
| 0x00 | 全断 / Neither | No module at 0x50 |
| 0x04 | SC0 / SD0 | J2 at 0x50 |
| 0x05 | SC1 / SD1 | J3 at 0x50 |

### 使能、复位与保护 / Enables, reset and protection

| 级 / Stage | 硬件连接 / Hardware contract |
|---|---|
| U18 | [TPS3808G01DBVR](https://www.ti.com/lit/ds/symlink/tps3808.pdf) 由主 3.3 V 供电，AUX 接 MR# 并由 R35 下拉。R29/R30 分压检测 ORing 后的 12 V，名义门限约 10.733 V。R33 上拉输出 VDDQ_EN，驱动 U9.5。 |
| U19 | VDDQ_EN 接 MR#。R31/R32 取样 VDDQ，名义门限约 1.061 V。R34 上拉输出 VDDQ_PGOOD。C499、C500 各 470 pF，接两片监控器的 CT。 |
| U20 | [SN74LVC1G08DBVR](https://www.ti.com/lit/ds/symlink/sn74lvc1g08.pdf) 对 VDDQ_EN 和 VDDQ_PGOOD 做与运算。VCORE_EN 接 U10.7、U10.27，R20 下拉。 |
| U21 | VCORE_EN 与 U10.4 的 VCORE_PGOOD 生成 PWR_READY。R21 上拉开漏状态，指示灯由门电路输出驱动。 |
| U22 | 仅在 PWR_READY 与 HOST_PERST_N 同为高时释放 U1.L15。J1.A11、J4.10 保持在主机侧，R36 下拉本地 PCIE_PERST_N。 |

U18 qualifies the ORed input and the auxiliary logic level. U19 independently measures the VDDQ rail. U20–U22 qualify core enable, aggregate ready and local reset release. Across the [32 static input combinations](../releases/rev06/manufacturing/SEQUENCE_TRUTH_TABLE.csv), only the all-valid case releases reset. This exercise assumes valid main 3.3 V and settled supervisor delays. AUX acts on MR# as a logic input. It has no independent precision undervoltage detector. U9 and U10 are conceptual regulators with explicit enable and open-drain PGOOD assumptions. Confirm the pin functions, tolerances, delay and pre-bias behavior against selected devices. Verify loss of main supply, clock stability, host reset timing and power-off leakage before energizing a prototype.

D5–D17 为 [TI TPD1E05U06DYAR](https://www.ti.com/lit/ds/symlink/tpd1e05u06.pdf)，1 脚接信号，2 脚接地。覆盖 JTAG 四线、主机复位、两路光模块 I²C、插槽 SMBus 以及两路模块复位。板级放电路径及接口抗扰度仍需实测。The 13 shunts protect four JTAG signals, host reset, both downstream I²C links, slot SMBus and the two module resets. Verify the return inductance and clamping voltage with the final chassis and cable assembly.

## 05　装配和机械 / Assembly and mechanics

524 个封装有 529 条闭合庭院，J1 和 H1–H4 跨双面。按同面闭合边界中心线检查，正面 21,945 组合，背面 50,721 组合。两面最小间距均为 0.200 mm。全部编号焊盘位于所属庭院内，最小包络余量 0.060 mm。8,205 段走线、2,349 个过孔及铺铜等构成的 13,057 个几何对象按接触关系独立合并，292 个网络无跨网短接、断开或无端点孤岛。J1 槽电、J5 辅助电源、共漏极输出和地分别为独立铜分量。

- **L1–L4**　相距 11.00 mm，保留 7.75 mm 名义 STEP 本体，庭院扩至 8.16 × 8.16 mm，给 8 mm 本体留边。相邻两列 MLCC 分别左移 0.325 mm。各电感与最近邻庭院相距 0.220 mm。An actual 220 nH high-current part still requires terminal, saturation-current, temperature and height checks. Leave all four DNI until the vendor drawing fits.
- **J2/J3**　每笼 10 个接地屏蔽脚，孔径 1.05 mm，排距 19.00 mm。圆角庭院包住整个铜环，距 R12/R14 最近 0.208 mm。The current pattern defines shield stakes. A selected connector and cage drawing must define any additional locating holes, latch clearance, insertion depth and bracket opening before fabrication. Both cages remain DNI.
- **H1–H4**　3.18 mm 非金属化安装孔。双面庭院半径 3.50 mm，全层禁布区名义半径 3.53 mm，禁止走线、过孔、铺铜和其他封装。H4 到最近铜边、过孔环、焊盘、走线分别为 3.528、3.876、4.323、13.565 mm。The H4 courtyard has 0.713 mm to the closest components on either side. Confirm screw head, insulating washer, heatsink, board-edge and chassis stack tolerances in the final assembly.

STEP uses actual board geometry and simplified packages. An independent FreeCAD readback found a valid compound with 3,298 solids, 32,320 faces and bounds of 167.65 × 68.90 × 15.75 mm. The GLB contains 762 meshes and 369,758 indexed triangles before instancing. These models support interference review. Confirm CEM fit, airflow, structural loads, material declarations and supplier drawings independently.

[顶部 / Top](figures/render_top_3d_rev06.png) · [底部 / Bottom](figures/render_bottom_3d_rev06.png) · [STEP](../releases/rev06/mechanical/nova_ax16_20l_rev06.step) · [GLB](../releases/rev06/mechanical/nova_ax16_20l_rev06.glb)

## 06　制造包与核验 / Manufacturing package

KiCad 10.0.6 的原始 DRC、重新铺铜 DRC、图板一致性以及 8 页 ERC 均为 0 错误、0 警告、0 排除、0 忽略。三轮板级检查未连接项均为 0。导出的原理图网表与 PCB 的 524 个位号及 2,461 个编号焊盘一致。四份 JSON 保留全部检查级别。

The IPC-2581C export synchronizes each BOM RefDes package reference with the corresponding CAD Component, with 524 exact matches and 47 CAD packages. The independent transform check compares footprint pin coordinates, side, net and location against physical copper PinRefs. All **3,183/3,183** match within 1 nm, including the 24 pins of C418–C429. The Rev 0.4 negative control still detects its 24 mismatches. The IPC-D-356A reader reconciles 4,814 records, including 2,387 plated holes, 2,423 surface sites and 4 NPTHs. Its 292 abbreviated net names are unique.

| 交付项 / Files | 复核要点 / Review |
|---|---|
| [制造图 / Fabrication](../releases/rev06/manufacturing/FAB_DRAWING_rev06.pdf) · [装配图 / Assembly](../releases/rev06/manufacturing/ASSEMBLY_DRAWING_rev06.pdf) | A2 fabrication sheet and two A0 assembly sheets, all vector. The bottom assembly is viewed from below. |
| [Gerber](../releases/rev06/manufacturing/gerbers/) · [Excellon](../releases/rev06/manufacturing/drill/) | 20 copper plus 7 process layers. Separate PTH and NPTH files. CAD Y points down. |
| [IPC-2581C](../releases/rev06/manufacturing/ipc2581/pcie_accel_20l_rev06.xml) · [封装核对 / Packages](../releases/rev06/manufacturing/IPC_PACKAGE_CHECK.csv) · [IPC-D-356A](../releases/rev06/manufacturing/pcie_accel_20l_rev06.d356) | Preserve net names and coordinates. Review in an independent CAM tool before board-shop release. |
| [背钻 / Backdrill](../releases/rev06/manufacturing/BACKDRILL_TABLE.csv) · [VIPPO](../releases/rev06/manufacturing/VIPPO_TABLE.csv) | 12 front and 90 back cuts. Minimum tool-edge margin 0.1505 mm. Of 1,616 via-in-pad centers, 56 require both operations. Verify residual by microsection and retain the far-side cap. |
| [评审 BOM / Review BOM](../releases/rev06/manufacturing/BOM_REVIEW_rev06.csv) · [变更 / Delta](../releases/rev06/manufacturing/REV06_BOM_DELTA.csv) | 498 candidates, 13 concepts, 8 DNI and 5 PCB features. Review MPNs, pad geometry and placement before procurement. |

## 07　复建与边界 / Reproduction and limits

工程自带专属符号、封装与库表。请从 `hardware/rev06/` 打开工程，保留相对于 `releases/rev06/mechanical/envelopes/` 的目录关系。分离工程可避免改动旧版共享库表。执行下列命令时工作目录为项目根目录。The two scripts read the frozen board, historical project modules, audits and component envelopes. Keep the KiCad 10.0.6 libraries available and use FreeCAD's Python for the STEP check. The default reader uses the macOS app bundle. Set `FREECAD_PYTHON` for a different installation.

```sh
python3 sim/apply_rev06_fixes.py --export
python3 sim/eval_rev06_compare.py
python3 -m pytest -q
shasum -a 256 -c releases/rev06/SHA256SUMS
```

The recorded environment used Python 3.9.6, NumPy 2.0.2, SciPy 1.13.1, Shapely 2.0.7, scikit-rf 1.9.0, lxml 6.1.3, Matplotlib 3.9.4, Pillow 11.3.0, ReportLab 3.6.13 and pypdf 6.19.0. The build normalizes export timestamps, equivalent graphic IDs, unordered dictionaries and package aliases. Trace order, pin transforms and polygon vertices remain intact. The extra `--render` option retraces the stochastic images. Existing renders are preserved by default.

[独立复建记录 / Independent build record](../releases/rev06/verification/rebuild.json) 收录 **206 项逐字节匹配**，包括 82 个 KiCad 源文件、47 个制造文件、21 个机械文件、4 个 PI 文件、51 个 SI 文件及 1 张眼图。光追及其合成图不计入独立确定性比较，已按交付字节纳入总清单。要复核第二份独立构建，可在两份项目各完成上述前两步后运行 `python3 sim/eval_rev06_compare.py --reuse-studies --compare-root ../second-build`。重用仿真时会核对 PCB 及每个 S4P 文件的哈希。

- Rev 0.5 SHA-256  `90b9ac7ad349201c67c77f478d86bf69ef9c7d37b8a5b1f6ec9ff36e76cb0536`
- Rev 0.6 SHA-256  `c4d12155c0fea09c8331923563179463b254e6e4d38de32a03b1f8cdc459c93a`

**范围说明 / Distribution scope.** Rev 0.6 交付清单中的文件已扫描个人路径、邮箱及密钥特征。开工时记录的 389 个历史文件哈希全部不变。冻结的 Rev 0.4 原理图网表 XML 仍在 source 字段保留一处历史个人路径，未纳入本次交付。仅分发清单内文件。The Rev 0.6 inventory is the distribution boundary. A pre-existing absolute home path remains in the frozen Rev 0.4 schematic netlist. Keep that historical file out of any external bundle. The repository regression suite passed 28 of 28 tests. Neither these tests nor the 29 engineering checks authorize procurement or production.
