# NOVA AX16 · OSHWA 认证申请草稿 / Certification worksheet

**草稿，未提交，未认证。** 本次只拟申报 Rev 0.5 裸板设计与工程教学基准。无可运行加速卡、无认证编号、无认证标志使用授权。提交前由权利人向 OSHWA 确认此范围是否适用，并核实下列所有声明。  
**Draft only.** Scope is the editable bare-PCB study at revision 0.5. The concept silicon cannot be purchased or built from this release. No submission, UID or mark authorization exists. Confirm eligibility of this scope with OSHWA before applying.

依据 [官方四段式表单 / Application](https://application.oshwa.org/apply) 和 [认证要求 / Requirements](https://certification.oshwa.org/requirements.html) 整理。以下方括号均留给授权签署人。Keep private data out of the repository. Enter it directly on the official form.

## 1 · 申请人 / Responsible party

| 表单字段 / Field | 待填值 / Draft entry |
|---|---|
| 身份类型 / Applicant type | `<INDIVIDUAL_COMPANY_OR_ORGANIZATION>` |
| 个人或实体法定名称 / Responsible name | `<LEGAL_NAME>` |
| 机构签署人 / Authorized individual if applicable | `<AUTHORIZED_SIGNATORY>` |
| 国家或地区 / Country | `<COUNTRY>` |
| 地址 / Street lines 1 and 2 | `<STREET_1>`, `<STREET_2_IF_NEEDED>` |
| 城市、州省、邮编 / Locality, region, postal code | `<CITY>`, `<REGION>`, `<POSTAL_CODE>` |
| OSHWA 私密联系邮箱 / Private correspondence | `276597748+seteiro@users.noreply.github.com` |
| 公开邮箱 / Directory contact | `<PUBLIC_PROJECT_EMAIL>` |

项目维护标识 / Public maintainer handle `seteiro`. Use the legal signer's identity in the agreement.

## 2 · 项目登记 / Directory entry

| 字段 / Field | 建议填写 / Suggested entry |
|---|---|
| 名称 / Name | NOVA AX16 — 20-layer PCIe bare-board design benchmark |
| 版本 / Version | 0.5 |
| 已认证衍生或集成项目 / Builds on a registered design? | `<VERIFY_YES_OR_NO>`，核对 [目录 / directory](https://certification.oshwa.org/list.html) 及来源记录 |
| 先前版本与上游 / Related UIDs | `<VERIFIED_UIDS_IF_ANY>`。Only verified registrations qualify. Local revision numbers do not count. |
| 网站 / Website | `https://<PROJECT_HOST>/<PROJECT_SLUG>` |
| 主类与附类 / Primary and additional types | Electronics · Education, Science |
| 关键词 / Keywords | PCIe, KiCad, multilayer PCB, signal integrity, power integrity, DDR5, QSFP28, DFM |
| 文档和可修改源文件 / Documentation URL | `https://<PROJECT_HOST>/<PROJECT_SLUG>/tree/<REV05_TAG>` |
| 未认证上游作品 / Other open project citations | KiCad Libraries · [source and attribution](https://www.kicad.org/libraries/license/) for any library assets actually reused. Add `<UPSTREAM_TITLE>` and `<UPSTREAM_URL>` per applicable design after checking provenance. |

**英文项目简介 / Description · ≤500 characters**

> NOVA AX16 is a 20-layer KiCad bare-board study of PCIe x16 routing, two QSFP28 ports, DDR5 and multiphase power. It includes editable schematics, PCB sources, fabrication review files and reproducible signal and power simulations. The ASIC and several peripheral pin maps are conceptual. The board is for layout research and cannot function as a populated accelerator in this revision.

**用途 / Intended use**

> Study high-speed escape routing, inspect stackup and copper balance, reproduce nominal models and compare redesigns. Physical fabrication requires independent process review. The supplied design is on fabrication and power-up hold.

- [ ] 理解衍生项目可另选用途。A derivative may have a different intended use.
- [ ] 确认匿名访问者能下载、编辑、重建所有资料。Verify anonymous access to the preferred editable formats, including source assets and any necessary library dependencies.

### 交付内容与边界 / Release manifest and limits

| 项目 / Item | 证据及交付条件 / Evidence and conditions |
|---|---|
| 设计 / Design | [PCB](../hardware/pcie_accel_20l_rev05.kicad_pcb) · [SCH](../hardware/pcie_accel_20l_rev05.kicad_sch) · [project](../hardware/pcie_accel_20l_rev05.kicad_pro) · [7 child sheets, symbols and footprints](../hardware/schematics/). Include the [symbol](../hardware/sym-lib-table) and [footprint](../hardware/fp-lib-table) tables. 原理图按板上连接生成，需核实器件真实引脚。 |
| 物料 / Sourcing | [CSV](../bom/bom_global_mpn.csv) · [audit](../audit/global_bom_summary.json) · [generator](../bom/build_global_bom.py). Verify with `python3 bom/build_global_bom.py --check` for this tag. 核对摘要源哈希与版本。旧 JLCPCB BOM/CPL 对应 A0，不能用于此版。 |
| 制造评审 / Fabrication review | `../releases/rev05/manufacturing/` contains Gerbers, drills, IPC-2581, schematic PDF, XML netlist and check reports. 另附`../releases/rev05/manufacturing/FAB_DRAWING_rev05.pdf`、`../releases/rev05/manufacturing/ASSEMBLY_DRAWING_rev05.pdf`、`../releases/rev05/manufacturing/pcie_accel_20l_rev05.d356`和 [U1 球图](PINOUT_NOVA_AX16.csv)。器件定版、装配方向和工艺验证仍待签核。 |
| 可复算资料 / Reproduction | [Simulation source](../sim/) · [dependencies](../requirements.txt) · [results](../audit/rev05_comparison.json) · [changes and limitations](REV05_CHANGELOG.md). These are model results. 本版无已验证的固件、ASIC RTL 或流片资料。 |
| 上电和结构 / Integration | [Rail and bus audit](POWER_SEQUENCING_I2C.md) · [mechanical audit](MECHANICAL_PCIE_CEM.md). Both integration notes are Rev 0.4 baselines. Review [Rev 0.5 open issues](ERRATA.md) before reuse. No host insertion or power-up clearance. |

U1 的 `NOVA_AX16_BGA400` 是虚构封装映射。U2–U6、U8–U14 也使用概念引脚。不能把无法取得的芯片描述为普通闭源标准件。若要改报功能加速卡，应先提供可取得的实现、完整引脚与电源设计、运行所需软件或充分开放的接口及验证资料。  
U1 is a fictional ball map. U2–U6 and U8–U14 also depend on conceptual pinouts. No vendor, MPN or substitute can make these positions functional as drawn. A working-card application would require a realizable implementation, revised design sources and sufficient software or interface documentation for reproduction.

## 3 · 许可与自查 / Licensing

三层许可文本均已纳入仓库。提交前逐项核对授权范围、来源与署名。  
All three license texts are in the repository. Verify scope and provenance against the release before signing.

| 范围 / Scope | 仓库许可 / License on file | 提交前复核 / Sign-off checks |
|---|---|---|
| 硬件与制造源文件 / Hardware and manufacturing sources | [CERN-OHL-S-2.0](../LICENSES/CERN-OHL-S-2.0.txt) · [Root copy](../LICENSE) | 核对可修改源文件的位置、权属与声明。Verify source location, rights and notices. |
| 脚本与仿真代码 / Project scripts and simulations | [MIT](../LICENSES/MIT.txt) | 核实署名及第三方依赖，复查[主机自检](../sw/bringup_selftest.py)和[仿真工具](../sim/export_openems_via.py)。Check attribution and dependencies. |
| 说明文档与原创图解 / Documentation and original diagrams | [CC-BY-4.0](../LICENSES/CC-BY-4.0.txt) | 核实[系统框图](figures/system_block_diagram.svg)等文件的作者与署名。Verify credits, including figures. |

草稿不改变第三方模型、库、插图或依赖项的许可，须保留原作者的声明。  
Retain third-party notices and verify redistribution terms for models, libraries, figures and dependencies. Review OSHWA guidance for [hardware](https://certification.oshwa.org/process/hardware.html), [software](https://certification.oshwa.org/process/software.html) and [documents](https://certification.oshwa.org/process/documentation.html).

下列九项按表单顺序逐项确认 / Verify all nine in form order.

- [ ] 允许商业使用及改作 / Commercial derivatives permitted.
- [ ] 可销售及赠送文档 / Documentation may be sold or given away.
- [ ] 可行时选用开放组件 / Open components chosen where practical.
- [ ] 已公开作者全部贡献 / All creator contributions released as required.
- [ ] 对人员、群体和用途无歧视 / No user or field restrictions.
- [ ] 下游取得相同许可权利 / Rights extend to recipients.
- [ ] 权利不依附特定产品 / Rights independent of a particular product.
- [ ] 不限制独立的其他硬件或软件 / No restrictions on unrelated works.
- [ ] 技术中立 / Technology-neutral terms.

**未勾选项说明 / Explanation if any item is unchecked**

> Sign-off is pending a rights and attribution review, a public revision-pinned source archive and confirmation of the bare-board study scope. Concept components are disclosed in the bill of materials. No complete accelerator is offered.

## 4 · 签署页 / Certification

由有权签署者阅读 [标志许可协议 / Mark license agreement](https://certification.oshwa.org/license-agreement.html) 及 [使用指南 / mark rules](https://certification.oshwa.org/mark-usage.html) 后在官网操作。Only the authorized signer can accept these terms.

- [ ] 联系信息准确，持续接收并更新官方通信 / Accurate and maintained contact information.
- [ ] 按指南使用标志 / Follow mark usage rules.
- [ ] 承认 OSHWA 的标志权利 / Recognize OSHWA ownership.
- [ ] 理解违规执行与可能的经济责任 / Understand enforcement and potential financial consequences.
- [ ] 有权约束申请主体 / Authority to bind the applicant.
- 如不同意请说明 / Objections, if any · `<SIGNER_EXPLANATION>`.
- [ ] 确认与项目关系并接受完整协议、要求和 UID 使用条件 / Signer's relationship `<ROLE>` and acceptance of the complete agreement, requirements and UID conditions.
- 未成年申请人适用 / Parent or legal guardian when applicable · `<GUARDIAN_NAME>`.

批准后记录对应版本、UID、确认日期和年度复核人。After approval, record the certified revision, UID, confirmation date and annual renewal owner. Reassess later revisions separately.
