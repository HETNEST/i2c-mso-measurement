---
name: i2c-mso-measurement
description: I2C electrical measurement on Tektronix MSO oscilloscopes per UM10204 Table 11 — offline engine, live SCPI capture, tkinter GUI, decode search. Use when measuring I2C timing/electrical parameters, capturing SCL/SDA from an MSO, or extending this codebase.
---

# I2C 量測（Tektronix MSO）— 進度紀錄與量測規則

最後更新：2026-12-18（對應 GUI v24）。安裝與執行見 [README.md](README.md)。

> 中文：Tektronix MSO 上的 I2C 電氣量測自動化——UM10204 Table 11 十三項 worst-case 判定、GUI＋decode 搜尋、Python/PyVISA 即時擷取。English: Automated I2C electrical measurement on Tektronix MSO oscilloscopes — 13 UM10204 Table 11 parameters with worst-case judgment, GUI with decode search, live capture via Python/PyVISA.

## 進度

### Phase 1 — 離線量測引擎（完成）

- UM10204 Rev. 7.0 Table 11 十三項量測（Sm/Fm/Fm+），profile 凍結於 `phase1/phase1-profile-draft.yaml`，限值以此為唯一來源。
- 合成 pass/fail 波形驗證、真實擷取交叉驗證；結果表（CSV 13 列）、詳細 JSON（全實例）、波形 PNG（worst 實例 zoom）。

### Phase 2 — 即時擷取與 GUI（進行中，主體完成）

已完成並實機驗證（MSO46B；MSO24 亦已驗證）：

- 連線：VISA 列舉＋逐台 `*IDN?` 探測（子程序隔離，原生崩潰不拖垮流程），GUI 只列可連線儀器、型號優先、USB/LAN 分列標示；手動 IP 備援。下拉只選目標，按「連線」後才能即時擷取，「中斷」強制斷線（含量測中中止）。
- 解碼與觸發：Bus B1 I2C decode；7 種 Bus 觸發條件（START/STOP/Repeated START/Missing ACK/Address/Data/Address+Data）全數實機接受。Address/Data 留空即不寫入觸發（皆空＝START 觸發）；Address 00–7F 為 7-bit、080–3FF 為 10-bit（ADDR10）。
- 擷取：視窗 400 µs／1 ms／2 ms（預設 400 µs，dt 目標 0.64 ns，記錄長度不足時降級警告）；Autoset 後驗證觸發型別（Autoset 會把 BUS 改成 EDGE，須重寫）與 dt/記錄長度（不足重套時基，刻度/偏移不動）。
- 波形下載：`CURVe?` 為預設（速度優先）；WFM 檔案路線保留為 `--fetch wfm` 選項。
- GUI 結果頁：13 核心項＋tr/tf 分線收合、實例導覽、FAIL 原因、錨點標記於 VIH/VIL 交點、水平刻度（µs/div）、拖曳平移、可拖曳分隔條、CSV/PNG 匯出。
- 波形預覽照 UM10204 Figure 38：SDA 上、SCL 下、協定解碼帶最下方（START/Sr/STOP、位址/資料位元組、ACK/NACK）；HTML 報告與匯出 PNG 同序。
- Decode 搜尋抽屜（v24）：結果頁波形預覽下方可收合抽屜，decode table 全文搜尋（token AND）、即時過濾、點命中列波形跳到該封包；live 與 offline 兩路徑皆建表。
- 離線匯入：合併 CSV 單檔；單通道 CSV/WFM 成對匯入（選任一通道自動配對另一通道，檔名無通道資訊時詢問不猜，時間軸不一致報錯）。
- HTML 報告、跨擷取統計（平均/標準差/最大/最小）、worst 實例溯源到封包位址與資料、10-bit 觸發與解碼（合成離線驗證）。
- 測試：`phase2/tests/` 共 270 項。公開副本新 clone 預期 `OK (skipped=22)`（248 pass）：通用離線／FakeSession 測試在真實波形缺席時 fallback 到合成 fixture `phase2/tests/fixtures/synth_i2c.csv`（A0 17 Sr A1 3E NACK、10 Pass/2 Fail/1 n/a，產生器同目錄 `make_synth_i2c.py`）；golden 專屬測試（exact 真實值、Phase 1 golden、真實 event table、跨擷取統計）以 skipUnless 跳過並註明原因，不 error。

剩餘佇列：

1. Hs 合成離線驗證（限值/錨點已凍結：Table 13 100 pF 欄；引擎 Hs 路徑未做，GUI Hs 目前阻擋並說明）。
2. 最小可用版安裝檔（installer）。

已知限制：

- 10-bit 未實機驗證（無 10-bit 裝置）；保留位址 0x78–0x7B 的 7-bit 影格不得誤判為 10-bit（NACK 的 11110XXr 為 7-bit 保留影格）。
- `--fetch wfm` 未實機 A/B 計時；TekHSI 路線保留於程式、未開放於 GUI（DPO1/MSO2/MDO3 不支援 TekHSI）。
- DPO1 與 ISF 延後；Cb 相關項目（Cb、VnL、VnH）不量測。
- 授權歸屬（正式選配是否含 Bus 觸發）屬後續階段查驗；能力查驗與不支援時明確報錯的分支必須保留，不可假設機台有展示授權。

## 量測規則（凍結，勿改）

