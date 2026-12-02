PoE Analytics 本機使用

1. 安裝 Python 3.10 或更新版。保留完整儲存庫，Windows 雙擊 START_WINDOWS.bat，macOS 可用 START_MAC.command，其他平台從根目錄執行 python3 local/app.py --open。
2. 在上方選 PoE1 或 PoE2，輸入聯盟正式英文名稱後切換。最新行情和歷史均按遊戲及聯盟區分。
3. 在「系統設定」的「資料來源及更新」填入 t1542869-sys/poe-market 同步雲端資料。留白可在 GGG 官方 Currency Exchange API 更新，兩代分開設定。透過「本機儲存」可查使用量、整理公開快取或補回已發布時段。
4. 「市場分析」包含通貨量價、歷史圖、自選和直接成交雙向匯率。已成交的均價與間接折算或第三方掛牌估價分開標示。缺少時段留白，確認零成交不會顯示成交均價。
5. 「套利分析」以同遊戲、聯盟和完整小時的直接成交資料掃描，並可輸入遊戲報價做整數試算。歷史成交量無法代表即時可成交深度。
6. 「流派裝備分析」可查玩家採用率、Build Radar、掛牌估價及供需研究與回測。資料可以手動輸入、從合法樣本匯入，或由公開報告提供。沒有可靠來源的欄位保持未知。
7. 「系統設定」的「雙語道具名稱」可按遊戲查覆蓋率和缺少名稱的完整 GGG ID。程式沿用原有本機名稱字典及少量核對的內建名稱。完整遊戲文字的自動下載與更新需另外確認授權。

既有私人資料
舊版個人收益資料留在同一個本機 SQLite，已從新版介面、API 和背景程序移除。需要整份備份時，請先關閉程式，複製 .poe-analytics/analytics.sqlite3 及所需的公開快取檔。可用 POE_PRIVATE_ROOT 指定 Git 工作樹以外的私人資料夾。遇到新舊資料庫內容不一致，啟動會保留兩份並停止。

雙語名稱覆蓋與授權
使用公開行情提交 a07f61a 的完整歷史和既有觀測 ID 驗證。先前本機裝好的固定版本字典命中 PoE1 938／938、PoE2 674／674。乾淨環境內建名稱命中 PoE1 16／938、PoE2 6／674。

GGG 的 Data Exports 只列出被動與輿圖樹資料。官方 Currency Exchange 提供交易對 ID 與成交量，沒有兩代完整繁中及英文名稱字典。GGG 條款第 4、6、7 條及第三方開發政策限定了遊戲文字、自動存取、未列出端點和遊戲檔案的使用範圍。
https://www.pathofexile.com/developer/docs/data
https://www.pathofexile.com/developer/docs/reference#currencyexchange
https://www.pathofexile.com/developer/docs
https://www.pathofexile.com/legal/terms-of-use-and-privacy-policy

PathOfExile_Translated 的固定版本包含 PoE1 英文及繁中、PoE2 英文。該專案的 MIT 聲明及 RePoE 的程式授權未確認涵蓋擷取的 GGG 遊戲文字。ackness 固定版本的 PoE2 繁中語言檔也未確認有准許第三方自動取得及再分發的資料授權。上述資料僅以先前已裝好的本機字典比對覆蓋。
https://github.com/gw1108/PathOfExile_Translated/tree/ab5c6a714462f1a6428dad7270f7c8822acf3994
https://github.com/repoe-fork/repoe
https://github.com/ackness/poe2-zh-cn-stats/tree/6587db723a8c6334953c2b8fd141900a8550427d

取得涵蓋自動取得、更新及所需使用範圍的書面授權，或 GGG 提供正式雙語資料後，可沿用現有版本、雜湊及全量 ID 覆蓋檢查。若只取得本機使用授權，可由安裝端部署已獲准的本機字典，程式啟動時會讀取。可用 python3 -m local.item_catalog --market market --catalog-directory <本機字典目錄> --summary 重驗覆蓋，移除 --summary 可列出缺漏 ID。
