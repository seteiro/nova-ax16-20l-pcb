"""Run with python3 -m pytest from the repository root. No KiCad or network needed."""
import csv
import hashlib
import json
import math
from pathlib import Path
import re
from xml.etree import ElementTree

from PIL import Image
import pytest

from sim.build_audit_report import COPPER, LAYERS, PLOTS, SOURCES, kpis, release_paths

ROOT = Path(__file__).resolve().parents[1]
A0 = 'bac63a8cb2502cf093310ad6825a22fb73a96d86a88fddc82339bacf557f8c51'
NONFINITE = re.compile(r'(?<!\w)[+-]?(?:nan|inf(?:inity)?)(?!\w)', re.I)


def load(path):
    raw = (ROOT / path).read_text(encoding='utf8')
    assert not NONFINITE.search(raw), path
    value = json.loads(raw)
    json.dumps(value, allow_nan=False)  # catches overflow as well as literal NaN
    return value


@pytest.fixture(scope='session')
def report():
    return load('audit/audit_report.json')


def test_frozen_board(report):
    board = ROOT / 'hardware/pcie_accel_20l.kicad_pcb'
    assert report['board_sha256'] == hashlib.sha256(board.read_bytes()).hexdigest() == A0
    assert ROOT / report['board'] == board


@pytest.mark.parametrize('source', SOURCES)
def test_lossless_source(report, source):
    actual = load(f'audit/{source}.json')
    assert actual['board_sha256'] == A0 and actual['board'] == report['board']
    assert actual == report['sources'][source]


def test_kpis(report):
    k = report['kpis']
    assert k == kpis(report['sources'])
    assert k['bom']['matched_lcsc_count'] == 372 and k['bom']['total_footprints'] == 398
    assert not k['bom']['production_ready']
    before, after = (k['channel'][n] for n in ('before', 'after'))
    assert [round(m['tdr_median_ohm'], 2) for m in (before, after)] == [43.14, 82.98]
    assert before['raw_eye']['worst_pattern']['height_mv'] == 0
    assert round(after['equalized_eye']['worst_pattern']['height_mv'], 1) == 539.2
    assert k['return_path']['counts']['return_via'] == 139
    assert [round(k['ir_drop_85C_mV']['In3.Cu'][n+'_85C'], 2) for n in ('18um','70um')] == [131.97, 33.93]
    assert k['dfm']['max_symmetric_delta_pp'] == 1.2784
    assert k['thermal']['shared_12V_net'] and round(k['thermal']['required_input_at_stage_max_W'], 1) == 244.4


@pytest.mark.parametrize('case', ('raw', 'refilled'))
def test_drc(report, case):
    drc = report['kpis']['drc']
    summary = drc[case]
    assert [summary[k] for k in ('errors', 'warnings', 'unconnected')] == [0, 0, 0]
    assert summary['exit_code'] == summary['exclusions'] == 0
    actual = load(summary['report'])
    assert actual['violations'] == actual['unconnected_items'] == []
    assert actual['source'] == Path(report['board']).name
    assert [r['key'] for r in actual['ignored_checks']] == drc['ignored_checks']
    assert not drc['schematic_parity_checked']


def test_stackup_table(report):
    doc = (ROOT / 'docs/STACKUP.md').read_text(encoding='utf8')
    rows = re.findall(r'^\| \d\d \| .*', doc, re.M)
    assert len(rows) == len(LAYERS)
    s = report['sources']['si_metrics']
    stack = s['assumptions']
    for i, line in enumerate(rows):
        index, name, _, thick, z, gap, ref, pct = [v.strip() for v in line.strip('|').split('|')]
        assert int(index) == i+1 and name == LAYERS[i]
        layer = report['sources']['pi_dfm_metrics']['dfm']['layers'][name]
        assert layer['copper_pct'] == float(pct)
        assert layer['thickness_um'] == int(thick)
        assert float(z) == stack['copper_centres_mm'][name]
        if i+1 < len(rows):
            assert int(gap.split()[1]) == stack['dielectric_gaps_mm'][i]*1000
        if ref != '—':
            assert ref+'.Cu' == s['return_path']['by_layer'][name]['plane']


def test_local_links():
    for file in [ROOT / 'README.md', *(ROOT / 'docs').glob('*.md')]:
        for link in re.findall(r'\]\(([^)]+)\)', file.read_text(encoding='utf8')):
            if not link.startswith(('https:', 'http:', '#')):
                assert (file.parent / link.split('#')[0]).exists(), (file, link)


