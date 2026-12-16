# NOVA AX16 · Rev 0.6 电源时序和管理总线 / Power sequencing and management

**暂停上电 / POWER HOLD · `production_ready=false`**。本版已布入 U17 两通道 I²C 多路器、U18/U19 双电压监控器、U20–U22 三级硬件联锁，以及 D5–D17 共 13 颗 TVS。U9、U10、U1 和 U8 仍使用概念引脚。下述逻辑只描述冻结设计与静态检查，器件选型、时序和整板保护仍须实测。

Rev 0.6 implements channel selection, rail sensing, enable and reset gating on copper. Static logic assumes a valid main 3.3 V rail and settled supervisor delays. A failed rail, an unpowered I/O pin or a stuck bus needs separate qualification.

[系统图 / Diagram](figures/system_block_diagram.svg) · [工程 / Project](../hardware/rev06/pcie_accel_20l_rev06.kicad_pro) · [八页原理图 / Schematic](../releases/rev06/manufacturing/pcie_accel_20l_rev06_schematics.pdf) · [XML 网表](../releases/rev06/manufacturing/schematic_netlist.xml) · [PCB](../hardware/rev06/pcie_accel_20l_rev06.kicad_pcb) · [U1 引脚 / Pinout](PINOUT_NOVA_AX16.csv) · [32 行真值表 / Truth table](../releases/rev06/manufacturing/SEQUENCE_TRUTH_TABLE.csv)

## 1 · 电源网络 / Rail inventory

[Rev 0.6 核验](../audit/rev06_comparison.json)覆盖 524 个位号、292 个网络和 2,461 个编号焊盘。电容只计两端直接接本轨与地的标称值，不含偏压、容差、寄生、电源内部或模块负载。The last column sums nominal rail-to-ground capacitors. Pad counts use numbered PCB contacts. The full positive-path estimates exclude the ground return and package.

| 实际网络 / CAD net | 来源和负载 / Sources and loads | 焊盘 / Pads | 对地电容 / µF |
|---|---|---:|---:|
| `+12V_SLOT` | J1.A2/A3/B1–3 → U15, Q1 · C413 | 12 | 0.1 |
| `+12V_AUX` | J5.1–3 → U16, Q2 · C414 | 10 | 0.1 |
| `+12V` | Q1/Q2 → U9, U11–14, R29 · In9 + local pours | 160 | 1490.2 |
| `3V3_AUX` | J1.B10 → R15–19, C184, U18.3, R35 | 9 | 1 |
| `+3V3` | J1.A9/A10/B8 → J2–4, U6–14, U17–22, pull-ups · In10 | 95 | 76 |
| `VDDQ_DDR5_1V1` | U9.8/.9/.17/.18 → U1–5, R24, R31 · In9 | 292 | 125.1 |
| `VCCINT_0V85` | L1–4.2 → U1, R22 · In8/In11 | 245 | 3248.354 |
| `GND` | J1, J5.4–8, common return · In1/4/7/12/15/18 | 957 | — |

