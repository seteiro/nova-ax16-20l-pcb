# NOVA AX16 · Rev 0.6 勘误与签核边界 / Errata and release criteria

**工程评审版 · `production_ready=false` · FAB_HOLD**。暂停制板、装配、上电和量产。P0 阻断相应操作，P1 须在设计签核前关闭。所有数值来自冻结 CAD 或指定模型，尚无实板合规结论。

**Assembly conflict.** Eight references marked DNI on the assembly drawing and review BOM still have `populate=true` in IPC. Seven retain 92 front-paste openings. Hold fabrication, assembly and power-up. Reconcile the variant, stencil, placement and electrical requirements before any release.

[冻结对照 / Comparison](../audit/rev06_comparison.json) · [变更 / Changes](REV06_CHANGELOG.md) · [独立 DFM](../audit/redteam_dfm_sch_rev06.json) · [独立 SI](../audit/redteam_si_rev06.json) · [独立 PI](../audit/redteam_pi_rev06.json) · [评审 BOM](../releases/rev06/manufacturing/BOM_REVIEW_rev06.csv) · [交互查件](ibom_rev06.html) · [装配图](../releases/rev06/manufacturing/ASSEMBLY_DRAWING_rev06.pdf)

## 六代演进 / Rev 0.1 → Rev 0.6

| 指标 / Metric | [0.1 · A0](../audit/audit_report.json) | [0.2](REV02_CHANGELOG.md) | [0.3](REV03_CHANGELOG.md) | [0.4](REV04_CHANGELOG.md) | [0.5](REV05_CHANGELOG.md) | [0.6](REV06_CHANGELOG.md) |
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

Rev 0.1 为裸板筛查基线。0.2 补回流孔并分离 12 V 入口，0.3 恢复 3 mil 最小线宽，0.4 补齐原理图，0.5 修正 C418–C429 引脚映射和背钻，0.6 加入硬件复位联锁、I²C 单选与侧带保护。表中 DRC 范围随版本变化，旧版零违规不能代替新版签核。

The table compares CAD geometry. Earlier DRC configurations, models and electrical limits differ. For the physical changes and guard bands, use the [six-revision chart](figures/rev01_to_rev06_evolution.png) and the [frozen release ledger](../releases/rev06/SHA256SUMS).

## 已复现的 CAD 结果 / Verified CAD checks

- **ER-006** · 8 页原理图的 524/524 位号和 2,461 个编号焊盘匹配。原始 DRC、重新铺铜 DRC、图板一致性与 ERC 无违规、忽略或排除。292 个网络的实铜连通图无短路或开路。/ Clean CAD checks cover connectivity. Verify silicon functions, real pin levels and power sourcing separately.
- **ER-011** · [发布 IPC-2581C](../releases/rev06/manufacturing/ipc2581/pcie_accel_20l_rev06.xml)已按位号归一化，524 个封装引用一致，3,183/3,183 个实铜 PinRef 匹配。0.4 的 24 处错位仍可用作负对照。/ Raw KiCad exports retain 524 package-name mismatches. Resolve each component by reference and compare the [package table](../releases/rev06/manufacturing/IPC_PACKAGE_CHECK.csv) before CAM import. The 4,814 [IPC-D-356A](../releases/rev06/manufacturing/pcie_accel_20l_rev06.d356) records check bare-board features only.
- **ER-004** · 高速过孔 332 个，超出 1.2 mm 回流半径的为 0，最远 1.17047 mm。/ The 29.53 µm geometric margin says little about return inductance or plane slots. Review the actual layer transitions in the [X-ray viewer](layer-viewer-rev06.html).

## P0 · 器件、装配与工艺 / Parts, assembly and fabrication

