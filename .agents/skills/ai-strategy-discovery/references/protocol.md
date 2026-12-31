# 研究契約（protocol）

本檔是 `ai-strategy-discovery` 的執行契約：欄位怎麼填、預算怎麼宣告、什麼才算過關。
產物寫在使用者**選定的研究工作區**；只存精簡設定／雜湊／指標／拒絕理由，**不存**原始帳戶明細、憑證或可識別個資。

> **範例值的性質（適用本檔以下全部範例）**
> 本檔所有範例裡的本金、日期、風險百分比、試次數、雜湊片段、門檻、結果與策略卡內容，**全部是合成示意值**：不是使用者資料、不是實際績效、也不是預設值。
> **禁止**把任何範例數字當成真實證據或預設驗收門檻照抄。凡與情境相關的值（門檻、最低樣本、風險上限、成本）都必須附上來源或理由；未解析的 `<欄位>` 必須在執行與過閘**之前**補齊。
> 搜尋預算範例（`max_*`）只是**可配置上限**，不是獲利標準。

## 0. 不可顛倒的順序

`profile` → `run_plan`（預算 + 驗收門檻，凍結）→ 搜尋與試次帳本 → **一次**最終測試 → 策略卡 + 狀態。
指標、門檻、成本模型都在看到任何結果**之前**定案；事後才挑門檻一律作廢。

## 1. profile.json（使用者情境；問不到就 `unknown`）

```json
{
  "profile_id": "p-20261103-01",
  "markets": ["tw_equity_etf", "us_equity_etf", "crypto_spot"],
  "settlement_currency": "TWD",
  "research_capital": 300000,
  "loss_comfort": { "kind": "max_drawdown_pct", "value": 15, "source": "user_stated" },
  "horizon": "swing_days_to_weeks",
  "attention": "once_per_evening",
  "restrictions": ["spot_cash_only", "long_only", "no_leverage"],
  "mode": "guided",
  "unknown_fields": [],
  "personalization": "tailored_to_stated_assumptions",
  "capital_source_flag": "not_borrowed_not_essential"
}
```

- `research_capital`／`loss_comfort` **只能**來自使用者原話，**禁止**推測或補值。
- 任一欄 `unknown` → `personalization: "generic_public_research"`，不得做部位大小或適合性主張。
- `capital_source_flag` 若為借款／生活必需 → 全程最高 `RESEARCH_ONLY`，不產出實盤計畫。
- `loss_comfort` 是研究假設，**不是**保證回撤上限。

## 2. run_plan.json（搜尋前凍結，含驗收條件）

