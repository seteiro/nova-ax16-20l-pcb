"""Pack the untouched KiCad SVGs and audit locations into one offline viewer."""
import json
import re
from xml.etree import ElementTree
from build_audit_report import ROOT, BOARD, COPPER, LAYERS, read_sources


def viewer_data(src):
    s, p = src['si_metrics'], src['pi_dfm_metrics']
    view = src['drc_summary']['svg']['viewBox_mm']
    if s['coordinates'] != p['coordinates'] or s['coordinates'] != 'KiCad mm, +x right, +y down':
        raise ValueError('Check audit coordinate frame')
    gnd = s['return_path']['gnd_planes']
    zones = {name: net for net, name in re.findall(
        r'\(zone \(net \d+\) \(net_name "([^"]+)"\) \(layer "(In\d+\.Cu)"\)',
        (ROOT / BOARD).read_text(encoding='utf8'))}
    assert set(gnd) == {layer for layer, net in zones.items() if net == 'GND'}
    ddr = s['timing']['ddr5']
    legs = ddr['dq'] + [pair[leg] for pair in ddr['dqs'] for leg in 'pn']
    dq = {layer for leg in legs for layer in leg['by_layer_mm']}
    layers = []
    for i, name in enumerate(LAYERS):
        info = p['dfm']['layers'][name]
        kind = 'gnd' if name in gnd else 'power' if name in zones else 'signal'
        layers.append(dict(name=name, kind=kind, net=zones.get(name, ''), dq=name in dq,
                           stack=i <= max(LAYERS.index(l) for l in dq),
                           um=info['thickness_um'], copper=info['copper_pct']))
    points = s['hotspots'] + p['hotspots']
    via = s['return_path']['worst_via']
    xt = s['crosstalk']['worst_dq_dqs_window']['next']
    rail = p['ir_drop']['rails']['In3.Cu']
    th = p['thermal']
    cards = []
    cases = [
        ('return_via', [via['x'], via['y']], via['net'], f"{via['distance_mm']:.3f} mm"),
        ('crosstalk', [xt['x'], xt['y']], ' / '.join(xt['nets']).replace('DDR5_', ''), f"{xt['next_db']:.2f} dB"),
        ('ir_drop', rail['worst_load_via_mm'], rail['net'], f"{rail['cases']['18um_85C']['worst_load_drop_mV']:.2f} mV"),
        ('power_budget', th['input_connectors']['J5']['xy_mm'], 'J5 + J1  /  +12V',
         f"{th['required_input_at_stage_max_W']:.1f} W")
    ]
    for kind, xy, net, value in cases:
        index = next(i for i, a in enumerate(points) if a['type'] == kind and [a['x'], a['y']] == xy)
        cards.append(dict(index=index, net=net, value=value))
    # The J1 anchor is connector metadata, not an additional audit finding.
    return dict(layers=layers, view=view, points=points, cards=cards, gnd_limit=s['return_path']['limit_mm'],
                j1=th['input_connectors']['J1'], digest=s['board_sha256'], via=via, xt=xt,
                ir=rail['cases']['18um_85C'], input_W=th['required_input_at_stage_max_W'])


def main():
    data = viewer_data(read_sources())
    blocks = []
    for name in COPPER + ['edge_cuts.svg']:
        xml = (ROOT / 'docs/layers_svg' / name).read_text(encoding='utf8')
        doc = ElementTree.fromstring(xml)
        box = [float(i) for i in doc.attrib['viewBox'].split()]
        if box != data['view'] or '</script' in xml.lower() or 'xlink:href=' in xml:
            raise ValueError(f'Unaligned or linked layer: {name}')
        blocks.append(f'<script type="image/svg+xml" data-file="{name}">{xml}</script>')
    html = (ROOT / 'sim/layer_viewer.html.in').read_text(encoding='utf8')
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    out = ROOT / 'docs/layer-viewer.html'
    out.write_text(html.replace('@@DATA@@', payload).replace('@@SVGS@@', '\n'.join(blocks)), encoding='utf8')
    print(f'{out.name}: {len(blocks)} SVGs, {len(data["points"])} markers, {out.stat().st_size:,} bytes')


if __name__ == '__main__':
    main()
