# 凱基 SuperPy 台股唯讀研究

凱基使用者可在「API 資料」頁查詢已實現損益與對帳差額、帳戶持倉、會話成交回報和歷史還原日 K。瀏覽器與桌面視窗共用工作台。從 Python 安裝版使用此功能。

```bash
pip install -e ".[kgi]"
python -m core.ui
```

選配安裝固定使用 `kgisuperpy 2.1.4`，請先完成凱基的開戶、API 申請與憑證前置設定。工作台使用凱基登入身分證字號及密碼登入正式環境，憑證由使用者依凱基流程管理。工作台只使用官方查詢介面。

- [前置準備](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/prefix)
- [登入](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/inAccount)
- [設定證券帳號](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/setTransaction)

## 查詢與核對

1. 在「API 資料」點「查凱基歷史損益／對帳」，或手動選「凱基 SuperPy 台股」查看其他資料。輸入身分證字號與密碼後，先按「設定本次凱基登入資料」。登入資料只保留在本次程式記憶體。每次查詢由獨立程序登入正式環境執行唯讀查詢，並在 SDK 呼叫完成後登出。程序在私人暫存目錄使用從安裝清單複製的 SDK 檔案，查詢結束時清理該目錄。
2. 歷史損益可選台北日期，單次最多 31 個日曆日（含起訖日）。日期留空查最近 31 天。選「凱基會話成交回報」時，工作台讀取當次連線的成交。按「讀取資料」發出查詢。帳務有多個證券帳戶時，會先列出遮罩選項，選定後再按「讀取資料」。
3. 讀取明細和涵蓋狀態，可下載本次查詢的 CSV 或 JSON。帳務 CSV 附來源、區間與核對狀態，JSON 同時保留每日損益與對帳差額。日 K CSV 保留標的、還原價及成交量口徑。帳務匯出含個人交易資料，請依本機資料用途保管。

帳戶尾碼相同時，工作台會在遮罩標籤附上分公司。若分公司和尾碼仍相同，工作台會停止帳務查詢，請改由券商帳務工具核對。

工作台在等待券商時顯示登入、帳戶確認及讀取階段。查詢完成後，表單區會列出收到的筆數及「查看查詢結果」。重開瀏覽器頁面後，同一個仍在運作的工作台可用「查看最近一次凱基查詢」重讀上一筆完成的結果。

| 資料種類 | 來源與口徑 |
| --- | --- |
| 已實現損益 | [`Account.RealizePL`](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/accountRealizePL) 的 `D` 明細。標的留空查所選帳戶，或填代號篩選。以台北交易日期查詢，工作台限制在既有 31 天視窗。 `NETPL` 為券商回報損益，另列成本、稅費、交割金額及自設損益。 |
| 對帳差額 | [`Account.BalanceStatement`](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/accountBalanceStatement) 的 `D` 明細。同一帳戶與區間按交易日、標的與幣別比對 `NETPL` 金額。明細有截斷或格式錯誤時，暫不比對。差額提示供核對，可能來自兩個報表的口徑差異。 |
| 持倉摘要 | [`Account.InventorySum("B")`](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/accountInventorySum) 的券商持倉，單位為股。現股、零股、融資、融券和借券分欄列示。逐列核對證券帳號及分公司。 |
| 會話成交 | [`Account.ExecReport()`](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/accountExecReport) 的會話回報。逐列核對證券帳號及分公司，保留市場成交序號、委託別與券商回報數量。 |
| 歷史還原日 K | [`Data.get`](https://superpy.kgieworld.com.tw/kgipythonapi/guide/tw/getData) 的個股、ETF、大盤還原日資料集。只取查詢日前的交易日。成交量沿用該資料集的口徑。 |

## 使用損益資料

曲線呈現回傳列按幣別分組的累積已實現損益。已回傳的最早、最晚日期只表示實際收到的資料範圍。成功空表和查詢失敗有各自的提示。只有一份報表回傳的金額另行列示，缺列顯示「—」。即使同期間的兩份報表金額相符，仍需另有資料確認完整性與逐筆沖銷。

`D` 明細可能包含券商的當沖彙總。工作台保留彙總列供查閱及匯出，並停用該資料集的逐筆勝率、期望值與交易判定。若已持有完整的逐筆平倉紀錄，可透過工作台原有的「匯入交易紀錄」分析。

## 在紙上專案回放同一份行情

從「API 資料」讀取凱基台股還原日 K 並下載 JSON，在 CLI 或工作台產生對應標的的台股紙上專案。
在產出的專案目錄安裝原有依賴後，將 JSON 路徑交給歷史 runner。

```bash
python main.py --kgi-history "./kgi-daily.json"
```

長區間可將多份匯出以多個 `--kgi-history` 帶入。同一標的的分段資料請在同一台北日期匯出，避免跨日調整基準。重複日 K 相同時會合併。匯出已標記截斷或拒收、價格或量有衝突時會停止。多標的需有一致的交易日序列。執行摘要會顯示實際匯入的日期、根數、來源擷取日期及檔案 SHA-256。回放以還原價及 PaperBroker 的收盤價撮合假設執行，期間完整性仍須自行核對。

## 離線驗證

```bash
python -m pytest tests/test_kgi_data_worker.py tests/test_ui_data_api.py -q
node --test tests/ui_api_state.test.cjs
```

測試以合成券商回報檢查帳戶選擇、資料口徑、對帳差額、空表、失敗及匯出。歷史涵蓋上限、正式環境目前權限與特定日期的實帳回傳，需按帳戶和使用的 SDK 版本核實。