```json
{
  "run_id": "rp-20261103-01",
  "profile_ref": "p-20261103-01",
  "frozen_at": "2026-11-03T10:12:00+08:00",
  "hypothesis_sources": [
    { "title": "<來源標題>", "url": "<URL>", "retrieved_at": "2026-11-03T09:40:00+08:00" }
  ],
  "budgets": {
    "max_candidates": 12,
    "max_param_points_per_candidate": 8,
    "universe_size": 30,
    "date_range": { "start": "2014-01-01", "end": "2026-06-30" },
    "max_data_requests": 200,
    "max_compute_minutes": 30
  },
  "prior_searches": { "sessions": 2, "variants_counted": 61, "failures_counted": 58 },
  "splits": {
    "warmup": "2014-01-01/2014-12-31 (僅供指標上下文，不計績效)",
    "development": "2015-01-01/2021-12-31",
    "validation": "2022-01-01/2024-12-31",
    "final_holdout": "2025-01-01/2026-06-30 (未觸碰)",
    "embargo_bars": 10,
    "boundary_rule": "每段的結果必須在該段內完整可觀察；需要後段才能定案的重疊交易與標籤一律 purge，不以後段價格補結算"
  },
  "costs": {
    "source": "<官方費率頁／券商公告>",
    "as_of": "2026-10-31",
    "fees_bps": null,
    "tax_bps": null,
    "slippage_model": "spread_half_plus_impact",
    "assumption_if_missing": "明示保守假設並做壓力測試；禁止預設為零"
  },
  "acceptance": {
    "primary_metric": "<預先指定的主要驗證指標>",
    "threshold": "<依該市場／頻率／樣本情境設定的值>",
    "threshold_rationale": "<為何這個值對此情境有意義>",
    "min_information": { "min_trades": 40, "min_effective_n": 12, "min_distinct_regimes": 2 },
    "risk_limit": "<預先宣告的風險上限>",
    "baseline_must_beat": ["cash", "buy_and_hold_same_cost_and_exposure"],
    "cost_stress": "成本／滑價 ×2 仍須通過"
  },
  "multiplicity": {
    "method": "block_bootstrap_base_test + Holm",
    "block_length_rule": "<依自相關結構說明>",
    "hypothesis_unit": "<一個假設的單位：單一標的各算一個，或預先宣告的投組整體算一個>",
    "declared_tests": null,
    "declared_tests_status": "unresolved：待校正家族列舉完成才可填入",
    "family_must_enumerate": ["candidates", "param_points", "symbols", "markets", "timeframes", "cost_variants", "prior_related_attempts"],
    "note": "相關搜尋禁用逐筆交易獨立 p 值；輸入或假設不足時不硬報 DSR／PBO"
  },
  "stop_rules": ["預算用盡", "無合格候選", "資料／引擎缺口", "使用者撤回授權"]
}
```

- `max_*` 可配置為小型預設，但那是**搜尋規模**上限，**不是**獲利門檻。
- `prior_searches` 跨工作階段**累計**：續跑同一條線時把先前變體與失敗全部帶入計數，**禁止**暗中歸零或換檔名重算。
- 固定輸入：每個資料集存 `data_hash`、列數、時間範圍、`retrieved_at`，之後比對不符就視為新資料集。
- 把「贏過買進持有」拆成兩個可回讀數字。日均超額是每天策略淨報酬減同日同成本基準淨報酬後取平均；累計差額是同期間兩者各自的期末資金除以起始資金後相減。缺價格、天數不齊、幣別不同或本金不同時，先列比較限制。按專案原先的主要統計量做檢定，兩項方向不一致時要明示，不能事後改用較有利的數字。
- 對使用加一修正的重抽樣，最小原始 p 值是 `1 / (抽樣次數 + 1)`。先檢查它能否達到第一順位的 Holm 門檻，再凍結抽樣數。不要因為嘗試次數多而刪掉過往失敗。

**邊界規則（`boundary_rule`）的實質要求**

- 每一段（development／validation／final holdout）的結果必須**在該段內完整可觀察**。凡是要等到後段才能確定出場、報酬或標籤的重疊交易，一律 purge，不得保留在前段。
- **不得**用後段的 K 棒或事件來結算前段部位、計算前段指標或補任何缺口；前段績效裡不能含有任何只有後段才知道的資訊。
- 預先宣告的 `embargo_bars` 與暖身段**只能**降低邊界附近的資訊污染，**不能**授權跨邊界的結果洩漏——宣告過不等於合法。

**校正家族（`multiplicity`）的實質要求**

- 先定義 `hypothesis_unit`：「一個假設」是單一標的各算一個，還是預先宣告的投組整體算一個。事後改單位等於製造有利計數。
- 家族必須列舉**所有影響選取**的項目：候選規則、參數點、標的、市場、時間框架、成本／滑價變體，以及先前相關嘗試。`12 × 8 = 96` 只是其中兩個維度的乘積，**不代表**家族完整，因此 `declared_tests` 在列舉完成前維持 `null`／unresolved。
- `prior_searches` 的彙總次數**不足以**宣稱 Holm 校正有效：Holm 需要每一檢定的個別記錄（規則／參數／資料版本／檢定統計量）。缺這些記錄 → **不得**宣稱已校正顯著性，也**不得**晉升 `PAPER_CANDIDATE`。
- 有理由採用的替代方法（選取感知檢定、以**估計**試驗數為輸入者）可用估計值，但要標明那是估計假設、估法與成立條件，**不可**與可數的實際檢定數混為一談。

