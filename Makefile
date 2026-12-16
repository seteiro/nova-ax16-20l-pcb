PYTHON ?= python3
KICAD ?= $(if $(wildcard /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli),/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli,kicad-cli)
BOARD := hardware/pcie_accel_20l.kicad_pcb
OUT := build/hardware
LAYERS := F.Cu,In1.Cu,In2.Cu,In3.Cu,In4.Cu,In5.Cu,In6.Cu,In7.Cu,In8.Cu,In9.Cu,In10.Cu,In11.Cu,In12.Cu,In13.Cu,In14.Cu,In15.Cu,In16.Cu,In17.Cu,In18.Cu,B.Cu,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,F.Paste,B.Paste,Edge.Cuts
export PYTHONDONTWRITEBYTECODE := 1
export MPLBACKEND := Agg
.PHONY: all drc fab bom sim viewer poster report test
.NOTPARALLEL:

all: fab bom sim viewer poster report test

# Keep time-stamped KiCad exports separate from the frozen audit inputs.
drc:
	mkdir -p $(OUT)
	"$(KICAD)" pcb drc --severity-all --exit-code-violations --format json -o $(OUT)/drc_raw.json $(BOARD)
	"$(KICAD)" pcb drc --severity-all --exit-code-violations --format json --refill-zones -o $(OUT)/drc_refilled.json $(BOARD)

fab: drc
	mkdir -p $(OUT)/gerbers $(OUT)/drill $(OUT)/ipc2581
	cp manufacturing/FAB_NOTES.md $(OUT)/
	"$(KICAD)" pcb export gerbers --no-protel-ext --subtract-soldermask -l $(LAYERS) -o $(OUT)/gerbers/ $(BOARD)
	"$(KICAD)" pcb export drill --format excellon --excellon-separate-th --generate-map --map-format pdf --generate-report --report-path $(OUT)/drill/drill_report.rpt -o $(OUT)/drill/ $(BOARD)
	"$(KICAD)" pcb export ipc2581 --version C --units mm -o $(OUT)/ipc2581/pcie_accel_20l.xml $(BOARD)
	$(PYTHON) sim/build_audit_report.py --check-fab $(OUT)

bom:
	$(PYTHON) bom/extract_bom_cpl.py

sim:
	$(PYTHON) sim/si_channel_audit.py
	$(PYTHON) sim/dfm_copper_balance.py
	$(PYTHON) sim/pi_ir_drop_fem.py
	$(PYTHON) sim/pi_ac_pdn.py
	$(PYTHON) sim/thermal_power_budget.py

viewer:
	$(PYTHON) sim/build_layer_viewer.py

poster:
	$(PYTHON) sim/build_blueprint_poster.py

report:
	$(PYTHON) sim/build_audit_report.py

test:
	$(PYTHON) -m pytest -v
