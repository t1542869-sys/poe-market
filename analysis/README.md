# PoE 供需研究

預設由 GGG 已發布的通貨交易所行情與透明規則執行，不呼叫 AI API。研究優先度描述可供追查的異動。以同代、聯盟、同交易對的 4 小時成交變動及近 24 小時量能基準給出保守排序。缺少行情、低量、過期或樣本不足時硬性降級。機制及因果未知時列為待研究，保留反證與觀察事項。可輸入已獲合法再發布許可的玩家採用或攻略聚合，未許可的影片、掛單或私人資料不進 Git。

## GitHub 資料契約

1. 讀 `analysis/manifest.json`，並開啟 `analysis/latest/poe1/index.json`。已發布的 PoE2 研究保留為歷史存檔。
2. 每筆摘要的 `path` 對到未壓縮的事件 JSON。道具保留 GGG 原始 ID，時間為 UTC 秒，計價幣用 `quote_id`，`null` 表示未知。兩側成交量用 `units.item`、`units.quote`。
3. `source_refs` 指到固定提交中的小時檔並附 SHA-256，`source_snapshot` 連到共用的行情參考集合。索引、事件、來源分別存一份，可用 GitHub Connector 依路徑讀取。
4. 事件 ID 包含遊戲、聯盟、交易對、as-of 與模型版本。同事件不覆寫。支援 `analysis/view.html` 開啟整個 analysis 資料夾，僅在使用者選擇事件時讀明細。

本分支包含由 2026-12-01 03:00 UTC 真實行情產生的索引和事件。可循 PoE1 索引任一 `path` 追到 `market/poe1/1796094000.json.gz`。樣本數仍少，分析及時點可查，尚未證明任何預測準確率。

## 模型與限制

- `python3 -m analysis.engine --source-commit <SHA>` 可重跑。工作流程定義每 3 小時，PR 執行測試。真實排程須於獲准合併後觀察。
- `python3 -m analysis.operations backtest <series.json>` 基於同源成熟觀測，資料需提供 `realm,league,item_id,quote_id,hour,published_at,source_type,price`。可比較持平基準及回測覆蓋率。沒有足夠成熟觀測時保持冷啟動。
- `analysis.operations weights` 分同代、賽季、補丁與期限，時間驗證及隔離重疊目標後才接受候選。候選尚未自動替換已發布模型。未觀測到的採用率、掛單量、相關材料指標保持未知。
- `analysis.operations alerts` 僅依本機設定顯示事件，含健康、範圍、持續性、去重、冷卻與上限閘門。未啟用為零通知，不接外部通知服務；完整的六類當季自動校準仍需足量同口徑來源。
- `analysis/provider.py` 是預設關閉的可選提供者契約。模型、成本、身份與外部來源配置須另行授權，註解與原報告分開。預設生成流程無供應商呼叫。

`python3 -m analysis.pipeline --source-commit <SHA>` 為 POE1 正式 3 小時入口。每次先結算已到期的同源觀測，當日有足量樣本才依時間切分、隔離重疊目標，並與現行模型和持平基準比較。聯盟、計價幣、版本、期限分別發布。新樣本在啟用後若持續比回退模型差，記錄及啟用回退權重。觀測不足維持冷啟動。小型 `health.json` 連到各權重版本，事件保留當時使用的權重。

`analysis/approved/` 接受事先核准再發布且具 `available_at` 的第 1 版聚合證據。攻略、採用及掛單的資料類型分開。公開排程不載入私人估價、YouTube 原始資料或私人倉庫。具關聯證據時列出候選需求、供給、製作或替代原因及反證；證據不足保留待研究。成熟的真正回測仍須累積。
