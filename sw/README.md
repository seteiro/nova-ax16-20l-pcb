<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# NOVA AX16 Rev 0.5 · Linux 主机自检 / Linux host self-test

**暂停上电 / POWER HOLD.** 本脚本供离线演练及经批准的独立测试平台使用。概念引脚、供电时序和模块互斥均未取得实物验证。任何 PASS 都不能解除[上电限制](../docs/BRINGUP_CHECKLIST.md)。  
Use offline or on an independently qualified fixture. Pinouts, sequencing and module exclusion remain unverified. A passing result never authorizes power-up.

## 离线演练 / Offline rehearsal

在仓库根目录使用 Python 3.9+，仅依赖标准库。Mock 模式不访问硬件。  
Run from the repository root with Python 3.9+ and the standard library. Mock mode makes no device accesses.

```sh
python3 sw/bringup_selftest.py --mock
python3 sw/bringup_selftest.py --mock --json
python3 sw/bringup_selftest.py --help
```

`--json` 将单个 JSON 对象写入 stdout。检查 `mode`、`qsfp_scope`、总状态 `status` 及每项 `checks`。两个模拟光口分别使用独立数据。  
With `--json`, stdout contains one JSON report. Check `mode`, `qsfp_scope`, overall `status` and individual `checks`. The two mock module images are independent.

| 退出码 / Exit | 结果 / Result |
|---|---|
| 0 · PASS | 本次范围内全部通过 / All checks within this run's scope passed |
| 1 · FAIL | 至少一项实测或模拟值越界、无响应或校验失败 / A limit, response or checksum check failed |
| 2 · INCOMPLETE | 缺参数、权限、工具、设备数据或驱动占用 / Missing evidence, access, tools or a driver-owned address. CLI usage errors also exit 2 on stderr. |

## Linux 读取 / Linux measurements

[寄存器和地址表](register_map.yaml) 采用 YAML 1.2 的 JSON 子集，允许独立的 `#` 注释行。`concept_placeholder: true` 表示 BAR0 仅为接口草案。脚本不访问 MMIO、不写选择器、不控制电源。  
The map uses JSON-compatible YAML with full-line comments. BAR0 offsets are placeholders. The tool never accesses MMIO, sets module selects or sequences power.

下例中的变量须由测试平台提供。未指定的输入不自动猜测。  
Supply the variables from an approved fixture configuration. Missing inputs stay unmeasured.

```sh
python3 sw/bringup_selftest.py --bdf "$PCI_BDF" \
  --smb-bus "$SMB_BUS" --qsfp-bus "$QSFP_BUS" --probe-i2c \
  --selected J2 --core-mv "$CORE_INPUT" --vddq-mv "$VDDQ_INPUT" \
  --temp-mc "$TEMP_INPUT" --json
```

- **PCIe** · 用完整 BDF（如 `0000:03:00.0`）指定已确认的端点。优先读取 PCI sysfs 的最大及当前链路，缺项时调用 `lspci -D -s … -vv`。  
  Identify the endpoint independently. PCI sysfs or `lspci` from pciutils must show at least 32 GT/s ×16 capability (`LnkCap`) and exactly 32 GT/s ×16 negotiated (`LnkSta`).
- **SMBus / I²C** · 遵循[管理总线地址规划](../docs/POWER_SEQUENCING_I2C.md)。主机段 U1 `0x30`、U10 `0x40` 和光口段 U8 `0x20` 都是规划值。U1 控制的光口段需另有 Linux 适配器映射。仅在确认允许接收字节探测的专用总线上使用 `--probe-i2c`，[探测可能干扰设备](https://manpages.debian.org/bookworm/i2c-tools/i2cdetect.8.en.html)。  
  Bus numbers must be distinct. The U1-controlled segment requires a separate Linux adapter. Only `--probe-i2c` enables targeted `i2cdetect -y -r` reads at the three reservations above. A receive-byte operation can change device state. ACK does not identify a part. `UU` leaves the response untested.
- **QSFP28** · J2/J3 共用 7 位地址 `0x50`。必须由外部硬件互斥、外部锁串行化。先进入空闲 `11`，再按 `SEL1_N/SEL2_N` 选择 J2 `01` 或 J3 `10`，禁止 `00`。建立与保持时间暂按各 ≥2 ms，按最终器件复核。  
  `--selected` asserts that the fixture already holds an exclusive selection and page 00h. Keep the lock through selection, access and release. Return to idle before switching. Run separately for J3 after J2. The driver must expose `/sys/bus/i2c/devices/<bus>-0050/eeprom` with absolute offsets. No blind probe or page write is issued at `0x50`. Verify identifier `0x11` and [SFF-8636](https://members.snia.org/document/dl/26712) CC_BASE (sum of bytes 128–190 modulo 256 at 191) and CC_EXT (192–222 at 223).
- **遥测 / Telemetry** · 传入经确认的 hwmon `in*_input` 毫伏和 `temp*_input` 毫摄氏度文件。U10 的遥测协议未知，U6/U9 没有管理总线引脚。VDDQ 可能需要外部测量。  
  Use independently mapped hwmon files in mV and millidegrees Celsius. No PMBus registers or VDDQ sensor are assumed. The 850 mV core and 1100 mV VDDQ ±3% windows are provisional. The 85 °C ceiling is an example. A single reading cannot establish settling time, sequencing or thermal safety.

## 仿真接口 / Simulation handoff

```sh
python3 sim/export_openems_via.py --out-dir build/openems
python3 build/openems/openems_via.py --check
```

输出 `via_geometry.json` 和 `openems_via.py`。坐标从 PCB 正面观察，X 向右、Y 向下，Z 自正面阻焊外表面向板内为正，单位 mm。反焊盘直径由铜区间距和焊盘直径推导。  
The exporter matches the frozen PCB against all 102 rows in the [backdrill table](../releases/rev05/manufacturing/BACKDRILL_TABLE.csv). The dry run checks 80 isolated P/N transitions, including short or full barrels without cuts. Each case models one end of a routed pair.

安装 [openEMS 和 CSXCAD Python 绑定](https://docs.openems.de/en/latest/python/openEMS/openEMS.html) 后，指定 `--case QSFP2_RX1-remote` 或 `--case PCIE_TX00-U1` 生成 XML 预览。仅加 `--run` 时启动 FDTD，每次使用新的输出目录。  
With the bindings installed, select a case on the generated script to write a preview in a new case directory under the working directory. Add `--run` to invoke FDTD. The model uses nominal circular antipads, continuous planes and ideal differential ports. It omits nearby vias, trace launches and power splits. Inspect the mesh, material assumptions, return paths and port calibration before interpreting results.

[IBIS 5.0 模板](../sim/models/nova_ax16_io_reference.ibs) · **Reference/Nominal Model — Not Silicon-Characterized**. 仅列出 U1 示例引脚。文件按 [IBIS 5.0](https://ibis.org/ver5.0/ver5_0.pdf) 使用 ASCII。  
Selected U1 pins use nominal 85 Ω PCIe, 100 Ω QSFP and 40 Ω single-ended / 80 Ω differential DDR5 references. Replace the analytical I/V, package, ramps and thresholds with vendor models before qualification.

## 许可 / Licensing

硬件 / Hardware [CERN-OHL-S-2.0](../LICENSES/CERN-OHL-S-2.0.txt) · 软件与仿真脚本 / Software and simulation scripts [MIT](../LICENSES/MIT.txt) · 文档与图表 / Documentation and figures [CC-BY-4.0](../LICENSES/CC-BY-4.0.txt)  
© 2026 `seteiro`
