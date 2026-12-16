# NOVA AX16 · Rev 0.2 改版记录 / Engineering change log

**工程评审版，暂停制造、装配与上电。** 双轮 DRC 通过。核心压降和交流阻抗仍超预算，器件球图、原理图、电热和反灌保护尚未签核。

**Engineering review only. Hold fabrication, assembly and power-up.** Both DRC passes are clean. Core drop and AC impedance exceed the assumed limits. Pin maps, schematic parity, power, cooling and reverse-current behavior need validation.

[PCB](../hardware/pcie_accel_20l_rev02.kicad_pcb) · [Project](../hardware/pcie_accel_20l_rev02.kicad_pro) · [Rules](../hardware/pcie_accel_20l_rev02.kicad_dru) · [JSON](../audit/rev02_comparison.json) · `../releases/rev02/manufacturing/` · [Top](figures/render_top_3d_rev02.png) · [Bottom](figures/render_bottom_3d_rev02.png)

![Rev 0.1 and 0.2 numerical comparison](figures/rev01_vs_rev02_compare.png)

## 实板文件对照 / CAD and model comparison

Rev 0.1 使用冻结审计的板内标称低损耗 FR-4 与实际标值。Rev 0.2 重新读取走线、钻孔、叠层、焊盘和 KiCad 填铜。距离和 DRC 来自 CAD，SI、PI 和眼图均为模型值。

The baseline uses the frozen board_nominal channel and fitted capacitor mix. The revised run reads actual board geometry. The A0 hypothetical FR-4 and uniform-width backdrilled cases are excluded. No bench data were collected.

| 指标 / Metric | Rev 0.1 | Rev 0.2 | Δ |
|---|---:|---:|---:|
| 超距高速孔 / HS vias beyond 1.2 mm | 139 | 0 | -139 |
| 最大回流距离 / Max return distance (mm) | 4.34806 | 1.17047 | -3.17759 |
| RX14 TDR 中位值 / median (Ω) | 47.472 | 91.835 | +44.363 |
| RX14 TDR 最低 / minimum (Ω) | 45.803 | 71.738 | +25.935 |
| RX14 TDR 最高 / maximum (Ω) | 86.114 | 94.508 | +8.393 |
| RX14 16 GHz 插损 / insertion loss (dB) | 5.2382 | 4.8197 | -0.4185 |
| TX15 最差通道 / worst lane IL (dB) | 7.1905 | 6.5411 | -0.6494 |
| RX14 16 GHz Sdd11 (dB) | -8.921 | -14.832 | -5.911 |
| 32 GT/s 原始眼高 / raw eye (mV) | 314.766 | 350.050 | +35.284 |
| 均衡眼高 / equalized eye (mV) | 456.554 | 518.231 | +61.677 |
| 均衡眼宽 / equalized width (UI) | 0.859375 | 0.875000 | +0.015625 |
| 均衡最差码型界 / EQ worst-pattern bound (mV) | 434.054 | 517.305 | +83.251 |
| In3 60 A · 85 °C 最大压降 / core drop (mV) | 131.968 | 32.970 | -98.998 |
| In7 8 A · 85 °C 最大压降 / DDR drop (mV) | 19.841 | 4.812 | -15.029 |
| 10 kHz–30 MHz 核心峰值 / peak impedance (mΩ) | 11.40703 | 6.21524 | -5.19179 |
| 镜像残铜率最大差 / max coverage delta (pp) | 1.27840 | 0.73272 | -0.54568 |
| 过孔 / vias | 1990 | 2091 | +101 |
| 总钻孔 / drill hits | 2032 | 2133 | +101 |
| 最大厚径比 / max aspect ratio | 5.333 | 8.000 | +2.667 |

## ER-004 · 回流 / Return paths

87 个新增贯穿地孔覆盖 139 个原超距点，逐孔核实与 In1、5、9、10、14、18 六层连续地铜相接。136 个在 0.85 mm 内，137 个在 1.0 mm 内。受局部走线限制，PCIE_TX01_N 与 PCIE_RX02_P 各为 1.17047 mm。332 个高速孔全部通过 1.2 mm 筛查，其中跨参考面超距从 124 降至 0。逐点记录见 JSON 的 rev02.return_path.original_outliers。

A 25 µm placement grid screened existing pads, via lands and tracks on all layers. One return may serve several launches. Minimum new-stitch edge clearances are 0.3168 mm bore to bore, 0.1780 mm bore to track and 0.1154 mm land to pad. The finite-width scan still finds 85 BGA corridor regions. Proximity alone cannot prove field continuity.