## 3. trials.jsonl（每試次一行，成功與失敗都要留）

```json
{"trial": 37, "run_id": "rp-20261103-01", "candidate": "donchian_breakout_long", "params_hash": "sha256:9f2c…", "rules_hash": "sha256:7d10…", "data_hash": "sha256:41ab…", "segment": "validation", "market": "tw_equity_etf", "currency": "TWD", "n_trades": 41, "effective_n": 11, "metrics": {"excess_vs_buy_and_hold": -0.021, "max_drawdown": 0.27}, "cost_stress_pass": false, "status": "REJECTED", "reject_reason": "成本×2 後超額報酬中位數 ≤ 0；有效樣本低於 min_effective_n"}
```

拒絕理由寫**具體失敗條件**，不寫「表現不佳」。帳本不得刪行；改版就新增 `rules_hash` 另計。

## 4. 資料與真實性（缺一項就降級）

- 出處、`retrieved_at`、時區／交易曆、完整時間範圍；標的歷史含**已下市／已下架**者（否則倖存者偏誤要寫進限制）。
- 調整價 vs 原始價、公司行動（配息、分割、換股）、計價幣別與單位。
- 缺漏／重複／亂序／未收盤 K 棒處理規則；OHLC 合理性檢查（`low ≤ open,close ≤ high`、非負量、跳空標記）。
- 只用**決策當時可得**的資訊；成交最早落在下一個現實可交易事件（next-bar 或之後）。
- 跳空、漲跌幅限制、暫停交易、買賣價差、參與率上限；資金有限，**不得**出現未支援的槓桿或負現金。
- 費用與稅負依**官方來源 + 日期**；查不到就明示假設並做壓力測試，**禁止**預設為零。
- **禁止**跨幣別靜默合併；每個市場獨立 profile 與結果。

### 股息與剔除驗證

1. **先區分兩個問題。** 相同選股訊號下比較股息再投入與留現金，只量到現金使用方式造成的差異。要判斷選股貢獻，新研究要另加同樣可再投入的被動基準，並保留原買進持有與雙倍成本門檻。缺少這項對照就標示無法分離複利、曝險與選股效果。
2. **核對當時能取得的資料。** 除息形成應收，確認發放後才按凍結的可用時間投入。期間末未賣完按帳面估值揭露股數與占淨值比例，不列完整交易。股利及零碎股款缺資料不得填零。說明各歷史名單的日期、原始和可用檔數、下市與缺件處理。固定快照子樣本仍有倖存者偏差，共用股票或時間的測試不得當成獨立複現。
3. **先定義集中度的分母。** 各成本逐股核對含股息、費稅及期末持股的淨損益，加總須對回淨值變動。單股正獲利占比用該股正獲利除以全部正獲利之和，虧損仍列入總損益。無正獲利時占比不適用。另算逐股相對持有的超額貢獻，兩者第一名可能不同。集中度上限只沿用有事前依據的設定。
4. **剔除要重新模擬。** 正常與雙倍成本分別辨識最大獲利股和最大超額貢獻股，取聯集核對。從原池、事件和基準同時移除，固定期間、本金、持股檔數和成本，重算排名、成交與清算。不得直接從報酬扣掉一檔的損益。宣稱逐檔穩健須涵蓋每個原始成分。缺試驗或身分對不上時，停止該結論。
5. **分開報告各道條件。** 兩種成本都至少 20 趟、淨利為正、日均與累計都勝同成本持有，才算本專案的報酬與趟數達標。重要個股剔除後仍須另核對回撤、累積校正、同家族參數、資料與執行限制。通過部分條件不能開保留期。對照、失敗和剔除試驗全部保留在累積校正帳本。

## 5. 統計防線

