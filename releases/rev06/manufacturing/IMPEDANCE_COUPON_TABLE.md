# NOVA AX16 · Rev 0.6 · 阻抗测试条 / Impedance coupons

**工程评审件，暂缓制造。Engineering hold.** Confirm finished conductor profiles, material lots, launch geometry, press data and reference-plane continuity with the fabricator before artwork compensation.

## 截面和量测 / Cross-sections and measurement

Use the actual 20-layer layup in the [fabrication drawing](FAB_DRAWING_rev06.pdf). All dimensions below are finished µm. For identical parallel lines the gap is pitch minus width. Each family’s target applies to the routed channel medians. Individual trim sections may differ. Include both a uniform reference line and a stepped replica of the routing on the same panel.

| Family | Layer | Adjacent return | Cu | Press gap | Actual widths on P legs | Pitch for reference sample | Channel target |
|---|---|---|---:|---:|---|---:|---|
| PCIe | F.Cu | In1.Cu | 35 | 65 | 132, 133, 134, 135, 136, 139, 140, 141, 142, 143, 148, 149, 150, 151, 152, 155, 156, 157, 159, 160, 161, 162, 163, 164 | 424 | 85 ± 3 Ω |
| PCIe | In3.Cu | In4.Cu | 12 | 54 | 88, 88.72, 91.6, 93.76, 94.48, 95.92, 97.36, 98.08, 103.84, 106, 106.72, 107.44, 108.16, 108.88, 110.32 | 424 | 85 ± 3 Ω |
| PCIe | In5.Cu | In4.Cu | 12 | 54 | 87.28, 88, 93.76, 96.64, 98.08, 106, 106.72, 107.44, 108.16, 109.6 | 424 | 85 ± 3 Ω |
| PCIe | In6.Cu | In7.Cu | 12 | 54 | 93.04, 93.76, 94.48, 97.36, 98.08, 106, 108.16, 108.88, 109.6 | 424 | 85 ± 3 Ω |
| PCIe | In13.Cu | In12.Cu | 12 | 54 | 87.28, 90.16, 93.04, 93.76, 94.48, 95.2, 97.36, 98.08, 101.68, 103.84, 106, 107.44, 108.16, 108.88, 110.32 | 424 | 85 ± 3 Ω |
| PCIe | In16.Cu | In15.Cu | 12 | 54 | 87.28, 88, 89.44, 93.76, 94.48, 97.36, 98.8, 103.84, 105.28, 106, 106.72, 107.44, 108.16, 108.88, 109.6, 110.32 | 424 | 85 ± 3 Ω |
| PCIe | B.Cu | In18.Cu | 35 | 65 | 132, 133, 134, 136, 138, 139, 140, 141, 143, 145, 147, 148, 149, 150, 151, 155, 156, 157, 160, 161, 162, 163, 164 | 424 | 85 ± 3 Ω |
| QSFP28 | F.Cu | In1.Cu | 35 | 65 | 118 | 424 | 100 ± 5 Ω |
| QSFP28 | In2.Cu | In1.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |
| QSFP28 | In3.Cu | In4.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |
| QSFP28 | In5.Cu | In4.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |
| QSFP28 | In6.Cu | In7.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |
| QSFP28 | In13.Cu | In12.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |
| QSFP28 | In14.Cu | In15.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |
| QSFP28 | In16.Cu | In15.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |
| QSFP28 | In17.Cu | In18.Cu | 12 | 54 | 78.4 | 424 | 100 ± 5 Ω |

Apply the 10 µm solder mask on both faces. Use the production copper treatment and weave orientation. Record the finished widths at top and base, spacings, copper and dielectric thicknesses, Dk and profile from cross-sections. Mirror coupons at both panel ends. Provide a two-launch thru plus two matched line lengths for de-embedding, and adjacent ground vias at both launches. Capture differential TDR with a 15 ps 10–90% step. For uniform lines report the middle 60% and all extrema. Use the channel replica for the 200–700 ps and 20–80% round-trip medians. Return calibrated four-port files through 16 GHz with launch definitions and loss at 15.25 and 16 GHz.

PCB 外层阻焊厚 10 µm。保留参考面、同批铜箔、玻纤方向及压合工艺。测试条应包括直段、实际变宽路径和两种长度的去嵌结构。记录切片实测与 TDR 全波形，禁止只以中值代替局部检查。DDR5 另做 40 Ω 单端及 80 Ω 差分试条，限值待内存拓扑签核。

## QSFP28 局部复刻 / Local replicas

Add the following eight buried segments at 78.4 µm width, 324 µm pitch and 245.6 µm gap. Reproduce their original 45° entry and exit transitions. The nominal local estimate is 95.799 Ω. Thin dielectric can push these below 95 Ω. Require process adjustment, coupon measurement and engineering review before release.

| Channel | Layer | Parallel length (mm) |
|---|---|---:|
| QSFP1_RX3 | In6.Cu | 6.652 |
| QSFP1_RX4 | In17.Cu | 7.124 |
| QSFP1_TX2 | In3.Cu | 3.252 |
| QSFP1_TX4 | In14.Cu | 5.052 |
| QSFP2_RX3 | In14.Cu | 5.952 |
| QSFP2_RX4 | In17.Cu | 7.124 |
| QSFP2_TX2 | In2.Cu | 3.252 |
| QSFP2_TX4 | In6.Cu | 4.952 |

## 压合敏感性 / Press sensitivity

| All 19 gaps | Board (mm) | PCIe static Ω | PCIe dual-window misses | QSFP static Ω | QSFP dual-window misses | QSFP neck Ω |
|---|---:|---|---:|---|---:|---:|
| 95% | 1.51840 | 82.120–82.307 | 0/33 | 93.647–94.584 | 0/16 | 93.221 |
| 100% | 1.57000 | 84.694–84.872 | 0/33 | 96.314–97.326 | 0/16 | 95.799 |
| 105% | 1.62160 | 87.179–87.348 | 0/33 | 98.878–99.957 | 0/16 | 98.264 |

依实压层位重定背钻深度。Recalculate backdrill depths from the pressed stack. Keep the 100 µm nominal residual and verify the 50 µm depth tolerance against the cut layer by microsection. Coupon measurements, supplier tolerances and calibrated three-dimensional via models remain open.
