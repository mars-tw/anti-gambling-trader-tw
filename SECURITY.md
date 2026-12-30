# 安全政策與私人通報

## 如何通報

登入 GitHub，使用本專案的[私人漏洞通報表單](https://github.com/mars-tw/anti-gambling-trader-tw/security/advisories/new)。
也可以從儲存庫的 Security 頁面選擇 **Report a vulnerability**。
請勿把尚未公開的問題或重現材料放在公開 Issue、PR、討論區或社群貼文。

- 請提供版本、作業系統、使用入口、預期與實際結果及影響範圍。優先使用虛構資料和最少必要的去識別化範例。
- 勿附上 API 金鑰、密碼、帳號、原始對帳單、未遮蔽的截圖或完整日誌。若已誤傳有效憑證，請先透過供應商撤銷或更換。
- 僅在有權使用的本機環境進行驗證。請勿接觸他人資料、測試第三方服務、干擾營運或發出真實交易指令。

## 公開協調、署名與權利

維護者透過私人通報討論影響、修補和覆驗。請在公開技術細節、重現材料或測量資料前，
先以書面協調公開時間。在約定時間前，請對這些內容保密，包含預印本、簡報和會議資料。
時間協調僅涉及公開時程，不構成對發表內容的核准，也不會觸發自動發布。

研究人員可提供偏好的署名或要求匿名。專案可在確認後記載具體貢獻，例如通報問題與獨立複測。
**通報、往來、修補、時間協調及致謝均不授予任何額外權利、授權或許可，也不代表維護者同意、核准或背書研究方法、成果、結論或出版物。**
請勿以專案名義對外發言或暗示合作、贊助或背書。本政策不變更本專案的 [MIT 授權](LICENSE)。

## 資料處理與使用邊界

| 入口 | 資料流向與注意事項 |
| --- | --- |
| 本機工作台 | 瀏覽器與桌面版都使用本機服務 `127.0.0.1`。內建示範和匯入檔案分析在本機執行。按「結束本次使用」關閉服務，另行保管已下載的報告與 CSV。 |
| API 資料 | 使用者主動查詢時會連線至所選供應商。公開行情可免金鑰。讀取個人資料需向供應商驗證身分，請只用本人唯讀憑證，停用交易和提領權限。憑證預設只保留在本次程式記憶體，勾選記住後才存入 Windows Credential Manager。 |
| 交易與專案匯出 | 工作台不提供真實下單、改單、撤單或實盤解鎖。從工作台匯出的紙上專案使用 `PaperBroker`。另行產生的 CLI 專案可含券商範本或載入外部圖表資源，執行前須另行檢查配置、網路連線及權限。 |
| 截圖與 OCR | `scan-screenshot` 的文字、文字檔及圖片辨識結果，每次最多 65,536 個字元。超量時整筆拒絕，請依完整交易分段。輸出可含原始文字片段，分享前請逐項遮蔽。 |
| AI 研究 | 工作台產生研究指令。若另把文字、檔案或截圖送到外部 AI，資料會依該服務的設定處理。請先移除交易明細和個人資訊。 |

## English summary

Use [GitHub private vulnerability reporting](https://github.com/mars-tw/anti-gambling-trader-tw/security/advisories/new).
Share only sanitized examples. Keep technical details private until the coordinated time, including in preprints and conference materials.
Coordination concerns timing only. Reports, correspondence, fixes, scheduling and acknowledgment grant no additional rights,
licenses or permissions and imply no agreement with, approval of or endorsement of research findings, conclusions or publications.
The existing MIT license remains unchanged.
