#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Hiroki Irie
"""
CLAS (PPP-RTK) 測位結果の日別解析スクリプト

入力
  - 解ファイル: RTKLIB / CLASLIB の .pos（lat/lon/height 形式, 度表記）
                または NMEA (GGA) ログ、または Septentrio SBF ログ（PVTGeodetic, MeanCorrAge を age に使用）
  - 状態ファイル: CLASLIB / RTKLIB の .pos.stat（$SAT 行, 任意）

出力（--out で指定したフォルダ）
  1. daily_fix_loss.csv     : 日別 FIX 外れ回数・合計時間・最長
  2. fix_loss_events.csv    : FIX 外れの全イベント（開始/終了時刻, 継続秒, その間の Q, 補正 age）
  3. daily_fix_error.csv    : 日別 FIX 時の真値とのずれ（E/N/U 平均・標準偏差・RMS, 水平/3D）
  4. outlier_events.csv     : FIX 中に閾値（既定 10 cm）を超えたイベント
  5. daily_outlier.csv      : 日別 閾値超え回数・合計時間
  6. age_summary.csv        : 状態別（FIX正常 / FIX外れ / 閾値超え）の補正 age 平均・最短・最長（日別＋全体）
  7. sat_residual.csv       : 衛星別 搬送波位相残差（resc）の RMS・最大（全体 / FIX外れ・閾値超え中 / 正常時）
  8. daily_sat_residual_top.csv : 日別に残差 RMS の大きい衛星の上位

使い方（例）
  python clas_analyze.py --pos out.pos --stat out.pos.stat \
      --truth 32.123456789 130.123456789 45.678 --out result
  python clas_analyze.py --nmea log.nmea --truth ... --out result
  python clas_analyze.py --sbf log.bin --truth ... --out result
  （--merge 10 とすると、10 秒以内に再発した外れを 1 回として数える）

注意
  - .pos の時刻は既定で GPST（RTKPOST/CLASLIB の既定）。
    GPST→UTC の閏秒 --leap（既定 18 s）を差し引いて UTC にそろえる。日の区切りは既定で UTC 0〜24 時。
  - NMEA の時刻は UTC。日付は RMC/ZDA 行、無ければ --date で与える。
  - 真値の高さは解ファイルと同じ高さ系（.pos 既定は楕円体高、GGA は標高＋ジオイド高から楕円体高に戻す）。
"""
VERSION = "1.0.0"
import argparse
import sys
sys.dont_write_bytecode = True  # __pycache__ を作らない
import binascii
import math
import struct
import os
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

# ---------------------------------------------------------------- 座標変換
A = 6378137.0
F = 1 / 298.257222101  # GRS80
E2 = F * (2 - F)


def llh2ecef(lat, lon, h):
    lat, lon = np.radians(lat), np.radians(lon)
    n = A / np.sqrt(1 - E2 * np.sin(lat) ** 2)
    x = (n + h) * np.cos(lat) * np.cos(lon)
    y = (n + h) * np.cos(lat) * np.sin(lon)
    z = (n * (1 - E2) + h) * np.sin(lat)
    return np.stack([x, y, z], axis=-1)


def ecef2enu(dxyz, lat0, lon0):
    la, lo = math.radians(lat0), math.radians(lon0)
    r = np.array([
        [-math.sin(lo), math.cos(lo), 0],
        [-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)],
        [math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)],
    ])
    return dxyz @ r.T


# ---------------------------------------------------------------- 読み込み
def read_pos(path, leap, tz):
    """RTKLIB/CLASLIB .pos (lat/lon/height, 度) を読む。
    列: date time lat lon h Q ns sdn sde sdu sdne sdeu sdun age ratio"""
    rows = []
    with open(path, errors="ignore") as f:
        for line in f:
            if line.startswith("%") or not line.strip():
                continue
            p = line.split()
            if len(p) < 6:
                continue
            try:
                t = datetime.strptime(p[0] + " " + p[1][:15], "%Y/%m/%d %H:%M:%S.%f") \
                    if "." in p[1] else datetime.strptime(p[0] + " " + p[1], "%Y/%m/%d %H:%M:%S")
                lat, lon, h = float(p[2]), float(p[3]), float(p[4])
                q, ns = int(p[5]), int(p[6])
                age = float(p[13]) if len(p) > 13 else np.nan
                ratio = float(p[14]) if len(p) > 14 else np.nan
            except (ValueError, IndexError):
                continue
            rows.append((t, lat, lon, h, q, ns, age, ratio))
    df = pd.DataFrame(rows, columns=["gpst", "lat", "lon", "h", "Q", "ns", "age", "ratio"])
    df["local"] = df["gpst"] - pd.Timedelta(seconds=leap) + pd.Timedelta(hours=tz)
    return df