## ER-002 · 叠层与通道 / Stack and channel

板厚保留 1.60 mm。四层 70 µm 铜增加 208 µm，重新分配介质厚度。外侧两层介质 76 µm，中心 42 µm，其余 16 层各 52 µm。内层信号铜 12 µm，六层地铜 18 µm，外铜 35 µm。19 层介质标注 Megtron 6 R-5775(N)，Dk 3.34、Df 0.0037。需板厂核实玻纤布、含胶量、填隙、压合厚度和铜粗糙度。

| 走线 / Class | F & B (µm) | Inner (µm) | 代表截面 / Representative sections |
|---|---:|---:|---|
| PCIe data + REFCLK | 194 | 60 | RX14 F.Cu 85.06 Ω · In13 85.10 Ω |
| QSFP28 + 125/156 MHz clocks | 146 | 42 | QSFP1_RX1 F.Cu 99.90 Ω · In13 99.55 Ω |
| DDR5 incl. DQ / DQS / CA | 200 | 68 | 40 Ω single-ended / 80 Ω pair design assumption |

With 52 µm gaps, a uniform 89 µm stripline would miss the target. The A0 finite-volume solver gives 82.21–85.10 Ω for PCIe and 97.43–99.90 Ω for QSFP at dominant pitches. The 332 signal holes use 0.20 mm bores in existing 0.50 mm lands. The six GND planes have 0.10 mm clearance and 0.09 mm minimum webs. The four 70 µm planes use 0.15 mm for both. This preserves ground between 0.8 mm-pitch launches.

通道沿用原 15 ps 阶跃，200–700 ps 取中位值，0–1100 ps 取极值。TDR 局部超出 85 Ω ±10%，仍需试片与实测。32 GT/s 眼图使用同一 PRBS15、噪声种子和均衡设置。信号过孔未背钻。

