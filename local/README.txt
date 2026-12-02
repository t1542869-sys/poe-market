PoE Analytics 本機使用

1. 安裝 Python 3.10 或更新版。保留完整儲存庫，Windows 雙擊 START_WINDOWS.bat，macOS 可用 START_MAC.command，其他平台從根目錄執行 python3 local/app.py --open。
2. 直接點左側 POE1 或 POE2 的功能，於頁面上方選擇聯盟。瀏覽器各自記住兩代最後使用的聯盟，並按遊戲及聯盟保存搜尋和篩選。
3. 在「系統設定」的「資料來源及更新」填入 t1542869-sys/poe-market 同步雲端資料。留白可在 GGG 官方 Currency Exchange API 更新，兩代分開設定。透過「本機儲存」可查使用量、整理公開快取或補回已發布時段。
4. 「市場分析」包含通貨量價、歷史圖與自選。「通貨匯率」顯示直接成交雙向匯率、兩側成交量及歷史。已成交的均價與間接折算或第三方掛牌估價分開標示。缺少時段留白，確認零成交不會顯示成交均價。
5. 「套利分析」以同遊戲、聯盟和完整小時的直接成交資料掃描，並可輸入遊戲報價做整數試算。歷史成交量無法代表即時可成交深度。
6. POE1「供需研究」可查供需、回測，以及既有玩家採用率、Build Radar 與掛牌估價。資料可以手動輸入、從合法樣本匯入，或由公開報告提供。沒有可靠來源的欄位保持未知。
7. 「系統設定」的「雙語道具名稱」可按遊戲查覆蓋率和缺少名稱的完整 GGG ID。首次啟動會驗證並下載固定版本的雙語字典至本機。

既有私人資料
舊版個人收益資料留在同一個本機 SQLite，已從新版介面、API 和背景程序移除。需要整份備份時，請先關閉程式，複製 .poe-analytics/analytics.sqlite3 及所需的公開快取檔。可用 POE_PRIVATE_ROOT 指定 Git 工作樹以外的私人資料夾。遇到新舊資料庫內容不一致，啟動會保留兩份並停止。

雙語名稱來源及快取

首次啟動且本機字典尚未涵蓋觀測道具時，程式會從 raw.githubusercontent.com 讀取固定版本的公開靜態資料。依 SHA-256 驗證原始檔，再按完整 Metadata ID 核對每代的全部雙語觀測名稱。通過後才原子寫入本機快取。既有本機字典照原樣保留。有完整快取時直接載入，下次啟動無須連線取得字典。全新環境初次下載需能連線 GitHub，失敗時可在「系統設定」查看原因及實際覆蓋，下次啟動會再試。

遊戲文字及 Path of Exile 商標屬 Grinding Gear Games。PoE1 英文與繁中、PoE2 英文來自 PathOfExile_Translated 固定版本，依其原始聲明由 RePoE 提供結構化遊戲文字，專案程式採 MIT。PoE2 繁中使用 ackness 固定版本的國際服語言來源，原著作權歸各權利人。完整文字保存在本機快取，上游來源與權利聲明見下列連結。
https://github.com/gw1108/PathOfExile_Translated/tree/ab5c6a714462f1a6428dad7270f7c8822acf3994
https://github.com/repoe-fork/repoe
https://github.com/ackness/poe2-zh-cn-stats/tree/6587db723a8c6334953c2b8fd141900a8550427d

裝備掛牌的站方識別碼保留供查價及分辨變體。PoE1 傳奇名稱使用 PathOfExile_Translated 同一固定版本的繁中 uniques 表，裝備基底使用各代的 base_items 字典。傳奇譯名缺漏時保留站方英文原名並標示未知，基底譯名另列。
