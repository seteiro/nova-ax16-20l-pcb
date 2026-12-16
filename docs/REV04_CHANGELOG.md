# NOVA AX16 · Rev 0.4 工程变更 / Engineering changes

**29/29 项 CAD 与标称模型检查通过。** Rev 0.4 在 85 °C 下的 VDDQ 压降由 19.686 降至 8.537 mV，核心为 16.674 mV。49 对通道的 TDR 中位数及分总线均衡眼图通过指定门槛。完整波形仍有阻抗突变，沿用原均衡设置时有 23 对眼图未达标。

**29/29 CAD and nominal-model checks passed.** VDDQ drop fell by 56.6% while core stayed below 20 mV. All 49 medians and bus-specific equalized eyes meet the requested limits. Local discontinuities remain. The original EQ misses the eye limits on 23 pairs. This is an engineering review of a concept board. Physical measurements and production qualification remain open.

[PCB](../hardware/pcie_accel_20l_rev04.kicad_pcb) · [原理图 / Schematic](../hardware/pcie_accel_20l_rev04.kicad_sch) · `../releases/rev04/manufacturing/pcie_accel_20l_rev04.pdf` · [JSON](../audit/rev04_comparison.json) · `../releases/rev04/manufacturing/` · [Top](figures/render_top_3d_rev04.png) · [Bottom](figures/render_bottom_3d_rev04.png)

![Four revisions and 49 serial pairs](figures/rev01_to_rev04_evolution.png)

## 四代对比 / Revision history

| 指标 / Metric | 0.1 | 0.2 | 0.3 | 0.4 | 判定 / Verdict |
|---|---:|---:|---:|---:|---|
| 板厚 / Thickness (mm) | 1.600 | 1.600 | 1.700 | 1.570 | PASS |
| +8% (mm) | 1.7280 | 1.7280 | 1.8360 | 1.6956 | PASS |
| 最小线宽 / Min track (mm) | 0.2000 | 0.0420 | 0.0762 | 0.0784 | PASS |
| RX14 TDR (Ω) | 47.472 | 91.835 | 85.014 | 85.129 | PASS |
| RX14 loss @ 16 GHz (dB) | 5.238 | 4.820 | 3.114 | 3.196 | PASS |
| RX14 原均衡 / Original EQ (mV) | 456.55 | 518.23 | 601.06 | 596.85 | PASS |
| RX14 原均衡 / Original EQ (UI) | 0.85938 | 0.87500 | 0.87500 | 0.87500 | PASS |
| 回流超距 / Return > 1.2 mm | 139 | 0 | 0 | 0 | PASS |
| Core @ 85 °C (mV) | 131.968 | 32.970 | 16.674 | 16.674 | PASS |
| VDDQ @ 85 °C (mV) | 19.841 | 4.812 | 19.686 | 8.537 | PASS |
| 10 kHz–30 MHz peak (mΩ) | 11.407 | 6.215 | 1.626 | 1.771 | PASS |
| 最大镜像残铜差 / Mirror delta (pp) | 1.27840 | 0.73272 | 0.75891 | 0.60942 | PASS |
| DRC raw | 0 | 0 | 0 | 0 | PASS |
| DRC refilled | 0 | 0 | 0 | 0 | PASS |

前三版沿用封存的审计数据，本次按 Rev 0.4 的共同阈值重新判定，板厚从各 PCB 直接读取。Rev 0.3 与 Rev 0.4 的串扰另用相同算法重算。Rev 0.4 的 RX14 损耗与 PDN 峰值均比 0.3 略高。

The first three columns preserve archived model results. Current common limits are applied retrospectively. Thickness comes from each PCB. Both latest layouts were reprocessed for coupling. The thinner board trades some RX14 insertion loss and PDN margin for mechanical headroom and lower VDDQ drop.

## 叠层与电源 / Stack and power

