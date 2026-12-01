# poe-market
PoE1 &amp; PoE2 Market Analytics

## 本機使用

取得完整儲存庫原始碼，保留 `local/`、`integration/` 及各模組目錄。安裝 Python 3.10 以上後，從儲存庫根目錄執行 `python3 local/app.py --open`。Windows 也可執行 `local/START_WINDOWS.bat`。

雲端市場設定填入 `t1542869-sys/poe-market` 可同步兩代；留空可直接向 GGG 取得已完成小時的市場資料。個人收益與流派記錄保存在 Git 工作樹外的本機 SQLite。

- 本機操作方式見 [local/README.txt](local/README.txt)
- 排程、資料格式和錯誤處理見 [CLOUD_README.txt](CLOUD_README.txt)
- 測試指令為 `python3 -m unittest test_collector` 和 `cd local && python3 -m unittest test_local`
