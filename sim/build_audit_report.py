"""Validate the release inventory and bundle full-precision source evidence."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD = 'hardware/pcie_accel_20l.kicad_pcb'
DIGEST = 'bac63a8cb2502cf093310ad6825a22fb73a96d86a88fddc82339bacf557f8c51'
SOURCES = ('drc_summary', 'bom_summary', 'si_metrics', 'pi_dfm_metrics')
LAYERS = ['F.Cu'] + [f'In{i}.Cu' for i in range(1, 19)] + ['B.Cu']
COPPER = [f'{i:02}_{name.replace(".", "_")}.svg' for i, name in enumerate(LAYERS, 1)]
PLOTS = ('si_dq_dqs_crosstalk si_eyediagram_32gt si_flight_time_skew '
         'si_return_path_heatmap si_sparam_tdr_compare dfm_copper_balance_20l '
         'pi_ac_pdn_impedance pi_ir_drop_swiss_cheese thermal_pcie75w_audit '
         'render_top_3d render_bottom_3d x_blueprint_4k').split()


def digest(file):
    h = sha256()
    with file.open('rb') as stream:
        for data in iter(lambda: stream.read(1 << 20), b''):
            h.update(data)
    return h.hexdigest()


def read_sources():
    if digest(ROOT / BOARD) != DIGEST:
        raise ValueError('A0 board checksum mismatch')
    sources = {}
    for name in SOURCES:
        obj = json.loads((ROOT / f'audit/{name}.json').read_text(encoding='utf8'))
        if obj['board'] != BOARD or obj['board_sha256'] != DIGEST:
            raise ValueError(f'Wrong board in {name}')
        json.dumps(obj, allow_nan=False)
        sources[name] = obj
    return sources


def kpis(sources):
    d, b, s, p = (sources[key] for key in SOURCES)
    c = s['channel']
    return {
        'drc': d['drc'], 'fabrication_review': d['fabrication_review'],
        'copper_layers': d['copper_layers'], 'gerbers': d['gerber_count'], 'drill': d['drill'],
        'bom': {k: b[k] for k in ('matched_lcsc_count', 'total_footprints', 'matched_lcsc_percent',
                                  'smt_candidates', 'production_ready', 'common_bom_by_lot')},
        'routing': s['counts'], 'pair': c['pair'], 'path_mm': c['path_mm'],
        'channel': {case: {k: v for k, v in c[case].items() if k != 'lanes_16ghz'}
                    for case in ('before', 'board_nominal', 'after')},
        'skew_ps': {k: v for k, v in s['timing'].items() if k.startswith('max_')},
        'coupling': s['crosstalk']['worst_dq_dqs'],
        'return_path': {k: s['return_path'][k] for k in ('limit_mm', 'counts', 'worst_via',
                        'reference_change_vias', 'reference_change_beyond_limit')},
        'ir_drop_85C_mV': {layer: {case: v['worst_load_drop_mV'] for case, v in rail['cases'].items()
                                    if v['temperature_C'] == 85}
                           for layer, rail in p['ir_drop']['rails'].items()},
        'ac_pdn': {k: p['ac_pdn'][k] for k in ('target_mohm', 'optimization')},
        'dfm': {k: p['dfm'][k] for k in ('max_symmetric_delta_pp', 'worst_pair', 'min_drill_mm',
                                         'min_annular_ring_mm', 'aspect_ratio_at_min_drill', 'u1')},
        'thermal': p['thermal']
    }


def fab_paths():
    yield 'FAB_NOTES.md'
    yield 'drc_raw.json'
    yield 'drc_refilled.json'
    stem = Path(BOARD).stem
    for layer in LAYERS + ['F.Mask', 'B.Mask', 'F.Paste', 'B.Paste',
                           'F.Silkscreen', 'B.Silkscreen', 'Edge.Cuts']:
        yield f'gerbers/{stem}-{layer.replace(".", "_")}.gbr'
    yield f'gerbers/{stem}-job.gbrjob'
    for holes in ('PTH', 'NPTH'):
        yield f'drill/{stem}-{holes}.drl'
        yield f'drill/{stem}-{holes}-drl_map.pdf'
    yield 'drill/drill_report.rpt'
    yield f'ipc2581/{stem}.xml'


def release_paths():
    yield BOARD
    for name in SOURCES:
        yield f'audit/{name}.json'
    for file in fab_paths():
        yield 'manufacturing/' + file
    for file in COPPER + ['edge_cuts.svg', 'composite.svg']:
        yield 'docs/layers_svg/' + file
    for name in PLOTS:
        yield f'docs/figures/{name}.png'
    for name in ('pcie_fixed_3p5mil_m6', 'pcie_orig_8mil_fr4'):
        yield f'sim/touchstone/{name}.s4p'
    yield from ('bom/bom_jlcpcb.csv', 'bom/cpl_jlcpcb.csv', 'docs/ibom.html', 'docs/layer-viewer.html')
    for name in ('COST_ANALYSIS', 'STACKUP', 'POWER_TREE', 'THERMAL_MECHANICAL',
                 'ERRATA', 'BRINGUP_CHECKLIST', 'X_THREAD'):
        yield f'docs/{name}.md'
    yield from ('README.md', 'Makefile', 'LICENSE', 'CITATION.cff', '.gitignore',
                'requirements.txt', 'tests/test_audit.py', 'bom/extract_bom_cpl.py',
                '.github/workflows/hardware-ci.yml', '.github/ISSUE_TEMPLATE/dfm-si-pi-review.yml',
                '.github/ISSUE_TEMPLATE/rev02-chip-proposal.yml')
    for name in ('si_channel_audit', 'si_return_path_audit', 'pi_ac_pdn', 'pi_ir_drop_fem',
                 'dfm_copper_balance', 'thermal_power_budget', 'build_audit_report',
                 'build_layer_viewer', 'build_blueprint_poster', 'stackup_widths'):
        yield f'sim/{name}.py'
    yield 'sim/layer_viewer.html.in'


def inventory(root, files):
    result = {}
    for file in files:
        path = root / file
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f'Missing or empty artifact: {path}')
        result[file] = dict(bytes=path.stat().st_size, sha256=digest(path))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-fab', type=Path, help='Check a new KiCad export without replacing the audit')
    args = parser.parse_args()
    data = read_sources()
    if args.check_fab:
        check = inventory(args.check_fab, fab_paths())
        print(f'{len(check)} fabrication review artifacts verified')
        return
    files = inventory(ROOT, release_paths())
    ipc = data['drc_summary']['ipc2581']
    if files[ipc['file']]['sha256'] != ipc['sha256']:
        raise ValueError('IPC-2581 checksum mismatch')
    report = dict(board=BOARD, board_sha256=DIGEST, kpis=kpis(data), artifacts=files,
                  artifact_count=len(files), sources=data)
    out = ROOT / 'audit/audit_report.json'
    out.write_text(json.dumps(report, allow_nan=False, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    print(f'{out.name}: {len(files)} nonempty artifacts verified, {len(data)} source audits')


if __name__ == '__main__':
    main()