- 主 3.3 V 与待机 3.3 V 由插槽独立供给。U17–U22 均接主电源，C493–C498 各 100 nF。U1 的电源球仅有核心与 VDDQ。/ Verify 3.3 V I/O tolerance, pre-bias and backfeed in every power state. The design has no separate DDR VPP rail, onboard AUX regulator, EEPROM or standby controller.
- U15/U16 为 [LM74700-Q1](https://www.ti.com/lit/ds/symlink/lm74700-q1.pdf)，分别驱动 [Q1/Q2](https://www.ti.com/lit/ds/symlink/csd17577q3a.pdf)。每路 3、6 脚接本路输入，4 脚检测共漏极输出，2 脚接地，1 脚经 C411/C412 浮接本路输入，5 脚驱动栅极。/ Check effective VCAP capacitance, turn-off and reverse current. ORing alone guarantees neither load sharing nor inrush limiting. J5 remains DNI.
- U10.9/.11/.13/.15 驱动 PWM1–4，.10/.12/.14/.16 接 ISEN1–4。R22/R23 经 0 Ω 连接核心与地采样点。/ Validate Kelvin endpoints, current balance and power-stage drive before fitting L1–L4. The four inductors remain DNI.
- 85 °C 模型给出 [VDDQ](../releases/rev06/pi/VDDQ_85C.csv) 8 A 至 U2.D7 最差 8.081 mV，[核心](../releases/rev06/pi/U1_85C.csv) 60 A 至 U1.P5 最差 17.645 mV。/ These are DC positive-path drops. They cannot determine reset release, transient headroom or regulator thresholds.

## 2 · 监控和三级门控 / Supervisors and three AND gates

[U18、U19 TPS3808G01DBVR](https://www.ti.com/lit/ds/symlink/tps3808.pdf) 的 SENSE 名义参考值为 0.405 V。分压门限按 `0.405 × (1 + Rtop/Rbottom)` 估算。两片的 1 脚为开漏输出，2 脚接地，3 脚为 MR#，4 脚为 CT，5 脚接取样点，6 脚接主 3.3 V。U20–U22 采用 [SN74LVC1G08DBVR](https://www.ti.com/lit/ds/symlink/sn74lvc1g08.pdf)，1、2 脚输入，4 脚输出。

| 级 / Stage | 输入条件 / Inputs | 连接与输出 / Output and consumers |
|---|---|---|
| U18 · OR sense | R29/R30 = 255 kΩ / 10 kΩ → `OR_SENSE`，名义 10.7325 V。MR# 接 `3V3_AUX`，R35 10 kΩ 下拉。 | C499 470 pF → `OR_DELAY`。R33 10 kΩ 上拉 `VDDQ_EN` → U9.5、U19.3、U20.1。 |
| U19 · VDDQ sense | R31/R32 = 16.2 kΩ / 10 kΩ → `DQ_SENSE`，名义 1.0611 V。MR# 接 `VDDQ_EN`。 | C500 470 pF → `DQ_DELAY`。R34 10 kΩ 上拉 `VDDQ_PGOOD` → U20.2。 |
| U20 · AND 1 | `VDDQ_EN ∧ VDDQ_PGOOD` | `VCORE_EN` → U10.7/.27 和 U21.1。R20 10 kΩ 下拉。 |
| U21 · AND 2 | `VCORE_EN ∧ VCORE_PGOOD`，后者由 U10.4 提供，R21 10 kΩ 上拉并接 U1.N17。 | `PWR_READY` → U22.1 与 R10/D3 指示支路。LED 负载已移到逻辑门输出。 |
| U22 · AND 3 | `PWR_READY ∧ HOST_PERST_N`，主机端 J1.A11、J4.10 和 R7 10 kΩ 上拉。 | 本地 `PCIE_PERST_N` → U1.L15，R36 47 kΩ 下拉。主机复位与本地复位分网。 |

```mermaid
flowchart LR
  A["J1.B10 · 3V3_AUX"] -->|MR#| S1["U18 · 12 V sense"]
  V["ORed +12V"] -->|R29/R30| S1
  S1 -->|VDDQ_EN| D["U9 · VDDQ"]
  S1 -->|MR#| S2["U19 · VDDQ sense"]
  D -->|R31/R32| S2
  S1 --> G1["U20 AND"]
  S2 -->|VDDQ_PGOOD| G1
  G1 -->|VCORE_EN| P["U10 · core PWM"]
  G1 --> G2["U21 AND"]
  P -->|VCORE_PGOOD| G2
  G2 -->|PWR_READY| G3["U22 AND"]
  H["J1.A11 · J4.10"] -->|HOST_PERST_N| G3
  G3 -->|PCIE_PERST_N| U["U1.L15"]
```

32 种静态组合中仅 1 种释放本地复位。待机逻辑有效、合路输入有效、VDDQ 有效、核心 PGOOD 和主机 PERST# 五项缺一不可。U18 的 MR# 只检测待机逻辑电平，不能精确监控 AUX 欠压。时钟稳定性没有进入三级与门。J4.10 在主机侧，调试器不得与主机争驱。

Only the all-valid row releases local reset. U19 monitors VDDQ externally. The design assumes U9 accepts EN and U10 provides an open-drain PGOOD. Confirm these functions on selected regulators. Characterize resistor and threshold tolerance, hysteresis, CT delay, LED loading, power-off leakage, loss of main 3.3 V, cold start, brownout and rapid restart. The static test gives no guarantee of monotonic ramps, safe discharge, clock lock or PCIe enumeration.

## 3 · 两通道光口管理 / Two-channel module management

U17 是 [NXP PCA9540BDP,118](https://www.nxp.com/docs/en/data-sheet/PCA9540B.pdf)，7 位地址 **0x70**，3 脚接主 3.3 V，6 脚接地。上电时两路均断开，写控制字并发出 STOP 后切换。U8 负责 ModSel# 等边带，保留在上游。两个 0x50 模块分别位于独立铜网。

| 物理段 / Segment | 端点 / Endpoints (SCL / SDA) | 上拉 / Pull-ups | 地址 / 7-bit address |
|---|---|---|---|
| `QSFP_SCL/SDA` | U1.H1/K1 ↔ U8.21/.22 ↔ U17.1/.2 | R14/R13 · 2.2 kΩ → +3V3 | U17 0x70、U8 暂拟 0x20 |
| `QSFP1_SCL/SDA` | U17.5/.4 ↔ J2.11/.12 | R25/R26 · 2.2 kΩ → +3V3 | J2 0x50 |
| `QSFP2_SCL/SDA` | U17.8/.7 ↔ J3.11/.12 | R27/R28 · 2.2 kΩ → +3V3 | J3 0x50 |
| `SMB_SCL/SDA` | J1.B5/B6 ↔ U1.L16/N16 ↔ U10.2/.1 | R15/R16 · 10 kΩ → 3V3_AUX | U1 0x30、U10 0x40 均为预留 |

| 写入 U17 / Control | 接通路径 / Connected path | U8.1 / U8.7 建议状态 | 预期 / Expected |
|---|---|---|---|
| `0x00` | 断开 / Neither | 1 / 1 | 空闲，无模块响应 / idle |
| `0x04` | SC0 / SD0 | 0 / 1 | J2 at 0x50 |
| `0x05` | SC1 / SD1 | 1 / 0 | J3 at 0x50 |

1. 对同一上游总线加锁，包含 U8 片选、U17 写入、STOP、模块访问与退出，热插拔操作复用同一锁。先断开旧通道并撤销片选，再按模块要求建立新片选。事务结束回到空闲。/ Serialize the complete operation. Validate select setup and hold against the selected modules and [SFF-8636](https://members.snia.org/document/dl/26712).
2. U8.1/.7 → J2/J3.8。U8.2–5 和 .8–11 分别接各模块 .9/.31/.27/.28 的复位、低功耗、在位及中断。U8.20 经 R12 上拉至 U1.L1。/ Verify U8's actual address and defaults. A selected module holding SDA or SCL low may block even a deselect write. Qualify independent recovery and timeout behavior.
3. 选通后两侧 2.2 kΩ 上拉在低电平时近似并联。按 [UM10204](https://www.nxp.com/docs/en/user-guide/UM10204.pdf) 复核总线电容、灌电流、VOL、上升沿、时钟延展和掉电漏电。/ Check the combined load with the mux on. Confirm slot SMBus allocations independently. The slot bus bypasses U17.

## 4 · 接口保护和调试 / Sideband ESD and debug

D5–D17 为 [TI TPD1E05U06DYAR](https://www.ti.com/lit/ds/symlink/tpd1e05u06.pdf)，DYA / SOD-523，1 脚接信号，2 脚接地。13 颗器件保护下表所列控制线。高速差分对不在此清单内。[DFM 复核](../audit/redteam_dfm_sch_rev06.json)指出 D9.1 距 J4.10 和 J1.A11 的焊盘中心分别为 2.244 和 82.324 mm，两处入口需分别实测。

| 位号 / References | 依次对应网络 / Nets in order | 数量 / Qty |
|---|---|---:|
| D5–D8 | `JTAG_TMS`, `JTAG_TCK`, `JTAG_TDO`, `JTAG_TDI` | 4 |
| D9 | `HOST_PERST_N` | 1 |
| D10–D13 | `QSFP1_SCL`, `QSFP1_SDA`, `QSFP2_SCL`, `QSFP2_SDA` | 4 |
| D14–D15 | `SMB_SCL`, `SMB_SDA` | 2 |
| D16–D17 | `QSFP1_RST_N`, `QSFP2_RST_N` | 2 |

- J4.2/.4/.6/.8 ↔ U1.L19/N19/N18/L18。J4.1 为 +3V3 参考，无独立 TRST#。U7 单片选 QSPI NOR 为 DNI，U1.H17/H18 驱动 CS#/CLK。/ Review debugger levels, flash pinout, boot mode, QE and addressing before selection.
- J1.A13/A14 → U1.W1/W3 100 MHz。Y1 25 MHz → U6 → U1 156.25/125 MHz。DDR5_RESET_N 从 U1.E13 接 U2–U5.G7。/ Verify clock stability, DDR training and reset timing on a common time base. Confirm surge return paths, TVS polarity, clamping, interface immunity and hot-plug recovery with the final chassis and cabling. A shunt count alone gives no compliance rating.
