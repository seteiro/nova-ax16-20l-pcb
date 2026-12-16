# NOVA AX16 · Rev 0.5 修订记录 / Engineering change record

**2026-12-15 · 工程评审版，待签核 / Engineering review, fabrication on hold**

KiCad 10.0.6 的两轮 DRC、ERC、图板一致性和独立引脚坐标核对均通过。标称含阻焊模型中，49 对高速通道全部落入双窗目标。85 °C 下核心正电源压降和分布式 PDN 也回到预算内。背钻、盘中孔填塞和叠层需要板厂共同确认，概念芯片引脚与机械外形需要供应商确认。

Both DRC runs, ERC, parity and independent pin geometry checks pass. All 49 serial pairs meet both nominal masked TDR windows. The 85 °C core supply path meets both DC and AC budgets. This is a simulation-backed design review. The fabricator must qualify the stack, backdrill and capped vias together. Device pinouts and mechanical limits still need supplier approval.

[设计源文件 / PCB](../hardware/pcie_accel_20l_rev05.kicad_pcb) · [原理图 / Schematic](../hardware/pcie_accel_20l_rev05.kicad_sch) · `../releases/rev05/manufacturing/pcie_accel_20l_rev05_schematics.pdf` · `../releases/rev05/mechanical/nova_ax16_20l_rev05.step` · [完整结果 / Audit JSON](../audit/rev05_comparison.json) · `../releases/rev05/SHA256SUMS`

![五代板级几何和同模型复算 / Five board revisions and matched simulations](figures/rev01_to_rev05_evolution.png)

## 1 · 同条件对照 / Matched comparisons

| 指标 / Metric | 0.4 红队 / Published | 0.4 复算 / Replay | 0.5 | 预算 / Gate |
|---|---:|---:|---:|---:|
| PCIe 双窗超差 / PCIe pairs outside either window | 12/33 | 12/33 | **0/33** | 82–88 Ω |
| QSFP 双窗超差 / QSFP pairs outside either window | 0/16 | 0/16 | **0/16** | 95–105 Ω |
| QSFP2_RX1 插损 / Loss at 15.25 GHz | 6.523 dB | 6.531 dB | **2.310 dB** | 消除干涉峰 / Remove peak |
| 核心最差球端正线压降 / Worst ball, positive rail | 36.285 mV | 36.099 mV | **17.368 mV** | ≤25.5 mV |
| 分布式 PDN / Peak impedance, 10 kHz–30 MHz | 2.754 mΩ | 2.752 mΩ | **2.272 mΩ** | ≤2.55 mΩ |
| 镜像层最大残铜差 / Max mirror delta | — | 0.60942 pp¹ | **0.51303 pp** | 降低 / Reduce |

¹ 前四代几何统计沿用 [Rev 0.4 对照表](../audit/rev04_comparison.json)，电气量另用相同求解器重算 0.4 和 0.5。网格、离散化与时域采样造成复算与原审计的小幅偏差。复算结果保留在 JSON 的 `rev04` 与 `rev05`，原值保留在 `red_team_rev04`。

Historical geometry comes from the previous comparison. Electrical replay uses a common solver for both boards. Mesh, discretization and sampling account for small differences from the original audits. See the frozen [SI](../audit/redteam_si.json), [PI](../audit/redteam_pi.json) and [CAM/DFM](../audit/redteam_dfm_sch.json) findings.

## 2 · 装配与制造数据 / Assembly and CAM

