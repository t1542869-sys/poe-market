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

1. 在使用者明確同意第三方傳輸後，才用真實帳號啟用 Exilence。beta.4 即使在單人模式，也會向自身服務嘗試上傳。Analytics 適配器只使用本機唯讀檔案，帳號登入表及憑證不在欄位白名單內。
2. 安裝 Exilence CE v2.0.0-beta.4。在 Settings → General 開啟 Auto snapshot 並設為 5 分鐘，選擇 PoE1 聯盟、設定檔及倉庫範圍。可將 Exilence 最小化。
3. Windows 先雙擊 INSTALL_EXILENCE_WINDOWS.bat，確認後會從 PyPI 安裝 zstandard 到目前使用者的獨立 Python 環境。以後雙擊 START_WINDOWS.bat 開啟 Analytics。macOS 或 Linux 可在目前 Python 環境執行 python3 -m pip install --only-binary=:all: -r local/requirements-exilence.txt，再執行 python3 local/app.py --exilence --open。
4. 在 Analytics 選擇與 Exilence 相同的 PoE1 聯盟。展開「刷圖收益快照」及「設定 Exilence CE 唯讀快照」，核對傳輸同意後讀取設定檔。預設會找標準安裝位置或上次設定的資料庫。非標準安裝可填本機 exilence-ce-ng.db 的絕對路徑。
5. 從清單選取設定檔及要監控的倉庫頁。尚無快照時會使用頁碼呈現，完成一次快照可讀取頁名。若希望下次雙擊時也啟動 Exilence，填入已安裝且信任的執行檔絕對路徑；Windows 會先檢查同名程序。儲存後設定記在本機私人資料夾，請勿提交到 Git。遇到缺依賴、版本或資料庫問題時，Analytics 仍可使用其他來源。
6. 勾選「以 Exilence CE 最新快照建立基準」再開始刷圖。系統帶入所選倉庫頁的已辨識道具與數量，後續快照也會納入新出現的道具。以「最近快照的倉庫數量」核對結果。未辨識的種類數、實際快照時間、操作時間及秒差會標示。新掉落若在上一筆快照缺列，期初數量仍是未知；已核對的可比部分可單獨顯示。
7. Exilence 每五分鐘拍快照。Analytics 只在操作時讀取，允許最多八分鐘差距，包含三分鐘供正常請求與解碼延遲。較舊、未來或已使用快照會拒絕。休息後繼續須有一筆比暫停晚的快照。若結束時沒有更新快照，可確認略過尾段，歷史會保留未統計時間。
8. 部分缺值時按可比道具數標示覆蓋，並在已核對的區間顯示已知部分估算。完整淨收益、收益率及策略重估沿用足額資料；缺列保持未知。範圍內耗材已反映於數量差，範圍外成本按一次扣除。

格式依 beta.4 公開 SQLite 遷移及 protobuf 規格獨立實作。Exilence CE 原始碼採 AGPL-3.0，zstandard Python 依賴採 BSD-3-Clause。見 https://github.com/exilence-ce/exilence-ce/tree/v2.0.0-beta.4 、https://github.com/exilence-ce/exilence-ce/blob/v2.0.0-beta.4/src-tauri/src/snapshot.rs#L700-L743 及 https://github.com/indygreg/python-zstandard/blob/0.25.0/LICENSE 。

道具名稱與市場

- 展開「市場量價、自選、流派與供需研究」，選「交易所行情」。可用繁中、英文、簡稱或原始 ID 搜尋，按 Enter 或「讀取」套用。分類、C／D、排序和整點可切換。按道具名稱才讀取 24 小時、3 天或 7 天圖表，價格和成交量共用 UTC 時軸。折算價會標示橋接幣；折算的成交量來自實際第一腿，折算成交總額留白。掛單仍在「獨立估價與掛單」。
- PoE2 的收益可從道具清單選擇，不必輸入 ID。在場次中可帶入上一筆道具與數量，也可增減列。未知數量留白。快照會先使用既有 GGG 市價，缺價時才採用人工價格。CSV 支援 item,quantity，可加 price；item 可用唯一中英文名稱、簡稱或 GGG ID。新增或移除監控道具使當段相關數量不可比，避免將差額誤算為掉落或消耗。
- 未核對名稱的道具以原始識別尾碼呈現，保留可搜尋及選擇。若取得可使用的精準中英文對照，可在私人目錄放入 item-names.json，重新載入頁面。此檔不會上傳或影響 GGG ID、倉庫計量及歷史紀錄。
- 名稱檔需要 source（來源說明）、license（使用授權說明）、realms（poe1／poe2）。各遊戲以完整 GGG ID 作鍵，內容須有 en、zh，可加 aliases 字串陣列。PoE1 若有核對過的 Exilence beta.4 定義，可加 identity，其欄位為 name、type_line、frame_type、tier、variant、corrupted；符合單一精準身分時才匯入。僅供合成範例的格式如下。

  {"source":"本機合成範例","license":"測試資料","realms":{"poe2":{"Metadata/Items/Currency/Example":{"en":"Example Orb","zh":"範例石","aliases":["example"]}}}}

- 以 python -m local.item_catalog 產生觀測覆蓋與逐 ID 缺口；--catalog-directory 可指定已有授權名稱檔的私人目錄。維護者可用 --ids 匯出更新過的 GGG ID 清單。比對依照 GGG 的公開 Currency Exchange 檔案。GGG Data Exports 未提供全量雙語道具映射；RePoE 將其程式授權與 GGG 所有的生成資料分開說明。本版包含個別通用名稱，完整名稱及圖示需有可確認授權的資料來源。
  https://www.pathofexile.com/developer/docs/data
  https://github.com/brather1ng/RePoE/blob/master/LICENSE.md