The channel uses [Panasonic material data](https://industrial.panasonic.com/content/data/EM/PDF/CDS_MEGTRON6_R-5775%28N%29_220401.pdf) at 13 GHz with assumed 0.4 µm Rq. Each trace uses its extracted width. The open-stub via approximation averages log diameter ratios over six 0.70 mm and four 0.80 mm antipads. Fills and return vias are screened separately. Connector, package, etched sidewalls and mask effects require further analysis.

## ER-003 · 两路理想二极管 / Dual ideal diodes

| 入口 / Inlet | 输入铜网 / Source | 控制器 / Controller | N-MOSFET | VCAP / CIN / COUT | 输出 / Drain |
|---|---|---|---|---|---|
| J1 A2 A3 B1 B2 B3 | +12V_SLOT | U15 | Q1 | C411 / C413 / C415 | +12V |
| J5 1–3 | +12V_AUX | U16 | Q2 | C412 / C414 / C416 | +12V |

按入口就近放置两组保护电路。EN 接本路 ANODE，GATE 独立，100 nF 0603 电荷泵电容跨接 VCAP 与 ANODE，输入和输出各 100 nF，选型需复核耐压与直流偏置。MOSFET 源极接输入，漏极与散热焊盘接 In16 主干。铜连接图核验七个独立网络各自连通，两路输入间无直通铜路。

- [TI LM74700QDBVRQ1](https://www.ti.com/lit/ds/symlink/lm74700-q1.pdf) · SOT-23-6 DBV · [LCSC C2941042](https://www.lcsc.com/product-detail/ORing-Controllers_TI-LM74700QDBVRQ1_C2941042.html)
- [TI CSD17577Q3A](https://www.ti.com/lit/ds/symlink/csd17577q3a.pdf#page=9) · 3.3 mm VSON · [LCSC C201632](https://www.lcsc.com/product-detail/C201632.html)

The copper graph joins intersecting pads, traces, pours and plated barrels, keeping transistor terminals separate. Check the proposed lands, paste and VIPPO with assembly engineering. Always-enabled ORing has no active current allocation, source qualification or inrush limit. Verify reverse leakage, dropout, unequal sources, thermal rise, overload and insertion transients on a controlled prototype before closing ER-003.

## ER-005 / ER-009 · 核心供电 / Core power

In3、In7、In12、In16 镜像升级至 70 µm。C108、C111、C113、C115、C120 保持原 0402 焊盘，改为 1 µF。局部 100 nF / 220 nF / 1 µF 由 10 / 7 / 0 变为 8 / 4 / 5，沿用冻结优化方案，80 个大容量位不动。

The 0.30 mm FEM mesh uses the refilled positive planes, with a 0.48 mm convergence check. The model excludes ground, barrels, contacts and package. Core loss at 85 °C is 1.773 W. Peak impedance occurs at 30.00 MHz on the 3,001-point sweep. The fitted mix is reported above. A fresh 136-combination search predicts 6.121 mΩ for 10 / 4 / 3, an unimplemented alternative. Validate regulator dynamics, MLCC bias, Kelvin drop and load steps. Both 25.5 mV and 2.55 mΩ targets remain open.

## ER-007 · 制造 / Fabrication

板面和图框统一 REV 0.2 与 20° PCIe CEM Bevel。斜面为名义标注，Gerber 平面轮廓不能定义切深。须回签连接器、硬金、双面切深、公差与残厚。原 45° 记录只适用于历史冲突追溯。

KiCad 10.0.6 `../releases/rev02/manufacturing/drc_raw.json` and `../releases/rev02/manufacturing/drc_refilled.json` report zero errors, warnings, exclusions and opens. The five original default ignored checks remain. No schematic is available. The project requires 42 µm minimum trace width, 100 µm minimum copper clearance, 170 µm hole-to-copper clearance and 250 µm hole spacing. Custom rules retain 200 µm spacing outside pours and small ground stitches, with 146 µm minimum surface traces. Obtain fabrication approval for these features, 75 µm stitch annuli, 8:1 PTH, 2 oz etching and planar filled/capped vias.

交付 27 张 Gerber、1 份作业文件、2,129 个金属化孔及 4 个非金属化孔。IPC-2581C 已解析，核对 20 铜层、408 个封装、2,091 个过孔和 42 个元件孔。外部 EDA 导入、翘曲与装配验证尚未进行。光追使用 KiCad 库的阻容和新增器件模型，未配模型的原板器件显示焊盘。

| Layer | Rev 0.2 Cu (µm) | Rev 0.1 coverage (%) | Rev 0.2 coverage (%) |
|---|---:|---:|---:|
| F.Cu | 35 | 17.11365 | 17.43130 |
| In1.Cu | 18 | 87.02509 | 89.54664 |
| In2.Cu | 12 | 4.16755 | 3.70053 |
| In3.Cu | 70 | 82.80198 | 85.24549 |
| In4.Cu | 12 | 4.19128 | 3.75925 |
| In5.Cu | 18 | 87.02509 | 89.54664 |
| In6.Cu | 12 | 4.35858 | 3.71798 |
| In7.Cu | 70 | 82.80374 | 85.32886 |
| In8.Cu | 12 | 4.58396 | 3.67049 |
| In9.Cu | 18 | 87.02509 | 89.54664 |
| In10.Cu | 18 | 87.02509 | 89.54664 |
| In11.Cu | 12 | 4.79819 | 3.65805 |
| In12.Cu | 70 | 82.45675 | 84.91342 |
| In13.Cu | 12 | 5.24196 | 4.09403 |
| In14.Cu | 18 | 87.02509 | 89.54664 |
| In15.Cu | 12 | 4.78133 | 4.02484 |
| In16.Cu | 70 | 82.68196 | 85.03912 |
| In17.Cu | 12 | 5.03086 | 4.39424 |
| In18.Cu | 18 | 87.02509 | 89.54664 |
| B.Cu | 35 | 15.83525 | 16.69858 |

## 复现 / Reproduce

独立制造包位于 `../releases/rev02/manufacturing/`，manufacturing/rev02 为仓库内相对符号链接。原测试要求原制造目录内每份文件均在冻结清单中。新包的逐文件 SHA-256 见 rev02.manufacturing.artifacts。

The frozen A0 manifest covers its entire manufacturing tree. The new package has a separate manifest and a relative directory symlink at manufacturing/rev02. Preserve symlinks on checkout or open the release directory directly.

Keep the PCB, project and custom rules together. Run from the repository root with requirements.txt, KiCad 10.0.6 and its 3D libraries. The build reads frozen inputs and writes Rev 0.2 files only.

~~~sh
python3 sim/apply_rev02_fixes.py --export
python3 sim/eval_rev02_compare.py
python3 -m pytest -v
~~~

- Rev 0.1 SHA-256  `bac63a8cb2502cf093310ad6825a22fb73a96d86a88fddc82339bacf557f8c51`
- Rev 0.2 SHA-256  `ea5fa3875ada509e2d961764384a678da463da57d2777b9e01d242ccae08cc05`

[原始问题与关闭标准 / Remaining release gates](ERRATA.md) · [Frozen audit](../audit/audit_report.json)
