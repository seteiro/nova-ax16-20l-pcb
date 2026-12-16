"""Compose the UHD review plate from KiCad artwork, audited data and original models."""
from functools import lru_cache
from pathlib import Path

import matplotlib
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from build_audit_report import ROOT, read_sources
from si_channel_audit import rf, F, tdr, db
from pi_ac_pdn import LOCAL, branches, impedance

FIG = ROOT / 'docs/figures'
FONTS = Path(matplotlib.get_data_path()) / 'fonts/ttf'
BG, PANEL, RULE, GRID = '#06101d', '#0b1b2d', '#30455e', '#1b3249'
WHITE, SOFT, MINT, BLUE, RED, AMBER = '#f4f9ff', '#adc4dc', '#50efd1', '#79aeff', '#ff7b71', '#ffca70'
img = Image.new('RGB', (3840, 2160), BG)
draw = ImageDraw.Draw(img)
bounds = []


@lru_cache(None)
def font(size, face):
    stem = {'bold': 'DejaVuSans-Bold', 'mono': 'DejaVuSansMono', 'regular': 'DejaVuSans'}[face]
    return ImageFont.truetype(str(FONTS / (stem + '.ttf')), size)


def text(x, y, label, size=24, color=WHITE, face='mono', align='l', width=900):
    """All positions use the visual top. Fail the build on text collision."""
    f = font(size, face)
    while draw.textlength(label, font=f) > width and size > 20:
        size -= 1
        f = font(size, face)
    anchor = align + 't'
    a, b, c, d = draw.textbbox((x, y), label, font=f, anchor=anchor)
    assert 0 <= a < c <= img.width and 0 <= b < d <= img.height and c-a <= width+2, label
    for i, j, k, l, other in bounds:
        if a < k and c > i and b < l and d > j:
            raise ValueError(f'Label collision: {label} / {other}')
    bounds.append((a, b, c, d, label))
    draw.text((x, y), label, fill=color, font=f, anchor=anchor)


def line(x1, y1, x2, y2, color=RULE, w=2):
    draw.line((x1, y1, x2, y2), fill=color, width=w)


def header(d, b, s, p):
    c, dfm = s['channel'], p['dfm']
    base, after = c['before'], c['after']
    ir = p['ir_drop']['rails']['In3.Cu']['cases']
    checks = d['drc']['refilled']
    # Layer motif and two independent metadata lines.
    for i in range(4):
        start = 84 + i*28
        draw.polygon([(start,125), (start+37,47), (start+56,47), (start+19,125)], fill=MINT)
    text(253,45,'NOVA AX16',100,WHITE,'bold')
    text(1010,50,'20-LAYER PCB    /    ENGINEERING AUDIT',35,MINT,'bold',width=1010)
    text(1010,107,'PCIe x16     +     2 × 100G QSFP28     +     DDR5',27,SOFT)
    text(3760,49,'A0     /     REV 0.1     +     CONCEPT BOARD     /     FAB HOLD',29,AMBER,align='r',width=1480)
    text(3760,107,'SHA-256   '+d['board_sha256'],26,SOFT,align='r',width=1480)
    y = 176
    draw.rectangle((80,y,3760,349),fill=PANEL)
    metrics = [
        (80, 564, 'KiCad DRC', ' / '.join(str(checks[k]) for k in ('errors','warnings','unconnected')),
         'ERROR   WARN   OPEN', MINT),
        (564, 1080, 'LCSC MATCH',f"{b['matched_lcsc_count']} / {b['total_footprints']}",
         f"{b['smt_candidates']} SMT CANDIDATES", WHITE),
        (1080, 1770, 'TDR MEDIAN  /  Ω',f"{base['tdr_median_ohm']:.2f} → {after['tdr_median_ohm']:.2f}",
         c['pair']+'   •   200–700 ps',MINT),
        (1770, 2400, 'EYE HEIGHT  /  mV',f"{base['raw_eye']['worst_pattern']['height_mv']:.0f} → {after['equalized_eye']['worst_pattern']['height_mv']:.1f}",
         'NOISELESS WORST PATTERN',MINT),
        (2400, 3195, 'CORE IR DROP  /  mV',f"{ir['18um_85C']['worst_load_drop_mV']:.2f} → {ir['70um_85C']['worst_load_drop_mV']:.2f}",
         '85 °C   •   60 A   •   18 → 70 µm',AMBER),
        (3195,3760,'MIRROR Δ  /  MAX',f"{dfm['max_symmetric_delta_pp']:.2f} pp",
         'F.Cu  vs  B.Cu',WHITE)]
    for x, end, label, value, caption, ink in metrics:
        line(x,y,end-3,y,ink,3)
        if x>80:
            line(x,y+25,x,326)
        text(x+36,200,label,26,SOFT)
        text(x+33,243,value,55,ink,'bold',width=end-x-62)
        text(x+36,311,caption,22,SOFT)