- **引脚与图板一致性**　统一反向端接 0306 的脚号方向。C110、C114 原先与 C418–C429 的脚号相反，修订时保留各物理焊盘原有网络，在同一库命名空间下生成 60 个独立的 `rev05_` 封装。逐件变换 IPC 封装引脚，核对铜层 PinRef、焊盘坐标、网络和层。同一验证器在 0.4 原始 IPC 中复现恰好 24 处错位。0.5 的 C418–C429 共 24 脚、全板 2,324 个编号焊盘、3,046 条实铜 PinRef 均匹配。八页原理图的 467 个位号、值、封装和逐脚网络也全部匹配。
- **外廓与 DRC**　依据本体和焊盘外缘加 60–150 µm 单侧装配余量，J2/J3 沿笼体和屏蔽脚阶梯退让，H1–H4 两侧预留直径 5 mm。修正 19 个偏孔端点和两处混装笼体类别。原始、重铺、图板对比及 ERC 均检查全部严重级别，零错误、零警告、零忽略、零排除，PCB 零未连接。项目沿用 100 µm 间隙、76.2 µm 线宽下限和 75 µm 环宽下限，无 Rev 0.5 自定义规则豁免。
- **制程**　J1 金手指选择性硬金，接触边相对板面双侧各 20°，其余位置 ENIG。27 张 Gerber、任务文件、2,284 个 PTH 与 4 个 NPTH 钻点均从当前 PCB 导出。按 1 µm 的 Excellon 坐标分辨率匹配孔表。独立核对 Gerber X2 外层编号焊盘闪孔与设计坐标。

C110 and C114 now use the same 0306 orientation as C418–C429. Copper nets stay at the same physical locations. The eight-sheet hierarchy and 467 references agree on values, footprints and all 2,324 numbered connections. Transformed package pins agree with 3,046 IPC copper references including all 24 reported failures. The same check catches exactly 24 reversals in the frozen 0.4 export. It also matches four unnumbered mounting holes and eight paste-only features by position. Third-party CAM import remains a release check.

Courtyards follow the body and land envelope, with stepped shield-tab clearances on the two mixed-technology cages. KiCad checks 198 front and 274 back outlines. The five formerly ignored DRC checks and four ERC checks are enabled. Nineteen track ends now meet via centres. Both DRC passes, parity and ERC report zero ignored checks and zero findings. Minimum actual trace width is 78.4 µm. Both sides of the J1 mating edge receive a 20° bevel from the board face and selective hard gold. The 27 Gerbers include all twenty copper layers. Outer-layer pad flashes and both drill files were compared to the source design.

`../releases/rev05/manufacturing/IMPEDANCE_COUPON_TABLE.md` · `../releases/rev05/manufacturing/ipc2581/pcie_accel_20l_rev05.xml` · `../releases/rev05/manufacturing/drc_raw.json` · `../releases/rev05/manufacturing/drc_refilled.json` · `../releases/rev05/manufacturing/drc_parity.json` · `../releases/rev05/manufacturing/erc.json`

## 3 · 信号完整性 / Signal integrity

| 通道 / Family | 主线外层宽 / Surface width | 内层宽 / Inner width | 线长加权 / Static Ω | 固定窗 / Fixed Ω | 路径窗 / Relative Ω | 至 16 GHz 最差损耗 / Worst loss |
|---|---:|---:|---:|---:|---:|---:|
| PCIe + REFCLK | 176 → 158 µm | 106 µm | 82.495–83.647 | 86.057–87.062 | 84.396–86.389 | 2.693 dB |
| QSFP | 130 → 118 µm | 78.4 µm | 95.965–96.950 | 100.579–101.623 | 100.808–101.064 | 2.791 dB |

采用 10 µm 共形阻焊、Dk 3.5，板材 Dk 3.34、Df 0.0037，以 13 GHz 为锚点。奇偶模有限差分截面按实际平行区段、线距和换层串联，差分 TDR 上升沿 15 ps，取 200–700 ps 及往返时延 20–80% 的中位数。主节距 424 µm，U1 区部分 PCIe 成对展开到 700 µm 以让出供电过孔，P/N 等长。332 个高速信号孔全部在地孔 1.2 mm 内，最大 1.17047 mm。

QSFP2_RX1 改为 F–In3–F，与 TX2 交换内层。四个孔由背面控深背钻。仅换层时 15.25 GHz 仍有 6.030 dB 损耗，目标残长 100 µm 时降至 2.310 dB，Sdd11 从复算的 −2.91 降到 −21.61 dB。扫频峰移至带边 16 GHz 的 2.363 dB。全板 102 处背钻包含 B 面 90 处和 F 面 12 处。1,471 个过孔中心落在 SMT 盘内，其中 56 处还需反侧背钻。逐孔检查名义刀缘至扫过铜区的最小距离为 150.5 µm。

