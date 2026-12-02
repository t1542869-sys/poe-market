# poe-market

PoE1、PoE2 市場研究及交易決策輔助工具。

## 本機使用

取得完整儲存庫原始碼，保留 `local/`、`integration/` 及各模組目錄。安裝 Python 3.10 以上後，執行 `python3 local/app.py --open`。Windows 也可雙擊 `local/START_WINDOWS.bat`。

- 「總覽」查看市場、自選、套利及研究摘要。
- 「市場分析」查看通貨量價、直接成交雙向匯率與自選清單。「套利分析」可篩選三角路徑和試算即時報價。
- 「流派裝備分析」查看採用率、掛牌估價、材料需求、Build Radar 及供需研究與回測。
- 「系統設定」管理資料來源、更新、名稱覆蓋與本機儲存。填入 `t1542869-sys/poe-market` 可同步兩代公開行情。

- 本機操作及名稱授權說明見 [local/README.txt](local/README.txt)
- 資料授權、公開行情重播和驗收證據見 [市場驗收報告](docs/market-acceptance.md)
- 排程、資料格式和錯誤處理見 [CLOUD_README.txt](CLOUD_README.txt)
- 測試指令為 `python3 -m unittest test_collector` 和 `cd local && python3 -m unittest test_local`
