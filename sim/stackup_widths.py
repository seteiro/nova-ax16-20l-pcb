"""Reproduce the illustrative per-section trace width table in docs/STACKUP.md."""
from math import sqrt
from scipy.optimize import brentq

from build_audit_report import read_sources
from si_channel_audit import Board, modes, topology


def main():
    s = read_sources()['si_metrics']
    board = Board()
    c = s['channel']
    for family, net, target in [('pcie', c['pair'], 85), ('qsfp28', 'QSFP1_RX1', 100)]:
        pair = next(pair for pair in s['timing'][family] if pair['name'] == net)
        for kind, *args in topology(board, pair):
            if kind != 'line':
                continue
            layer, pitch, _ = args
            result = []
            for case in ('board_nominal', 'after'):
                material = c[case]['parameters']

                def zd(width):
                    inductance, _, cap = modes(board, layer, layer, pitch, width, material['dk'])[1]
                    return 2*sqrt(inductance / cap)

                z = zd(material['width_mm'])
                if family == 'pcie':
                    assert abs(c[case]['sections'][layer]['z_diff_ohm'] - z) < 1e-6
                # Solve sections independently at fixed pitch, not at fixed edge gap.
                width = brentq(lambda w: zd(w) - target, .02, .30, xtol=1e-7)
                assert abs(zd(width) - target) < .2
                result += [f'{z:.2f}', f'{width*1000:.1f}']
            print('|', ' | '.join([net, layer, str(target), str(pitch)] + result), '|')


if __name__ == '__main__':
    main()
