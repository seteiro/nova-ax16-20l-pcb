# NOVA AX16 · Rev 0.6 双轨物料成本 / Component cost comparison

**工程评审参考 · 暂停采购和装配 / FAB_HOLD · `production_ready=false`**

一块板的 498 个候选位号涉及 40 个主型号。LCSC 用量估值为 **$42.0419 / ¥302.70**。按目录起购量计算的预算为 **$50.7525 / ¥365.42**。海外渠道如采用两项待验证的剪带替代，估算为 **$76.5224 / ¥550.96**。实际采购仍需确认库存、交期、包装和工程许可。

This estimate covers 498 candidate placements. A working board still needs the concept devices and redesigned parts. **No substitutes have been approved.** Do not order from the complete inventory or use the CPL as a placement program.

[全球 BOM / Global CSV](../bom/bom_global_mpn.csv) · [JLCPCB BOM](../bom/bom_jlcpcb_rev06.csv) · [CPL](../bom/cpl_jlcpcb_rev06.csv) · [离线 iBOM](ibom_rev06.html) · [成本与来源 / Sources](../audit/global_bom_summary.json) · [生成脚本 / Builder](../bom/build_global_bom.py) · [逐位号基线 / Release inventory](../releases/rev06/manufacturing/BOM_REVIEW_rev06.csv)

## 1 · 单板预算 / One-board budget

| 场景 / Basket | 主型号 / MPNs | 位号 / Qty | 国内 / LCSC | 国际 / DigiKey + Mouser |
|---|---:|---:|---:|---:|
| 相同型号小批量，去掉两项整卷 / Same parts, omit two reels | 38 | 469 | $43.8438 / ¥315.68 | $67.2224 / ¥484.00 |
| 全部主型号，含整卷 / All originals with reel floors | 40 | 498 | $50.7525 / ¥365.42 | $3,923.2624 / ¥28,247.49 |
| 国内主料，海外两项剪带替代 / Two overseas cut-tape alternatives | 40 | 498 | $50.7525 / ¥365.42 | $76.5224 / ¥550.96 |

同一主型号跨封装组合并数量。采购量按需求与首档数量取大，TVS 按 5 件一组向上取整，13 颗用量按 15 颗购买。其余型号未模拟订单倍数。共 25 种料有余量，LCSC 预算计 2,052 件，比实际用量多 $8.7106。iBOM 筛选只调整用量，不重算阶梯。旧料沿用 2026-12-15 快照，8 项新增主料按 2026-12-16 核对的公开目录估算。**目录收录不代表有货**，例如核价时 C2652901、C19653、C327361 的页面库存为零。

Aggregate identical primary MPNs across CAD variants. Apply the price tier for the larger of demand and the first captured break, rounding C3702980 up to multiples of five. Overseas prices use DigiKey except Y1 at Mouser. Convert the unrounded USD subtotal at a planning rate of CNY 7.20 per USD. These are static catalog observations. Exclude PCB, stencil, loading, assembly, loss, inspection, optics, tax, freight and all non-candidates. Recheck availability and obtain a separate quote for the [20-layer process](../releases/rev06/manufacturing/IMPEDANCE_COUPON_TABLE.md).

## 2 · 57 个新增位号 / Placement changes

[变更表](../releases/rev06/manufacturing/REV06_BOM_DELTA.csv)列出 57 个新增位号与两项已有位号变更。U9.5 增加使能定义，仍属概念降压器。C114 改为 1 µF 0402。下表链接指向新增主料的公开目录。每个替代候选、对应原厂及第二来源链接见全球 BOM 和 JSON。