def _nmea_ok(s):
    if "*" not in s:
        return True
    body, cs = s[1:].split("*", 1)
    c = 0
    for ch in body:
        c ^= ord(ch)
    try:
        return c == int(cs[:2], 16)
    except ValueError:
        return False


def read_nmea(path, tz, date0):
    """GGA を読む。Q は RTKLIB 表記へ変換（GGA 4→1 fix, 5→2 float, 2→4 dgps, 1→5 single）。"""
    qmap = {4: 1, 5: 2, 2: 4, 1: 5, 6: 0, 0: 0}
    rows, cur_date, last_tod = [], date0, None
    with open(path, errors="ignore") as f:
        for line in f:
            s = line.strip()
            i = s.find("$")
            if i < 0:
                continue
            s = s[i:]
            if not _nmea_ok(s):
                continue
            p = s.split("*")[0].split(",")
            typ = p[0][3:]
            if typ == "RMC" and len(p) > 9 and p[9]:
                cur_date = datetime.strptime(p[9], "%d%m%y").date()
            elif typ == "ZDA" and len(p) > 4 and p[2]:
                cur_date = datetime(int(p[4]), int(p[3]), int(p[2])).date()
            elif typ == "GGA" and len(p) > 13 and p[2] and p[6]:
                if cur_date is None:
                    sys.exit("NMEA に日付（RMC/ZDA）がありません。--date YYYY-MM-DD を指定してください。")
                hh, mm, ss = int(p[1][:2]), int(p[1][2:4]), float(p[1][4:])
                tod = hh * 3600 + mm * 60 + ss
                if last_tod is not None and tod < last_tod - 43200 and typ == "GGA":
                    cur_date = cur_date + timedelta(days=1)  # RMC が無い場合の日付繰り上げ
                last_tod = tod
                t = datetime.combine(cur_date, datetime.min.time()) + timedelta(seconds=tod)
                lat = int(p[2][:2]) + float(p[2][2:]) / 60 * 1
                lat = -lat if p[3] == "S" else lat
                lon = int(p[4][:3]) + float(p[4][3:]) / 60
                lon = -lon if p[5] == "W" else lon
                msl = float(p[9]) if p[9] else np.nan
                und = float(p[11]) if p[11] else 0.0
                age = float(p[13]) if p[13] else np.nan
                rows.append((t, lat, lon, msl + und, qmap.get(int(p[6]), 0), int(p[7] or 0), age, np.nan))
    df = pd.DataFrame(rows, columns=["gpst", "lat", "lon", "h", "Q", "ns", "age", "ratio"])
    df["local"] = df["gpst"] + pd.Timedelta(hours=tz)  # ここでの gpst 列は UTC
    return df


SBF_NAMES = {4007: "PVTGeodetic", 4027: "MeasEpoch", 4109: "Meas3Ranges", 4270: "QZSRawL6D", 4069: "QZSRawL6(mosaic-CLAS)",
             4271: "QZSRawL6E", 5891: "GPSNav", 4002: "GALNav", 4095: "QZSNav", 4004: "GLONav",
             4081: "BDSNav", 4013: "ChannelStatus", 4012: "SatVisibility", 4001: "DOP",
             5906: "PosCovGeodetic", 4014: "ReceiverStatus", 4082: "QualityInd", 5919: "DiffCorrIn"}
# PVTGeodetic Mode bit0-3 -> RTKLIB の Q
SBF_Q = {4: 1, 5: 2, 7: 1, 8: 2, 1: 5, 2: 4, 6: 3, 10: 6, 3: 1, 0: 0}


