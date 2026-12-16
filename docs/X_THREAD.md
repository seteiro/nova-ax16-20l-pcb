# NOVA AX16 · X 长帖草稿 / Thread draft

中英文各成一串。每条使用标题所列文件，配图说明不计入正文。数字按 [A0 总报告](../audit/audit_report.json) 的模型条件取舍显示位数。  
Post the Chinese and English versions separately. Each heading names the attachment. These are CAD findings and simulations.

### 01 / 12 · [x_blueprint_4k.png](figures/x_blueprint_4k.png)

1/12　两轮 KiCad DRC 都是 0 错误、0 警告、0 未连接。这张 AI 概念加速卡能上电吗？先别插。我们沿着 20 层铜、7,580 段走线和 1,990 个过孔，查到了规则检查之外的问题。

1/12 Two KiCad checks, each with zero errors, warnings or opens. Would you power this AI concept board? Hold off. We traced 20 layers, 7,580 segments and 1,990 vias to see what DRC leaves open.

### 02 / 12 · [render_top_3d.png](figures/render_top_3d.png) + [render_bottom_3d.png](figures/render_bottom_3d.png)

2/12　167.65 × 68.90 mm，1.60 mm 厚。PCIe x16、双 QSFP28、四颗 DDR5 x8。U1 和 DDR5 仍用概念球图，原板没有器件 3D 模型，也缺原理图。渲染展示的是裸板。

2/12 A 167.65 × 68.90 mm layout, 1.60 mm thick, with PCIe x16, two QSFP28 interfaces and four DDR5 x8 sites. U1 and DRAM use concept ball maps. No schematic or component models. These are bare-board renders.

### 03 / 12 · [si_sparam_tdr_compare.png](figures/si_sparam_tdr_compare.png)

3/12　RX14 长 74.001 mm。普通 FR-4 的 0.20 mm 走线对比 M6、3.5 mil、改反焊盘与背钻，TDR 中位 43.14 → 82.98 Ω，16 GHz 插损 9.29 → 3.77 dB。原板标称低损耗 FR-4 另算为 47.47 Ω、5.24 dB。

3/12 RX14, 74.001 mm. Generic FR-4 at 0.20 mm vs 3.5 mil Megtron 6 with revised antipads and backdrilling. Median TDR 43.14 → 82.98 Ω. Loss at 16 GHz 9.29 → 3.77 dB. The declared low-loss FR-4 model gives 47.47 Ω and 5.24 dB.

### 04 / 12 · [si_eyediagram_32gt.png](figures/si_eyediagram_32gt.png)

4/12　32 GT/s 下，普通 FR-4 原始眼到 M6 加 FFE、CTLE、DFE，无噪声最坏码型眼高 0 → 539.2 mV。含抖动噪声的 PRBS15 分位眼高是 145.7 → 536.2 mV。两种口径都不能推出 BER。

4/12 At 32 GT/s, raw FR-4 vs M6 with FFE, CTLE and DFE. The noiseless worst-pattern eye opens from 0 to 539.2 mV. The noisy PRBS15 percentile eye moves from 145.7 to 536.2 mV. Neither establishes BER.

### 05 / 12 · [si_return_path_heatmap.png](figures/si_return_path_heatmap.png)

5/12　332 个高速过孔中，139 个在 1.2 mm 内没有地孔。PCIE_TX00_N 从 In6 到底层，坐标 (63.525, 56.8) mm。最近地孔在 4.348 mm 外。打开离线透视页的 01 号标点，就能回到现场。

5/12 Of 332 high-speed vias, 139 have no GND via within 1.2 mm. PCIE_TX00_N at (63.525, 56.8) mm is 4.348 mm from its nearest ground via. Open marker 01 in the offline X-ray viewer.

### 06 / 12 · [si_flight_time_skew.png](figures/si_flight_time_skew.png) + [si_dq_dqs_crosstalk.png](figures/si_dq_dqs_crosstalk.png)