- 範圍：Table 11 十三項 — fSCL、tHD;STA、tLOW、tHIGH、tSU;STA、tHD;DAT、tSU;DAT、tr、tf、tSU;STO、tBUF、tVD;DAT、tVD;ACK。Cb、VnL、VnH 排除，不計算不呈現。模式 Sm/Fm/Fm+（Hs 待驗證）。
- VDD 由用戶輸入，閾值 VIL = 0.3×VDD、VIH = 0.7×VDD，不寫死電壓。
- 判定：單次擷取 worst-case 單一實例（margin 最小者；同 margin 取較小值）。margin：僅 min 時 value−min、僅 max 時 max−value、兩者取小；margin ≥ 0 為 Pass。Table 11 空白限值＝該側無限值（顯示「—」）。
- fSCL max-only：取排除 suspected stretching（SCL LOW > 1.3×該擷取 tLOW 中位數；專案啟發式，非規範定義）後池內最快頻率，margin = max − value。實例池僅含同一交易內連續 bit-clock 週期；idle、Sr、STOP-setup 間隔不是時脈週期。排除實例保留於 JSON 並註記比例與個數。
- Figure 38 錨點（量測邊緣永遠不用 0.5×VDD）：
  - fSCL：SCL↑@30% → 下一 SCL↑@30%
  - tLOW：SCL↓@30% → SCL↑@30%；tHIGH：SCL↑@70% → SCL↓@70%
  - tr：@30% → @70%；tf：@70% → @30%（SCL/SDA 各量）
  - tHD;STA：SDA↓@30% → SCL↓@70%；tSU;STA：SCL↑@70% → SDA↓@70%
  - tSU;DAT：SDA 轉換@30% → SCL↑@30%；tHD;DAT：SCL↓@30% → SDA 轉換@30%
  - tSU;STO：SCL↑@70% → SDA↑@30%；tBUF：SDA↑@70% → 下一 SDA↓@70%
  - tVD;DAT / tVD;ACK：SCL↓@30% → SDA 有效（↓@30% 或 ↑@70%，取較差者）
- tVD 交接規則：取視窗內所有 SDA 轉換中最差的有效點，不是第一個轉換（發送端釋放暫態會造成假 Pass）。無 SDA 轉換的 bit 不產生 tVD;DAT 實例。
- tVD;ACK 只算 ACK 實例（NACK 無 acknowledgement signal，footnote [11]）；NACK 實例保留於 JSON 並註記排除。ACK 池空＝n/a 加提示，不強制給值。
- 片段位元：第一個 START 之前的片段 bit 排除出 tVD;ACK 與 tVD;DAT 兩池（bit phase 未知）；擷取內完全沒有 START 時 tVD 不計算，n/a 並提示用戶增加水平刻度擷取更完整波形。內部排除個數/標籤只留 JSON，不呈現於 GUI。
- tBUF 需同一擷取內 STOP → 下一 START；沒有就 n/a 加提示（延長擷取或含兩次交易），不強制給值，JSON 註明原因。
- tf Fm/Fm+ 下限為公式 20×(VDD/5.5) ns，顯示捨入不得改變判定。tHD;DAT 用 I2C device 列（min 0），不用 CBUS 列；footnote [3] 條件 max 不是 Pass/Fail 限值。
- 邊緣交點搜尋不得用固定取樣點數視窗（dt 相依 bug）；下界用前一個已偵測邊緣索引。
- 結果表順序照 Table 11；Pass/Fail 個數以 13 核心項計；n/a 值顯示「n/a」。
- 離線產出標示 OFFLINE TEST DOUBLE，不得呈現為即時量測結果。

## SCPI 實作要點（實機驗證過）

- Bus 觸發 Address/Data 寫二進位字串（`0`/`1`/`X`，X = don't-care），不是十六進位：0x50 = `"1010000"`、0x17 = `"00010111"`。方向預設 NOCARE。
- `TRIGger:STATE?` 值只有 ARMED/AUTO/READY/SAVE/TRIGGER，沒有 STOP；SAVE＝單次擷取完成，計為已觸發。
- Autoset 會把觸發型別 BUS→EDGE：Autoset 後必須驗證 `TYPe?`，非 BUS 就重寫 Bus 觸發，確認回 BUS 才 arm。
- 通道終端：接 TPP1000 時 `TERmination?` 為 250 kΩ，寫 1 MΩ 回 241 錯誤；一律嘗試寫入、僅容忍全 241＋ESR EXE，讀回記錄，不以探棒型號分支。
- VISA 列舉只列已設定資源、不掃網段；LAN 儀器可能需先在 NI MAX 重新搜尋才出現。探測逐台子程序隔離。
- 指令不清楚時以手動設定前後 `*LRN?` 差異取得真實指令字串，不猜格式；所有 SCPI 字串集中於 `phase2/instrument.py`。
- 協定解碼以示波器內建 decode 為準做交叉驗證；Python 端只做最小 bus 事件分類與封包結構，不以自製 decoder 取代示波器解碼宣稱。

## 維護約定

- 技術問題先查既有紀錄與本文件，再查 GitHub 現成方案（星數高、近期更新、README 對題優先），驗證後才採用。
- GUI 調整批次修正、提案先行；GUI 只呈現量測結果與 FAIL 原因，不呈現軟體內部判斷細節。
- 效能優先：即時下載預設 `CURVe?`；新路線先比運行效率再定預設。
- 本 repo 為去識別化公開副本：序號、內網 IP、展示授權名稱、個人路徑已泛化（見 README 授權段）；capability 實測紀錄、run-report、量測產出與波形檔未上傳，技術結論摘要於本文件。