def read_sbf(path, leap, tz, inventory):
    """Septentrio SBF から PVTGeodetic(4007) を読む。
    ヘッダ: '$@', CRC(u2), ID(u2: bit0-12 番号), Length(u2)。本体: TOW(u4, ms), WNc(u2), Mode, Error,
    Lat/Lon(rad, f8), Height(f8, 楕円体高), ..., NrSV(u1 @74), WACorrInfo(u1 @75), MeanCorrAge(u2 @78, 0.01 s)"""
    data = open(path, "rb").read()
    rows, i, n = [], 0, len(data)
    gps0 = datetime(1980, 1, 6)
    while True:
        i = data.find(b"$@", i)
        if i < 0 or i + 8 > n:
            break
        crc, bid, ln = struct.unpack_from("<HHH", data, i + 2)
        if ln < 8 or ln % 4 or i + ln > n:
            i += 2
            continue
        num = bid & 0x1FFF
        if num == 4007:
            if binascii.crc_hqx(data[i + 4:i + ln], 0) != crc:
                i += 2
                continue
            tow, wn, mode, err = struct.unpack_from("<IHBB", data, i + 8)
            lat, lon, h = struct.unpack_from("<ddd", data, i + 16)
            nsv, wac = struct.unpack_from("<BB", data, i + 74)
            age = struct.unpack_from("<H", data, i + 78)[0]
            inventory[num] = inventory.get(num, 0) + 1
            if tow != 0xFFFFFFFF and lat > -1e10:
                t = gps0 + timedelta(weeks=wn, milliseconds=tow)
                rows.append((t, math.degrees(lat), math.degrees(lon), h, SBF_Q.get(mode & 0x0F, 0),
                             nsv, np.nan if age == 0xFFFF else age * 0.01, np.nan, mode & 0x0F, (wac >> 5) & 3))
            else:
                t = gps0 + timedelta(weeks=wn, milliseconds=tow) if tow != 0xFFFFFFFF else None
                if t:
                    rows.append((t, np.nan, np.nan, np.nan, 0, nsv, np.nan, np.nan, 0, 0))
            i += ln
            continue
        inventory[num] = inventory.get(num, 0) + 1
        i += ln
    df = pd.DataFrame(rows, columns=["gpst", "lat", "lon", "h", "Q", "ns", "age", "ratio",
                                     "sbf_mode", "rtk_type"])
    df["gpst"] = pd.to_datetime(df["gpst"])
    df["local"] = df["gpst"] - pd.Timedelta(seconds=leap) + pd.Timedelta(hours=tz)
    return df


def read_stat(path):
    """$SAT,week,tow,sat,frq,az,el,resp,resc,vsat,snr,fix,slip,lock,outc,slipc,rejc"""
    rows = []
    with open(path, errors="ignore") as f:
        for line in f:
            if not line.startswith("$SAT"):
                continue
            p = line.strip().split(",")
            if len(p) < 17:
                continue
            try:
                rows.append((int(p[1]), float(p[2]), p[3], int(p[4]), float(p[5]), float(p[6]),
                             float(p[7]), float(p[8]), int(p[9]), float(p[10]), int(p[11]),
                             int(p[12]), int(p[16])))
            except ValueError:
                continue
    cols = ["week", "tow", "sat", "frq", "az", "el", "resp", "resc", "vsat", "snr", "fix", "slip", "rejc"]
    st = pd.DataFrame(rows, columns=cols)
    gps0 = datetime(1980, 1, 6)
    st["gpst"] = pd.to_datetime(gps0) + pd.to_timedelta(st["week"] * 604800 + st["tow"], unit="s")
    st["gpst"] = st["gpst"].dt.round("1ms")
    return st


# ---------------------------------------------------------------- イベント抽出
def episodes(mask, times, dt):
    """mask が True の連続区間を (開始idx, 終了idx) で返す。
    時間間隔が dt*1.5 を超えて空いた場合も区間を区切る。"""
    out, start = [], None
    tsec = (times - times.iloc[0]).dt.total_seconds().values
    m = mask.values
    for i in range(len(m)):
        gap = i > 0 and (tsec[i] - tsec[i - 1]) > dt * 1.5
        if m[i] and (start is None or gap):
            if start is not None:
                out.append((start, i - 1))
            start = i
        elif not m[i] and start is not None:
            out.append((start, i - 1))
            start = None
    if start is not None:
        out.append((start, len(m) - 1))
    return out


def merge_eps(eps, times, gap_s):
    """間隔が gap_s 秒以下の隣接イベントを 1 つにまとめる（ばたつき対策）"""
    if gap_s <= 0 or not eps:
        return eps
    out = [list(eps[0])]
    for s, e in eps[1:]:
        if (times.iloc[s] - times.iloc[out[-1][1]]).total_seconds() <= gap_s:
            out[-1][1] = e
        else:
            out.append([s, e])
    return [tuple(x) for x in out]


