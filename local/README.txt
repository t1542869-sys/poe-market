PoE Analytics v0.2.2 — 本機端（繁體中文）

1. 安裝 Python 3.10 或更新版：https://www.python.org/downloads/
   Windows 安裝時勾選 Add Python to PATH。
2. 取得並保留完整 poe-market 原始碼。Windows 可雙擊 local/START_WINDOWS.bat。
   macOS 或 Linux：在儲存庫根目錄執行 python3 local/app.py --open。macOS 也可執行 local/START_MAC.command。
3. 瀏覽器自動開啟 http://127.0.0.1:8765；若沒有，手動貼上網址。
4. 選擇 PoE1 或 PoE2，輸入遊戲聯盟的正式英文名稱（市場下載後可選擇）。
5. 還未部署雲端時，勾選每小時自動更新市場資料，再按立即更新即可直接嘗試 GGG 官方 API。兩代分別勾選。
6. 個人收益：展開「刷圖收益快照」，填策略、監控範圍及道具，選 15 或 30 分鐘後開始統計。填寫期初數量或匯入 CSV 並保存基準。區間結束時保存新快照並核對場數及移轉／耗材。休息時使用「儲存快照並暫停」，繼續後建立新基準。完成刷圖時可儲存最後快照並結束。
7. 流派：手動輸入採用樣本，或以 Excel 編輯 build_sample.csv 後另存 UTF-8 CSV，選檔匯入。日期 YYYY-MM-DD，players 不大於 sample；material 選填官方市場 ID（不是中文名稱），同一日期/流派/裝備/詞綴會覆蓋。每個組合只支援一個關聯材料。採用率差是上一次同口徑樣本，不是成交量。
8. Boss 理論期望：輸入每次成本、成功率、耗時及成功時的掉落率、數量、價值，即可試算。假定失敗零收益、每次消耗成本；不提供未驗證的掉落機率，也不計算信賴區間。
9. 混合模式：雲端 Actions 上線後，將 t1542869-sys/poe-market 填到本機的雲端市場設定。它會啟用兩代同步；每小時約第 15 分更新，也可手動按更新。每次最多補 48 小時；較長缺口需多次同步。留空雲端設定可恢復直接更新。
10. 備份：關閉本機程式後，複製使用者家目錄下 .poe-analytics/analytics.sqlite3 到私人位置。POE_PRIVATE_ROOT 可指定 Git 以外的私人資料夾。Windows 請選擇目前帳號獨用的資料夾。首次啟動會先驗證舊版資料，再搬移私人資料庫、公開快取及既有遷移備份。發現新舊兩份資料庫內容不同時會保留兩份並停止啟動。

PoE1 官方倉庫授權

- 設定 POE_OAUTH_CLIENT_ID 為 GGG 核准給本專案的公開客戶端 ID。註冊的回呼 URI 必須是 http://127.0.0.1:8765/oauth/callback。未設定時仍可使用手動與 CSV。GGG 目前暫停接受新申請。
- 在客戶端按「前往 GGG 授權」，在官方網站確認 account:stashes 讀取權限。使用本機 loopback、PKCE S256 與單次 state。權杖保存在本次執行的記憶體，關閉程式後需重新授權。PoE1 選定倉庫頁並開始場次才會啟用定時快照。
- 「本機登出」清除本機授權並停止自動讀取。在 GGG 帳號的應用程式頁面可撤銷伺服器端權杖。既有收益快照保留於私人資料庫。
- PoE2 提供手動數量及 CSV 快照。

限制：
- PoE1 倉庫自動化須有本專案獲准的 GGG 註冊及使用者同意。
- 市場更新狀態依遊戲顯示同步來源、最近完整時段、最後成功時間及待補或缺失時段。零成交時段具有資料時間，但沒有均價。
- 官方市場為已完成小時的聚合交易，並非當前小時。價格=計價單位成交總量/道具成交總量，未交易的時段或比較時點留白。道具名為原始 ID。每個價量比較只限同一聯盟、同一交易對。
- 稀有裝真實交易量、完整自動流派資料、掉落率資料庫未完成，無法藉此得知玩家實際購買紀錄。

收益與現價重估

