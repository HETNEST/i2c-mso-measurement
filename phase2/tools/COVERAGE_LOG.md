# Coverage log（交付判讀）

Maintainer 定案 2026-12-30：coverage 改由 log file 判斷回報，不再每批
固定附完整數字。

## 用法（phase2/ 下）

```
pip install coverage ruff        # 開發用，非量測工具必要相依
python -X utf8 tools/coverage_log.py --version v37.16
```

- 跑全套件（coverage 下）＋ ruff F821/F401，寫
  `tools/coverage-log.json`，印一行判讀。
- 與上一版 log（同檔舊內容）比對：overall / 量測核心 / gui_app
  百分比、測試數、ruff 未定義/未使用數、diff。
- 判讀規則：測試未全綠、ruff 未定義 >0、overall 或核心跌
  >0.5pp、gui_app 跌 >2pp、測試數減少 → `REGRESSION`，
  Assistant 主動回報；否則 `OK`，交付只附一行數字。
- 首版 log（v37.16）為新基準：量測核心定義為判定路徑模組
  （platform_core、i2c/smbus extractors、smbus_stretch、
  twowire_*、live_measure、spec_profiles），與 v36 報告
  （核心僅 i2c_extractors 95.1%、整體 72.0%）口徑不同，
  不直接比 diff；之後同口徑逐版比。
- `--skip-tests` 可重用既有 .coverage 資料只重算判讀。
