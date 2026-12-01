# poe-market
PoE1 &amp; PoE2 Market Analytics

## 本機使用

取得完整儲存庫原始碼，保留 `local/`、`integration/` 及各模組目錄。安裝 Python 3.10 以上後，從儲存庫根目錄執行 `python3 local/app.py --open`。Windows 也可執行 `local/START_WINDOWS.bat`。

在左側選擇「系統設定」，於「資料來源及更新」填入 `t1542869-sys/poe-market` 可同步兩代。留空可直接向 GGG 取得已完成小時的市場資料。個人收益與流派記錄保存在 Git 工作樹外的本機 SQLite。

- 「總覽」查看收益、自選與套利摘要。「收益統計」建立倉庫快照、記錄刷圖場次及比較策略。
- 「市場分析」切換市場行情、通貨匯率、套利機會及自選清單。「供需研究」查看流派與供需資料。「收益試算」開啟 Boss 試算。
- 「系統設定」也提供雙語道具名稱匯入、Exilence 設定、PoE1 倉庫授權及本機儲存管理。

- 本機操作方式見 [local/README.txt](local/README.txt)
- 排程、資料格式和錯誤處理見 [CLOUD_README.txt](CLOUD_README.txt)
- 測試指令為 `python3 -m unittest test_collector` 和 `cd local && python3 -m unittest test_local`