The quasi-TEM model includes 10 µm conformal mask at Dk 3.5, substrate Dk 3.34 and Df 0.0037 at 13 GHz. A 15 ps TDR uses fixed 200–700 ps and route-relative 20–80% round-trip windows. Local pitch varies along measured trace intervals. The residual-stub sweep at 50, 100 and 150 µm gives zero failures in both windows. RX1 loss at 15.25 GHz spans 2.287–2.342 dB across those cuts. Uncut short stubs remain up to 236.5 µm. The 214 µm pitch QSFP tuning section would read 92.61 Ω as a uniform line. Check local excursions separately from channel medians.

The 49 passive single-ended four-ports use connector P/N on ports 1/2 and ASIC P/N on 3/4. Each port uses 42.5 Ω for PCIe or 50 Ω for QSFP. Each file is read back with scikit-rf. Symmetric modal reconstruction assumes ideal series capacitors, smooth copper and no mode conversion. These models omit packages, connectors and simultaneous aggressors. Eye diagrams use one PRBS15 period at 32 GT/s with 800 mVpp, 6 mV RMS noise and 0.6 ps RMS sampling jitter. PCIE_RX14 opens from 481.5 mV and 0.891 UI to 648.2 mV and 0.922 UI with CTLE and five-tap DFE. Reference-clock and QSFP results use the same synthetic stress rate. No BER or protocol certification follows.

`../releases/rev05/manufacturing/BACKDRILL_TABLE.csv` · `../releases/rev05/manufacturing/VIPPO_TABLE.csv` · `../releases/rev05/si/channel_summary.csv` · `../releases/rev05/si/touchstone/`

![32 GT/s 接收端眼图 / Receiver eye](figures/eye_32gt_rev05.png)

**串扰仍需实测 / Crosstalk remains open.** 移动 QSFP2_TX4、RX3 返程斜段与 DDR5_CA0。相邻层 QSFP 非平行交点 71 → 65，平行铜投影重叠 0.291 → 0 mm。QSFP2_RX2/TX4 交点 15 → 10，含交叉的近端耦合估计 −16.94 → −17.56 dB。DDR5_CA0 与 DQ10 的 1.093 mm 投影重叠已消除，该端口定义下近端估计却由 −52.70 升至 −44.45 dB。55 条 DDR5 通道沿用上一版探索模型，需进一步检查。

Moving QSFP return diagonals reduced crossings and removed measured parallel copper overlap. The worst RX2/TX4 estimate remains −17.56 dB. The CA0/DQ10 projection cleared while estimated NEXT increased to −44.45 dB under this port convention. The 55 DDR5 channels retain the earlier exploratory model. Absolute crosstalk limits, shared return paths and multiport extraction still require review.

## 4 · 热态供电 / Power integrity at 85 °C

U1 新增 36 个核心直通孔，球下供电孔从 25 增至 61，六条 0.20 mm 支路加宽到 0.38 mm。背面 C463–C468 加六颗 1 µF，C469–C474 加六颗 470 nF，均为 0306，每颗各带供电与接地过孔。核心去耦从 143 颗增至 155 颗。全板 2,246 个过孔，镜像残铜差最大值出现在 In9/In10。

- **DC**　四个电感输出等势，60 A 均分至 67 个球。F/In8/In11/B 四层实铜三角单元通过 20 µm 镀铜孔壁分段相连，电导率 46.2 MS/m。最差球 U1.P5，正线余量 8.132 mV，平均压降 15.472 mV。峰值单段孔电流从 7.164 降至 1.811 A，正线损耗从 1.588 降至 0.928 W。
- **AC**　两组 70/12 µm 电源地平面对并联，间隔 38 µm，含集肤阻抗、平面重叠电容、每颗电容的一组等效电源地孔和红队独立 RLC 参数。调压器模型 0.35 mΩ 加 0.85 nH。12,001 个对数频点，峰值位于 30 MHz，余量 0.278 mΩ。粗网格对照为 17.297 mV 和 2.267 mΩ。