def boards(d, s, p):
    z = p['dfm']
    for x, key, title, note in [
        (80,'top','01   /   COMPONENT SIDE', f"{s['counts']['segments']:,} TRACK SEGMENTS     /     {z['via_count']:,} VIAS"),
        (1940,'bottom','02   /   REVERSE SIDE',f"{z['board_thickness_mm']:.2f} mm     /     {d['copper_layers']} COPPER LAYERS")]:
        right = x+1820
        for xx in range(x,right+1,52):
            line(xx,446,xx,1150,'#102236',1)
        for yy in range(446,1151,44):
            line(x,yy,right,yy,'#102236',1)
        for xx in range(x,right+1,26):
            line(xx,433,xx,445 if (xx-x)%130==0 else 439,RULE)
        for xx in (x,right):
            for yy in (446,1150):
                line(xx-8,yy,xx+8,yy,BLUE)
                line(xx,yy-8,xx,yy+8,BLUE)
        text(x,385,title,28,MINT,'bold')
        text(right,386,note,25,SOFT,align='r')
        # Only transparent margins are removed. Preserve every non-zero alpha pixel.
        with Image.open(ROOT / d['renders'][key]['file']) as raw:
            box = raw.getchannel('A').getbbox()
            assert list(box)==d['renders'][key]['nontransparent_bbox_px']
            board = raw.crop(box)
        board.thumbnail((1710,682),Image.Resampling.LANCZOS)
        origin=(x+(1820-board.width)//2,798-board.height//2)
        glow=Image.new('L',img.size)
        glow.paste(board.getchannel('A'),origin)
        img.paste('#184c83',(0,0,*img.size),glow.filter(ImageFilter.GaussianBlur(40)))
        img.paste(board,origin,board.getchannel('A'))


def chart(x,y,w,h,xlim,ylim,xt,yt,curves,ref=None):
    """Linear-axis chart. Render paths at 3× sampling for smooth downscaling."""
    r=3
    surface=Image.new('RGB',(w*r,h*r),'#0f2135')
    g=ImageDraw.Draw(surface)
    def scale(v, lim, length):
        return (v-lim[0])/(lim[1]-lim[0])*(length-1)
    for t in xt:
        u=round(scale(t,xlim,w))
        g.line((u*r,0,u*r,h*r),GRID,2*r)
        text(x+u,y+h+14,str(t),22,SOFT,align='m')
    for t in yt:
        v=round(scale(t,ylim[::-1],h))
        g.line((0,v*r,w*r,v*r),GRID,2*r)
        text(x-14,y+v-9,str(t),22,SOFT,align='r')
    if ref:
        v=scale(ref[0],ylim[::-1],h)*r
        for u in range(0,w,19):
            g.line((u*r,v,(u+10)*r,v),ref[1],2*r)
    for a,b,color in curves:
        sel=(a>=xlim[0]) & (a<=xlim[1])
        assert np.isfinite(b[sel]).all() and b[sel].min()>=ylim[0] and b[sel].max()<=ylim[1]
        coords=list(zip(scale(a[sel],xlim,w*r),scale(b[sel],ylim[::-1],h*r)))
        g.line(coords,color,4*r,joint='curve')
    img.paste(surface.resize((w,h),Image.Resampling.LANCZOS),(x,y))


def channel(x, c):
    loss, response=[],[]
    for name, color in [('before', RED),('after', MINT)]:
        trace=rf.Network(str(ROOT / c[name]['touchstone']))
        np.testing.assert_allclose(trace.f,F)
        hz=trace.f/1e9
        time, z=tdr(trace.s)
        s21=db(trace.s[:,1,0])
        assert abs(np.median(z[(time>200)&(time<700)])-c[name]['tdr_median_ohm'])<1e-7
        assert abs(s21[hz==16].item()+c[name]['il_16ghz_db'])<1e-7
        loss.append((hz,s21,color))
        response.append((time,z,color))
    text(x,1294,'FR-4   /   0.20 mm',25,RED,'bold')
    text(x+824,1294,'Megtron 6   /   3.5 mil + backdrill',25,MINT,'bold','r',width=525)
    text(x,1350,'Sdd21  ·  dB vs GHz',25,WHITE)
    text(x+824,1350,'16 GHz    '+' → '.join(f"{-c[k]['il_16ghz_db']:.2f}" for k in ('before','after'))+' dB',24,SOFT,align='r')
    chart(x+72,1401,725,224,(0,20),(-12,0),[0,4,8,12,16,20],[0,-3,-6,-9,-12],loss)
    text(x,1710,'TDR  ·  Ω vs ps',25,WHITE)
    text(x+824,1710,'85 Ω TARGET    /    15 ps STEP',24,SOFT,align='r')
    chart(x+72,1760,725,224,(-30,1180),(25,150),[0,200,400,600,800,1000],[25,50,75,100,125,150],response,(85,AMBER))
    text(x,2041,'Tune surface and inner widths independently.',24,SOFT,'regular')


def eyes(x,c):
    with Image.open(FIG / 'si_eyediagram_32gt.png') as source:
        assert source.size==(4050,2400)
        text(x,1294,'PRBS15 density   /   dashed worst-pattern bounds',25,SOFT,'regular')
        for i,(settings,eq,name,color) in enumerate([
            ('before','raw_eye','FR-4  /  RAW',RED),('after','equalized_eye','M6  /  FFE + CTLE + DFE',MINT)]):
            y=1350+i*356
            val=c[settings][eq]
            text(x,y,name,25,color,'bold')
            text(x+824,y,f"PRBS15   {val['height_mv']:.1f} mV   ×   {val['width_ui']:.3f} UI",23,WHITE,align='r')
            # Same axes as plot_eye in si_channel_audit.py. No resynthesis.
            x1=round((.076+.475*i)*source.width)
            eye=source.crop((x1,660,x1+1632,1584))
            eye.thumbnail((495,272),Image.Resampling.LANCZOS)
            img.paste(eye,(x,y+40))
            worst=val['worst_pattern']
            text(x+530,y+78,'ISI BOUND',22,SOFT)
            text(x+528,y+126,f"{worst['height_mv']:.1f} mV",39,color,'bold')
            text(x+529,y+190,f"{worst['width_ui']:.3f} UI",32,WHITE)
    text(x,2041,'Phase  ±1 UI      /      Differential  ±450 mV',24,SOFT)


def power(x,p):
    rail=p['ir_drop']['rails']['In3.Cu']
    ac=p['ac_pdn']
    text(x,1294,f"In3.Cu   /   {rail['supply_V']} V   ·   {rail['assumed_current_A']:g} A   ·   85 °C   ·   {rail['board_copper_um']} µm",25,SOFT)
    with Image.open(FIG / 'pi_ir_drop_swiss_cheese.png') as heat:
        assert heat.size==(4800,2700)
        # FEM viewport and corresponding colour ramp, without the slide furniture.
        tile=heat.crop((226,672,2948,1665))
        tile.thumbnail((790,284),Image.Resampling.LANCZOS)
        img.paste(tile,(x+20,1350))
        ramp=heat.crop((250,1726,2913,1767))
        img.paste(ramp.resize((555,15)),(x+91,1653))
    text(x+70,1651,'0',22,SOFT,align='r')
    text(x+665,1651,f"{rail['cases']['18um_85C']['max_drop_mV']:.2f} mV",22,SOFT)
    text(x,1710,'AC PDN   /   mΩ vs MHz',25,WHITE)
    text(x+824,1710,f"TARGET   {ac['target_mohm']} mΩ",24,AMBER,align='r')
    f=np.geomspace(1e4,30e6,3001)
    bank=branches(f,ac['model'])
    curves=[]
    for k,color in [('before',BLUE),('after',MINT)]:
        mix=ac[k]['local_0402_mix']
        z=impedance(bank,[mix[key] for key in LOCAL])
        assert abs(z.max()-ac['optimization'][k+'_max_mohm'])<1e-7
        curves.append((f*1e-6,z,color))
    chart(x+72,1760,725,224,(.01,30),(0,13),[1,5,10,15,20,25,30],[0,3,6,9,12],curves,(ac['target_mohm'],AMBER))
    o=ac['optimization']
    text(x,2041,f"ORIGINAL   {o['before_max_mohm']:.2f} mΩ",24,BLUE)
    text(x+824,2041,f"REVISED   {o['after_max_mohm']:.2f} mΩ   /   PEAK",24,MINT,align='r')


def copper(x,d):
    text(x,1294,'LAYER PAIR',24,SOFT)
    text(x+220,1294,'FRONT  %',24,MINT)
    text(x+420,1294,'BACK  %',24,BLUE)
    text(x+824,1294,'|Δ|  pp',24,SOFT,align='r')
    for i,pair in enumerate(d['symmetric_pairs']):
        y=1360+i*65
        text(x,y,f"L{i+1:02} / L{20-i:02}",24,WHITE)
        for j,(key,color) in enumerate([('top',MINT),('bottom',BLUE)]):
            pct=d['layers'][pair[key]]['copper_pct']
            u=x+200
            v=y-2+17*j
            line(u,v,u+310,v,GRID,10)
            line(u,v,u+round(pct*3.1),v,color,10)
            text(x+606+j*96,y,f"{pct:.2f}",23,color,align='r')
        text(x+824,y,f"{pair['abs_delta_pp']:.3f}",23,AMBER if i==0 else SOFT,align='r')
        line(x,y+39,x+824,y+39,GRID,1)
    text(x,2041,'Global copper area   /   pp = percentage points',24,SOFT,'regular')


def main():
    data=read_sources()
    d,b,s,p=[data[k] for k in ('drc_summary','bom_summary','si_metrics','pi_dfm_metrics')]
    c=s['channel']
    header(d,b,s,p)
    boards(d,s,p)
    for n,(title,plot,arg) in enumerate([
        ('Channel response',channel,c),(f"{c['eye_settings']['rate_gt_s']} GT/s eye",eyes,c),
        ('Core plane & PDN',power,p),('Copper balance',copper,p['dfm'])]):
        x=80+n*930
        draw.rectangle((x,1188,x+890,2091),fill=PANEL)
        line(x,1188,x+890,1188,RULE,3)
        line(x,1188,x+92,1188,MINT,5)
        text(x+32,1223,f'0{n+3}',36,MINT,'bold')
        text(x+122,1219,title,42,WHITE,'bold')
        plot(x+32,arg)
    text(80,2117,'GEOMETRY + SIMULATION    /    NO BENCH DATA    /    FR-4 & M6 ARE COMPARISON CASES',23,SOFT,width=1830)
    text(3760,2117,f"BOARD NOMINAL   •   LOW-LOSS FR-4    /    TDR {c['board_nominal']['tdr_median_ohm']:.2f} Ω    /    CERN-OHL-S-2.0",23,MINT,align='r',width=1780)
    out=FIG / 'x_blueprint_4k.png'
    img.save(out,dpi=(300,300))
    print(f'{out.name}: {img.size}, {len(bounds)} labels checked, no overlap')


if __name__=='__main__':
    main()
