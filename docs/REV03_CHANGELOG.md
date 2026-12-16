# NOVA AX16 · Rev 0.3 工程改版记录 / Engineering change record

**PASS · 13 项板级设计检查。** Rev 0.3 在标称模型下达到四项改版目标。相比 Rev 0.2，核心正电源平面压降下降 49.4%，带内阻抗峰值下降 73.8%。仍需板厂复核、样板测试和系统签核。

**PASS · 13 CAD and model checks.** The four requested design changes meet the specified nominal thresholds. Geometry and DRC come from KiCad. Electrical values are simulations. Fabrication, assembly and power-up still require engineering approval.

[PCB](../hardware/pcie_accel_20l_rev03.kicad_pcb) · [Project](../hardware/pcie_accel_20l_rev03.kicad_pro) · [Audit JSON](../audit/rev03_comparison.json) · `../releases/rev03/manufacturing/` · [Top view](figures/render_top_3d_rev03.png) · [Bottom view](figures/render_bottom_3d_rev03.png)

![Three revisions of the NOVA AX16 board](figures/rev01_02_03_evolution.png)

## 三代对照 / Comparison

| 项目 / Metric | Rev 0.1 | Rev 0.2 | Rev 0.3 |
| --- | ---: | ---: | ---: |
| 最小线宽 / Minimum track, mm | 0.2000 · PASS | 0.0420 · FAIL | 0.0762 · PASS |
| RX14 TDR 中位数 / Median, Ω | 47.472 · FAIL | 91.835 · FAIL | 85.014 · PASS |
| RX14 插损 / Loss at 16 GHz, dB | 5.238 · FAIL | 4.820 · PASS | 3.114 · PASS |
| 32 条 PCIe 通道最差插损 / Worst loss, dB | 7.190 · FAIL | 6.541 · FAIL | 4.647 · PASS |
| 均衡眼高 / EQ height, mV | 456.55 · FAIL | 518.23 · PASS | 601.06 · PASS |
| 均衡眼宽 / EQ width, UI | 0.859375 · PASS | 0.875000 · PASS | 0.875000 · PASS |
| 超距回流 / Returns beyond 1.2 mm | 139 · FAIL | 0 · PASS | 0 · PASS |
| 核心压降 / Core drop at 85°C, mV | 131.968 · FAIL | 32.970 · FAIL | 16.674 · PASS |
| 10 kHz – 30 MHz 峰值 / Peak, mΩ | 11.407 · FAIL | 6.215 · FAIL | 1.626 · PASS |
| 镜像残铜最大差 / Max. imbalance, pp | 1.27840 · PASS | 0.73272 · PASS | 0.75891 · PASS |
| J1 与 J5 直接共铜 / Shared input | Yes · FAIL | No · PASS | No · PASS |
| 原始 DRC / Raw issues | 0 · PASS | 0 · PASS | 0 · PASS |
| 重铺 DRC / Refilled issues | 0 · PASS | 0 · PASS | 0 · PASS |

电气门槛取 RX14 在 200–700 ps 内的 TDR 中位数 82–88 Ω，16 GHz 插损 < 5 dB，均衡眼高 > 500 mV、眼宽 > 0.85 UI。332 个高速换层过孔中，距最近 GND 孔超过 1.2 mm 的数量必须为零。另核对 32 条 PCIe 路径中的最差插损。

The trace floor is 3.000 mil or 76.2 µm. The largest mirrored copper difference must stay below 1.5 percentage points. The 60 A positive-plane limit is 25.5 mV at 85°C. The AC budget uses a separate 10 A step and 25.5 mV of ripple, giving 2.55 mΩ from 10 kHz through 30 MHz. Allocating the full 3% to each separate test leaves a combined transient budget to verify.

## 01 · 叠层、线宽与信号完整性 / Stack and signal integrity