Thirty-six new U1 feeds and six wider branches reduce spreading and barrel loss. Twelve reverse-geometry capacitors add dedicated supply and return vias. The DC solve combines four actual copper sheets with series barrel resistors and equal currents at 67 balls. Fine mesh pitches are 0.30 mm for planes and 0.065 mm for outer layers. The distributed AC network reduces the two parallel plane pairs to via ports with independent capacitor branches. Both meshes pass. The AC load port is equipotential, and the peak is at the upper frequency boundary. Ground return drop, joints, package, regulator transients, thermal gradients and behaviour above 30 MHz remain outside these budgets.

`../releases/rev05/manufacturing/REV05_BOM_DELTA.csv` · `../releases/rev05/pi/U1_85C.csv` · `../releases/rev05/pi/pdn_85C.csv`

## 5 · 机械与试制前检查 / Mechanical release checks

KiCad 实导装配 STEP 包括焊盘、板体和 462 处器件模型。409 处引用 KiCad 库，53 处使用 18 种标注尺寸的简化外形。其余为 4 个安装孔和金手指。OCCT 回读 1 个根、3,070 个实体，逐体有效。模型未加工板边斜面，未表示完整内层铜或散热组件。

KiCad exported the board and pads with 409 library placements and 53 placements using 18 simplified envelopes. OCCT read back one root with 3,070 valid solids. Check final height, full head and tool clearance around H4, cage solder sequence, Q1/Q2 common drains, silkscreen visibility after assembly, and actual finger engagement before release. Validate all five 38 µm dielectric gaps near heavy copper, Type VII via caps, backdrill registration, measured impedance and selective hard gold on qualification panels. The STEP omits machined bevels, full internal copper and cooling hardware.

`../releases/rev05/mechanical/envelopes/dimensions.csv` · `../releases/rev05/mechanical/STEP_VALIDATION.json` · [正面光追 / Top](figures/render_top_3d_rev05.png) · [背面光追 / Bottom](figures/render_bottom_3d_rev05.png)

## 6 · 复现与校验 / Rebuild and verify

从项目根目录运行。保留历史输入、库表、原理图库和 0.4 制造检查文件。使用 KiCad 10.0.6 及匹配的 3D 模型库、Python 3.9、根目录 requirements、lxml 6.1.3 和 pypdf 6.19.0。重新生成简化模型和强制 STEP 回读另需 cadquery-ocp 7.7.2。

Use the project root and original frozen inputs. Install the packages pinned by `requirements.txt` plus lxml 6.1.3 and pypdf 6.19.0 with Python 3.9. KiCad 10.0.6 and its matching STEP library are required. Use cadquery-ocp 7.7.2 for `--models` and `--recheck-step`.

```sh
shasum -a 256 -c releases/rev05/SHA256SUMS
python3 sim/apply_rev05_fixes.py --models --export
python3 sim/eval_rev05_compare.py --cam-only --recheck-step
python3 sim/eval_rev05_compare.py
python3 -m pytest -q -p no:cacheprovider
```

脚本从冻结 0.4 源文件重建板和分层原理图。日期统一为发布日零时。IPC 只规范字典编号和无序集合，STEP 规范显示样式编号。光追 PNG 为随机采样，默认保留已核对的两张原图，额外指定 `--render` 会改变像素与哈希。本文和工艺说明是人工评审输入。复现前请另存发布校验清单，避免和新生成的清单自比。

The build freezes metadata to the release epoch, canonicalizes IPC dictionaries and unordered sets, and normalizes STEP presentation references. The two approved ray traces are retained by default. Explicit `--render` invokes stochastic sampling and changes image hashes. This record and the fabrication instructions are authored inputs. Keep a separate copy of the original manifest when comparing a rebuild. The evaluator writes a new manifest after all checks. The CAM-only command reads the exports without repeating the electrical sweep.

| 文件 / File | SHA-256 |
|---|---|
| PCB | `90b9ac7ad349201c67c77f478d86bf69ef9c7d37b8a5b1f6ec9ff36e76cb0536` |
| IPC-2581C | `7fa8ffcabf128c7909d90278d85170d0b47c077d7c819263f6ddf1b21c495350` |
| STEP | `a223c457187cb0a9187a792e9ca9d0ab70fcd354b5bef52cd70daee81ce24538` |
| Schematic PDF | `27aaa51353a731d1140bf77504379af568da4e2e106bf03fee2bfa5bf0674d25` |
