PoE Analytics v0.2.2 — GitHub Actions 市場資料管線

雲端只保存 GGG 公開通貨交易所的每小時聚合資料。本機 SQLite、收益、倉庫資料及憑證保存在個人電腦。

GitHub Actions
- PoE hourly market 是唯一正式發布入口，在 UTC 每小時第 12 分執行。可在 Actions 選此流程手動執行以恢復，發布只用 main。索引和研究各自的工作流程只在 PR 跑測試。
- 同一執行依序測試、從各代已保存游標補齊公開時段、更新索引，並在新的 UTC 三小時區段更新研究。相同區段重跑時跳過研究。行情與衍生報告分別驗證白名單，透過同一次 fast-forward 推送發布，研究引用固定的行情提交。
- 採集部分失敗時，保留通過驗證的可用時段與錯誤狀態，把執行標為失敗。索引、研究或白名單驗證失敗時，該次提交保留在執行環境供診斷，下一次從已發布游標重試。
- 首次驗收須確認 Actions 成功，且 main 上的 market/manifest.json 與 market/poe1、market/poe2 各有至少一份真實小時檔。
- GitHub 排程可能延誤或跳過，公開儲存庫閒置 60 天可能停用排程。正式驗收須查 Actions 的 event=schedule 及 market/manifest.json 的 last_scheduled_execution，手動執行會保留 workflow_dispatch 事件。GitHub 公開狀態與管理設定可由儲存庫管理員另外核對。

資料格式
- market/manifest.json 為版本 1，每代分別列出起點、下一個待處理小時、最近完整時段、檢查狀態和最後成功時間。時段以 UTC Unix 時間戳記表示。
- market/<遊戲>/<時段開始>.json.gz 是已完成小時的官方聚合資料。保存每個聯盟交易對的兩側成交量、庫存和比例欄位。成交均價按計價側成交量除以道具側成交量計算，零成交沒有價格。比例與庫存沿用官方欄位。
- 游標留在原時段且市場陣列為空表示資料流末端，等待發布。游標按小時前進時，零成交可由空陣列或僅含零成交市場確認。跳號或 HTTP 404/410 標示缺失，游標保留原處。
- HTTP 401/403/429 會停止該次收集，記錄狀態並暫緩至下一小時或 Retry-After 指定時間。若持續出現，檢查 Actions 日誌和官方服務狀態。
- 首次從最近兩個已完成小時開始。每次至多收集 24 個小時，本機每次至多同步 48 個小時。正式行情以已完成的歷史小時呈現。

保留建議
- 目前逐時檔案全數保留。以這次同一小時的兩代 gzip 大小估算，全年可能約 1.3 GiB，實際隨市場活躍度變動，Git 歷史也會增長。
- 長期可把較舊月份打包到獨立歸檔位置，先驗證可還原及舊版同步相容性，再調整主儲存庫的保留窗口。移除工作樹內的檔案也仍會留在 Git 歷史中。

GGG API：https://www.pathofexile.com/developer/docs/reference#currencyexchange
GitHub 排程：https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule
