# PoE Analytics 下一階段驗收

基底為 PR #20 的 `1cfe6e3`。本報告區分已發布的 GGG 資料、重播驗證及合成測試。

## P0 雙語名稱及資料授權

以公開行情 `a07f61a` 的兩代各 22 個完整小時、與既有觀測 ID 的聯集驗證。清潔安裝為 PoE1 **16／938**、PoE2 **6／674**。先前已安裝的固定版本本機字典分別為 **938／938**、**674／674**，未從網路重新取得或提交任何全量語言檔。合格的本機字典仍以完整 Metadata ID 及遊戲版本隔離。每次同步完整行情會核對該小時的所有 ID，設定頁可核對觀測全集及缺少名稱的 ID。已合法部署的本機檔更新後，切頁會重新讀取名稱。[原始行情](https://github.com/t1542869-sys/poe-market/tree/a07f61a/market)

| 工具 | 資料、載入及更新 | 可重用範圍 |
| --- | --- | --- |
| PathOfExile_Translated | 將 RePoE 的遊戲語言表轉成按版本發布的 JSON。已核對版本含 PoE1 英文與繁中、PoE2 英文 | MIT 為程式授權。來源聲明文字出自遊戲，自動使用及再分發全量文字的授權仍待確認。[來源](https://github.com/gw1108/PathOfExile_Translated) |
| RePoE | 由客戶端資料與解析器產生 JSON，發布端可事先產生版本化資料；ackness 的衍生版另有來源收據與 SHA-256 | 解析器 MIT 與資料權限需要分別核對。來源收據確認出處，遊戲資料權利仍屬 GGG。[上游](https://github.com/repoe-fork/repoe) · [版本格式與權利聲明](https://github.com/ackness/repoe) |
| poe2-zh-cn-stats | 用固定的客戶端語言輸入產生詞綴字典。已核對版本中的國際服繁中 `base_items.json` 可用於本機 ID 比對 | 來源註記可供追溯。全量遊戲文字的自動下載及再分發許可仍待確認。[固定版本](https://github.com/ackness/poe2-zh-cn-stats/tree/6587db723a8c6334953c2b8fd141900a8550427d) |
| Exilence CE | 使用遊戲倉庫快照與 poe.ninja 價格估值。beta.4 的測試資料含倉庫與估價樣本 | AGPL-3.0 為程式授權。已公開的流程無法提供兩代同一 ID 的完整雙語字典。[來源](https://github.com/exilence-ce/exilence-ce/tree/v2.0.0-beta.4) |
| Xiletrade | 隨工具攜帶多語系解析資源，依玩家客戶端語言做物品辨識及查價 | 語系表標示繁中來源為 Garena。國際服兩代的完整 GGG ID 對應及可再使用權限未獲證實。[語系表](https://github.com/maxensas/xiletrade/blob/master/LANGUAGES.md) |
| Path of Building Community | 啟動後載入隨程式提供的建置資料。匯出工具更新 `src/Data` | 可互通的是玩家明確授權的建置匯出。隨附資料無法證明有兩代全量雙語資料再分發權。[專案](https://github.com/PathOfBuildingCommunity/PathOfBuilding) · [程式授權](https://github.com/PathOfBuildingCommunity/PathOfBuilding/blob/dev/LICENSE.md) |
| Path of Building Community PoE2 | DatView／匯出腳本使用 GGPK 或 Steam 安裝資源產生本機 Lua 表 | 建置匯出可保留為獲授權證據。用遊戲檔案自動抽取資料另受 GGG 第三方政策限制。[貢獻指南](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/blob/dev/CONTRIBUTING.md) |
| ExileData | 按版本提供自客戶端抽取的靜態 JSON | 本次未找到兩代完整雙語對照及底層 GGG 文字的自動使用授權。[來源說明](https://docs.exiledata.dev/sources) |

**自動初始化仍待授權。** GGG 的正式資料匯出只有樹資料，Currency Exchange 提供交易對和數量。現行第三方政策限制未列出的內部端點及直接互動遊戲檔案。若僅取得本機使用授權，可以由受授權的安裝者預置現有格式的字典，使用者開啟程式即可使用。[資料匯出](https://www.pathofexile.com/developer/docs/data) · [第三方政策](https://www.pathofexile.com/developer/docs) · [使用條款](https://www.pathofexile.com/legal/terms-of-use-and-privacy-policy)

**申請步驟。** 在官方支援頁提出資料使用詢問，附專案網址、非商業用途、兩代範圍、完整 Metadata ID、`en` 與 `zh-Hant`、所需版本歷史、僅於版本變動時請求及校驗的設計。分項請 GGG 書面確認自動下載、留存期限、更新、應用內顯示、公開再分發與署名要求，並指定允許使用的資料端點或版本封存。官方開發頁目前暫停受理新 API 應用，取得書面回覆是上線前提。獲准後以固定版本和 SHA-256 驗證完整性，先對兩代觀測全集驗收，通過才原子替換本機字典。[官方支援](https://www.pathofexile.com/support) · [應用登記狀態](https://www.pathofexile.com/developer/docs#registering-your-application)

## P1 真實市場量價驗證

以 `python3 -m market_tools.verify_archive --market <封存目錄>` 對同一版本的兩代公開歷史重播，從原始雙側成交量獨立重算價格及變化。PoE1 覆蓋 5 個聯盟、PoE2 覆蓋 7 個聯盟。最新完整時段共核對 1,393 筆 PoE1 及 882 筆 PoE2 的直接 C／D 行情。全窗口分別觀察到 1,372 與 3,820 次「相鄰小時絕對價變至少 50%、較小一側成交量最多 5 件」的案例。最新小時相對量至少 5 倍的直接行情分別有 117 與 46 筆。門檻只用於診斷樣本。介面在低量直接成交的明細提示均價易波動。

來源的 22 小時連續。重播確認有交易對明確零成交與單一交易對未回報，並在暫存 SQLite 隔離一個真實時段，核對缺檔與恢復後的歷史值。此封存未滿 24 小時，長區間比較在本次重播如實顯示缺值。7 天視窗、跨遊戲及聯盟隔離仍由回歸測試覆蓋。[真實封存](https://github.com/t1542869-sys/poe-market/tree/a07f61a/market)

## P2 三角路徑驗證

路徑明細逐段顯示可支持的理論本金容量。建議篩選本金上限為瓶頸除以倍數後向下取整。可按需查看所選路徑截至該小時的前 24 小時，逐小時重算收益率及瓶頸，區分零成交、交易對未回報與缺檔，並標示單次、重複或連續達標。回看的是目前選定路徑，並非在每個歷史時間點盲選策略的績效。

以 `python3 -m market_tools.verify_archive --market <封存目錄> --arbitrage` 獨立重算最後 3 個小時的 45 條路徑和逐時歷史。PoE1 通過 27 條，涵蓋 Covens、Hardcore Covens 與 Standard。PoE2 通過 18 條，涵蓋 Forbidden Rites、Runes of Aldur。封存重播含 44 小時雙代資料及量價檢查，Linux 5.30 秒、CPU 約 4.85 秒、峰值 RSS 74,564 KiB，含測試程式及兩代資料。路徑階段各用 0.47 及 0.40 秒。收益是歷史理論值。

封存各代分別有 39,315／37,486 筆交易對含最高最低比率及庫存欄位。這些聚合只適合描述該小時歷史條件，無法還原當前訂單簿、連續可成交價或同一瞬間三段的深度。參考工具的路徑分段與整數試算值得保留。供給深度仍以本工具的歷史瓶頸與遊戲內手填報價分開呈現。[Divine Tendies](https://www.divinetendies.com/dashboard) · [PoE2 Market Arbitrage Desk](https://github.com/Ifan24/poe2-market-arbitrage-desk) · [lilmarket](https://poe2.lilmarket.io/arbitrage/) · [GGG 欄位](https://www.pathofexile.com/developer/docs/reference#currencyexchange)

## P3 流派資料來源

| 工具或來源 | 已核對的能力及資料界線 |
| --- | --- |
| poe.ninja | 網站可查看玩家樣本的昇華、技能、裝備等分布。API 文件只允許對外的 economy 路由。builds、profiles、角色與 PoB 路由列為內部，網站更新頻率不等同第三方可用配額。沿用已配置的 economy 估價，沒有接入樣本端點。[API](https://poe.ninja/docs/api) |
| poe2scout | OpenAPI 有按遊戲與聯盟區隔的幣值、交易對、物品、傳奇及價格歷史。未找到玩家、技能或角色使用率端點，也未核實符合本案的資料留存、再分發授權或正式請求配額。現有 GGG 歷史足以重播本輪行情，未增來源。[OpenAPI](https://api.poe2scout.com/swagger/index.html) · [專案](https://github.com/poe2scout/poe2scout) |
| PoB Price Checker | 可把玩家交付的 PoB／建置連結轉成裝備查價條件，並使用交易搜尋。它描述單一建置與查價，不提供兩代採用率或樣本分母。GGG 開發者清單沒有對應本案的自動 Trade 查價 API。[專案](https://github.com/ring9zzzz/pob-price-checker) · [GGG API](https://www.pathofexile.com/developer/docs/reference) |
| Xiletrade | 從使用者選定的道具辨識屬性、變體並查價。這類逐件資料沒有玩家母體、重複樣本控制或長期採用率。[專案](https://github.com/maxensas/xiletrade) |
| Path of Building | 由建置匯出取得技能、昇華、裝備、串聯與部分物品屬性。個別玩家授權匯出可作證據，仍需群組與觀測日期才能比較採用率。[PoE1](https://github.com/PathOfBuildingCommunity/PathOfBuilding) · [PoE2](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2) |
| poe2-build-mcp | 在本機使用 PoB 計算，通貨與傳奇價格來自 poe2scout，昇華熱度來自 poe.ninja。上游 builds 端點的使用限制依 poe.ninja 政策。[工具說明](https://github.com/MaxWilk/poe2-build-mcp#tools) · [poe.ninja API 政策](https://poe.ninja/docs/api) |
| PoE2 Forge | `etancik/poe2-forge` 使用本機 PoB2 計算與雜湊驗證的 PoE2 天賦樹資料，進行流派檢查及天賦樹規劃，另附估算單一流派造價的技能。未找到可用於兩代全體玩家採用率的歷史來源。[專案說明](https://github.com/etancik/poe2-forge) |

沿用合法樣本匯入、授權收件匣、Build Radar 與攻略證據。既有採用率保存遊戲、聯盟、版本、樣本群、觀測時間、分母及來源；有歷史同群樣本才能算百分點變化。沒有足以覆蓋玩家母體、具可再使用授權並明定頻率的來源，暫無全體採用率排程。個別建置提供物品等級、基底或詞綴時可做查價身分參考，缺欄保留未知。

## P4 流派裝備價格與唯讀查詢

Build Radar 可在本機合法攻略中依流派、昇華或技能搜尋。攻略依來源展示基底、詞綴、變體及角色，再分開呈現掛牌小計和明列材料的 GGG 直接成交。材料表顯示觀測時間、較早快取／零成交／缺漏及可比的 24 小時變化。傳奇歷史沿用裝備估價模組的已配置資料。使用率仍按原始授權樣本的群組、分母和日期呈現；未明確關聯至某流派的裝備比例保持未知。

唯讀本機查詢使用 `GET /modules?name=price&realm=poe1&league=...&item=...&coin=C`。支援選用 `as_of`、`source=exchange_trade|listing_estimate`、JSON `variant`、`affixes`、`item_level`、`base` 及 `kind`。結果含精確 ID、遊戲、聯盟、資料時間、來源、口徑與品質。 歷史掛牌估價採截止時間前最後一筆精確變體紀錄，並顯示該筆紀錄時間。資料沒有變化時沿用原觀測時間。缺紀錄或變體已刪除時回傳未知。直接成交查詢只有兩側都確定為零才標記零成交。只讀現有快取，保留將來介接空間。測試確認跨遊戲、跨聯盟、歷史截止與同變體隔離。未有可按基底、物品等級和詞綴階級精確核對的稀有裝備來源，該類查價回傳未知，整套造價仍未估出。

## P5 供需研究與樣本外驗證

保留現有授權關聯、正反證、材料與成交量訊號，以及時間序列複核。介面分開標注成交觀察、待驗證關聯與模型推論，並列市場相對證據觀測時間差。時間差只由可追溯的樣本時戳計算，供比較先後與共同事件；未推定因果關係。

執行 `python3 -m analysis.audit_holdout <封存研究目錄>` 核對已發布的樣本。沿用既有模型時間分割與 1 小時隔離，訓練標籤須在留出樣本之前成熟，當時未取得的結算排除。此次有 88 個合格標籤分散於 18 個遊戲／聯盟／計價／版本／期限群組，單組最多 20 個。需要每組訓練與留出至少各 30 個，18 組均不足，沒有有效樣本外表現可宣稱。另有 8 筆已發布結果為未知。模型既有權重及發布流程維持原狀。[研究封存](https://github.com/t1542869-sys/poe-market/tree/a07f61a/analysis)

## P6 操作與資料狀態

保留既有五頁。切換遊戲或聯盟立即清除舊市場畫面與手動套利結果，資料回應後才重新顯示。雙圖明列共同 UTC 時軸、已確認零成交及缺值數。預設頁若只讀到較早快取會明示待同步；選取的歷史時段仍照選擇呈現。路徑歷史與裝備細節按需展開，沒有加入背景輪詢。

## P7 啟動、同步、安全與效能

- 乾淨本機設定檔的實際程式啟動已驗證兩代 loopback 資料路由、CSP、名稱覆蓋及已移除的私人端點。Windows CI 也執行相同啟動測試，並保留雙擊啟動參數測試。使用者實機環境仍待驗收。
- `python3 -m integration.verify_sync <封存市場目錄>` 以完整的已發布 GGG 檔案重播原同步與補回流程。PoE1 快取 78,630 個方向性資料列，PoE2 74,972。移除兩代最新小時快取後補回，兩側數量及資料列總量一致。再次補回走去重，封存共讀 46 個小時檔，沒有再次向 GGG 採集。
- Chromium 測試使用乾淨本機設定檔與合成交易對驗證五個入口、繁中搜尋、雙側成交、自選、共用時軸、套利明細與歷史、無效篩選、整數手動報價、切換遊戲、攻略搜尋與材料查價。真實價格與路徑的原始數量核對另見 P1、P2。操作測試在使用 Playwright 與 Chromium 的驗收環境執行 `node integration/browser_smoke.cjs`。
- 截止本次核對，兩代公開行情及索引最新完整時段為 2026-12-02 06:00（台北）。07:50 的主工作流為 GitHub 原生 `schedule` 且已成功採集和發布；同日 05:59 原生執行另提交了到期研究。兩次之間逾一小時，最新封存 22 小時連續，未證實能穩定每個整點觸發。這些是現有 main 的運行證據。[07:50 定時紀錄](https://github.com/t1542869-sys/poe-market/actions/runs/46773443168) · [05:59 定時紀錄](https://github.com/t1542869-sys/poe-market/actions/runs/46754908970) · [研究發布](https://github.com/t1542869-sys/poe-market/commit/e14c2d2)
- Linux 的三分鐘 Chromium 待機測試中，本機服務累計 CPU 0.15 秒，約一顆核心的 0.08%，RSS 約 31.0 → 30.8 MiB。合成設定檔磁碟維持 132 KiB，畫面操作發出 37 個 loopback 請求，待機 3 個，瀏覽器無對外請求。兩代 44 小時真實行情重播後，公開 SQLite 快取為 72.9 MiB。以上是該環境實測，跨日穩定性及使用者 Windows 硬體資源仍待長期觀察。