- 20 层镜像 Megtron 6，Dk 3.34，Df 0.0037。标称 1.570 mm 包含两侧各 10 µm 阻焊。±8% 对应 1.4444–1.6956 mm，距 1.70 mm 上限仅余 4.4 µm。若按 +10% 生产则达到 1.727 mm，必须约定成品插接区厚度并测量镀金、倒角及阻焊后的实物。
- The mirrored 20-layer stack includes both 10 µm masks. The specified ±8% envelope leaves only 4.4 µm of upper clearance. A +10% process exceeds the requested envelope. Confirm finished edge thickness, plating and bevel with the fabricator.
- 铜厚从正面至中心为 `35, 12, 12, 12, 12, 12, 12, 12, 70, 70` µm，反面镜像。19 层介质从正面到中心为 `65, 54, 70, 54, 54, 70, 54, 38, 38, 38` µm，中心 38 µm 只计一次。全板 7,711 段线，最窄 78.4 µm，约 3.087 mil。无 Rev 0.4 DRU 或项目 DRC 排除项。
- Inner / outer widths in µm are PCIe 106 / 176, optics 78.4 / 130 and DDR 110 / 188. The trace floor is 76.2 µm. Confirm the 38 µm gaps, resin fill between 70 µm planes, 12 µm reference foils, VIPPO, material tolerances and coupon impedance before fabrication.
- In9 的 VDDQ 分区边界由 y = 34 移到 48 mm，保留 +12 V 主干及 U9 输入缺口。实铺面积从 3938.7 增至 5690.9 mm²，In9 / In10 同步从 35 增至 70 µm。核心继续使用 In8 / In11 双层 70 µm。
- In9 gains width and doubles in thickness. In10 mirrors its copper weight. Positive-plane P1 finite elements use 8 A VDDQ and two identical 30 A core sheets at 85 °C. Fine grids are 0.28 / 0.30 mm with a 0.48 mm cross-check. The model assumes ideal plated posts and omits ground, barrel, contact, package and VRM drops.
- 沿用 Rev 0.3 去耦阵列。10 A 阶跃模型的峰值出现在 130.09 kHz。按安装位置分布复核为 1.870 mΩ，C −20% 且 L +20% 时为 2.175 mΩ。100 MHz 为 5.910 mΩ，已超出判定频段。
- The retained decoupling network is fitted site by site to the same two-bank line model. The distributed and C/L sensitivity cases are reported separately. Package, die, mutual ESL and lateral spreading remain outside this model.

## 49 对通道和 DDR5 / Serial and memory sweeps

| 总线 / Bus | 数目 / Count | TDR min / median / max of medians (Ω) | 0–1100 ps extrema (Ω) | Worst loss @ Nyquist (dB) | Worst @ 16 GHz (dB) |
|---|---:|---:|---:|---:|---:|
| PCIe, incl. REF | 33 | 84.656 / 85.095 / 87.650 | 59.84–112.14 | 4.621 | 4.621 |
| QSFP28 | 16 | 99.436 / 99.665 / 100.982 | 53.22–109.03 | 3.808 | 4.195 |
| DDR DQ, CA, control | 50 | 40.711 / 40.970 / 41.795 | 23.46–46.15 | 1.822 | 7.400 |
| DDR DQS, CK | 5 | 81.136 / 81.694 / 82.293 | 63.55–84.56 | 2.013 | 8.519 |

- PCIe 包含 16 RX、16 TX 与 1 REFCLK，两个光口各 4 RX 和 4 TX。16 GHz 最差为 PCIE_TX15 的 4.621 dB。49 对串行通道 0.1–16 GHz 的最大插损为 6.352 dB，位于 QSFP2_RX1 的 15.300 GHz，高于光口奈奎斯特频率。标称对内飞行时间差最大 0.000000 ps。回流过孔核对 332 处，最远 1.1705 mm。
- The sweep combines both complex odd-mode legs over 0–96 GHz with 25 MHz bins. PCIe uses 16 GHz Nyquist, optics 12.890625 GHz and DDR 3.2 GHz. The 49-pair sweep peaks at 6.352 dB on QSFP2_RX1 at 15.300 GHz, above optical Nyquist. The first unresolved TX DC-block bin uses 6.25 MHz midpoint quadrature. Coupled cross sections and via stubs are nominal, without backdrilling. Equal CAD flight times do not establish manufactured skew.
- 使用 15 ps 阶跃，判定窗口分别为 200–700 ps 和往返时间的 20%–80%。瞬时最低 53.22 Ω（QSFP2_RX1），最高 112.14 Ω（PCIE_TX15）。两个窗口的中位数达标，瞬态极值仍需定位反射。每对数据见 JSON 的 `rev04.signal_integrity.serial`。
- The TDR gates apply to the median in both apertures. Full local extremes are retained, including via and AC-block discontinuities. These require fixture-aware validation. Neither a pointwise impedance guarantee nor a BER claim follows from these checks.
- 32 GT/s、800 mVpp、PRBS15 一周期、64 点/UI、6 mV RMS 噪声、0.6 ps RMS 抖动及 5 抽头 DFE。各总线统一采用 FFE [0, 1, 0]。PCIe 的 CTLE 零点为 9 GHz、极点为 14 / 36 GHz，光口压力测试为 1.2 GHz 与 1.62 / 35 GHz。最小眼高 520.82 mV（QSFP2_RX1），最小眼宽 0.859375 UI（QSFP1_RX1）。
- One receiver preset per bus was selected in simulation. The archived 8 GHz zero, 14 / 36 GHz poles and FFE [−0.04, 0.88, −0.08] remain in each lane’s `legacy_eye`. The 32 GT/s test on the 100 MHz reference and 25.78125 Gb/s optical lanes is a stress comparison. Receiver realizability, simultaneous aggressors, connectors, package, solder mask, PVT and BER need separate validation.

