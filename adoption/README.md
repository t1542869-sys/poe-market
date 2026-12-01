# 玩家流派採用率

維持同遊戲、聯盟、模式、補丁、採樣口徑及來源的比較。使用具備合法使用權的樣本，不要求帳號或私人角色資料，原始角色或 PoB 僅用於本機匯入及去重。

例如在本機執行 `python3 -m adoption.catalog --db /tmp/poe-adoption.sqlite3 import sample.json`。再執行 `python3 -m adoption.catalog --db /tmp/poe-adoption.sqlite3 report poe1 League > report.json`，用瀏覽器開啟 `adoption/view.html` 並載入報告。

匯入檔使用 UTF-8 JSON。最小示例是模擬資料，請換成實際合法樣本。

```json
{
  "realm": "poe1", "league": "League", "mode": "trade", "patch": "v1",
  "cohort": "同一採樣規則", "source": "https://example.org/samples", "observed_at": 1796094000,
  "denominator": 100,
  "features": [{"id":"example-ring","kind":"rare","count":20,"slot":"ring","base":"Example",
    "variant":"corrupted","role":"optional","affixes":[{"id":"life","min":50,"max":70,"type":"random"}]}]
}
```

可以用 `players` 取代聚合樣本。每筆包含僅用於本次去重的匿名 `sample_id`、`features` 或合法提供的 `pob`。PoB 目前讀取匯出中明確存在的昇華和寶石，其餘道具及詞綴由樣本附註。相同觀測無須重複寫入。6／24／168 小時無對應資料時留為未知。提供 `material` 可用正式市場 ID 關聯 P4，採用仍屬需求代理。

只有明確允許再發布的聚合設定 `public_aggregation_allowed` 才能匯出 `--public`。API 或站方授權可用後才啟用 6 小時取樣。此模組未呼叫 poe.ninja builds/profiles；正式自動來源尚未接通。