def test_manifest(report):
    files = report['artifacts']
    assert len(files) == report['artifact_count']
    assert set(files) == set(release_paths())
    for name, meta in files.items():
        file = ROOT / name
        assert file.is_file() and file.stat().st_size == meta['bytes'] > 0, name
        assert hashlib.sha256(file.read_bytes()).hexdigest() == meta['sha256'], name


def test_manufacturing(report):
    d = report['sources']['drc_summary']
    fab = ROOT / 'manufacturing'
    assert len(list(fab.glob('gerbers/*.gbr'))) == d['gerber_count'] == 27
    job, = fab.glob('gerbers/*.gbrjob')
    assert load(job)['GeneralSpecs']['LayerNumber'] == 20
    assert len(list(fab.glob('drill/*.drl'))) == 2
    assert len(list(fab.glob('drill/*.pdf'))) == 2
    ipc = d['ipc2581']
    assert report['artifacts'][ipc['file']] == {k: ipc[k] for k in ('bytes', 'sha256')}
    for file in fab.rglob('*'):
        if file.is_file():
            assert file.stat().st_size and str(file.relative_to(ROOT)) in report['artifacts']


def test_bom(report):
    def rows(path):
        with (ROOT / path).open(encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f))
    bom = rows('bom/bom_jlcpcb.csv')
    placements = rows('bom/cpl_jlcpcb.csv')
    refs = [name for row in bom for name in row['Designator'].split(',')]
    assert sorted(refs) == sorted(row['Designator'] for row in placements)
    assert len(set(refs)) == len(refs) == report['kpis']['bom']['total_footprints']
    assert sum(len(r['Designator'].split(',')) for r in bom if r['LCSC Part #']) == 372
    for row in placements:
        assert all(math.isfinite(float(row[name].replace('mm', ''))) for name in ('Mid X','Mid Y','Rotation'))
    assert 'Interactive BOM' in (ROOT / 'docs/ibom.html').read_text(encoding='utf8')


def test_viewer_alignment_and_evidence(report):
    root = ROOT / 'docs/layers_svg'
    files = COPPER + ['edge_cuts.svg']
    assert {f.name for f in root.glob('*.svg')} == set(files + ['composite.svg'])
    html = (ROOT / 'docs/layer-viewer.html').read_text(encoding='utf8')
    assert not re.search(r'<(?:link|script|iframe|img)\b[^>]*\b(?:src|href)\s*=',html,re.I)
    data = json.loads(re.search(r'id="audit">(.*?)</script>', html).group(1))
    assert data['digest'] == A0
    assert [l['name'] for l in data['layers']] == LAYERS
    assert sum(l['kind']=='gnd' for l in data['layers']) == 6
    assert sum(l['kind']=='power' for l in data['layers']) == 4
    src = report['sources']
    assert data['points'] == src['si_metrics']['hotspots'] + src['pi_dfm_metrics']['hotspots']
    assert [data['points'][c['index']]['type'] for c in data['cards']] == [
        'return_via','crosstalk','ir_drop','power_budget']
    assert data['view'] == src['drc_summary']['svg']['viewBox_mm']
    x,y,w,h = data['view']
    assert all(x<=p['x']<=x+w and y<=p['y']<=y+h and p['layer'] in LAYERS for p in data['points'])
    for file in files + ['composite.svg']:
        svg = (root / file).read_text(encoding='utf8')
        assert not NONFINITE.search(svg)
        if file != 'composite.svg':
            assert svg in html
        assert list(map(float, ElementTree.fromstring(svg).attrib['viewBox'].split())) == data['view']


@pytest.mark.parametrize('name', PLOTS)
def test_figure(name):
    with Image.open(ROOT / f'docs/figures/{name}.png') as im:
        if name == 'x_blueprint_4k':
            assert im.size == (3840,2160)
        elif name.startswith('render_'):
            assert im.size == (2400,1200)
        else:
            assert abs(im.info['dpi'][0]-300) < 1
        im.verify()


@pytest.mark.parametrize('case', ('before', 'after'))
def test_touchstone(report, case):
    channel = report['kpis']['channel'][case]
    data = (ROOT / channel['touchstone']).read_text(encoding='ascii')
    samples = int(re.search(r'\[Number of Frequencies\] (\d+)',data)[1])
    assert '[Number of Ports] 4' in data and data.rstrip().endswith('[End]')
    fields = list(map(float,data.split('[Network Data]')[1].split('[End]')[0].split()))
    assert len(fields) == 33*samples and all(map(math.isfinite, fields))
    freq = fields[::33]
    assert all(x<y for x,y in zip(freq, freq[1:]))
    i = freq.index(16e9)*33
    s21 = complex(fields[i+9], fields[i+10])
    assert -20*math.log10(abs(s21)) == pytest.approx(channel['il_16ghz_db'], abs=1e-7)