### 串扰与宽边耦合 / Crosstalk and broadside coupling

| 通道 / Scope | NEXT 0.3 → 0.4 (dB) | 0.4 aggressor → victim @ GHz | FEXT 0.3 → 0.4 (dB) | 0.4 aggressor → victim @ GHz |
|---|---:|---|---:|---|
| PCIe | -36.13 → -37.26 | PCIE_RX15 → PCIE_RX12 @ 16.0 | -33.15 → -34.79 | PCIE_RX15 → PCIE_RX12 @ 16.0 |
| QSFP28 | -3.70 → -26.11 | QSFP2_TX4 → QSFP2_RX2 @ 14.1 | -22.61 → -51.29 | QSFP2_RX2 → QSFP2_TX4 @ 16.0 |
| QSFP broadside | -3.70 → -26.11 | QSFP2_TX4 → QSFP2_RX2 @ 14.1 | -22.61 → -51.29 | QSFP2_RX2 → QSFP2_TX4 @ 16.0 |
| DDR5 | -27.00 → -28.56 | DDR5_ODT → DDR5_ALERT_N @ 3.2 | -21.92 → -23.60 | DDR5_DQ25 → DDR5_DQ24 @ 3.2 |
| DDR broadside | -31.53 → -49.89 | DDR5_DQS1 → DDR5_CS_N @ 3.2 | -25.41 → -26.80 | DDR5_DQ10 → DDR5_CA0 @ 3.2 |

QSFP 重新分配八个内层通道，在六对蛇形补偿线的入口沿对角线平移 2.65 mm 并等长折返，错开 ASIC 入口。移位的 13 颗地孔逐孔核对六层地铜。DDR5 的 CA2、CA6、CA10 横向干线从 y = 19.1 移至 20.0 mm，两端竖线等量增减。相邻布线层投影间距小于 0.24 mm 的 QSFP 累计平行段从 197.223 降至 9.788 mm，最长段从 6.912 降至 0.642 mm。DDR5 从 31.312 降至 18.009 mm，仍有残留。

Both layouts use the same first-order mixed-mode screen. It accumulates parallel-run contributions coherently for one aggressor at a time. Routed order defines the near end. The search spans 2.5 mm on the same and adjacent signal layers. Even/odd finite-volume cuts use mean width and 10 / 25 / 50 µm pitch bins. Frequency steps are 100 MHz through 16 GHz or 3.2 GHz for DDR. Treat values below −100 dB as unresolved. Plane apertures, coupled vias, crossings and multiple scattering are omitted. No absolute crosstalk mask was specified. The checks track improvement against Rev 0.3.

### DDR5 四个字节 / Four DDR5 bytes

| Byte | DQ TDR (Ω) | DQS TDR (Ω) | Max abs DQ–DQS (ps) | Worst DQ @ 3.2 GHz (dB) | NEXT / FEXT (dB) |
|---|---:|---:|---|---:|---:|
| 0 | 40.82–41.40 | 82.29 | 37.405 (DDR5_DQ1) | 0.570 | -29.20 / -23.60 |
| 1 | 40.71–40.97 | 81.69 | 31.655 (DDR5_DQ9) | 0.425 | -29.16 / -26.80 |
| 2 | 40.71–40.97 | 81.69 | 31.655 (DDR5_DQ16) | 0.425 | -29.16 / -26.93 |
| 3 | 40.82–41.40 | 82.29 | 37.405 (DDR5_DQ24) | 0.570 | -29.20 / -23.60 |

每组核算 8 条 DQ 与一对 DQS，另含 14 条 CA、CK、CS、ODT、RESET、ALERT，共 55 条逻辑路径。DQ 对 DQS 最差偏差为 37.405 ps，需用器件时序预算与训练模型复核。

The memory screen uses 40 Ω single-ended and 80 Ω differential references. Fly-by routes terminate at the last load with intermediate barrel shunts. All taps, per-byte statistics and per-net spectra samples are retained in the JSON. Timing training, actual IC loads and a DDR compliance mask remain open.

## 原理图与制造 / Schematic and manufacturing

顶层加七张子图，覆盖 ASIC、DDR5、PCIe、双光口、电源、控制和旁路。按实物封装反建概念器件的引脚图，电气方向含工程假设。J1 与 U8 的 16 个 NC 焊盘分别独立。新增背面 R24，1 kΩ 上拉 DDR5_ALERT_N 至 VDDQ，直接落在原走线上。实际阻值需随存储器和控制器规格核对。

