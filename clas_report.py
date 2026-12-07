# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Hiroki Irie
"""
clas_analyze.py の出力（epochs_with_error.csv など）から、
グラフ入りの報告書 report.html を作る。clas_analyze.py から自動で呼ばれる。
単独で使う場合: python clas_report.py <結果フォルダ>
"""
import base64
import io
import os
import sys

import numpy as np
import pandas as pd

BLUE = "#257de0"     # FIX
ORANGE = "#f47230"   # FIX 以外（float など）
GRAY = "#6b6b6b"
SHADE = "#e9e9e9"


def _setup_font():
    import matplotlib
    from matplotlib import font_manager
    names = {f.name for f in font_manager.fontManager.ttflist}
    for cand in ["Yu Gothic", "Meiryo", "BIZ UDGothic", "Noto Sans CJK JP", "IPAexGothic", "IPAGothic"]:
        if cand in names:
            matplotlib.rcParams["font.family"] = cand
            break
    matplotlib.rcParams.update({
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.edgecolor": "#bbbbbb", "axes.labelcolor": "#333333",
        "xtick.color": "#555555", "ytick.color": "#555555",
        "axes.grid": True, "grid.color": "#eeeeee", "grid.linewidth": 0.8,
        "font.size": 10,
    })


def _png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    import matplotlib.pyplot as plt
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def _shade_losses(ax, ev):
    for _, r in ev.iterrows():
        ax.axvspan(r["start"], r["end"], color=SHADE, lw=0, zorder=0)


def _timeseries(day, d, ev, col, ylab, th, lim, sym, tzlabel="UTC"):
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    fig, ax = plt.subplots(figsize=(10, 3.2))
    _shade_losses(ax, ev)
    y = d[col] * 100
    fx = d["Q"] == 1
    yc = y.clip(-lim if sym else 0, lim)
    ax.scatter(d.loc[fx, "local"], yc[fx], s=2, c=BLUE, lw=0, label="FIX", zorder=3)
    ax.scatter(d.loc[~fx, "local"], yc[~fx], s=2, c=ORANGE, lw=0, label="FIX以外（float等）", zorder=3)
    ax.axhline(th, color="#333333", lw=1, ls="--", zorder=2)
    ax.text(1.005, th / (lim * 1.05) if not sym else 0.5 + th / (lim * 2.1), f"{th:.0f} cm",
            transform=ax.transAxes, va="center", ha="left", fontsize=9, color="#333333")
    if sym:
        ax.axhline(-th, color="#333333", lw=1, ls="--", zorder=2)
        ax.axhline(0, color="#999999", lw=0.8, zorder=2)
    n_out = int((y.abs() > lim).sum())
    ax.set_ylim(-lim * 1.05 if sym else 0, lim * 1.05)
    ax.set_ylabel(ylab)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax.set_xlabel(f"{day}（{tzlabel}）　灰色の帯 = FIX が外れていた時間"
                  + (f"　※{lim:.0f} cm を超えた {n_out} 点は上端に表示" if n_out else ""))
    ax.legend(loc="upper left", markerscale=5, frameon=False, ncol=2, bbox_to_anchor=(0, 1.15))
    return _png(fig)


def _scatter(d, th):
    import matplotlib.pyplot as plt
    f = d[d["Q"] == 1]
    fig, ax = plt.subplots(figsize=(4.6, 4.6))
    lim = max(th * 1.5, min(50, np.nanpercentile(np.hypot(f["dE"], f["dN"]) * 100, 99.9) * 1.1))
    for r, ls in [(th / 2, ":"), (th, "--")]:
        ax.add_patch(plt.Circle((0, 0), r, fill=False, ec="#333333", lw=1, ls=ls))
        ax.text(r * 0.707, r * 0.707, f"{r:.0f} cm", fontsize=9, color="#333333")
    ok = np.hypot(f["dE"], f["dN"]) * 100 <= th
    ax.scatter(f.loc[ok, "dE"] * 100, f.loc[ok, "dN"] * 100, s=2, c=BLUE, lw=0, alpha=0.4, label="FIX（10 cm 以内）")
    ax.scatter(f.loc[~ok, "dE"] * 100, f.loc[~ok, "dN"] * 100, s=4, c=ORANGE, lw=0, label="FIX（10 cm 超え）")
    ax.plot(0, 0, "+", color="#000000", ms=12, mew=1.5)
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)
    ax.set_aspect("equal")
    ax.set_xlabel("東西のずれ（cm、東が＋）")
    ax.set_ylabel("南北のずれ（cm、北が＋）")
    ax.legend(loc="upper left", markerscale=4, frameon=False, fontsize=9)
    return _png(fig)


