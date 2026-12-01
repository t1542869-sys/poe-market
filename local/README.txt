PoE Analytics v0.2.2 — 本機端（繁體中文）

1. 安裝 Python 3.10 或更新版：https://www.python.org/downloads/
   Windows 安裝時勾選 Add Python to PATH。
2. 取得並保留完整 poe-market 原始碼。Windows 可雙擊 local/START_WINDOWS.bat。
   macOS 或 Linux：在儲存庫根目錄執行 python3 local/app.py --open。macOS 也可執行 local/START_MAC.command。
3. 瀏覽器自動開啟 http://127.0.0.1:8765；若沒有，手動貼上網址。
4. 選擇 PoE1 或 PoE2，輸入遊戲聯盟的正式英文名稱（市場下載後可選擇）。
5. 還未部署雲端時，到「系統設定」的「資料來源及更新」勾選每小時自動更新市場資料，再按立即更新即可直接嘗試 GGG 官方 API。兩代分別勾選。
6. 個人收益：進入「收益統計」的「倉庫快照與刷圖收益」，填策略、監控範圍及道具，選 15 或 30 分鐘後開始統計。填寫期初數量或匯入 CSV 並保存基準。區間結束時保存新快照並核對場數及移轉／耗材。休息時使用「儲存快照並暫停」，繼續後建立新基準。完成刷圖時可儲存最後快照並結束。
7. 流派：在「供需研究」手動輸入採用樣本，或以 Excel 編輯 build_sample.csv 後另存 UTF-8 CSV，選檔匯入。日期 YYYY-MM-DD，players 不大於 sample；material 選填官方市場 ID（不是中文名稱），同一日期/流派/裝備/詞綴會覆蓋。每個組合只支援一個關聯材料。採用率差是上一次同口徑樣本，不是成交量。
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
4. 在 Analytics 選擇與 Exilence 相同的 PoE1 聯盟。進入「系統設定」並展開「設定 Exilence CE 唯讀快照」，核對傳輸同意後讀取設定檔。預設會找標準安裝位置或上次設定的資料庫。非標準安裝可填本機 exilence-ce-ng.db 的絕對路徑。
5. 從清單選取設定檔及要監控的倉庫頁。尚無快照時會使用頁碼呈現，完成一次快照可讀取頁名。若希望下次雙擊時也啟動 Exilence，填入已安裝且信任的執行檔絕對路徑；Windows 會先檢查同名程序。儲存後設定記在本機私人資料夾，請勿提交到 Git。遇到缺依賴、版本或資料庫問題時，Analytics 仍可使用其他來源。
6. 勾選「以 Exilence CE 最新快照建立基準」再開始刷圖。系統帶入所選倉庫頁的已辨識道具與數量，後續快照也會納入新出現的道具。以「最近快照的倉庫數量」核對結果。未辨識的種類數、實際快照時間、操作時間及秒差會標示。新掉落若在上一筆快照缺列，期初數量仍是未知；已核對的可比部分可單獨顯示。
7. Exilence 每五分鐘拍快照。Analytics 只在操作時讀取，允許最多八分鐘差距，包含三分鐘供正常請求與解碼延遲。較舊、未來或已使用快照會拒絕。休息後繼續須有一筆比暫停晚的快照。若結束時沒有更新快照，可確認略過尾段，歷史會保留未統計時間。
8. 部分缺值時按可比道具數標示覆蓋，並在已核對的區間顯示已知部分估算。完整淨收益、收益率及策略重估沿用足額資料；缺列保持未知。範圍內耗材已反映於數量差，範圍外成本按一次扣除。

格式依 beta.4 公開 SQLite 遷移及 protobuf 規格獨立實作。Exilence CE 原始碼採 AGPL-3.0，zstandard Python 依賴採 BSD-3-Clause。見 https://github.com/exilence-ce/exilence-ce/tree/v2.0.0-beta.4 、https://github.com/exilence-ce/exilence-ce/blob/v2.0.0-beta.4/src-tauri/src/snapshot.rs#L700-L743 及 https://github.com/indygreg/python-zstandard/blob/0.25.0/LICENSE 。

Exilence 道具身分參照