| 位号 / Ref | 主料 / Primary | 数量 / Qty | LCSC | DigiKey | Mouser |
|---|---|---:|---|---|---|
| U17 | PCA9540BDP,118 | 1 | [C2652901](https://www.lcsc.com/product-detail/C2652901.html) | [568-1845-1-ND](https://www.digikey.com/en/products/detail/nxp-usa-inc/PCA9540BDP-118/789977) | [771-PCA9540BDP-T](https://www.mouser.com/c/?q=771-PCA9540BDP-T) |
| U18–U19 | TPS3808G01DBVR | 2 | [C19653](https://www.lcsc.com/product-detail/C19653.html) | [296-17188-1-ND](https://www.digikey.com/en/products/detail/texas-instruments/TPS3808G01DBVR/666712) | [595-TPS3808G01DBVR](https://www.mouser.com/c/?q=595-TPS3808G01DBVR) |
| U20–U22 | SN74LVC1G08DBVR | 3 | [C7666](https://www.lcsc.com/product-detail/C7666.html) | [296-11601-1-ND](https://www.digikey.com/en/products/detail/texas-instruments/SN74LVC1G08DBVR/1243366) | [595-SN74LVC1G08DBVR](https://www.mouser.com/c/?q=595-SN74LVC1G08DBVR) |
| D5–D17 | TPD1E05U06DYAR | 13 | [C3702980](https://www.lcsc.com/product-detail/C3702980.html) | [296-TPD1E05U06DYARCT-ND](https://www.digikey.com/en/products/detail/texas-instruments/TPD1E05U06DYAR/16341513) | [595-TPD1E05U06DYAR](https://www.mouser.com/c/?q=595-TPD1E05U06DYAR) |
| C499–C500 | GRM1555C1H471JA01D | 2 | [C76971](https://www.lcsc.com/product-detail/C76971.html) | [490-1297-1-ND](https://www.digikey.com/en/products/detail/murata-electronics/GRM1555C1H471JA01D/587210) | [81-GRM1555C1H471JA01](https://www.mouser.com/c/?q=81-GRM1555C1H471JA01) |
| R29 | RC0402FR-07255KL | 1 | [C327361](https://www.lcsc.com/product-detail/C327361.html) | [YAG3074CT-ND](https://www.digikey.com/en/products/detail/yageo/RC0402FR-07255KL/5280934) | [603-RC0402FR-07255KL](https://www.mouser.com/c/?q=603-RC0402FR-07255KL) |
| R31 | RC0402FR-0716K2L | 1 | [C138050](https://www.lcsc.com/product-detail/C138050.html) | [311-16.2KLRCT-ND](https://www.digikey.com/en/products/detail/yageo/RC0402FR-0716K2L/726545) | [603-RC0402FR-0716K2L](https://www.mouser.com/c/?q=603-RC0402FR-0716K2L) |
| R36 | RC0402FR-0747KL | 1 | [C93943](https://www.lcsc.com/product-detail/C93943.html) | [311-47.0KLRCT-ND](https://www.digikey.com/en/products/detail/yageo/RC0402FR-0747KL/729563) | [603-RC0402FR-0747KL](https://www.mouser.com/c/?q=603-RC0402FR-0747KL) |

- U17 的备选 TCA9543A 可同时选通多个通道，封装和寄存器也不同。U18/U19 的替代方案需重算门限、使能极性和延时。两者都须重新设计。/ Mux and supervisor alternatives require circuit changes. Recheck gate timing, ESD polarity, capacitance and clamping with the final interfaces.
- R25–R28、R30、R32–R35 共 9 颗沿用两种电阻。C493–C498 沿用 100 nF 0402。C475–C492 增加 12 颗 1 µF 和 6 颗 470 nF 反向端接 0306，已包含在下方总数内。/ Nine resistors and six bypass capacitors reuse existing MPNs. After the C114 change, the entire board uses 25 × 1 µF and 18 × 470 nF in reverse geometry.

## 3 · 整卷与电气约束 / Reel and electrical review

| 主料 / Original | 需求 / Need | 海外首档 / First lot | 整卷金额 / USD | 剪带评估 / Cut tape | 金额 / USD |
|---|---:|---:|---:|---|---:|
| `2R5TPE220MUB` | 4 | 2,000 | 1,146.08 | `T520B227M2R5ATE035` | 4.6000 |
| `MSRLJ165SB5105MTNA01` | 25 | 44,000 | 2,709.96 | `MSRLJ165SC7105MTNA01` | 4.7000 |

C448–C451 的[核心 PDN 模型](../releases/rev06/pi/model.json)标称 ESR 为 15 mΩ，主料 30 mΩ，备料 35 mΩ。仅将聚合物 ESR 改为 30 mΩ 时峰值为 2.204 mΩ。全体器件 ESR 翻倍并叠加 C80、L120 时峰值为 2.429 mΩ，位于 30 MHz 上沿。35 mΩ 版本仍待验证。需核对实测阻抗、浪涌、极性和背面高度。

The polymer candidate and alternate differ from the nominal model. The combined stress case does not qualify either part. The cut-tape 1 µF alternative also changes dielectric from X5R to X7S. Check effective capacitance, ESL, terminal geometry, bias and lead time.

## 4 · 装配和坐标 / Placement controls

- 74 组共 524 位号。506 个目录匹配位号对应 44 个不同主型号，都有三渠道目录号和替代建议，含 8 个改板参考件。/ All 524 references reconcile with the release inventory. The 506 catalog mappings include redesign examples. Confirm packaging aliases and import part identifiers as text.
- 仅 `CANDIDATE_REVIEW` 行写入 JLCPCB 订货代码。J4 为通孔候选。J2/J3、J5、L1–L4 和 U7 共 **8 DNI**，另有 13 个概念位号及 J1、H1–H4 五个板内特征。/ Only the 498 candidates receive JLCPCB codes. Exclude all other references from placement. The combined QSFP footprint still needs a separate host receptacle for each cage.
- CPL 包含顶面 210、底面 314 个锚点，单位 mm。KiCad 绝对 X、Y 取负，俯视逆时针为正，47 个对称无源件按焊盘方向修正。/ Use absolute X and negated Y with top-view CCW angles. Check bottom-side transforms, feeder zero, polarity and fiducials with the assembler.

**装配冲突 / Assembly hold.** [制造复核](../audit/redteam_dfm_sch_rev06.json)发现 IPC 仍将 8 个 DNI 设为 `populate=true`。除 J5 外，7 件合计保留 92 个 F.Paste 开口。/ Resolve the eight population conflicts and 92 retained stencil openings before releasing a placement program.

## 5 · 逐料号核算 / Per-MPN ledger

数量按件，金额为 USD。`catalog_links` 收录主料和备选链接，`reference_cost.by_mpn` 收录所用阶梯。Octopart 仅作检索入口。

| MPN | LCSC | 需求 / Need | 国内数量 / CN qty | USD | 海外数量 / Intl qty | USD |
|---|---|---:|---:|---:|---:|---:|
| `2R5TPE220MUB` | C2972126 | 4 | 4 | 2.9512 | 2000 | 1146.08000 |
| `ABM8AIG-25.000MHZ-8-T` | C5565088 | 1 | 1 | 1.2597 | 1 | 0.87 |
| `CL03A104KQ3NNNC` | C160831 | 13 | 100 | 0.3700 | 13 | 0.24700 |
| `CL05A105KA5NQNC` | C52923 | 38 | 100 | 0.4700 | 38 | 4.14200 |
| `CL05A224KP5NNNC` | C160829 | 4 | 50 | 0.6150 | 4 | 0.44000 |
| `CL05A225MQ5NNNC` | C107371 | 6 | 50 | 0.6150 | 6 | 0.60000 |
| `CL05A475MP5NRNC` | C23733 | 6 | 50 | 0.3200 | 6 | 0.66000 |
| `CL05B104KO5NNNC` | C1525 | 89 | 100 | 0.2100 | 89 | 1.21040 |
| `CL05C100JB5NNNC` | C32949 | 2 | 50 | 0.2500 | 2 | 0.20000 |
| `CL10A106KP8NNNC` | C19702 | 6 | 20 | 0.2000 | 6 | 1.26000 |
| `CL10B104KB8NNNC` | C1591 | 6 | 100 | 0.5600 | 6 | 0.60000 |
| `CL21A106KAYNNNE` | C15850 | 40 | 40 | 0.8920 | 40 | 4.88000 |
| `CL21A476MQYNNNE` | C16780 | 40 | 40 | 1.5160 | 40 | 8.64000 |
| `CL21B105KBFNNNE` | C28323 | 60 | 60 | 1.4040 | 60 | 3.19200 |
| `CSD17577Q3A` | C201632 | 2 | 2 | 1.1252 | 2 | 2.04000 |
| `FTSH-105-01-L-D-K` | C19191796 | 1 | 1 | 1.8417 | 1 | 2.34000 |
| `GRM033R61C103MA12D` | C2183908 | 2 | 100 | 0.2600 | 2 | 0.20000 |
| `GRM033R61C473ME84D` | C426042 | 2 | 100 | 0.8900 | 2 | 0.22000 |
| `GRM1555C1H471JA01D` | C76971 | 2 | 50 | 0.4850 | 2 | 0.20000 |
| `GRM188R61C226ME01D` | C5116073 | 10 | 10 | 3.9660 | 10 | 2.89000 |
| `GRM21BR61E226ME44L` | C86816 | 60 | 60 | 7.9560 | 60 | 9.49200 |
| `HSMA-C191` | C6631511 | 1 | 1 | 0.5936 | 1 | 0.51000 |
| `LM74700QDBVRQ1` | C2941042 | 2 | 2 | 4.3568 | 2 | 4.80000 |
| `LTST-C190KGKT` | C125094 | 1 | 50 | 0.8950 | 1 | 0.15000 |
| `LTST-C190TBKT` | C125096 | 1 | 20 | 0.5560 | 1 | 0.26000 |
| `LTW-C191TS5` | C125123 | 1 | 20 | 0.6540 | 1 | 0.50000 |
| `MSRLE165SB7474MTNA01` | C5784745 | 18 | 18 | 1.0512 | 18 | 2.97000 |
| `MSRLJ165SB5105MTNA01` | C6600619 | 25 | 25 | 3.9575 | 44000 | 2709.96000 |
| `PCA9540BDP,118` | C2652901 | 1 | 1 | 1.6374 | 1 | 2.58000 |
| `RC0402FR-0710KL` | C60490 | 19 | 100 | 0.1100 | 19 | 0.39900 |
| `RC0402FR-0716K2L` | C138050 | 1 | 100 | 0.1000 | 1 | 0.10000 |
| `RC0402FR-071KL` | C106235 | 1 | 100 | 0.1100 | 1 | 0.10000 |
| `RC0402FR-07255KL` | C327361 | 1 | 100 | 0.1700 | 1 | 0.10000 |
| `RC0402FR-072K2L` | C114762 | 7 | 100 | 0.1400 | 7 | 0.77000 |
| `RC0402FR-0747KL` | C93943 | 1 | 100 | 0.2800 | 1 | 0.10000 |
| `RC0402FR-07680RL` | C137948 | 4 | 100 | 0.2600 | 4 | 0.40000 |
| `RC0402JR-070RL` | C60485 | 2 | 100 | 0.2400 | 2 | 0.20000 |
| `SN74LVC1G08DBVR` | C7666 | 3 | 10 | 0.4910 | 3 | 0.36000 |
| `TPD1E05U06DYAR` | C3702980 | 13 | 15 | 3.4410 | 13 | 4.68000 |
| `TPS3808G01DBVR` | C19653 | 2 | 2 | 3.5522 | 2 | 3.92000 |

---

<details>
<summary>A0 · 历史报价模型 / Historical assumptions only</summary>

45° 仅为旧版预算条件。当前工艺基线为双面各 20°，旧报价与 A0 脚本仅用于历史复查。

The historical 45° allowance is superseded by the 20° per-side review drawing. Run the A0 generator only in a scratch copy because it overwrites this page.

# NOVA AX16 · 成本拆解 / Cost analysis

**A0 · 2026-12-14 · 20L · 167.65 × 68.90 mm · 1.60 mm**  
全板 398 个封装中，372 个位号对应 20 个立创料号。按单板数量采购，通用件合计 **$10.8370 / ¥78.03**。板厂费用为预算假设，物料按下表公开阶梯价计算，均未锁价。  
372 catalogue matches out of 398 placements. The single-board basket uses published price breaks. Fabrication is a planning estimate. No supplier quotation or build approval is implied.

## 01 · 三种批量 / Three order scenarios

整单金额以 **USD / CNY** 表示，最后一行除以批量。采用预算汇率 1 USD = 7.20 CNY，各项以未舍入数相加后四舍五入。  
**USD / CNY** per lot except the last row. Fixed planning FX, calculated before rounding.

| 成本 / Item | 5 × FR-4 概念板 / Study | 5 × Megtron 6 高速 / Pilot | 100 × Megtron 6 高速 / Volume |
|:--|--:|--:|--:|
| 20 层基板及工程费 / Lamination & tooling | $900.00 / ¥6,480.00 | $1,450.00 / ¥10,440.00 | $11,500.00 / ¥82,800.00 |
| 盘中孔填平镀铜盖帽 / Filled & capped VIPPO | $0.00 / ¥0.00 | $250.00 / ¥1,800.00 | $1,800.00 / ¥12,960.00 |
| 背钻 / Backdrill | $0.00 / ¥0.00 | $160.00 / ¥1,152.00 | $1,100.00 / ¥7,920.00 |
| 30 µin 硬金及 45° 斜边 / Hard gold & bevel | $0.00 / ¥0.00 | $140.00 / ¥1,008.00 | $600.00 / ¥4,320.00 |
| **裸板合计 / Bare boards** | $900.00 / ¥6,480.00 | $2,000.00 / ¥14,400.00 | $15,000.00 / ¥108,000.00 |
| 通用物料 × 372 / Catalogued BOM | $43.39 / ¥312.37 | $43.39 / ¥312.37 | $669.25 / ¥4,818.60 |
| 双面开机及钢网 / Setup + stencil | $67.54 / ¥486.29 | $67.54 / ¥486.29 | $67.54 / ¥486.29 |
| 基础库上料 / Basic loads × 14 | $21.42 / ¥154.22 | $21.42 / ¥154.22 | $21.42 / ¥154.22 |
| 扩展库上料 / Extended loads × 7 | $10.71 / ¥77.11 | $10.71 / ¥77.11 | $10.71 / ¥77.11 |
| 贴片焊点 / SMT joints | $5.95 / ¥42.85 | $5.95 / ¥42.85 | $96.72 / ¥696.38 |
| J4 人工焊接 / Manual THT | $4.40 / ¥31.68 | $4.40 / ¥31.68 | $19.98 / ¥143.86 |
| 工装及最低处理费 / Fixtures + min. handling | $31.35 / ¥225.72 | $31.35 / ¥225.72 | $55.97 / ¥402.98 |
| **部分装配合计 / Partial build** | $1,084.76 / ¥7,810.25 | $2,184.76 / ¥15,730.25 | $15,941.59 / ¥114,779.45 |
| **部分装配单板 / Per board** | $216.95 / ¥1,562.05 | $436.95 / ¥3,146.05 | $159.42 / ¥1,147.79 |

**工艺边界 / Fabrication scope.** FR-4 仅作几何与装配评估，省略 VIPPO、背钻和选择性硬金，需先由板厂核准可制造性。原板注明盘中孔填平盖帽、20° 斜边。高速预算按指定的 Megtron 6、VIPPO、背钻、30 µin 硬金和 **45°** 斜边测算。斜边角、层压参数、背钻深度须另行签核，不能据此更改原板或下单。  
The FR-4 study omits mandatory via filling and edge finishing, so it is conditional on fab review and unsuitable for functional validation. Both high-speed scenarios assume Megtron 6 plus the listed processes. Resolve **20° in A0 vs 45° in the budget** before release. [20L prototype context](https://www.atlaspcb.com/blog/multilayer-pcb-cost-2026-pricing-analysis/) and [Megtron 6 comparison](https://www.ltpcba.com/de/knowledge-base/pcb-manufacturing-knowledge/hdi-pcb-cost-breakdown-microvia-stack-layer-count/) use different geometries. Process allocations above are explicit engineering assumptions.

**装配口径 / Assembly basis.** 参考 [JLCPCB Standard 双面费率 / standard assembly rates](https://jlcpcb.com/help/article/pcb-assembly-price)。基础库和扩展库均按每面每种 SMT 物料一次上料，每次 $1.53。J4 单独按 10 个通孔人工焊接估算。  
Assume one feeder per SMD SKU per side, $51.12 setup, $16.42 stencil, 744 SMD joints/board at $0.0016 (5) or $0.0013 (100) per joint. J4 adds $3.58/order plus $0.0164/joint. Fixture allowance is $16.42 or $41.04 plus $14.93 minimum handling. Actual charges depend on panelization and reuse.

## 02 · 通用物料核算 / Catalogue basket

同一料号先合并全批需求再取阶梯单价。例如 C1525 合并 PCIe 与普通去耦。点击料号查立创型号，点击库别查嘉立创价格。  
Unit prices are USD at **1 / 5 / 100 boards**, aggregated by SKU across both sides. Links point to LCSC identity and JLCPCB tier pricing. Last column is the one-board extension in USD / CNY.

| 料号 / SKU | 库 / Library | MPN | 每板 / Qty | 1 | 5 | 100 | 单板金额 / Extension |
|:--|:--|:--|--:|--:|--:|--:|--:|
| [C1525](https://www.lcsc.com/product-detail/C1525.html) | [Basic](https://jlcpcb.com/partdetail/C1525) | CL05B104KO5NNNC | 91 | 0.0021 | 0.0021 | 0.0013 | $0.1911 / ¥1.38 |
| [C730432](https://www.lcsc.com/product-detail/C730432.html) | [Extended](https://jlcpcb.com/partdetail/C730432) | CL05B224KQ5NNNC | 7 | 0.0091 | 0.0091 | 0.0073 | $0.0637 / ¥0.46 |
| [C52923](https://www.lcsc.com/product-detail/C52923.html) | [Basic](https://jlcpcb.com/partdetail/C52923) | CL05A105KA5NQNC | 27 | 0.0047 | 0.0047 | 0.0036 | $0.1269 / ¥0.91 |
| [C32949](https://www.lcsc.com/product-detail/C32949.html) | [Basic](https://jlcpcb.com/partdetail/C32949) | CL05C100JB5NNNC | 2 | 0.0049 | 0.0049 | 0.0049 | $0.0098 / ¥0.07 |
| [C19702](https://www.lcsc.com/product-detail/C19702.html) | [Basic](https://jlcpcb.com/partdetail/C19702) | CL10A106KP8NNNC | 6 | 0.0099 | 0.0099 | 0.0066 | $0.0594 / ¥0.43 |
| [C2880349](https://www.lcsc.com/product-detail/C2880349.html) | [Extended](https://jlcpcb.com/partdetail/C2880349) | EDK107BBJ226MA-T | 10 | 0.1910 | 0.1528 | 0.1159 | $1.9100 / ¥13.75 |
| [C45783](https://www.lcsc.com/product-detail/C45783.html) | [Basic](https://jlcpcb.com/partdetail/C45783) | CL21A226MAQNNNE | 60 | 0.0731 | 0.0587 | 0.0451 | $4.3860 / ¥31.58 |
| [C16780](https://www.lcsc.com/product-detail/C16780.html) | [Basic](https://jlcpcb.com/partdetail/C16780) | CL21A476MQYNNNE | 40 | 0.0375 | 0.0301 | 0.0221 | $1.5000 / ¥10.80 |
| [C28323](https://www.lcsc.com/product-detail/C28323.html) | [Basic](https://jlcpcb.com/partdetail/C28323) | CL21B105KBFNNNE | 60 | 0.0233 | 0.0166 | 0.0145 | $1.3980 / ¥10.07 |
| [C15850](https://www.lcsc.com/product-detail/C15850.html) | [Basic](https://jlcpcb.com/partdetail/C15850) | CL21A106KAYNNNE | 40 | 0.0221 | 0.0167 | 0.0124 | $0.8840 / ¥6.36 |
| [C72043](https://www.lcsc.com/product-detail/C72043.html) | [Extended](https://jlcpcb.com/partdetail/C72043) | 19-217/GHC-YR1S2/3T | 1 | 0.0239 | 0.0239 | 0.0239 | $0.0239 / ¥0.17 |
| [C72041](https://www.lcsc.com/product-detail/C72041.html) | [Extended](https://jlcpcb.com/partdetail/C72041) | 19-217/BHC-ZL1M2RY/3T | 1 | 0.0218 | 0.0218 | 0.0218 | $0.0218 / ¥0.16 |
| [C729291](https://www.lcsc.com/product-detail/C729291.html) | [Extended](https://jlcpcb.com/partdetail/C729291) | LC191JFCT-UEI | 1 | 0.0164 | 0.0164 | 0.0164 | $0.0164 / ¥0.12 |
| [C2290](https://www.lcsc.com/product-detail/C2290.html) | [Basic](https://jlcpcb.com/partdetail/C2290) | KT-0603W | 1 | 0.0123 | 0.0123 | 0.0123 | $0.0123 / ¥0.09 |
| [C5372809](https://www.lcsc.com/product-detail/C5372809.html) | [Extended](https://jlcpcb.com/partdetail/C5372809) | PZ127-2-05-Z | 1 | 0.1340 | 0.1340 | 0.1067 | $0.1340 / ¥0.96 |
| [C25744](https://www.lcsc.com/product-detail/C25744.html) | [Basic](https://jlcpcb.com/partdetail/C25744) | 0402WGF1002TCE | 14 | 0.0009 | 0.0009 | 0.0007 | $0.0126 / ¥0.09 |
| [C25130](https://www.lcsc.com/product-detail/C25130.html) | [Extended](https://jlcpcb.com/partdetail/C25130) | 0402WGF6800TCE | 4 | 0.0010 | 0.0010 | 0.0010 | $0.0040 / ¥0.03 |
| [C25879](https://www.lcsc.com/product-detail/C25879.html) | [Basic](https://jlcpcb.com/partdetail/C25879) | 0402WGF2201TCE | 3 | 0.0011 | 0.0011 | 0.0011 | $0.0033 / ¥0.02 |
| [C17168](https://www.lcsc.com/product-detail/C17168.html) | [Basic](https://jlcpcb.com/partdetail/C17168) | 0402WGF0000TCE | 2 | 0.0010 | 0.0010 | 0.0010 | $0.0020 / ¥0.01 |
| [C53454381](https://www.lcsc.com/product-detail/C53454381.html) | [Extended](https://jlcpcb.com/partdetail/C53454381) | XL2EL89CKI-111YLC-25M | 1 | 0.0778 | 0.0778 | 0.0613 | $0.0778 / ¥0.56 |

通用件每板 / Basket per board • **5 pcs $8.68 / ¥62.47** · **100 pcs $6.69 / ¥48.19**.  
MLCC 需复核直流偏压，尤其是 C185、C187、C189、C191、C193 的 12 V 工作点与 16 V 额定值。核验 LED 极性、低电流亮度、晶体负载、J4 成品孔径。  
Check effective capacitance and transient margin on 12 V, especially the five 16 V parts above. Verify LED polarity, low-current brightness, crystal load and J4 finished drill.

## 03 · 改板后增量 / Redesign allowances

下表为**每板物料增量**，按功能类比，未计入部分装配合计。概念板默认不装。  
Per-board **material** allowances after redesign. The FR-4 study omits these parts. No pin compatibility or volume discount is assumed for the controller or DRAM.

| 功能 / Function | 5 × FR-4 | 5 × 高速 / Pilot | 100 × 高速 / Volume |
|:--|--:|--:|--:|
| U1 · 主控 / Versal-class proxy | DNP | $2,500.00–8,000.00 / ¥18,000.00–57,600.00 | $2,500.00–8,000.00 / ¥18,000.00–57,600.00 |
| U2–U5 · 4 × DDR5 x8 | DNP | $60.00–200.00 / ¥432.00–1,440.00 | $60.00–200.00 / ¥432.00–1,440.00 |
| J2–J3 · 2 × QSFP28 插座和笼子 / socket + cage | DNP | $9.73–40.00 / ¥70.04–288.00 | $7.44–32.00 / ¥53.57–230.40 |
| U6, U8–U14, L1–L4, J5, U7 · 时钟、电源等 / clock, power, I/O, flash, AUX | DNP | $60.00–200.00 / ¥432.00–1,440.00 | $45.00–170.00 / ¥324.00–1,224.00 |
| **增量 / Extra per board** | — | $2,629.73–8,440.00 / ¥18,934.04–60,768.00 | $2,612.44–8,402.00 / ¥18,809.57–60,494.40 |
| **部分装配 + 增量整单 / Partial build + extra parts per lot** | $1,084.76 / ¥7,810.25 | $15,333.40–44,384.76 / ¥110,400.47–319,570.25 | $277,185.67–856,141.59 / ¥1,995,736.82–6,164,219.45 |

- 主控与 DDR5 为架构级预算，采购前需重新设计引脚、供电和布线。/ Controller and DRAM ranges are planning assumptions. [Versal Prime](https://www.digikey.com/en/products/detail/amd/XCVM1802-1LLIVSVD1760/15907982) uses 1,760 balls, while U1 has 400. [Micron DDR5 x8](https://www.micron.com/products/memory/dram-components/ddr5-sdram/part-catalog/part-detail/mt60b2g8hb-56b-g) is a functional reference.
- QSFP28 下限为每板两套，按 10 / 200 套阶梯计算。上限为结构选型预留，不含光模块。/ Lower bound uses two [C50159077 hosts](https://jlcpcb.com/partdetail/C50159077) and two [C50159078 cages](https://jlcpcb.com/partdetail/C50159078) at the lot break. Check all holes, mounting and pinout. Upper bounds allow for mechanical variants. Optics excluded.
- 电感标称 60 A 需澄清。/ [C5359190](https://jlcpcb.com/partdetail/C5359190) is rated 36 A with 60 A saturation. Check [J5 keying](https://www.lcsc.com/product-detail/C2845789.html). [W25Q256JVFIM](https://www.lcsc.com/product-detail/C2641269.html) has 16 pins. Even the [SOP-8 alternative](https://www.lcsc.com/product-detail/C46638715.html) requires span review. All eight positions remain DNP.
- 未计附加物料的装配、检测、研发、损耗、起订量、库存、包装、物流与税。/ Excludes incremental assembly, X-ray/test, development, attrition, MOQ, stock risk, packing, freight and tax. Obtain a DFM review and fresh quote before release.

## 04 · 数据与坐标 / Export controls

默认 BOM 和 CPL 保留全部位号供核账，**禁止直接投产**。脚本加 `--smt-only` 可在相同路径重写两份 CSV，仅保留 371 个贴片候选；不带参数重建全量。机贴前仍需确认原点、方向、料带极性及钢网。  
The default pair is a full audit, including DNP and board features. Use `python3 bom/extract_bom_cpl.py --smt-only` for a candidate-only CSV pair at the same paths. Rerun without flags for the full inventory. [CPL units](https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly) are mm with KiCad absolute X and negated Y, CCW positive through the board. Footprint anchors on DNP objects are for reference. 44 vertical R/C sites use the pad axis despite zero source rotation. Confirm Gerber alignment and tape orientation in assembly preview.

[交互 BOM / Interactive BOM](ibom.html) · [价格与角度审计 / Audit](../audit/bom_summary.json) · [源文件 / Generator](../bom/extract_bom_cpl.py)

</details>
