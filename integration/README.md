# PoE Analytics 整合與部署

## 客戶端

在專案目錄執行 `python3 local/app.py --open`。保留收益快照、Boss 試算、通貨歷史與既有流派紀錄。同一頁的「行情、流派與供需研究」可按需讀取已核准公開或本機資料。合法攻略與採用樣本可直接匯入。交易所報告的同小時折算會保留兩段交易對與成交時點，沒有直接計價側成交量時顯示未知。獨立估價表的掛單數不計為成交。

本機公開 SQLite 同時保存已請求的行情與報告，避免留存另一份壓縮或解壓暫存。以 7 日及 256 MiB 為預設、逐時刪過期資料並用 LRU 管理。實體回收只在暫停收益時計時或閒置保養。展開本機儲存選 UTC 整點，便能按需補回已發布且位於目前保留窗的時段。可先擴大保留期再重取，補回流程獨立於向前的同步游標。私人收益庫、固定期初估值、私人來源資料均分開管理。刪除舊遷移備份須由使用者確認。

## 公開 GitHub 執行

- PoE hourly market 每小時第 12 分，從 GGG 取得已結束的時段。最後一次執行與最近一次 GitHub schedule 的證據分開記載。
- PoE hourly market index 每小時第 47 分，使用已提交的 GGG 小時資料，輸出壓縮聚合及小型索引。
- PoE supply and demand research 每三小時第 42 分。按當時已發布行情與明確可公開的 `analysis/approved/` 證據產生事件，先結算到期觀測，並每日檢查獨立權重分群。事件由 manifest → 遊戲索引 → 事件及原始雜湊追溯。只在同源成熟結果支持時更新，候選必須通過時間隔離及持平基準，出現足量退化才回滾。
- 各正式工作流程的寫入 job 與 PR 測試分開，並共用發布鎖。確認 event 為 `schedule` 才記為定時上線成功。另可手動跑指定 workflow 驗證；手動與排程證據要分別記錄。

## 需要外部授權的私人來源

在已獲准、能持久存檔的主機配置環境變數 `POE_PRIVATE_ROOT` 指向 Git 工作樹外的目錄。客戶端在同主機讀取該目錄中的 SQLite 和私人分析，預設可使用使用者家目錄的 `.poe-analytics`。保持 loopback 存取。主機以例行排程執行 `python3 -m integration.worker --market /path/to/market --source-commit <SHA>`，也可在已配置的主機由服務管理器執行 `--loop`。在一份 settings.json 內填以下需要的授權設定。

- `economy` 是 `realm,league,category` 物件陣列。每小時依站方 ETag、預算與退避更新。只有核對同品項、變體、聯盟的 `verified_item_mappings` 才能把估價或掛單代理交給私人供需分析。映射含 `realm,league_id,category,item_key,market_league,ggg_item_id`。
- `radar` 包含 `enabled,channels,budget,min_views`。頻道 ID 經官方 API 核對，API key 僅透過主機環境變數 `YOUTUBE_API_KEY` 提供。每 3 小時檢查，30 日到期列會清理。原始影片統計不送入跨市場分析。
- `adoption_inbox` 為 true 時，每 6 小時處理放在該資料夾且設 `batch_approved=true` 的合法 JSON。外部來源由授權方自行提供或輸入；人工樣本有獨立狀態。
- `private_research` 為 true 時，每 3 小時自動結合法規允許的採用、攻略、同品項估價代理及 GGG 事實。通知只有配置 `alerts.enabled` 時才產出，並依自選、冷卻、上限與資料品質。原始設定、提醒標記和私人報告留在主機。
- 未取得長期再發布許可的估價、玩家樣本、YouTube 觀測，以及私人收益或 API key 都不寫入公開 Git。研究流程預設無 AI API 請求。

測試以隔離暫存資料庫與模擬成熟樣本驗證流程。真實市場資料的品質與模型效力須分開記錄。
