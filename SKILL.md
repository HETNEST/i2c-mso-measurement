---
name: i2c-mso-measurement
description: I2C/SMBus electrical measurement on Tektronix MSO oscilloscopes per UM10204 and SMBus 3.3.1 — offline engine, live SCPI capture (USB/VXI-11/HiSLIP 2.0), tkinter GUI, coloured decode with radix. Use when measuring I2C/SMBus timing/electrical parameters, capturing SCL/SDA from an MSO, or extending this codebase.
---

# I2C/SMBus 量測（Tektronix MSO）— 進度紀錄與量測規則

最後更新：2026-12-31（對應 v37.17）。安裝與執行見 [README.md](README.md)。

> 中文：Tektronix MSO 上的 I2C/SMBus 電氣量測自動化——I2C 13 項＋SMBus 14 項 worst-case 判定、GUI 三步驟＋decode 底色/Radix、Python/PyVISA 即時擷取。English: Automated I2C/SMBus electrical measurement on Tektronix MSO oscilloscopes — 13 I2C + 14 SMBus parameters with worst-case judgment, three-step GUI with coloured decode/radix, live capture via Python/PyVISA.

## 進度（v37.17）

- I2C：UM10204 13 項、Sm/Fm/Fm+、錨點 0.3/0.7×VDD、worst-case、限值 GUI 編輯＋自訂規格、匯出勾選。
- SMBus：3.3.1 14 項、固定門檻、速度級依 DUT 額定、stretch 規格分級（Indeterminate/unattributed、timeout event、雙值並呈、Repeated START 不重置 TEXT）、Tektronix 語意 decode（311/311 對照）、電位正規化 opt-in。
- Requirement/Optional 分群，選測不影響 overall。
- GUI 三步驟設定＋結果頁（餘裕 %、Fail 篩選定位）、decode 欄位底色 canvas 虛擬捲動、全域 Radix、Include R/W、錯誤彙總、深淺色、繁中/English、1920×1080。
- 連線：discovery 快取、HiSLIP 2.0 opt-in 明示 fallback、20 MHz、自訂擷取時間、萬用字元觸發、邊緣偵測向量化、per-stage timing log。
- 機型：MSO22/24、44/46/44B/46B、54/56/58/54B/56B/58B、MDO32/34；同手冊家族不硬擋未驗證型號，標示驗證狀態。
- 測試 626 項；公開副本缺 Tek000/Tek001 大檔相關 skip，其餘全綠。

## 量測規則（凍結，勿改）

- worst-case 單一實例判定；fSCL max-only 取排除 suspected stretching 後最快頻率（排除不可被其他協定包繼承）。
- 錨點 VIH/VIL 交點，不用 0.5×VDD；波形預覽 Figure 38 序 SDA/SCL/decode。
- 波形不可量測項目（強制電流/漏電/電容 DC 條件）忽略不顯示。
- SMBus stretch 歸屬未確立不得判單一裝置 Fail。
- HTML 報告為客戶文件，不呈現開發細節；離線結果標示 OFFLINE TEST DOUBLE。
- 授權能力以實際設定驗證，不查授權清單；公開副本授權名為泛化代號。

## 已知限制

SMBus live 待 DUT；10-bit 待實機；installer 未製作；Hs 取消；PMBus 第二階段未做。