The hierarchy and local symbol and footprint libraries travel with the PCB. KiCad netlist export matches 455 references, 2,300 numbered pads and 264 signal/power nets plus isolated NC nets. Source flags mark the ORing drains and inductor outputs. Vendor pinouts and electrical types require confirmation. Missing custom 3D models leave some CAD lands visible in the ray traces.

KiCad 10.0.6 的原始与重铺 DRC、板图一致性检查及 ERC 均为零报告项，使用默认忽略列表，未自定义豁免。导出 27 个 Gerber、2224 个镀孔、4 个非镀孔，最小孔厚径比 7.85。IPC-2581 XML 复核层数、铜厚、孔数和器件标号，尚未进行板厂 CAM 导入测试。

The raw and refill reports, separate PCB parity run, ERC, netlist XML, PDF, drill, Gerbers and IPC-2581 are in `../releases/rev04/manufacturing/`. The JSON records KiCad default ignored checks, artifact digests, conserved power connectivity and the fitted AC sweep to 100 MHz.

## 判定与复现 / Checks and reproduction

| 检查 / Check | 门槛 / Requirement | Rev 0.4 |
|---|---|---|
| `min_track_width_mm` | >= 0.0762 mm | PASS |
| `tdr_median_ohm` | 82 to 88 ohm inclusive | PASS |
| `il_16ghz_db` | < 5 dB | PASS |
| `worst_lane_il_db` | < 5 dB | PASS |
| `equalized_eye_height_mv` | > 500 mV | PASS |
| `equalized_eye_width_ui` | > 0.85 UI | PASS |
| `missing_return_vias` | 0 out of 332 above 1.2 mm | PASS |
| `core_drop_85C_mV` | <= 20 mV @ 60 A | PASS |
| `pdn_peak_10k_30M_mohm` | <= 2.55 mOhm | PASS |
| `max_mirror_delta_pp` | < 1.5 pp | PASS |
| `shared_input_copper` | J1 and J5 isolated | PASS |
| `drc_raw_total` | 0 issues | PASS |
| `drc_refilled_total` | 0 issues | PASS |
| `ddr_drop_85C_mV` | <= 10 mV @ 8 A | PASS |
| `nominal_mm` | <= 1.57 mm | PASS |
| `plus8pct_mm` | <= 1.696 mm | PASS |
| `stackup` | 20 mirror-symmetric copper layers, >=1.44 mm at -8% | PASS |
| `clearance_rules` | No DRU or project overrides, >= 3 mil width floor | PASS |
| `full_sweep` | 33 PCIe, 16 QSFP, 55 DDR, 4 bytes | PASS |
| `pcie_tdr` | All lane medians 82–88 ohm in both apertures | PASS |
| `pcie_eye` | 32 GT/s EQ >500 mV and >0.85 UI for every lane | PASS |
| `qsfp28_tdr` | All lane medians 95–105 ohm in both apertures | PASS |
| `qsfp28_eye` | 32 GT/s EQ >500 mV and >0.85 UI for every lane | PASS |
| `broadside_reduction` | QSFP worst NEXT and FEXT lower than Rev 0.3 | PASS |
| `ddr_broadside_reduction` | DDR worst adjacent-layer NEXT and FEXT lower than Rev 0.3 | PASS |
| `erc` | 8 sheets with no reported issues | PASS |
| `schematic_parity` | No PCB parity issues or netlist discrepancies | PASS |
| `pdn_by_site_x` | <= 2.55 mOhm | PASS |
| `pdn_sensitivity_minus20pct_C_plus20pct_L` | <= 2.55 mOhm | PASS |

| Revision | SHA-256 |
|---|---|
| 0.1 | `bac63a8cb2502cf093310ad6825a22fb73a96d86a88fddc82339bacf557f8c51` |
| 0.2 | `ea5fa3875ada509e2d961764384a678da463da57d2777b9e01d242ccae08cc05` |
| 0.3 | `9bde1c55e9c0c0dc95c9a46ff8055284b5591d459b888b8239e6fd4bcd81cb4d` |
| 0.4 | `1a639dd2f1203a9dd2f1c4a145b5563620d499dd9194afae2c5934f115966265` |

从仓库根目录运行以下命令，生成器只读 Rev 0.3。Run from the repository root with KiCad 10, the repository’s Python dependencies and local KiCad model libraries.

```sh
python3 sim/apply_rev04_fixes.py --export
python3 sim/eval_rev04_compare.py
python3 -m pytest -v
```
