# i2c-mso-measurement

**中文**：I2C 電氣量測自動化工具，在 Tektronix MSO 示波器上擷取 SCL/SDA 波形，依 NXP UM10204 Table 11 量測 13 項電氣參數並給出 worst-case 判定。含 tkinter GUI（Figure 38 波形預覽、錨點標記、decode 全文搜尋）與離線量測引擎，以 Python/PyVISA 透過 SCPI 即時擷取。

**English**: Automated I2C electrical measurement on Tektronix MSO oscilloscopes — captures SCL/SDA waveforms and evaluates the 13 UM10204 Table 11 parameters with worst-case judgment. Includes a tkinter GUI (Figure 38 waveform preview, anchor markers, decode full-text search) and an offline measurement engine, with live capture over SCPI via Python/PyVISA.

進度與量測規則紀錄見 [SKILL.md](SKILL.md)。

## 功能

- **13 項量測**（Sm/Fm/Fm+）：fSCL、tHD;STA、tLOW、tHIGH、tSU;STA、tHD;DAT、tSU;DAT、tr、tf、tSU;STO、tBUF、tVD;DAT、tVD;ACK；tr/tf 另分 SCL/SDA 兩線。Cb、VnL、VnH 不在範圍內。
- **worst-case 判定**：單次擷取以最差單一實例（margin 最小）為最終值；fSCL 為 max-only，取排除 clock stretching 後最快頻率。
- **Figure 38 錨點**：所有時間量測以 0.3×VDD / 0.7×VDD 交點為錨；波形預覽照 Figure 38 排列（SDA 上、SCL 下、解碼帶最下方）。
- **GUI**：儀器連線（USB/LAN 列舉、只列可連線者）、即時擷取或離線匯入、觸發設定（7 種 Bus 觸發條件，Address/Data 留空即不寫入）、結果頁（實例導覽、錨點、水平刻度、拖曳平移）、decode 搜尋抽屜（全文搜尋、點命中跳波形）、CSV/PNG 匯出、HTML 報告。
- **離線匯入**：合併 CSV 單檔，或單通道 CSV/WFM 成對匯入（選任一通道自動配對）。
- **10-bit 定址**：觸發（ADDR10）與解碼支援（合成波形離線驗證；實機待 10-bit 裝置）。

## 安裝

需求：Python 3.11+（開發環境 3.12；Windows 實機驗證）、tkinter（標準函式庫，Windows 版 Python 內建）。

```powershell
pip install "numpy==1.26.4" "scipy==1.11.4" pandas matplotlib pyyaml pyvisa
```

WFM 讀取需要 tm-data-types。**注意釘版**：直接 `pip install tm-data-types` 會拉入 numpy 2.x，與本專案釘版衝突，請用 `--no-deps` 並手動補相依：

```powershell
pip install --no-deps tm-data-types==0.6.0
pip install bidict numba pydantic python-dateutil typing-extensions certifi
```

即時擷取另需 VISA 後端：NI-VISA 或 TekVISA（擇一安裝於量測 PC），PyVISA 透過它連線；也可用 PyVISA-py（`pip install pyvisa-py`，執行時加 `--backend @py`）。

## 執行

GUI（建議）：

```powershell
cd phase2
python -X utf8 gui_app.py
```

`-X utf8` 避免 Windows 預設 cp950 編碼問題。設定頁：左上選儀器並按「連線」（下拉只選目標、連線後才能即時擷取；「中斷」強制斷線），或右上切換離線檔案匯入；左下選模式（Sm/Fm/Fm+）與 VDD；右下設觸發（即時擷取才啟用）。

CLI 即時擷取：

```powershell
cd phase2
python -X utf8 run_live.py --resource "TCPIP0::<scope-ip>::inst0::INSTR"
```

預設 Bus 觸發（Address 0x50、Data 0x17）、擷取視窗 400 µs（可選 `--window-us 400/1000/2000`）、波形以 `CURVe?` 下載（`--fetch wfm` 為 WFM 檔案路線選項）。`python -X utf8 run_live.py --help` 看全部參數。

離線引擎（Phase 1）：

```powershell
cd phase1
python -X utf8 i2c_phase1.py --csv <waveform.csv> --vdd 5.0 --mode Fm
```

## 測試

```powershell
cd phase2
python -m unittest discover -s tests
```

共 270 項。新 clone（本公開副本未含真實範例波形與 golden 產出）預期全綠：`OK (skipped=22)`，即 248 項 pass、22 項 skip（2026-12-18 以 Python 3.12 實測，約 1 分鐘）。

- 通用離線／FakeSession 測試在真實波形缺席時自動改用合成 fixture `phase2/tests/fixtures/synth_i2c.csv`（A0 17 Sr A1 3E NACK 交易，產生器 `make_synth_i2c.py` 同目錄），覆蓋不縮水。
- 22 項 skip 為 golden 專屬測試（真實擷取的 exact 值、Phase 1 golden 比對、真實 event table、跨擷取統計等）與缺參考檔案／tm_data_types 者；每項 skip 都註明原因，不會 error。
- 完整開發環境（真實波形＋golden＋參考檔案齊備）預期 270 項全過；tm_data_types 缺席時相關測試 skip。

## 支援機型與授權需求

- 主要驗證機型：Tektronix MSO 4 Series B（MSO46B 實機驗證）；MSO 2 Series 已驗證。CH1 = SCL、CH2 = SDA。
- I2C decode/trigger 為 SREMBD 家族選配（4 Series 為 SUP4-SREMBD）：一個選配含 I2C+SPI 的觸發、解碼、搜尋與事件表。程式在連線時做能力查驗（`LICense:LIST?` 與功能試寫），不支援時明確報錯、不靜默降級為 edge trigger。請確認你的機台已安裝對應選配；展示機授權不代表正式選配的歸屬。
- Hs（High-speed mode）尚未開放：GUI 可選但會說明阻擋，合成離線驗證排程中。

## 目錄

```text
phase1/   離線量測引擎 i2c_phase1.py、凍結 profile（phase1-profile-draft.yaml）、結果表模板
phase2/   即時擷取、GUI（gui_app.py/gui_model.py）、decode table、HTML 報告、tests/（含 fixtures/ 合成波形）
SKILL.md  進度紀錄與量測規則（給 AI agent / 維護者）
```

`phase1/` 與 `phase2/` 必須維持同層（sibling）佈局，profile/template 以相對路徑解析。

## 已知限制

- 10-bit 僅合成離線驗證，待 10-bit 裝置實機確認。
- `--fetch wfm` 路線尚未實機 A/B 計時（預設 `CURVe?` 已驗證）。
- Hs 未開放（見上）；Cb 相關項目不量測。
- 最小可用版安裝檔（installer）尚未製作，目前以原始碼執行。

## 授權

未附 LICENSE，保留所有權利（all rights reserved）。UM10204 為 NXP 文件，本 repo 不含其 PDF；限值以 profile YAML 記載，請自行對照原廠規範。