6/12　DDR5 最大板级走线 DQ–DQS 时差为 31.98 ps，CA 末抽头组跨度 127.65 ps。仅看 DQ 对 DQS，网络对最强 NEXT / FEXT 为 −69.24 / −87.31 dB，和标点显示的局部值口径不同。

6/12 Modeled DDR5 board skew reaches 31.98 ps between DQ and DQS. CA spread at the last tap is 127.65 ps. For DQ-to-DQS pairs, peak NEXT / FEXT are −69.24 / −87.31 dB. Viewer markers report individual coupling windows.

### 07 / 12 · [pi_ir_drop_swiss_cheese.png](figures/pi_ir_drop_swiss_cheese.png)

7/12　U1 下方 264 个过孔中，239 个在 In3 上留下反焊盘。0.85 V、60 A、85 °C 的单平面模型里，铜从 18 增至 70 µm，最差压降从 131.97 降至 33.93 mV，仍超假设的 25.5 mV 预算。

7/12 Under U1, 239 of 264 vias make antipads in In3. At 0.85 V, 60 A and 85 °C, increasing copper from 18 to 70 µm takes the worst modeled sheet drop from 131.97 to 33.93 mV. Still above the assumed 25.5 mV budget.

### 08 / 12 · [pi_ac_pdn_impedance.png](figures/pi_ac_pdn_impedance.png)

8/12　17 个局部去耦位，搜索 136 种组合。10 kHz–30 MHz 采样峰值从 11.407 降到 6.588 mΩ，减少 42.24%。距离 2.55 mΩ 目标还有一段路。

8/12 We tried 136 mixes on 17 local bypass sites. Peak sampled impedance across 10 kHz–30 MHz fell 42.24%, from 11.407 to 6.588 mΩ. The assumed target is 2.55 mΩ.

### 09 / 12 · [thermal_pcie75w_audit.png](figures/thermal_pcie75w_audit.png)

9/12　四相标签合计 240 A × 0.85 V = 204 W。模型需 244.44 W 输入，比理想 225 W 多 19.44 W。更直接的问题是 J5 八针和 J1 共用 +12V，没有独立反灌隔离。

9/12 Four phase labels sum to 240 A. At 0.85 V that implies 204 W out and a modeled 244.44 W in, 19.44 W over an ideal 225 W allocation. The J5 eight-pin input also shares +12V with J1 without reverse isolation.

### 10 / 12 · [thermal_pcie75w_audit.png](figures/thermal_pcie75w_audit.png)

10/12　入口 45 °C、核心 51 W，200 / 400 / 600 LFM 风速下模拟结温分别为 90.99 / 77.64 / 72.20 °C。把核心外推到 204 W，最快风速下也达 153.82 °C。还得用真实散热器复验。

10/12 A 45 °C inlet and 51 W core give estimated junction temperatures of 90.99 / 77.64 / 72.20 °C at 200 / 400 / 600 LFM. Extrapolate to 204 W and even the fastest case reaches 153.82 °C. Heatsink data matters.

### 11 / 12 · [dfm_copper_balance_20l.png](figures/dfm_copper_balance_20l.png)

11/12　20 层镜像残铜差最大为 1.2784 个百分点。全局对称还要结合局部密度和切片看。J1 源板的 20° 斜边与制造单的 45° 冲突，未回签剖面前保持暂停。

11/12 The largest mirrored copper gap is 1.2784 percentage points. Review local density and cross-sections too. J1 calls for 20° on the board and 45° in the fab request. Machining stays on hold pending a signed drawing.

### 12 / 12 · [x_blueprint_4k.png](figures/x_blueprint_4k.png)

12/12　398 个位号中有 372 个匹配立创目录，371 个 SMT 候选。单板通用件 $10.837，不含主控等概念器件。下载仓库后用 make test 核对快照，make all 复跑。欢迎用真实引脚和叠层挑战下一版。

12/12 LCSC matches 372 of 398 references, including 371 SMT candidates. The $10.837 single-board basket excludes concept parts. Run make test for the snapshot or make all for the workflow. Real pin maps and stackups are welcome.