- 在「設定 Exilence CE 唯讀快照」開啟 PoE1 身分參照來源，將可依法供個人、非商業本機使用的原始 base_items.min.json 另存，再按「匯入身分參照」。目前接受 SHA-256 4519986d3926981576ef584a907c73075e701534ca30869df7d6865a804a29f9，與雙語名稱來源的 PoE1 基底版本相同。程式只將必要的身分欄位存到私人目錄，來源及投影皆接受版本驗證。資料不隨程式分發。
- 在開始場次前可按「檢查最新快照辨識」。分母是所選倉庫頁中實際出現在最新版快照的道具定義數。已識別數和未識別原因也會隨新快照保存在本機收益紀錄。若上游快照略過未估價道具，這些道具不在分母內。
- 對可核對的精髓、碎片、命運卡及其他普通堆疊道具，使用快照名稱、類型文字、框型、遊戲圖示路徑與變體欄位比對完整 Metadata ID。只讀圖示路徑文字，無須下載圖示。同名且相同圖示、缺少有效圖示、變體或本機對照衝突均保留未知。已確認的既有明確對照仍適用於無參照時；參照中的疑義不會以名稱猜測。
- 身分參照中可得到唯一特徵的樣本為 902/928 個已觀測 PoE1 行情 ID。該數字描述參照範圍。若新掉落首次出現，同一期初數量仍為未知；待相鄰快照均有可比數量及 GGG 行情才計入可比收益。

雙語道具名稱及更新

1. 在「系統設定」展開「雙語道具名稱」，選 PoE1 或 PoE2。用「英文來源」及「繁中來源」開啟建議版本，將依法可供個人、非商業本機使用的兩份原始 JSON 另存。PoE1 為 en.json 與 zh-Hant.json，PoE2 為 en.json 與 base_items.json。
2. 選入兩份檔案，按「匯入名稱」，檢視完整中英文覆蓋筆數。另一代重複一次，最後按「重新整理並套用」。資料只有本機私人目錄內的 item-localizations-poe1.json 或 item-localizations-poe2.json。程式無須外部帳號，也不會上傳名稱檔或個人資料。
3. 搜尋完整或部分繁中及英文。顯示名稱相同的道具保留獨立選項，以同名序號區分，可查看選項的完整 Metadata ID。CSV 同名衝突時請使用道具選單確認正確變體。PoE2 的選單包含無公開行情、但有完整名稱的基底；估價仍沿用既有規則。
4. 有新遊戲版本時，先按「核對市場覆蓋」。程式會比對目前公開樣本與本機快取觀測到的 ID。若有缺口，可選入兩份較新的原始語言檔。覆蓋不足的更新會列出缺少雙語的 ID，保留原資料。程式記錄兩份檔案的 SHA-256 供版本比對。

來源與驗收

- PathOfExile_Translated 固定 ab5c6a714462f1a6428dad7270f7c8822acf3994，資料索引生成於 2026-11-20。PoE1 使用 dist/poe1/base_items/en.json 與 zh-Hant.json，PoE2 英文使用 dist/poe2/base_items/en.json。生成資料由 GGG 所有，程式的 MIT 授權未授予全量遊戲文字的再分發權。
  https://github.com/gw1108/PathOfExile_Translated/tree/ab5c6a714462f1a6428dad7270f7c8822acf3994
- PoE2 繁中使用 ackness 的 6587db723a8c6334953c2b8fd141900a8550427d，目標版本為 0.5.5.8 國際服，繁中基底名由既有語言包保留；該專案聲明未授予來源文字的新授權。全量檔由使用者自行合法取得，Analytics 僅在本機內合併。
  https://github.com/ackness/poe2-zh-cn-stats/tree/6587db723a8c6334953c2b8fd141900a8550427d/inputs/locale-0.5.5.8
  https://www.pathofexile.com/legal/terms-of-use-and-privacy-policy
- PoE1 的兩筆英文佔位已按確切 ID 與英文名稱核對為「開創者的崇高石」及「原始崇高石」。兩代資料按大小寫敏感的完整 ID 配對；文字可能因來源版本不同而改名，按新版檔重新匯入即可。
  https://poedb.tw/tw/Originators_Exalted_Orb
  https://poedb.tw/tw/Primordial_Exalted_Orb
- 以公開資料提交 b0d6028 驗收，匯入後 PoE1 為 928/928、PoE2 為 664/664。目錄分別有 5,178 與 4,899 筆可用雙語名稱。維護者可在目前行情工作樹執行 python -m local.item_catalog --catalog-directory 私人目錄 --summary 核對覆蓋，省略 --summary 可列出缺口。使用 --ids 可更新 local/observed-items.json 的公開 ID 基準。全量名稱資料留在本機私人目錄。