- 開啟刷圖收益時帶入同遊戲與聯盟的上次策略及範圍。建立基準後可在最後一筆快照直接結束。帶入上次耗材後請確認本段用量。
- 展開「策略比較與現價重估」時讀取本機快照，以同遊戲、聯盟、計價幣及監控範圍分組。已核對的歷史費率以總淨收益除以對應時間。現價情境只用快取中可取得的 GGG 成交價，缺值區間會從估算覆蓋中排除。
- 有足夠紀錄時顯示場次中位數及波動。產出排行與高價標記從可歸因的區間數量取得，歷史估價、成交紀錄及已實現收益保留於原本資料庫。
- 仍可在確認聯盟、倉庫範圍、實際快照時間及道具對照後，將 Exilence CE 的手動匯出整理為 item,quantity CSV。保留未知數量為留白。

Exilence CE v2.0.0-beta.4｜選用本機唯讀快照（PoE1）

- 先以合成資料驗收。使用真實帳號前，須明示接受 Exilence CE 的帳號授權及它向自身後端傳輸快照的行為。來源程式顯示單人模式亦會嘗試上傳。PoE Analytics 的適配器只連本機檔案，不讀取登入表、不呼叫私有網路 API，也不保存來源檔案或原始快照。
- 取得核准後，在 Exilence CE 的 Settings → General 啟用 Auto snapshot，將間隔設為 5 分鐘。選用固定 PoE1 聯盟、倉庫範圍與設定檔；可將視窗最小化。程式自行管理快照時間，Analytics 只在開始、繼續或儲存時讀取已完成快照。若是同一筆、超過六分鐘或時間在未來，請等下一筆。區間以實際快照時間查既有 GGG 行情，遊玩計時以操作時間計算。
- 在本機 Python 環境安裝一次選用依賴。從儲存庫根目錄執行 python3 -m pip install --only-binary=:all: -r local/requirements-exilence.txt。
- 在私人資料目錄（預設 ~/.poe-analytics/，亦可使用 POE_PRIVATE_ROOT）建立 exilence.json。以下為合成範例。用已確認的本機 beta.4 資料庫路徑、聯盟、設定檔 UUID、倉庫頁 ID 和道具對照替換。請勿將此設定檔或資料庫提交到 Git。此版本須手動確認道具對照，不猜測名稱或變體。

  {
    "format": "v2.0.0-beta.4",
    "acknowledge_upload": false,
    "database": "/home/you/.local/share/com.exilence.exilence-ce-ng/exilence-ce-ng.db",
    "profile_id": "11111111-1111-7111-8111-111111111111",
    "league": "Fixture",
    "tabs": ["aaaaaaaaaa"],
    "items": {
      "Metadata/Items/Currency/CurrencyFixture": {
        "name": "Fixture Orb", "type_line": "Fixture Orb", "frame_type": 5,
        "tier": 0, "variant": "", "corrupted": false
      }
    }
  }

- 核准上傳後才將 acknowledge_upload 設為 true。若要由同一指令啟動 Exilence CE，額外加入 executable 欄位，值為已安裝且信任的絕對路徑；若已先開啟 Exilence CE，可省略。Windows 的 JSON 路徑可用正斜線。執行 python3 local/app.py --exilence --open，然後在指定 PoE1 聯盟的刷圖收益勾選 Exilence CE。每行輸入一個已對應的 GGG 市場 ID，計價幣 C、D 亦可用完整 ID 來設定對照。啟動時可能顯示 Exilence CE 視窗，可自行最小化；Analytics 結束時會保留其程序。
- Exilence CE beta.4 會依上游估價篩選部分道具。快照缺列或對照有歧義時顯示未知；全部未知會拒絕該筆。實際估值只用 Analytics 既有的 GGG 行情。PoE2 與其他聯盟仍可使用原有來源。一般啟動方式仍可照常使用。
- 格式依 beta.4 公開 SQLite 遷移及 protobuf 規格獨立實作。Exilence CE 原始碼採 AGPL-3.0，zstandard Python 依賴採 BSD-3-Clause。見 https://github.com/exilence-ce/exilence-ce/tree/v2.0.0-beta.4 、https://github.com/exilence-ce/exilence-ce/blob/v2.0.0-beta.4/src-tauri/src/snapshot.rs#L700-L743 及 https://github.com/indygreg/python-zstandard/blob/0.25.0/LICENSE 。
