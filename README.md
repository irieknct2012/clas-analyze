# clas-analyze

みちびき CLAS（センチメータ級測位補強サービス）で測位した受信機の記録を、真値（基準座標）と比べて日別に集計し、グラフ入りのレポートを作るツールです。

- FIX が外れた回数・時刻・継続時間
- FIX 中の真値とのずれ（東西・南北・上下の平均、標準偏差、RMS、95% 値）
- FIX 中に閾値（既定 水平 10 cm）を超えた区間（誤 FIX の候補）
- 状態別（FIX 正常／FIX 外れ／閾値超え）の補正データの経過時間（age）
- 衛星ごとの搬送波位相残差（CLASLIB / RTKLIB の `.pos.stat` がある場合）

![水平のずれの時間変化（例）](docs/example_horizontal.png)

## 対応する入力

| 入力 | 内容 | 備考 |
|---|---|---|
| Septentrio SBF（`.bin` / `.sbf`） | PVTGeodetic（ブロック 4007）を読む | PVTGeodetic が無い場合は、同じファイルに混在している NMEA（GGA）を自動で使う |
| NMEA（`.nmea` / `.txt`） | GGA を読む | 日付は RMC / ZDA から取る |
| RTKLIB / CLASLIB の `.pos` | lat/lon/height（度）形式 | 同じ名前の `.pos.stat` があれば衛星別残差も集計 |

動作確認は、mosaic-CLAS を内蔵したロガーの記録（SBF と NMEA の混在ファイル）で行っています。

## 必要なもの

- Python 3.9 以上（Windows では <https://www.python.org/downloads/> から入手。インストール時に「Add python.exe to PATH」にチェック）
- pandas、numpy、matplotlib（`requirements.txt`。Windows 用バッチが初回に自動でインストールします）

## 使い方（Windows）

1. このリポジトリをダウンロードします（緑の「Code」→「Download ZIP」を展開、または `git clone https://github.com/irieknct2012/clas-analyze.git`）。
2. `config_example.bat` をコピーして `config.bat` という名前にし、メモ帳で開いて真値を書き込みます。

   ```bat
   set LAT=32.876929646
   set LON=130.747742519
   set HGT=122.6931
   set TH=0.10
   set MERGE=10
   ```

   - `LAT` `LON` は度、`HGT` は**楕円体高**（m）です。
   - `TH` は誤 FIX と判定する水平のずれ（m）、`MERGE` はこの秒数以内に再発した外れを 1 回にまとめる幅です。
   - `config.bat` は `.gitignore` で Git の管理から外してあります（測点の座標を公開しないため）。
3. 受信機の記録ファイル（`.bin` など）を、エクスプローラーで `run_clas_analyze.bat` のアイコンにドラッグ＆ドロップします。複数ファイルをまとめてドロップできます。
4. 入力ファイルと同じ場所に `（ファイル名）_result` フォルダができます。中の `report.html` をダブルクリックするとレポートが開きます。

## 使い方（コマンドライン）

```sh
pip install -r requirements.txt
python clas_analyze.py --sbf GNSS_A_20261016.bin --truth 32.876929646 130.747742519 122.6931 --merge 10 --out result
python clas_analyze.py --nmea log.nmea --truth LAT LON H --out result
python clas_analyze.py --pos out.pos --stat out.pos.stat --truth LAT LON H --out result
```

主なオプション：

| オプション | 既定値 | 意味 |
|---|---|---|
| `--truth LAT LON H` | （必須） | 真値（度、度、楕円体高 m） |
| `--th` | 0.10 | 閾値（m） |
| `--metric` | h | 閾値判定に使う誤差（h=水平、3d=3 次元、v=上下） |
| `--merge` | 0 | この秒数以内に再発したイベントを 1 回にまとめる |
| `--tz` | 0 | 表示と日区切りの時差（0 = UTC。日本時間にするなら 9） |
| `--leap` | 18 | GPST − UTC の閏秒（`.pos` と SBF の時刻を UTC にそろえるのに使用） |