| 编号 | 冻结设计与问题 | Closure evidence |
|---|---|---|
| ER-001 | **8 DNI** 为 J2/J3、J5、L1–L4 和 U7。**13 个概念器件**为 U1–U6、U8–U14。余下 498 个候选料待核准，另有 J1、H1–H4 五个板内特征。 | Select real silicon, regulators and connectors. Verify the 400-ball concept map, pin levels, footprint tolerances, currents and thermal ratings. No substitutes are qualified. |
| ER-011 | **装配指令冲突**。BOM 与装配图要求省略 8 件，原理图未设 DNP，IPC 却全部 `populate=true`。除通孔 J5 外，另 7 件在 F.Paste 保留 92 个开口。 | Reconcile the schematic DNP state, both BOMs, IPC population, placement file, stencil and drawings. With J5 and L1–L4 omitted, neither the dual feed nor four-phase output can be validated as modeled. |
| ER-012 | 标称厚度 1.570 mm。In8–In11 为 70 µm 重铜，最细线 78.4 µm。最大镜像残铜差 0.34879 个百分点。 | Obtain written fab limits for registration, etch, resin fill, foil roughness, finished copper, aspect ratio, warpage and dielectric tolerance. Verify every [coupon](../releases/rev06/manufacturing/IMPEDANCE_COUPON_TABLE.md). |
| ER-013 | [102 处背钻](../releases/rev06/manufacturing/BACKDRILL_TABLE.csv)中 F 面 12、B 面 90。与 [1,616 处 VIPPO](../releases/rev06/manufacturing/VIPPO_TABLE.csv) 共用 56 处。标称叠层下，计入刀深和径向偏移后最小轴向、径向余量约 0.044、0.1205 mm。 | Recalculate cuts for the actual press. Reusing nominal depth at −5% with +50 µm depth error could enter near-side copper by 1.65 µm at eight B-to-In2 sites in a flat-tip model. Confirm tool geometry, residuals, cap retention and wall copper by sectioning. |
| ER-014 | 524 个封装、529 条闭合庭院，同面最小间距 **0.200 mm**，恰达限值。焊盘至庭院最小余量 0.060 mm。 | Verify actual maximum bodies, stencil apertures, part rotation, feeder zero, shield holes, THT clearance, inspection access and pick-and-place accuracy. Nominal outlines alone cannot resolve tolerance stack-up. |
| ER-007 | [STEP](../releases/rev06/mechanical/nova_ax16_20l_rev06.step) 回读 3,298 个实体，70 处采用简化外形。H1–H4 双面庭院半径 3.50 mm，全层禁布半径 3.53 mm。J2/J3 各 10 个屏蔽孔，L1–L4 相邻中心距 11 mm。 | Confirm screw heads, washers, heatsink, chassis, latch, mating cage, coil envelope and bracket. Verify PCIe CEM revision, tongue thickness, key, insertion sequence, plating, hard gold and 20° per-side bevel. |

## 电气、时序和实测 / Electrical and system review

**ER-002 · P1 · SI**  
33 对 PCIe 在 −5%、标称和 +5% 的双窗越限数为 **0 / 0 / 0**。静态下沿最小余量仅 0.120 Ω。QSFP 8 处平行段已放宽至 324 µm，标称 95.799 Ω。**介质 −5% 时，16/16 对 QSFP 静态均低于 95 Ω**，加权 93.647–94.584 Ω，局部 93.221 Ω。QSFP2_RX1 背钻后 15.25 GHz 插损 2.3105 dB，余量约 0.090 dB。

Both TDR medians pass, while local samples can cross the median limits. Validate the actual mask and weave, connectors, package, via fields, crosstalk and fixture de-embedding with test coupons. The [32 GT/s eye](figures/eye_32gt_rev06.png) establishes no BER or PCI-SIG certification.

**ER-010 · P1 · DDR5**  
独立复审中四字节最大 DQ 相对 DQS 偏差为 37.405、31.655、31.655、37.405 ps。/ Recheck training, timing, skew, termination and simultaneous aggressors with vendor pinouts, drive models, temperature and voltage corners.

