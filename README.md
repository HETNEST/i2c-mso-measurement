# i2c-mso-measurement

**中文**：I2C/SMBus 電氣量測自動化工具（v37.17），在 Tektronix MSO 示波器上擷取 SCL/SDA（SMBCLK/SMBDAT）波形，依 NXP UM10204 量測 I2C 13 項、依 SMBus Specification 3.3.1 量測 SMBus 14 項電氣參數，worst-case 判定。含 tkinter GUI 三步驟設定、decode 欄位底色與全域 Radix 切換、HTML 客戶報告，以 Python/PyVISA 透過 SCPI 即時擷取（USB/LAN VXI-11/HiSLIP 2.0）。

**English**: Automated I2C/SMBus electrical measurement on Tektronix MSO oscilloscopes (v37.17) — captures SCL/SDA (SMBCLK/SMBDAT) waveforms and evaluates 13 I2C parameters per NXP UM10204 and 14 SMBus parameters per SMBus Specification 3.3.1 with worst-case judgment. Includes a three-step tkinter GUI, field-coloured decode with global radix switching, and HTML customer reports; live capture over SCPI via Python/PyVISA (USB / LAN VXI-11 / HiSLIP 2.0).

進度與量測規則紀錄見 [SKILL.md](SKILL.md)。

## 功能

- **I2C 13 項**（Sm/Fm/Fm+）：fSCL、tHD;STA、tLOW、tHIGH、tSU;STA、tHD;DAT、tSU;DAT、tr、tf、tSU;STO、tBUF、tVD;DAT、tVD;ACK；錨點 0.3/0.7×VDD，worst-case 判定，限值可 GUI 編輯（自訂規格）。
- **SMBus 14 項**（100k/400k/1M 裝置速度級）：固定 VIH/VIL 門檻、tLOW:TEXT/CEXT 與 timeout；stretch 依規格分級——歸屬未確立超限標 Indeterminate/unattributed 不誤判合法延伸，單一 low >25 ms 為 bus timeout event。SMBus decode 為 Tektronix 語意欄位（Protocol Type/Command/Byte Count/PEC/UDID）。
- **Requirement / Optional**：必測需求與選測（Overshoot/Undershoot/Spike Width）分群，選測不影響 overall 判定。
- **GUI 三步驟**：波形來源→規格→擷取，1920×1080 基準、深/淺色、繁中/English；結果頁餘裕 %、Fail 篩選與定位、Figure 38 波形序（SDA/SCL/decode 帶）。
- **Decode**：每列欄位底色對應封包格式、錯誤彙總、全域 Radix（Hex/Decimal/Binary/Octal/ASCII 附加段，CSV/HTML 固定 Hex）、搜尋跳封包、Include R/W bit 顯示切換。
- **連線**：USB/LAN 列舉只列可連線者、discovery 快取、HiSLIP 2.0 明文 client（opt-in，失敗明示 fallback VXI-11）、20 MHz 頻寬限制、自訂擷取時間、位址萬用字元觸發（5X）。
- **支援機型**：MSO22/24、MSO44/46/44B/46B、MSO54/56/58/54B/56B/58B、MDO32/34（代表機型實機驗證）。
- **離線匯入**：合併 CSV、單通道 CSV/WFM 成對、電位正規化（opt-in，僅時序/decode 驗證）。

## 安裝與執行

需求：Python 3.11+、tkinter、VISA 後端（NI-VISA/TekVISA 或 PyVISA-py）。

```powershell
pip install -r requirements.txt
cd phase2
python -X utf8 gui_app.py
```

WFM 讀取需 tm-data-types（釘版注意事項見 requirements.txt 註解）。

## 測試

```powershell
cd phase2
python -m unittest discover -s tests
```

共 626 項。公開副本未含大檔 golden 波形（i2c_ALL.csv/Tek000_ALL.csv/Tek001，超過上傳上限），相關測試自動 skip；event table 與 golden 結果隨附，新 clone 預期全綠（skipped 註明原因）。完整開發包含 fixture 時 626 項全跑。

## 已知限制

- SMBus live 擷取待 DUT 實機驗證（離線波形已驗證 decode 311/311 對照示波器）。
- 10-bit 僅合成離線驗證；Hs 已取消；Cb 相關與波形不可量測的 DC 項目不量測不顯示。
- 安裝檔（installer）尚未製作，以原始碼執行。
- 公開副本已去識別化：序號/IP/授權名為泛化代號，能力查驗 exact-match 不會命中真實展示授權。

## 授權

未附 LICENSE，保留所有權利（all rights reserved）。UM10204、SMBus Specification 為原廠/論壇文件，本 repo 不含其 PDF。
