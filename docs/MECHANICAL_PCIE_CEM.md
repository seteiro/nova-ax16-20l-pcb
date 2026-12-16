# NOVA AX16 · Rev 0.6 整卡结构与热设计 / Mechanical review

**双槽目标，工程评审中，FAB HOLD。** 名义几何检查为 0 次碰撞。背面距离限高仅余 0.13 mm，尚未叠加工差和翘曲。45 °C 入口、6 m/s 风速下的热压力工况超温。制板、装配和上电仍暂停。  
**Dual-slot concept.** The nominal collision screen passes. Validate tolerances, actual parts, preload, airflow and thermal performance before any release.

[整卡 3D](viewer3d.html) · [爆炸视图](viewer3d.html#exploded) · [装件 PCB](viewer3d.html#pcb) · [总装 STEP](../releases/rev06/mechanical/nova_ax16_full_assembly_rev06.step) · [结构 GLB](models/nova_ax16_mech_rev06.glb) · [逐位号审计](../audit/mechanical_clearance_rev06.json) · [参数化源代码](../mech/build_mechanical_assembly.py)

[![总装分解图，背板、背面热垫、装件板、正面热垫、主散热器及挡板](figures/mech_exploded_rev06.png)](viewer3d.html#exploded)

## 交付与基准 / Deliverables and datums

| 部件 | 交换文件 | 图纸及主要控制项 |
|---|---|---|
| B01 · I/O 挡板 | [STEP](../releases/rev06/mechanical/bracket_hhhl_rev06.step) · [STL](../releases/rev06/mechanical/bracket_hhhl_rev06.stl) | [钣金 A3](../releases/rev06/mechanical/BRACKET_DRAWING_rev06.pdf)，SUS304 0.80 mm，三处 90° 折弯，R0.80，15 孔通风 |
| S01 · 主散热器 | [STEP](../releases/rev06/mechanical/heatsink_rev06.step) · [STL](../releases/rev06/mechanical/heatsink_rev06.stl) | [总装及 CNC A3 第 2 页](../releases/rev06/mechanical/MECH_ASSEMBLY_DRAWING_rev06.pdf#page=2)，Al 1050，26 片纵向鳍片，9 个接触凸台 |
| P01 · 背板 | [STEP](../releases/rev06/mechanical/backplate_rev06.step) · [STL](../releases/rev06/mechanical/backplate_rev06.stl) | [CNC 背面开窗及导热区](../releases/rev06/mechanical/MECH_ASSEMBLY_DRAWING_rev06.pdf#page=2)，6061-T6，0.84 mm 腹板，4 个一体螺柱 |
| 总装 | [STEP AP214](../releases/rev06/mechanical/nova_ax16_full_assembly_rev06.step) · [4K PNG](figures/mech_exploded_rev06.png) | [三视图与材料清单](../releases/rev06/mechanical/MECH_ASSEMBLY_DRAWING_rev06.pdf)，含压缩厚度、Shore 00 目标值、M3 弹簧螺丝和 Mylar 绝缘片 |

[冻结板](../hardware/rev06/pcie_accel_20l_rev06.kicad_pcb) 的 SHA-256 为 `c4d12155c0fea09c8331923563179463b254e6e4d38de32a03b1f8cdc459c93a`。脚本校验板、原始 STEP 和 GLB 的哈希。直读板厚、Edge.Cuts、孔径、焊盘、位号、坐标和板面，再将 [KiCad GLB](models/nova_ax16_rev06.glb) 中每个实体封装的姿态与位号原点交叉验证。KiCad 的 PCB 文件没有给出全部实体的装配高度。采用已放置模型的外包络，包括 70 处简化放置，以及物料表中的 DNI。不要据此恢复装配这些零件。

- 以下均以 mm 计。KiCad 俯视左上为原点，+X 远离挡板，+Y 指向卡边，Z 从成品正面向外为正，背面为 −1.570。成品面在原模型中为 +1.525 和 −0.045，保留每面 0.040 的放置抬高量。
- STEP 和 STL 用右手坐标 `(X, −Y, Z)`，总装保留完整原始 KiCad 子装配，并将其下移 1.525。结构 GLB 与原板 GLB 同原点，单位 m，坐标为 `(X, Z+1.525, Y)/1000`。离线查看器内嵌两份 GLB，单独下载结构 GLB 仅含 34 个机械实体。
- 结构 STEP 用平面边界表示，圆孔按 48 边、折弯按每象限 12 段离散。图纸标注的直径和半径控制加工。模型中的螺纹、碟簧组和压缩导热垫为包络，须结合刀具、退刀槽和公差重新确认。STL 按 mm 导入。

## 挡板和安装点 / I/O and retention

参考 [PCIe CEM 3.0 图 9-9 低矮挡板](https://forums.developer.nvidia.com/uploads/short-url/4ERQj5sznwwmtCOkHFKBSFeAuko.pdf#page=139) 的 79.20 × 18.42 主尺寸、卡口和 53.90 安装孔距，针对本板改为 M3 共用安装耳。弯耳开槽 4.42，定位脚为直脚评审方案。机箱定位脚折角、EMI 压点和主机局部禁区仍需按适用版本与实物校对。采用 [SFF-8663 Rev 1.7 图 5-4](https://members.snia.org/document/dl/25961#page=16) 弹片型开窗基准，增加 0.55 宽、0.20 深的内侧止口。光笼模型从 X=0 开始，挡板内面在 X=−1.90。实际弹片伸出量、接触力和光模块进出行程需供应商确认。

| 位号 | Y 中心 | 投影开口 Y | 投影开口 Z | 对光笼包络的单侧余量 |
|---|---:|---:|---:|---|
| J2 | 20.30 | 10.30–30.30 | −0.415 至 9.735 | Y 0.500，Z 0.415 |
| J3 | 43.10 | 33.10–53.10 | −0.415 至 9.735 | Y 0.500，Z 0.415 |

H1–H4 均为 Ø3.18 NPTH。正面为 Ø5.80 柱、Ø3.40 通孔，背面盲孔柱的名义啮合长度只有 1.40。H1/H2 在柱下夹持挡板耳并双侧绝缘，H3/H4 直接落在 0.15 的绝缘垫圈上。螺杆包络 Ø2.92，径向余量 0.13，若按 Ø3.00 最大外径计算仅余 0.09。投产前须复核孔位公差、螺纹抗拔与底孔深度、板弯、装配压力及紧固扭矩。

## 热接触与避让 / Thermal interfaces

| 接触组 | 本体顶面 Z | 凸台接触面 Z | 压缩 TIM | 设计硬度 |
|---|---:|---:|---:|---|
| U1 | 2.08 | 2.28 | 0.20 | 30 Shore 00 |
| U2–U5 | 1.23 | 2.03 | 0.80 | 35 Shore 00 |
| U11–U14 | 1.09 | 1.74 | 0.65 | 35 Shore 00 |
| 背面核心去耦最高件 | −2.21 | −3.17 麦拉片表面 | 0.96 | 25 Shore 00 |
| 背面 VRM 电容排 | −2.86 | −3.17 麦拉片表面 | 0.31 | 25 Shore 00 |

S01 横跨板上四个固定点。气流沿 X 从 AUX 端吹向挡板，鳍厚 0.80，节距 2.15，高 24.80。底面避让 J2/J3、J4 和 J5，名义最近间隔分别为 1.30、1.40、0.55。L1–L4 各配 8.95 方形、1.80 深盲腔，圆角处最近约 0.593。P01 内表面距板背 1.70，覆 0.10 绝缘麦拉片。高封装与 38 个焊脚另作开窗，后者按各焊盘外扩 0.15、背面高 1.80 预留。背面导热片只在最高器件处接触，需验证局部压强和电容抗裂。

## 审计与热限制 / Nominal fit and thermal limits

[机器可读记录](../audit/mechanical_clearance_rev06.json)包含 210 个正面和 314 个背面位号。519 个实体用变换后的 AABB，J1 按 164 个触点分别检查，H1–H4 如实扣除钻孔空腔。524 × 3 共 **1,572 组，0 次体积碰撞**。另查机械件互碰、对板体与导热垫接触。方向间隙是在其余两轴投影重叠时，沿该轴平移至接触的最小距离。X 和 Y 各 0.500，来自 J2 屏蔽脚对背板，Z 为 U1 到凸台的 0.200，已由导热垫填充。安装孔绝缘区另计，最小金属间隔 0.150。这些数值没有扣除公差。既有器件之间的互碰、线缆与整机行程不在本次结论范围内。

- 整卡外接框 **182.19 × 79.20 × 36.11**。正面 32.00 超过单槽 14.47，按双槽 14.47 + 20.32 = 34.79 初筛。背面 2.54，相对 2.67 余 0.13。须验证实际机箱、插槽和 CEM 局部限制。
- 体积积分配合等效密度估算整卡 **318.51 g**，重心 **(92.041, 30.902, 9.864)**。含概念件和 DNI，未计光模块、连接线。散热器约 218.68 g，需验证冲击和热循环载荷。
- 一维热阻链用 `Tj = Tin + Pcore × (Rjc + Rtim + Rbase) + (Pcore + Pother) × (Rfin + Rair)`。U1 接触面积 252.81 mm²，界面和铝的假定导热率分别为 12.5、200 W/(m·K)。按直鳍效率和通道流量估算对流与平均空气温升。6 m/s 工况五项热阻依次为 0.120、0.063、0.097、0.094、0.090 K/W，合计约 **0.4645 K/W**。

| 入口 / 局部风速 | 核心 + 其他热负载 | 假设 h，W/(m²·K) | 估算结温 | 对假设 100 °C 温限 |
|---|---:|---:|---:|---|
| 25 °C · 9 m/s | 160 + 44 W | 135 | 97.24 °C | 仅余 2.76 °C |
| 45 °C · 3 m/s | 204 + 20 W | 58 | 175.93 °C | 超温 |
| 45 °C · 6 m/s | 204 + 20 W | 100 | 143.43 °C | 超温 |
| 45 °C · 9 m/s | 204 + 20 W | 135 | 132.26 °C | 超温 |

**200 W+ 是设计负载。** 表内风速和换热系数均为假设，未证明供电可达、散热可持续或系统风量达标。三维扩散、接触附加热阻、压降、旁路、背面并联散热和瞬态均待 CFD、风洞与首件测温。  
**Thermal hold.** The 204 W total case is conditional on a cold inlet and high channel velocity. The 204 W core stress case exceeds the assumed junction limit at every modeled hot-inlet speed.

## 复建 / Rebuild

在项目根目录使用 `requirements.txt` 所列科学计算库，另需 `reportlab==3.6.13`。运行 `python3 -B mech/build_mechanical_assembly.py`，读取原有 KiCad STEP / GLB，复建结构件、两份矢量图纸、爆炸图、审计 JSON 和查看器内嵌的结构网格。无需安装 CAD 内核。重新发布时按 [README](../README.md) 顺序更新发布目录清单及 ZIP。原有 [0.6 复建证据](../releases/rev06/verification/rebuild.json) 只覆盖当时的产物。

---

## 历史存档 · Rev 0.4 HHHL 结构审计 / Earlier mechanical audit

> 以下数字仅适用于 0.4 版。0.6 的光笼孔列、H4 保护区和装配方案见上文及 [0.6 变更记录](REV06_CHANGELOG.md)。

**机械放行暂停 / MECHANICAL HOLD.** 板外接框符合给定标称尺寸，两个方向均无正公差余量。金手指采用旧式长短触点。光笼孔列、安装区和器件高度尚未签核。  
The outline reaches both requested maxima. The edge pattern, cage holes and fastener clearances need revision review. No assembled height or mating test has been completed.

基准为 [Rev 0.4 PCB](../hardware/pcie_accel_20l_rev04.kicad_pcb)，SHA-256 `1a639dd2f1203a9dd2f1c4a145b5563620d499dd9194afae2c5934f115966265`。俯视主面，左上外接框为 (0,0)，+X 向右、+Y 向下，单位 mm。元件高度分别从本面成品板表面向外计。  
Coordinates are absolute KiCad millimetres, viewed from F.Cu. X increases away from the bracket, Y towards the card edge. Measure height outwards from each finished surface. The 28 straight Edge.Cuts segments and one key arc give the outline. All 455 footprint anchors have zero rotation. Pad centres below include their local offsets.

采用 [PCI-SIG CEM 版本目录](https://pcisig.com/specification-overview/pci-express-cem) 确定目标版本。以下筛查结合 [低矮卡图 66，4.0 草案](https://whycan.com/files/members/1761/PCIe_CEM_SPEC_R4_V9_12072018_NCB.pdf#page=138) 和 [CEM 5.0 §§6, 11](https://studylib.net/doc/27217394/pci-express-card-electromechanical-specification-r5-v1) 公开可查图文。最终须用项目选定的受控版本、ECN、主机和插槽厂商图逐项签核。  
The project targets a Gen5 link. Public drawings are screening references. Sign off with the applicable controlled CEM revision, amendments, chassis and slot drawings. A DRC pass alone cannot establish CEM compliance.

## 1 · 外形与插卡端 / Outline and mating edge

| 复核项 / Check | 图形提取 / As drawn | 结论 / Disposition |
|---|---|---|
| HHHL bounding box | X 0–167.65, Y 0–68.90. Main shoulder Y=60.01, tongue depth 8.89 | 标称 167.65 × 68.90，余量 0 / nominal match only. Negotiate unilateral tolerances or shrink the outline. |
| 边缘细节 / Profile | Upper corners 1.40 × 1.40. Left tab X 0–15, Ymax 64.05. Right tab X 133.20–143.20, Ymax 63.10 | 需校验挡板、锁扣和导轨 / verify bracket datum, retention feature and guides. |
| 板厚 / Thickness | 1.570 including solder mask. ±8% → 1.4444–1.6956 | [Stack study](REV04_CHANGELOG.md). 项目 1.70 上限只剩 0.0044。Measure the plated tongue separately, including minimum thickness. The masked stack is only a proxy. |
| J1 舌片 / Tongue | X 45.00–129.30. Slot walls X 56.20/58.10, arc centre (57.15,61.45), R0.95, apex Y=60.50 | 键槽宽 1.90，中心 X=57.15 / check finished width, profile and connector datum with a gauge. |
| 触点 / Fingers | A1–82 B.Cu, B1–82 F.Cu. 82 per face, width 0.70, pitch 1.00 except 3.00 across key. First/last X=45.65/128.65. 11 and 12 at X=55.65/58.65 | 164 pads, copper plus mask opening, no paste. Nominal copper gap 0.20 to key walls and 0.30 to outer tongue sides. |
| 长度 / Wipe length | Common top Y=63.30. 162 × 4.30 end at Y=67.60, leaving 1.30. A1/B81 `PCIE_PRSNT` 2 × 3.30 end at Y=66.60, leaving 2.30 | **HOLD**. CEM 5.0 Fig. 6-5 uses 3.0 mm presence fingers of equal length to the others. Review all fingers, upper datum, ground relief and mating sequence before Gen5 release. |
| 倒角、镀层 / Bevel and finish | PCB title specifies hard gold, 20°. Tongue corners have 0.50 × 0.50 plan-view chamfers. | 平面切角不能证明厚度方向倒角。Specify angle datum, residual land, nickel/gold thickness, mask setback and burr criteria on the fab section drawing. Measure on finished coupons. |

[A0 成本表](COST_ANALYSIS.md) 中 45° 只用于计价，不能覆盖 Rev 0.4 板注。保存铺铜的多边形与金手指的 XY 投影相交面积为零，仍须检查走线、过孔、邻近参考面和实际板厂补铜。  
The 45° A0 budget assumption cannot define this bevel. The saved zone polygons have no areal overlap with projected finger rectangles. Review routed copper, vias, reference-plane transitions and any fabricator-added copper separately.

## 2 · 单槽高度 / Single-slot height

主面按任务给定 14.48 筛查。公开图的单槽标注为 14.47，评审保守采用 **14.47 mm**。背面采用 **2.67 mm**。局部限高、卡扣和相邻插槽限制仍优先。  
The requested 14.48 mm front screen is 0.01 mm above the referenced drawing. Use the smaller value until the controlled drawing is approved. Check local exclusions as well as global limits.

| 表面 / Side | 封装与模型 / Footprints and model links | 关键干涉 / Critical items | 判定 / Result |
|---|---|---|---|
| 主面 / F | 198 anchors, 167 model links | U1 (84,33), U2–5, J2/J3 cages and sink, J4 (117.20,9), J5 (148.80,6.70), U9 (131.25,7), L1–4 at X=139.90 | **OPEN**. 31 缺模型含 5 个板特征。No verified stack for package, TIM, sink, clip, cable latch or solder standoff. |
| 背面 / B | 257 anchors, 256 model links | U8 (16,31.80) lacks a model. Q2 (140.50,12.95), U16 (144.95,13.81), C448–451 X=126, Y=16/22/37/42 | **OPEN**. Check backplate, screw ends, cage tails and J4/J5 pin protrusions as well as parts. |

- 背面 14 个 0306 反向端接电容使用普通 0603 模型链接。链接只代表引用，不能证明几何方向、文件可用性或高度。  
  The 14 reverse-geometry MLCCs reference standard 0603 models. For C448–451, [2R5TPE220MUB](https://www.digikey.com/en/products/detail/panasonic-industry/2R5TPE220MUB/14645846) has a 2.00 maximum seated height, leaving 0.67 before any additional allowances. Confirm polarity, pad match and assembled Z.
- L1–4 的 Fab 框只有 7.75 × 7.75，Y 中心距 11。两种参考电感都需要重做焊盘。  
  The [Vishay 220 nH reference](https://www.digikey.com/en/products/detail/vishay-dale/IHLP6767GZERR22M01/2025085) is 17.15 square, exceeding phase pitch by 6.15. The smaller [Würth alternative](https://www.digikey.com/en/products/detail/w%C3%BCrth-elektronik/7443082022/8134362) also exceeds the drawing. Both are DNP.
- J4 为 2×5、1.27 间距、Ø0.56 孔。J5 为 2×4、4.20 间距、Ø1.55 孔，Fab 框 X 139.80–157.80、Y 1.90–11.50。  
  Check finished drill, terminal diagonal, locating pegs, keying, cable exit and bend radius. Sum vendor maximum seated dimensions, additional solder lift, compressed TIM, cooling hardware, board bow and tolerance at each XY. Compare the local maximum with the available envelope and verify with a single-slot gauge.

## 3 · 双光口、前挡板 / QSFP28 and bracket

| 项目 / Geometry | J2 | J3 |
|---|---:|---:|
| 原点 / Anchor | (38.60, 20.30) | (38.60, 43.10) |
| F.Fab 框 / Cage sketch | X 0–44, Y 10.80–29.80 | X 0–44, Y 33.60–52.60 |
| 38 个 SMT 焊盘 / Contact rows | X 35.60/41.60, Y 13.10–27.50 | X 35.60/41.60, Y 35.90–50.30 |
| SH1–10 孔列 / Shield rows | Y 11.25/29.35 | Y 34.05/52.15 |
| 挡板开口宽度投影示例 / Example opening along Y | 10.30–30.30 | 33.10–53.10 |

两口 Y 中心距 22.80，Fab 框之间 3.80。每口 2×19 焊盘，节距 0.80，焊盘 1.65 × 0.40。每排屏蔽孔 X=3.10、10.00、22.30、32.80、40.50，焊盘 Ø1.55，钻孔 Ø1.00，接地。  
For a **spring-finger** reference only, [SFF-8663 Rev 1.7 Fig. 5-4](https://members.snia.org/document/dl/25961#page=16) shows a 20.0 ±0.1 by 10.15 ±0.10 cutout and 21.0 nominal minimum pitch. At 22.80 pitch the nominal web is 2.80. The projected intervals assume the bracket and PCB share a datum. They are unsuitable as a machining drawing.

**孔位不匹配 / Hole mismatch.** [表 5-1 / Table 5-1](https://members.snia.org/document/dl/25961#page=15) 的 Style A 横向孔距为 19.00，本板为 18.10，相差 0.90。压接成品孔参考 Ø1.05 ±0.05，板上 Ø1.00 已在下界，且没有单独的 K/L 定位柱孔。  
The pad pattern cannot be accepted for that press-fit cage. No bracket solid or vendor-specific Z and depth datum is defined. Select a matched host and cage, overlay the vendor drill template, align the opening to the inside bezel plane, and review gasket compression, latch travel, optics pull-tab access and heatsink height. Other gasket styles require their own cutouts. Verify with the assembled bracket and modules before tooling.

## 4 · M3 孔及禁布 / Fastener clearance

四孔均为 Ø3.18 NPTH。未发现 KiCad `keepout` 对象或明确的散热器螺钉图。H1/H2 也可能用作挡板定位，须先确认用途。以假设 Ø6.0 垫圈外加 0.50 径向余量形成 **R3.50** 双面筛查区。此为本次工程假设。  
The four holes do not establish a heatsink mounting pattern. This audit uses a provisional Ø7.00 exclusion disc, pending the real fastener, insulation, washer and assembly-tool drawings. It is not a CEM-mandated hole keepout.

| 孔 / Hole | X, Y | 最近异件焊盘 / Nearest other pad | 最近走线边 / Trace edge | 区内地过孔 / GND vias | 判定 / Result |
|---|---|---|---:|---:|---|
| H1 | 7.50, 5.05 | J2.SH2 · 5.910 | 24.266 | 12 | 过孔 / vias |
| H2 | 7.50, 58.95 | J3.SH7 · 6.470 | 16.219 | 14 | 过孔 / vias |
| H3 | 163.65, 4.00 | J5.4 · 7.171 | 16.636 | 13 | 过孔 / vias |
| H4 | 163.65, 56.58 | C375.2 F, C400.2 B · 2.664 | 13.565 | 14 | **两面焊盘和过孔 / pads and vias** |

距离均从孔中心计。逐段取到线中心距离减半线宽，圆盘减半径，圆角矩形按实际 R0.18 求距。统计与筛查圆相交的 Ø0.50 过孔焊盘。保存铺铜的 41 个多边形按零宽修复自交后测距。  
Distances are radial from each centre. Subtract half the trace width or circular pad diameter. For H4 the nearest rounded corner is `hypot(0.600 + 0.180, 2.555 + 0.180) − 0.180`. The C375/C400 bodies at (161.60,53.40) also intrude by their Fab outlines. Count via annuli that intersect the disc. Repair self-touching stored fill polygons with a zero-width buffer before measuring.

- 四孔最近过孔铜距中心 2.400，距孔壁 0.810。内层实铺最近约 1.761，距孔壁约 0.171。H4 背面另有 `+12V` 铺铜距中心 **1.880**，仅距孔壁 0.290。  
  All four discs contain GND vias and internal planes. H4 also intersects a back-side +12 V pour. Check mask openings, abrasion and dielectric isolation separately. Copper under mask does not establish an exposed short.
- 签核条件为确定真实孔用途和预紧力，处理 H4 双面电容及电源铜，定义分层禁布与绝缘件，再跑 DRC、三维干涉和实物装配。  
  Release only after defining hole roles and preload, relocating conflicting features or qualifying an insulated fastener system, enforcing layer-specific exclusions, and passing DRC, tolerance-stack review and physical fit checks. Recompute all figures for a new board revision.
