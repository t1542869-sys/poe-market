# poe-market

PoE1、PoE2 市場研究及交易決策輔助工具。

## 本機使用

取得完整儲存庫原始碼，保留 `local/`、`integration/` 及各模組目錄。安裝 Python 3.10 以上後，執行 `python3 local/app.py --open`。Windows 也可雙擊 `local/START_WINDOWS.bat`。

- 左側 POE1 與 POE2 各有「市場總覽」、「市場分析」、「通貨匯率」和「套利分析」。每代聯盟獨立選擇，搜尋及篩選會依遊戲與聯盟保存。
- 「市場分析」查看通貨量價與自選清單。「通貨匯率」查看直接成交雙向匯率。「套利分析」可篩選三角路徑和試算即時報價。
- POE1「供需研究」查看採用率、掛牌估價、材料需求、Build Radar 與供需回測。
- 「系統設定」管理資料來源、更新、名稱覆蓋與本機儲存。填入 `t1542869-sys/poe-market` 可同步兩代公開行情。

- 本機操作及名稱授權說明見 [local/README.txt](local/README.txt)
- 資料授權、公開行情重播和驗收證據見 [市場驗收報告](docs/market-acceptance.md)
- 排程、資料格式和錯誤處理見 [CLOUD_README.txt](CLOUD_README.txt)
- 測試指令為 `python3 -m unittest test_collector` 和 `cd local && python3 -m unittest test_local`
