# GGG 交易所行情索引

執行 `python3 -m market_tools.hourly --out /tmp/poe-index` 以本地或受控雲端的 `market/` 產生索引。可用 `--market` 選來源，不需要客戶端複製整個公開儲存庫。開啟 `market_tools/view.html`，選入欲檢查的逐時 JSON.gz。瀏覽器按需解壓，工作流程只保存壓縮版。索引雲端工作流程規格為每小時，PR 上只跑測試。

分類以原始 ID 中明確的命運卡、精髓、碎片、寶石等規則表示；未識別項保留原始 ID。品項涵蓋獨立於是否有 C 或 D 的直接交易對。如需多對換幣，須另外記錄換算路徑，這個版本顯示直接交易對。低量或缺乏時序樣本時顯示資料不足。基準使用前 24 小時同一交易對的成交數量中位數；真實零量和缺檔分開。未假設開收盤價、實際出貨深度或因果關係。

poe.ninja 僅能在單一中介程序透過 `python3 -m market_tools.ninja poe1 <league-id> UniqueWeapon --private-cache /tmp/ninja.json` 讀取公開 economy。PoE2 傳奇武器分類為 `UniqueWeapons`。具備逐範圍快取、ETag、每小時保護及失敗退避。其價格及掛單代理獨立載入估價區域。上線長期再發布前需確認使用條款；Git 歷史不保存這些估價。正式 GGG 裝備掛單的 confidential client 尚不可用。