def ev_table(df, eps, dt, extra=None):
    rec = []
    for s, e in eps:
        seg = df.iloc[s:e + 1]
        r = {
            "date": seg["local"].iloc[0].date(),
            "start": seg["local"].iloc[0],
            "end": seg["local"].iloc[-1],
            "duration_s": (seg["local"].iloc[-1] - seg["local"].iloc[0]).total_seconds() + dt,
            "epochs": len(seg),
            "Q_list": "/".join(str(q) for q in sorted(seg["Q"].unique())),
            "age_mean": seg["age"].mean(), "age_min": seg["age"].min(), "age_max": seg["age"].max(),
            "ns_min": seg["ns"].min(),
        }
        if extra:
            r.update(extra(seg))
        rec.append(r)
    return pd.DataFrame(rec)


def stats_age(x):
    x = x.dropna()
    return pd.Series({"n": len(x), "age_mean": x.mean(), "age_min": x.min(), "age_max": x.max(),
                      "age_median": x.median()})


# ---------------------------------------------------------------- メイン
def main():
    ap = argparse.ArgumentParser(description="CLAS 測位結果の日別解析")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pos", help="RTKLIB/CLASLIB .pos ファイル（lat/lon/height 度表記）")
    g.add_argument("--nmea", help="NMEA ログ（GGA）")
    g.add_argument("--sbf", help="Septentrio SBF ログ（PVTGeodetic を使用。拡張子 .bin でも可）")
    ap.add_argument("--stat", help="CLASLIB/RTKLIB .pos.stat（搬送波位相残差）")
    ap.add_argument("--truth", nargs=3, type=float, required=True, metavar=("LAT", "LON", "H"),
                    help="真値（度, 度, 楕円体高 m）")
    ap.add_argument("--th", type=float, default=0.10, help="外れ判定閾値 m（既定 0.10）")
    ap.add_argument("--metric", choices=["h", "3d", "v"], default="h",
                    help="閾値判定に使う誤差: h=水平, 3d=3次元, v=上下（既定 h）")
    ap.add_argument("--tz", type=float, default=0.0, help="日区切り・表示の時差（既定 0 = UTC。JST にするなら 9）")
    ap.add_argument("--leap", type=float, default=18.0, help="GPST-UTC 閏秒（既定 18）")
    ap.add_argument("--date", help="NMEA に日付が無い場合の開始日 YYYY-MM-DD")
    ap.add_argument("--merge", type=float, default=0.0,
                    help="この秒数以下の間隔で続くイベントを 1 回にまとめる（既定 0 = まとめない）")
    ap.add_argument("--top", type=int, default=5, help="日別上位衛星数（既定 5）")
    ap.add_argument("--out", default="clas_result", help="出力フォルダ")
    a = ap.parse_args()
    print(f"clas_analyze.py version {VERSION}")
    os.makedirs(a.out, exist_ok=True)

    if a.pos:
        df = read_pos(a.pos, a.leap, a.tz)
    elif a.sbf:
        inv = {}
        df = read_sbf(a.sbf, a.leap, a.tz, inv)
        print("SBF ブロック一覧（番号:名前:個数）")
        for k in sorted(inv):
            print(f"  {k}:{SBF_NAMES.get(k, '?')}:{inv[k]}")
        if 4027 not in inv and 4109 not in inv:
            print("  ※ 観測データ（MeasEpoch/Meas3Ranges）が無いため、搬送波位相残差の後処理はできません。")
        if 4270 not in inv and 4069 not in inv:
            print("  ※ QZSS L6 生データ（QZSRawL6/L6D）が無いため、CLAS 補正を使った後処理（CLASLIB 等）はできません。")
        if df.empty:
            # PVTGeodetic が無い場合は、同じファイルに混在している NMEA (GGA) を使う
            import re
            import tempfile
            raw = open(a.sbf, "rb").read()
            lines = re.findall(rb"\$G[A-Z]{4},[^\r\n$*]*\*[0-9A-F]{2}", raw)
            print(f"  PVTGeodetic が無いため、ファイル内の NMEA {len(lines)} 行を使います。")
            if not lines:
                sys.exit("このファイルには測位結果（PVTGeodetic も NMEA の GGA も）が入っていません。")
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".nmea")
            tmp.write(b"\r\n".join(lines) + b"\r\n")
            tmp.close()
            d0 = datetime.strptime(a.date, "%Y-%m-%d").date() if a.date else None
            df = read_nmea(tmp.name, a.tz, d0)
            os.unlink(tmp.name)
        elif not df.empty:
            print("  PVT モード内訳:", df["sbf_mode"].value_counts().to_dict(),
                  " RTK種別(3=SSR/CLAS):", df["rtk_type"].value_counts().to_dict())
    else:
        d0 = datetime.strptime(a.date, "%Y-%m-%d").date() if a.date else None
        df = read_nmea(a.nmea, a.tz, d0)
    if df.empty:
        sys.exit("測位結果を読めませんでした。.pos は lat/lon/height（度）形式で出力してください。SBF の場合は PVTGeodetic か NMEA(GGA) が必要です。")
    df = df.sort_values("gpst").reset_index(drop=True)
    dt = float(np.median(np.diff(df["gpst"].values).astype("timedelta64[ms]").astype(float)) / 1000)
    df["date"] = df["local"].dt.date
    print(f"エポック数 {len(df)}, 間隔 {dt:.2f} s, 期間 {df['local'].iloc[0]} 〜 {df['local'].iloc[-1]}")

    # 真値との差（ENU）
    lat0, lon0, h0 = a.truth
    d = llh2ecef(df["lat"].values, df["lon"].values, df["h"].values) - llh2ecef(lat0, lon0, h0)
    enu = ecef2enu(d, lat0, lon0)
    df["dE"], df["dN"], df["dU"] = enu[:, 0], enu[:, 1], enu[:, 2]
    df["dH"] = np.hypot(df["dE"], df["dN"])
    df["d3"] = np.sqrt(df["dH"] ** 2 + df["dU"] ** 2)
    err = {"h": df["dH"], "3d": df["d3"], "v": df["dU"].abs()}[a.metric]

    fix = df["Q"] == 1
    df["state"] = np.where(~fix, "nofix", np.where(err > a.th, "fix_outlier", "fix_ok"))

    # 1-2. FIX 外れ（データ欠測も別途集計）
    ev_loss = ev_table(df, merge_eps(episodes(~fix, df["gpst"], dt), df["gpst"], a.merge), dt)
    ev_loss.to_csv(os.path.join(a.out, "fix_loss_events.csv"), index=False, encoding="utf-8-sig")
    gaps = df["gpst"].diff().dt.total_seconds() > dt * 1.5
    days = sorted(df["date"].unique())
    daily = []
    for day in days:
        sub = df[df["date"] == day]
        e = ev_loss[ev_loss["date"] == day] if not ev_loss.empty else ev_loss
        daily.append({
            "date": day, "epochs": len(sub), "fix_rate_%": 100 * (sub["Q"] == 1).mean(),
            "loss_count": len(e), "loss_total_s": e["duration_s"].sum() if len(e) else 0,
            "loss_max_s": e["duration_s"].max() if len(e) else 0,
            "loss_first": e["start"].min() if len(e) else "", "loss_last": e["end"].max() if len(e) else "",
            "data_gap_count": int(gaps[sub.index].sum()),
        })
    pd.DataFrame(daily).to_csv(os.path.join(a.out, "daily_fix_loss.csv"), index=False, encoding="utf-8-sig")

    # 3. FIX 時の誤差
    rec = []
    for day in days:
        s = df[(df["date"] == day) & fix]
        if s.empty:
            continue
        rec.append({
            "date": day, "fix_epochs": len(s),
            "E_mean": s["dE"].mean(), "N_mean": s["dN"].mean(), "U_mean": s["dU"].mean(),
            "E_std": s["dE"].std(), "N_std": s["dN"].std(), "U_std": s["dU"].std(),
            "H_rms": np.sqrt((s["dH"] ** 2).mean()), "U_rms": np.sqrt((s["dU"] ** 2).mean()),
            "3D_rms": np.sqrt((s["d3"] ** 2).mean()),
            "H_95%": s["dH"].quantile(0.95), "H_max": s["dH"].max(), "U_absmax": s["dU"].abs().max(),
        })
    pd.DataFrame(rec).to_csv(os.path.join(a.out, "daily_fix_error.csv"), index=False,
                             encoding="utf-8-sig", float_format="%.4f")

    # 4-5. 閾値超え（FIX 中のみ = 誤 FIX 候補）
    out_mask = df["state"] == "fix_outlier"
    ev_out = ev_table(df, merge_eps(episodes(out_mask, df["gpst"], dt), df["gpst"], a.merge), dt,
                      extra=lambda s: {"dH_max": s["dH"].max(), "dU_absmax": s["dU"].abs().max(),
                                       "d3_max": s["d3"].max()})
    ev_out.to_csv(os.path.join(a.out, "outlier_events.csv"), index=False,
                  encoding="utf-8-sig", float_format="%.4f")
    rec = []
    for day in days:
        e = ev_out[ev_out["date"] == day] if not ev_out.empty else ev_out
        rec.append({"date": day, "outlier_count": len(e),
                    "outlier_total_s": e["duration_s"].sum() if len(e) else 0,
                    "outlier_max_s": e["duration_s"].max() if len(e) else 0,
                    "outlier_epochs_%_of_fix": 100 * out_mask[df["date"] == day].sum()
                    / max(1, (fix & (df["date"] == day)).sum())})
    pd.DataFrame(rec).to_csv(os.path.join(a.out, "daily_outlier.csv"), index=False,
                             encoding="utf-8-sig", float_format="%.3f")

    # 6. 補正 age
    ag = df.groupby(["date", "state"])["age"].apply(stats_age).unstack().reset_index()
    al = df.groupby("state")["age"].apply(stats_age).unstack().reset_index()
    al.insert(0, "date", "ALL")
    pd.concat([al, ag]).to_csv(os.path.join(a.out, "age_summary.csv"), index=False,
                               encoding="utf-8-sig", float_format="%.2f")

    # 7-8. 衛星別 搬送波位相残差
    if a.stat:
        st = read_stat(a.stat)
        st = st[st["vsat"] == 1]
        key = df[["gpst", "state", "date"]].copy()
        key["gpst"] = key["gpst"].dt.round("1ms")
        st = st.merge(key, on="gpst", how="left")
        st["abs_resc"] = st["resc"].abs()

        def agg(x):
            return pd.Series({"n": len(x), "resc_rms_m": np.sqrt((x["resc"] ** 2).mean()),
                              "resc_absmax_m": x["abs_resc"].max(),
                              "el_mean": x["el"].mean(), "snr_mean": x["snr"].mean(),
                              "slip_epochs": int((x["slip"] & 1).sum()), "rejc_max": x["rejc"].max()})

        res = []
        for lab, cond in [("ALL", st["state"].notna()), ("fix_ok", st["state"] == "fix_ok"),
                          ("nofix", st["state"] == "nofix"), ("fix_outlier", st["state"] == "fix_outlier")]:
            s = st[cond]
            if s.empty:
                continue
            r = s.groupby(["sat", "frq"]).apply(agg, include_groups=False).reset_index()
            r.insert(0, "state", lab)
            res.append(r)
        res = pd.concat(res)
        # 正常時との比（大きいほど問題時に残差が増える衛星）
        ok = res[res["state"] == "fix_ok"].set_index(["sat", "frq"])["resc_rms_m"]
        res["ratio_to_fix_ok"] = res.apply(
            lambda r: r["resc_rms_m"] / ok.get((r["sat"], r["frq"]), np.nan), axis=1)
        res = res.sort_values(["state", "resc_rms_m"], ascending=[True, False])
        res.to_csv(os.path.join(a.out, "sat_residual.csv"), index=False,
                   encoding="utf-8-sig", float_format="%.4f")

        top = (st.groupby(["date", "sat", "frq"]).apply(agg, include_groups=False).reset_index()
               .sort_values(["date", "resc_rms_m"], ascending=[True, False])
               .groupby("date").head(a.top))
        top.to_csv(os.path.join(a.out, "daily_sat_residual_top.csv"), index=False,
                   encoding="utf-8-sig", float_format="%.4f")
        print("搬送波位相残差 RMS 上位（全期間）:")
        print(res[res["state"] == "ALL"].head(a.top)[["sat", "frq", "n", "resc_rms_m", "resc_absmax_m", "el_mean"]]
              .to_string(index=False))

    df.to_csv(os.path.join(a.out, "epochs_with_error.csv"), index=False,
              encoding="utf-8-sig", float_format="%.4f")
    print(pd.DataFrame(daily).to_string(index=False))
    try:
        import importlib.util
        rp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clas_report.py")
        spec = importlib.util.spec_from_file_location("clas_report", rp)
        cr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cr)
        print("レポート:", os.path.abspath(cr.make_report(a.out, a.th, "UTC" if a.tz == 0 else f"UTC{a.tz:+g}")))
    except Exception as ex:  # レポートが作れなくても CSV は出力済み
        print("レポート（report.html）は作成できませんでした:", ex)
    print(f"出力: {os.path.abspath(a.out)}")


if __name__ == "__main__":
    main()