**ER-005 / ER-009 · P1 · PI**  
85 °C 正线模型中，VDDQ 8 A 至 U2.D7 为 **8.081 mV**，核心 60 A 至 U1.P5 为 **17.645 mV**。独立网格复算分别为 8.113、17.644 mV，均在 8.5、18 mV 门槛内。核心仅余约 0.355 mV。补入地回流、焊点、封装、温升、孔壁和非均匀电流后复核，并在负载端量测。

The [core PDN](../releases/rev06/pi/pdn_85C.csv) peaks at 2.080 mΩ nominal, 2.300 mΩ under C80/L120 and 2.206 mΩ with doubled device ESR alone. **Combined C80/L120/2× ESR reaches 2.429 mΩ** at the 30 MHz endpoint, with 0.071 mΩ left. The independent extension first exceeds 2.50 mΩ at a sampled 31.040 MHz outside the gate. Test transients and extend the bandwidth using vendor VRM, package and mounted capacitor models. Review the [15/30/35 mΩ polymer mismatch](COST_ANALYSIS.md), the reverse-geometry MLCCs and the 85 °C X5R limit.

**ER-003 / ER-008 · P0 · 系统与电热 / System and thermal**  
U17 PCA9540B 将两只 0x50 模块分到两条铜网。双监控器和三级与门在 [32 行静态真值表](../releases/rev06/manufacturing/SEQUENCE_TRUTH_TABLE.csv)中仅全有效一行释放复位。主 3.3 V 有效是前提，AUX 只接 MR#，时钟锁定未接入联锁。13 颗 TVS 已有实网，D9.1 至同网 J4.10 和 J1.A11 的焊盘中心直线距离分别为 2.244 mm 和 82.324 mm。需分别测试两处入口的钳位和回流。

Verify [power sequencing and I²C](POWER_SEQUENCING_I2C.md) under both source orders, missing supplies, brownout, hot insertion, clock loss and a stuck-low module. Test reverse current, inrush, current allocation, fault response, interface ESD, airflow and component temperatures. A0 thermal extrapolations cannot qualify this assembly.

## 关闭记录 / Closure record

每项关闭记录须注明编号、版本和 PCB 哈希、供应商图纸版本、样本、条件、原始数据与复核人。工程核验仅适用于相应快照，更新共享文档后须重跑验收。/ Record the issue ID, board version and hash, controlled drawings, sample size, conditions, raw data and reviewer. The [historical checklist](BRINGUP_CHECKLIST.md) requires revision before prototype work.

---

<details>
<summary>Rev 0.1 · A0 原始记录与当时路线图 / Historical issues and roadmap</summary>

# A0 已知问题与关闭标准 | Errata

**Rev 0.1 · 全部开放 · 暂停投产和上电**  
[证据总表](../audit/audit_report.json) · [热点评审](layer-viewer.html) · [制板评审单](../manufacturing/FAB_NOTES.md)

编号随版本保留。P0 阻断相应制造、装配或上电操作，P1 需在设计冻结前验证。严重度是本项目的评审优先级。数据来源分为 CAD 事实、几何筛查与模型推算，均未做实板签核。