## 出力ファイル

| ファイル | 内容 |
|---|---|
| `report.html` | グラフ入りレポート（ブラウザで開く） |
| `daily_fix_loss.csv` | 日別の FIX 率、FIX 外れの回数・合計時間・最長 |
| `fix_loss_events.csv` | FIX 外れ 1 回ごとの開始・終了時刻、継続秒、その間の状態と age |
| `daily_fix_error.csv` | 日別の FIX 時の誤差（E/N/U の平均・標準偏差、水平・上下・3D の RMS、水平 95% 値、最大） |
| `outlier_events.csv` / `daily_outlier.csv` | FIX 中に閾値を超えた区間と、その日別集計 |
| `age_summary.csv` | 状態別の補正 age の平均・最短・最長・中央値 |
| `sat_residual.csv` / `daily_sat_residual_top.csv` | 衛星別の搬送波位相残差（`.pos.stat` があるときのみ） |
| `epochs_with_error.csv` | 1 エポックごとの誤差（グラフ作成や独自解析用） |

時刻はすべて UTC です（NMEA は UTC のまま、`.pos` と SBF は GPST から閏秒を引いて UTC にそろえます）。1 日は UTC の 0〜24 時で区切ります。

## レポートの見方

- **水平のずれの時間変化**：青が FIX、オレンジが FIX 以外。破線（閾値）より上に青い点が続く区間は、FIX と表示されているのに位置がずれている（誤 FIX の疑い）区間です。灰色の帯は FIX が外れていた時間です。
- **上下のずれの時間変化**：点の帯全体が 0 から一定量ずれている場合は、受信機のばらつきではなく、真値やアンテナ高の基準の違い（系統誤差）を疑います。
- **真上から見た位置のばらつき**：中心の＋が真値です。雲の中心が＋から離れていれば系統誤差、雲が大きければばらつき（偶然誤差）です。

<img src="docs/example_scatter.png" width="360" alt="真上から見た位置のばらつき（例）">

## 真値の決め方についての注意

真値を電子基準点との RTK で求める場合、**基準局の座標に RINEX ヘッダの APPROX POSITION を使わないでください**。ヘッダの値は概略位置で、開発時の例では国土地理院の日々の座標値と比べて約 1.2 m ずれていました。基準局座標には、国土地理院「電子基準点日々の座標値」（F5.1 解、ITRF2020）の観測日の値を使うのが確実です。

CLAS の測位結果は ITRF2014 の今期座標です。F5.1 解（ITRF2020）との差は、水平でおおむね 1 cm 以内、高さでおおむね ±2 cm 未満とされています（国土地理院）。

## 補正 age と残差について

- SBF の PVTGeodetic がある場合は、その `MeanCorrAge`（補正の平均経過時間、0.01 s 単位）を age として使います。
- NMEA の GGA の age 欄は受信機によって意味が異なり、固定値が出る機種もあります。
- 衛星ごとの搬送波位相残差は受信機の出力には通常含まれません。観測データと L6 生データを CLASLIB（または MRTKLIB）で後処理し、`.pos.stat`（`out-outstat = residual`）を出力すると集計できます。

## 参考

- RTKLIB（解ファイル・状態ファイルの書式）：<https://github.com/tomojitakasu/RTKLIB>
- CLASLIB：<https://github.com/QZSS-Strategy-Office/claslib>
- MRTKLIB（SBF からの CLAS 後処理）：<https://github.com/h-shiono/MRTKLIB>
- pysbf2（SBF ブロック定義の確認に使用）：<https://pypi.org/project/pysbf2/>
- 国土地理院 電子基準点日々の座標値（F5.1 解）：<https://www.gsi.go.jp/denshi/denshi65021.html>
- みちびき CLAS の座標系の更新（ITRF2014）：<https://qzss.go.jp/en/overview/notices/clas_210714.html>

## ライセンス

[MIT License](LICENSE)　© 2026 Hiroki Irie
