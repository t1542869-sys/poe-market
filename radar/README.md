# Build Radar

開啟 `radar/view.html` 並載入本機匯出的 JSON。以 `python3 -m radar.monitor --db /tmp/poe-radar.sqlite3` 查看待設定狀態。使用 `--channels` 提供有 `id,name,realm,enabled` 的頻道陣列，`--min-views` 可限制原始累計觀看數。內附兩個由需求提供的 ID，正式同步前透過官方 channels.list 驗證及取得 uploads playlist。API key 由程序環境提供。使用取得授權後的單一私人執行處每三小時執行 `--poll`，同一 SQLite 保留觀測狀態及冷卻時間，格式錯誤和 API 拒絕可個別診斷。未啟用全站搜尋。

原始影片觀測只使用 6 小時視窗，原始觀看數保存在有 TTL 的私人 SQLite，查詢／同步會清除超過 30 日的資料。營運端仍需設定持續清理與刪除流程。保存最新一次原始觀測，不計算觀看增速或市場需求分數。沒有合法來源時，影片內容保持未知。期內沒有公開資料不得推論無活動。

合法攻略可提供帶 `id,realm,league,patch,observed_at,source_url,evidence,build,claims` 的 JSON。道具聲明帶 `id,kind,role,evidence`，可補 `variant,slot,base,affixes,confidence`。 `--guide` 匯入，僅明確標記可再利用的聚合透過 `--public-guides` 匯出。搭配 `--market-series` 可接受由市場匯出的同代、聯盟、同時段交易或估價列，產生事件前後 1／4／6／24 小時的對照，保留缺值。輸出特徵與 API 原始影片分開。

目前未配置 YouTube key、實際定時執行環境、額外頻道許可或進階衍生指標許可。其他論壇、攻略和討論由合法人工匯入。