def _fmt_s(s):
    s = float(s)
    if s < 60:
        return f"{s:.0f} 秒"
    if s < 3600:
        return f"{s / 60:.1f} 分"
    return f"{s / 3600:.2f} 時間"


def _table(df, cols, names):
    if df is None or df.empty:
        return "<p class='muted'>該当なし</p>"
    h = "<table><tr>" + "".join(f"<th>{n}</th>" for n in names) + "</tr>"
    for _, r in df.iterrows():
        h += "<tr>" + "".join(f"<td>{r[c]}</td>" for c in cols) + "</tr>"
    return h + "</table>"


def make_report(out, th=0.10, tzlabel="UTC"):
    _setup_font()
    ep = pd.read_csv(os.path.join(out, "epochs_with_error.csv"), parse_dates=["local"])
    ep["date"] = ep["local"].dt.date.astype(str)

    def rd(name):
        p = os.path.join(out, name)
        if not os.path.exists(p) or os.path.getsize(p) < 5:
            return pd.DataFrame()
        try:
            return pd.read_csv(p, parse_dates=["start", "end"])
        except (ValueError, pd.errors.EmptyDataError):
            return pd.DataFrame()

    loss, outl = rd("fix_loss_events.csv"), rd("outlier_events.csv")
    thc = th * 100
    body = []
    for day, d in ep.groupby("date"):
        d = d.sort_values("local")
        ev = loss[loss["date"].astype(str) == day] if not loss.empty else loss
        eo = outl[outl["date"].astype(str) == day] if not outl.empty else outl
        f = d[d["Q"] == 1]
        h = np.hypot(f["dE"], f["dN"]) * 100
        span = (d["local"].iloc[-1] - d["local"].iloc[0]).total_seconds() / 3600
        tiles = [
            ("記録時間", f"{span:.1f} 時間", f"{d['local'].iloc[0]:%H:%M} 〜 {d['local'].iloc[-1]:%H:%M}"),
            ("FIX 率", f"{100 * len(f) / len(d):.1f} %", f"{len(f)} / {len(d)} エポック"),
            ("FIX 外れ", f"{len(ev)} 回", f"合計 {_fmt_s(ev['duration_s'].sum()) if len(ev) else '0 秒'}"),
            ("水平のずれ（FIX中）", f"95% が {h.quantile(0.95):.1f} cm 以内",
             f"平均 {h.mean():.1f} cm、最大 {h.max():.1f} cm"),
            ("上下のずれ（FIX中）", f"平均 {f['dU'].mean() * 100:+.1f} cm",
             f"ばらつき（標準偏差） {f['dU'].std() * 100:.1f} cm"),
            (f"水平 {thc:.0f} cm 超え（FIX中）", f"{len(eo)} 回",
             f"合計 {_fmt_s(eo['duration_s'].sum()) if len(eo) else '0 秒'}"),
        ]
        t_html = "".join(f"<div class='tile'><div class='tl'>{a}</div><div class='tv'>{b}</div>"
                         f"<div class='ts'>{c}</div></div>" for a, b, c in tiles)
        g1 = _timeseries(day, d, ev, "dH", "水平のずれ（cm）", thc, 50, False, tzlabel)
        g2 = _timeseries(day, d, ev, "dU", "上下のずれ（cm）", thc, 50, True, tzlabel)
        g3 = _scatter(d, thc)
        evt = ev.copy()
        if not evt.empty:
            evt["s"] = evt["start"].dt.strftime("%H:%M:%S")
            evt["e"] = evt["end"].dt.strftime("%H:%M:%S")
            evt["d"] = evt["duration_s"].map(_fmt_s)
            evt["q"] = evt["Q_list"].astype(str).str.replace("2", "float").str.replace("5", "単独")
        eot = eo.copy()
        if not eot.empty:
            eot["s"] = eot["start"].dt.strftime("%H:%M:%S")
            eot["e"] = eot["end"].dt.strftime("%H:%M:%S")
            eot["d"] = eot["duration_s"].map(_fmt_s)
            eot["m"] = (eot["dH_max"] * 100).map(lambda v: f"{v:.1f} cm")
        body.append(f"""
<h2>{day}（{tzlabel}）</h2>
<div class='tiles'>{t_html}</div>
<h3>① 水平のずれの時間変化</h3>
<p class='how'>点 1 つが 1 秒の測位結果です。青が FIX、オレンジが FIX 以外。破線（{thc:.0f} cm）より上に青い点が続くところは、
<b>FIX と表示されているのに位置がずれている（誤 FIX の疑い）</b>区間です。灰色の帯は FIX が外れていた時間です。</p>
<img src='data:image/png;base64,{g1}'>
<h3>② 上下のずれの時間変化</h3>
<p class='how'>0 の線より上は「真値より高く出ている」ことを表します。点の帯全体が 0 から一定量ずれている場合は、
受信機のばらつきではなく、真値やアンテナ高さの基準の違い（系統誤差）を疑います。</p>
<img src='data:image/png;base64,{g2}'>
<div class='row'>
<div><h3>③ 真上から見た位置のばらつき（FIX 中）</h3>
<p class='how'>中心の＋が真値です。点の雲が中心に集まっているほど正確で、雲が小さいほど安定しています。
雲の中心が＋から離れていれば一定方向のずれ（系統誤差）、雲が大きければばらつき（偶然誤差）です。</p>
<img src='data:image/png;base64,{g3}' style='max-width:440px'></div>
<div><h3>FIX が外れた時刻</h3>
{_table(evt, ['s', 'e', 'd', 'q', 'ns_min'], ['開始', '終了', '長さ', '状態', '最少衛星数'])}
<h3>FIX 中に水平 {thc:.0f} cm を超えた時刻</h3>
{_table(eot, ['s', 'e', 'd', 'm'], ['開始', '終了', '長さ', '最大のずれ'])}
</div></div>""")

    html = f"""<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'>
<title>CLAS 測位結果レポート</title><style>
body{{font-family:'Yu Gothic','Meiryo','Noto Sans CJK JP',sans-serif;margin:24px;color:#222;max-width:1100px}}
h1{{font-size:22px}} h2{{font-size:19px;border-bottom:2px solid #ddd;padding-bottom:4px;margin-top:36px}}
h3{{font-size:15px;margin:22px 0 4px}} img{{max-width:100%}}
.tiles{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}
.tile{{border:1px solid #ddd;border-radius:8px;padding:10px 12px}}
.tl{{font-size:12px;color:#666}} .tv{{font-size:20px;font-weight:bold;margin:2px 0}} .ts{{font-size:12px;color:#666}}
.how{{font-size:13px;color:#444;margin:2px 0 6px}} .muted{{color:#888}}
.row{{display:grid;grid-template-columns:460px 1fr;gap:24px;align-items:start}}
table{{border-collapse:collapse;font-size:13px}} th,td{{border-bottom:1px solid #e3e3e3;padding:4px 10px;text-align:left}}
th{{color:#555;font-weight:normal;background:#f6f6f6}}
@media (max-width:800px){{.tiles{{grid-template-columns:1fr 1fr}} .row{{grid-template-columns:1fr}}}}
</style></head><body>
<h1>CLAS 測位結果レポート</h1>
<p class='how'>真値（RTK で求めたアンテナ位置）と、受信機が出した CLAS の測位結果との差を、1 秒ごとに比べたものです。日付・時刻はすべて {tzlabel}（GPST との差は閏秒 18 秒）で、1 日は {tzlabel} の 0〜24 時で区切っています。
目安：10 cm はおよそスマートフォンの横幅、2〜3 cm は指 1 本分の幅です。</p>
{''.join(body)}
</body></html>"""
    path = os.path.join(out, "report.html")
    with open(path, "w", encoding="utf-8") as fp:
        fp.write(html)
    return path


if __name__ == "__main__":
    print(make_report(sys.argv[1]))