| 编号 | 等级 / 责任域 | 观察与后果 | 关闭所需证据 |
|---|---|---|---|
| ER-001 | P0 · 系统 | U1 BGA400 与 U2–U5 DDR5 x8 使用概念球图。BOM 中另有时钟、I/O、功率器件待重选。按功能找出的候选器件不能直接贴装。 | 实选 MPN、逐球核对、供电与 BANK 审查、封装库来源、重新扇出和训练方案。 |
| ER-002 | P1 · SI | 标称低损耗 FR-4 下 RX14 的 0.20 mm 表层为 84.55 Ω，In13 为 44.98 Ω。统一改成 M6 3.5 mil 后，表层升至 129.37 Ω。 | 按[叠层](STACKUP.md)分层定宽，复核返回路径、背钻与封装通道。每类截面提交场求解和同批 Coupon TDR，达到制板单的 PCIe、QSFP 区间。 |
| ER-003 | P0 · 电源 | J5 八针与 J1 金手指直接共用 +12V，缺少独立 ORing 反灌隔离及受控分流。单路失电和偏压差均有风险。 | [供电树](POWER_TREE.md)拆网、限流与侦测逻辑完成。记录单源、掉电和双源测试的双向电流与温升。 |
| ER-004 | P1 · SI | 332 个高速过孔中 139 个在 1.2 mm 半径内无伴随 GND 孔。最远为 PCIE_TX00_N (63.525, 56.8) mm，距地孔 4.348 mm。其中换参考面的筛查另计 304 个、超距 124 个。 | 逐点补地孔或重排，并检查参考面与反焊盘。回归超距清单清零或逐项附已签核的回流仿真和例外记录。 |
| ER-005 | P1 · PI | In3 原铜厚 18 µm，约 0.5 oz。60 A、85 °C 模型最差压降 131.97 mV。70 µm 仍有 33.93 mV，超过假设预算 25.5 mV。 | 重新分配供电平面和注入位置，纳入地回路、过孔与封装。以实选器件预算核验最差负载点，补 Kelvin 实测。 |
| ER-006 | P0 · 原理图 | 缺 `.kicad_sch`。两轮 DRC 均未执行原理图一致性校验，且各有 5 个规则忽略项。 | 受控原理图、符号与封装库入库，ERC、网表对照、忽略项和器件引脚评审闭环。 |
| ER-007 | P0 · 机械 | J1 统一以 **20°** 为 A0 的 PCIe CEM 斜边名义基线。源板图框和封装一致。[CEM 3.0 插卡图](https://forums.developer.nvidia.com/uploads/short-url/4ERQj5sznwwmtCOkHFKBSFeAuko.pdf#page=92)给出该角度。[制造单](../manufacturing/FAB_NOTES.md)与[成本假设](COST_ANALYSIS.md)另列 45°。 | 保留冲突记录。核对目标版次与连接器后，回签基准、双侧切深、残厚、公差和触点余量，统一 CAM、报价及采购图。当前禁止据任一角度开工。 |
| ER-008 | P0 · 电热 | 204 W 名义核心输出需 244.44 W 输入，超过 225 W 理想合计预算。600 LFM 下结温外推仍为 153.82 °C。 | 冻结系统降额、辅助许可、风道与散热器，验证最差实测功耗、局部温升和保护动作。 |
| ER-009 | P1 · PDN | 10 kHz–30 MHz 的去耦优化峰值为 6.588 mΩ，仍超 2.55 mΩ 假设目标。 | 使用偏压、封装和转换器实际模型复算，实测阻抗与负载阶跃达标。 |
| ER-010 | P1 · DDR | 最大 DQ 相对 DQS 偏差 31.980 ps，末抽头 CA 组跨度 127.654 ps。回流与局部耦合仍需联合检查。 | 依据真实速率、器件时序与训练能力重建字节组，提交角落仿真及训练余量记录。 |

## Rev 0.2 路线图

1. **冻结器件与输入条件**。按 [选型提案](../.github/ISSUE_TEMPLATE/rev02-chip-proposal.yml)补齐接口、球图、电源和热约束，先解决 ER-001、003、006、008。
2. **冻结叠层与结构**。板厂提交逐层阻抗、VIPPO、背钻、选择性硬金及 J1 剖面，联合评审 ER-002、005、007。
3. **重布与复算**。为新板建立独立摘要与 SHA-256 基线，保留 A0 对照。复跑 SI、PI、DFM，按 [评审模板](../.github/ISSUE_TEMPLATE/dfm-si-pi-review.yml)记录 ER-004、009、010 和其他复验结果。
4. **首件验证**。签核后执行[首板清单](BRINGUP_CHECKLIST.md)，归档首件切片、阻抗试片、电气与热数据。关闭记录包含编号、板版本、证据路径、审核人与日期。

</details>