20 层总厚 1.700 mm，含双面各 10 µm 阻焊。19 层介质由顶到底的厚度为 **72 / 55 / 93 / 55 / 55 / 93 / 55 / 48 / 48 / 48 / 48 / 48 / 55 / 93 / 55 / 55 / 93 / 55 / 72 µm**。按 [Megtron 6 R-5775(N)](https://industrial.panasonic.com/content/data/EM/PDF/CDS_MEGTRON6_R-5775%28N%29_220401.pdf) 标称材料建模，13 GHz 取 Dk 3.34、Df 0.0037，铜面 Rq 假设为 0.4 µm。外铜 35 µm，内层信号铜 12 µm，六张 GND 为 18 µm。

| 用途 / Function | KiCad layers | 说明 / Geometry |
| --- | --- | --- |
| Microstrip | F.Cu, B.Cu | 72 µm to ground |
| Ground | In1, In4, In7, In12, In15, In18 | Adjacent to every routing layer |
| Dual stripline | In2/3, In5/6, In13/14, In16/17 | 55 µm to the nearer ground, 93 µm between signal layers |
| Core 0.85 V | In8, In11 | 70 µm each, 48 µm to In7 and In12 respectively |
| Other rails | In9, In10 | 35 µm each, In9 split between VDDQ and +12 V, In10 dedicated to +3V3 |

原 In3 与地之间夹着信号层，直接把一层介质减到 48 µm 无法形成相邻电源地对。本次重排了铜层，内层高速走线到两张参考地的面间距离为 55 µm 与 160 µm。远侧距离包含 93 µm 介质和相邻信号层的 12 µm 高度。线宽依次为内层 / 表层，PCIe 111.6 / 183 µm，QSFP 与辅助时钟 76.2 / 137 µm，DDR5 115 / 200 µm。全板 7,622 段走线中，低于 3 mil 的数量由 4,750 降至零。异网走线间实测最小边距为 220.0 µm，此数仅统计线与线。

RX14 uses a 0.750 mm dominant surface pitch and 0.424 mm on In13. The isolated quasi-static sections are 85.04 Ω and 81.56 Ω. The cascaded response includes skin loss, dispersion and open stubs. With a 15 ps step the median is 85.014 Ω. The full 0–1100 ps range is 69.45–88.62 Ω, including launches. The 82–88 Ω gate applies to the median only. The worst PCIe loss occurs on PCIE_TX15. A seeded 32 GT/s PRBS15 simulation uses one 32,767-bit period, 64 samples/UI, FFE, CTLE and five DFE taps. Eye height uses the 1st and 99th percentiles. A single period cannot establish BER.

所有 87 个原有小回流地孔均接入六层地，最远的高速孔到地孔距离为 1.1705 mm。相邻信号层存在宽边耦合风险，按投影间距 < 0.24 mm 筛出 342 段异网平行重叠，其中 RX14 有 0 段。最长 6.912 mm，涉及 QSFP1_TX1_P 与 QSFP1_RX3_N。需重点做 QSFP 多导体场求解。每段孤立线截面均按相邻信号铜缺席处建模，不能由过孔距离推断串扰达标。

All 87 small return stitches contact all six ground fills. The nearest-ground test covers every high-speed transition. Adjacent signal layers have 342 close parallel projections. The longest is 6.912 mm on QSFP. The isolated RX14 model omits aggressors, mask, connectors, package parasitics and plane detours. Full-wave extraction and coupon measurements remain necessary.

## 02 · 并联供电 / Parallel power delivery

两张核心层的实际敷铜、钻孔、厚度及源负载位置一致。四相输出共用 84 个电源孔，U1 区域共用 25 个负载孔。把共用孔柱视为等电位连接后，可通过对称性把 60 A 分成两层各 30 A。分别在两张实际铜面求解，并逐节点核对电位。每层细网格有 199,497 个节点和 355,340 个三角形，电流守恒误差 9.70e-11 A。

The same P1 triangular FEM solver gives 16.552 mV at 0.48 mm mesh spacing and 16.674 mV at 0.30 mm. The two layers dissipate 0.895 W together. Ideal shared posts and equal fields justify parallel reduction. The result covers the positive planes only. Add barrel, ground, contact, regulator and package losses to estimate ball voltage.

**代价 / Trade-off.** VDDQ 移到 In9 分区并减至 35 µm 后，8 A、85°C 的压降从 4.812 mV 升至 19.686 mV。DDR 网格步长从 0.48 mm 细化到 0.28 mm，避免分区轮廓的边界网格缺口。The shared In9 layer increases DDR drop. Review VDDQ margin and the +12 V feed near U9 before release. Copper connectivity still separates J1 and J5 and joins the two MOSFET drains on +12 V. Reverse-current and hot-plug behavior require powered testing.

## 03 · 去耦与阻尼 / Decoupling and damping

共 143 颗核心去耦，其中 16 颗中心位于 U1 球阵范围内。80 颗 0805 保留在稳压器端。C110 与 C114 改用反几何 0306，每端各接两孔。六个既有位置改为 0201，新增 C417–C462，含四颗 220 µF 聚合物钽及沿球阵边缘布置的 100 nF 去耦电容。对每颗电容按网络查找焊盘内的实际孔，使用板图提取的孔距、孔径、叠层深度和假设 20 µm 镀铜估计安装回路。双孔焊盘仍按单回路保守估算。

The target-impedance approach follows the design principles discussed by [Larry Smith and Eric Bogatin](https://www.pearson.com/en-us/subject-catalog/p/bogatin-signal-and-power-integrity-simplified-3rd-edition/P200000000140?view=educator). Short current loops reduce mounting inductance. Controlled ESR damps the low-frequency mode. Smaller power-to-ground separation increases capacitance and reduces external loop inductance. See [AMD UG583 on mounting inductance](https://docs.amd.com/r/en-US/ug583-ultrascale-pcb-design/Capacitor-Mounting-Inductance) and [placement](https://docs.amd.com/r/en-US/ug583-ultrascale-pcb-design/Capacitor-Placement-Background). Capacitance steps and package counts are design choices for this board.

| 板上标称 / CAD value | 数量 / Qty | U1 下方 / Under U1 | Effective µF | ESR mΩ | ESL nH |
| --- | ---: | ---: | ---: | ---: | ---: |
| 220u_polyB | 4 | 0 | 220 | 15 | 1.2 |
| 47u_0805 | 40 | 0 | 31.932 | 3.053 | 0.87849 |
| 10u_0805 | 40 | 0 | 5.5422 | 4.9777 | 0.63822 |
| 4.7u_0402 | 6 | 0 | 3 | 9 | 0.45 |
| 2.2u_0402 | 6 | 0 | 1.76 | 13 | 0.45 |
| 1u_0306 | 7 | 1 | 0.85 | 10 | 0.18 |
| 1u_0402 | 10 | 4 | 0.50577 | 14.418 | 0.33941 |
| 470n_0306 | 7 | 1 | 0.41 | 18 | 0.18 |
| 220n_0402 | 4 | 2 | 0.12547 | 23.27 | 0.35108 |
| 100n_0402 | 2 | 2 | 0.094838 | 20.737 | 0.36236 |
| 100n_0201 | 13 | 2 | 0.084 | 24 | 0.3 |
| 47n_0201 | 2 | 2 | 0.042 | 23 | 0.3 |
| 10n_0201 | 2 | 2 | 0.0095 | 30 | 0.3 |

原有五种电容沿用仓库的 [Murata GRM 等效参数](https://www.murata.com/en-global/tool/data/spicedata/netlist-mlcc)。聚合物器件采用 [KEMET T520B227M2R5ATE015](https://search.kemet.com/component-documentation/download/specsheet/T520B227M2R5ATE015) 的 220 µF、2.5 V 与 100 kHz 下 15 mΩ 规格。新增 MLCC 的有效容值、ESR、ESL 及聚合物 ESL 都是假设，需用偏压、温度和封装对应的供应商曲线替换。0306 的三维外形采用缩放的 0603 模型。板上部分概念器件只有焊盘和丝印。

The original five GRM equivalents retain their frozen parameters. Added MLCC values and polymer ESL are engineering assumptions. The table excludes the via-pair parasitics, which are added per site in the calculation. A scaled 0603 STEP envelope represents the 0306 body. Some inherited concept footprints have no solid model.

- 两对平面经反焊盘和钻孔扣除后总计约 10.944 nF，Rev 0.2 为 4.545 nF。使用原审计的有损传输线与两个电容组模型，扫描 30,001 个对数频点，包含端点并局部细化全部峰值。最大值 1.6256 mΩ 位于 30.000 MHz。移除聚合物支路后，约 130.6 kHz 的峰从 1.561 升至 1.911 mΩ。
- The two-bank sweep peaks at 1.6256 mΩ. Resolving individual X positions yields 1.9660 mΩ. With effective capacitance down 20% and mounted branch inductance up 20% together, that model reaches 2.2777 mΩ. Neither variant resolves lateral current spreading in Y, mutual inductance or silicon and package resonances.
- 100 MHz 扩展视图为 6.428 mΩ。The extended plot reaches 6.428 mΩ at 100 MHz. The 2.55 mΩ test stops at 30 MHz.

## 04 · 制造复核 / Fabrication review

`../releases/rev03/manufacturing/drc_raw.json` 和 `../releases/rev03/manufacturing/drc_refilled.json` 均为零错误、零警告、零排除、零未连接。独立项目统一铜间距 0.10 mm、孔到铜 0.17 mm、孔到孔 0.25 mm，电源内层覆铜间距 0.15 mm，未设置 .kicad_dru 例外或项目级排除。沿用 KiCad 的五个默认忽略项，详见 JSON。没有原理图一致性验证。

Both KiCad 10.0.6 reports use all severities with the same default ignored checks as Rev 0.1. The 27 Gerbers, Excellon files (2,223 PTH and 4 NPTH) and `../releases/rev03/manufacturing/ipc2581/pcie_accel_20l_rev03.xml` agree on the relevant layer, drill and component counts. The XML contains 454 components and the 20 copper gauges match the CAD stack. Re-import into the fabricator's CAM system remains pending.

1.70 mm 是本任务给出的板厚上限，正公差余量为零。板厂需回签压合、玻纤含胶量、阻抗试条、双面 20° 斜边切深与硬金窗口。最小孔径 0.20 mm，厚径比 8.5 比 1，最小标称孔环 75 µm。必须评估填孔盖铜、套准、2 oz 蚀刻和局部翘曲。镜像残铜差最大的一对是 In2 与 In17。

At the requested upper thickness limit there is no room for positive fabrication tolerance. Confirm the connector drawing, press targets, 20° bevel, hard gold, 8.5-to-1 via plating, planar filled and capped vias, registration and physical pin maps. Copper symmetry screens global coverage only. SI/PI simulation and zero DRC cannot certify compliance or authorize power-up.

## 复现 / Reproduction

在仓库根目录执行。Use Python 3.9+, the repository simulation dependencies and KiCad 10 with the STEP libraries installed.

```sh
python3 sim/apply_rev03_fixes.py --export
python3 sim/eval_rev03_compare.py
python3 -m pytest -v
shasum -a 256 hardware/pcie_accel_20l*.kicad_pcb
```

脚本只读取旧版电路板与审计记录。旧版 SI 波形和装配后的 PDN 曲线会重新计算并校验。Legacy DC, DFM and DRC values come from the frozen audit snapshots. Rev 0.3 uses the generated PCB, saved fills, DRC and exported files. Export timestamps may change.

| PCB | SHA-256 |
| --- | --- |
| Rev 0.1 | `bac63a8cb2502cf093310ad6825a22fb73a96d86a88fddc82339bacf557f8c51` |
| Rev 0.2 | `ea5fa3875ada509e2d961764384a678da463da57d2777b9e01d242ccae08cc05` |
| Rev 0.3 | `9bde1c55e9c0c0dc95c9a46ff8055284b5591d459b888b8239e6fd4bcd81cb4d` |
