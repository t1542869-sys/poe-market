# poe-market
PoE1 &amp; PoE2 Market Analytics

## 本機使用

進入 `local/`，執行對應的啟動器。雲端市場設定填入 `t1542869-sys/poe-market` 可同步兩代；留空可直接向 GGG 取得已完成小時的市場資料。個人收益與流派記錄存於本機 SQLite。

- 本機操作方式見 [local/README.txt](local/README.txt)
- 排程、資料格式和錯誤處理見 [CLOUD_README.txt](CLOUD_README.txt)
- 測試指令為 `python3 -m unittest test_collector` 和 `cd local && python3 -m unittest test_local`