1. 時序切分：development / validation / **未觸碰** final holdout；暖身段只供上下文。
2. 重疊訊號與未平倉部位做 embargo／purge，邊界處理**預先**宣告；每段結果須在該段內可觀察，預先宣告的 embargo 與暖身**不能**正當化跨邊界的結果洩漏。
3. 最終評估前凍結規則、程式、成本、指標、門檻；只跑**一次**。
4. 不得用最終結果回頭挑選、過濾或微調；最終測試後再調參 = **該 holdout 已消耗**，需真正未見的新資料（改切點、改檔名、重新取樣同期間都不算）。
5. AI 記憶與公開歷史裡出現過的資料，**可能本來就不是未見資料**；真正的前瞻紙上蒐集是另一回事，兩者不可互換。
6. 多重比較與序列相依在搜尋前宣告並照宣告執行（例如 block bootstrap 基礎檢定 + Holm，或有理由的選取感知方法）。
7. 沒有萬用的 Sharpe／勝率／最低交易次數魔術門檻；門檻要有情境理由。
8. 必報：不確定性區間、有效樣本限制、鄰近參數區域是否同樣可行、不同市場／期間穩健性、成本壓力結果。
9. 合成資料與噪音對照**只**用來查過擬合與引擎正確性，**永不**讓策略取得任何通過標籤。
10. 引擎在使用前先過手算向量：next-bar 進場、費用滑價、無前瞻、現金與部位守恆。

### 方法論參考（假設有限，不保證）

- Deflated Sharpe Ratio：<https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf>
- Backtest overfitting / PBO：<https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf>

兩者都建立在自身的分布與試驗次數假設上（例如試驗數可數、報酬結構可建模）。只有在試驗計數與輸入誠實完整時才引用其數字；假設不成立就說明無法計算，**不要**生成好看的代用值。通過任何統計檢定**不等於**未來有優勢。

## 6. 策略卡（給使用者的白話交付）

```markdown
# 候選策略卡：Donchian 突破（只做多，台股 ETF）
- 狀態：INSUFFICIENT_EVIDENCE（證據不足）
- 客製程度：依你提供的假設客製（台幣 / 研究本金 / 15% 舒適上限）
- 白話規則：收盤價突破過去 N 日最高點，隔天開盤買；跌破 M 日最低點，隔天開盤賣。只用現金、不借錢、一次只持有少數標的。
- 為什麼沒過：成本加倍測試後優勢消失；有效樣本 11 < 預先要求 12。
- 跟最單純做法比：扣同樣成本後未勝過買進持有。
- 風險話術校正：15% 是你的舒適度，不是上限；跳空可能一次虧更多。
- 證據路徑：research/rp-20261103-01/run_plan.json、trials.jsonl、report/validation.md
- 資料版本：data_hash sha256:41ab…（2014-01-01/2026-06-30，TWSE 曆法，Asia/Taipei）
```

晉升到 `PAPER_CANDIDATE` 需要：每道預註冊閘門都有**實際執行輸出**、版本化／雜湊固定的輸入資料、完整可追溯的結果與拒絕理由帳本。缺執行紀錄、缺資料版本或缺任一預註冊結果 → 不得晉升。

## 7. 前瞻紙上監控（僅在進入 `FORWARD_PAPER` 時）

- 依策略頻率與檢定力**預先**宣告觀察期與資訊目標（例如需要多少獨立訊號），**不是**萬用「30 天」；時鐘不可偽造或加速。
- 只計入凍結版本與凍結時點**之後**的觀察；動作不可事後修改；不下任何帳戶委託。歷史重播不是前瞻紙上。
- 定期核對預期成交價／成本與觀察到的紙上結果，差異過大先查引擎與成本模型。
- 改版重啟相關證據，但**保留**失敗歷史；監控／停止／選取校正用於重複檢核，不是每天重算 p 值撿好看的。
- 呼叫本技能**不會**建立常駐工作或訂閱；僅在使用者明確授權時使用其既有排程機制。
- 研究結束：關閉自己開的程序、清理自有暫存，保留精簡形式證據與可重用設定。
