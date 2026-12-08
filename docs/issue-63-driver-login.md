# Issue #63 司機專屬登入

- 新 QR 指向固定的 `/driver/<public_id>`。識別碼只用來定位司機。原先未撤銷的 QR 導向同一位司機的 PIN 頁，撤銷的舊 QR 不再接受。舊裝置紀錄保留查閱。舊裝置已被撤銷時，相關既有 session 不可使用。
- 四碼 PIN（包含前導零）繼續可用，新增或重設也可使用四碼。既有 PIN 和雜湊原樣保留。管理者明確設定的 PIN 使用 600,000 回合 PBKDF2-SHA256，常見弱 PIN 會有提醒。不得批次重設或公開 PIN。
- Session 最長 12 小時，使用 32 隨機位元組、伺服器雜湊、HttpOnly 和 SameSite=Strict cookie，正式環境使用 HTTPS 與 Secure cookie。停用、重設 PIN、撤銷與登出皆由伺服器使 session 失效。現存有效的舊 session 可依原有效期使用。新瀏覽器須輸入 PIN 取得自己的 session，各 session 不依賴 IP 或瀏覽器識別。
- 帳號在 15 分鐘內第 5 次失敗時，從當次失敗開始冷卻 15 分鐘。各可信來源每 15 分鐘最多 30 次；Render 未確認來源標頭前使用共用來源桶，每 15 分鐘最多 120 次。不同來源對同一帳號的失敗會合併。頻繁錯誤可能造成惡意鎖號，管理者可在核對司機身分後按「解除登入冷卻」，只解除該帳號冷卻，來源上限、PIN 與其他登入狀態維持原樣。登入及管理操作有稽核，資料庫不記錄明文 PIN 或 session token。
- 已以兩個正式主機名稱的合成 HTTP 請求驗證，預設模式下偽造 `CF-Connecting-IP` 和 `X-Forwarded-For` 不會避開共用上限。這項測試驗證應用程式行為。正式 ingress 是否覆寫仍須在有授權的測試部署用同配置驗證兩條入口，再決定是否啟用 `DRIVER_RENDER_TRUST_CF_IP=1`。在此之前保留保守共用桶。試行時應量測共用出口的登入尖峰與誤鎖情況。
- Chromium 手機設定、桌機及 Playwright WebKit 測試覆蓋舊網址導向、PIN 登入、清除 Web Storage／cookie、重開與登出。實地驗收需使用 Android Chrome、Samsung Internet、Edge、iPhone Safari、桌面捷徑與無痕模式，實際掃描既有 QR，並驗證不同位置的連線與 12 小時到期後重新登入。

## 正式 schema-only 上線與回復

1. 取得合併、資料庫 DDL 與部署核准。確認正式 PostgreSQL 的可用備份並在隔離還原副本驗證，保留目前 Render Live 的提交 SHA。記錄配送、歷史簽收、司機與舊 QR 的唯讀基準。
2. 先在還原副本，後在獲准的正式維護流程，以目標版本和正式連線執行 `python -c "from app.main import init_db; init_db()"`。只新增登入識別／限速表及索引；不得呼叫 demo seed、reset 或改寫正式 PIN。Schema 初始化由交易封裝，失敗應停止部署並檢查錯誤。
3. 確認 schema 存在且歷史基準一致後，再部署程式。檢查健康端點，以獲准的測試帳號驗證兩條入口、登入、安全 cookie、舊 QR、停用與撤銷。
4. 若新程式需回復，重新部署前一版並重跑健康檢查。新增表留存供稽核；不需降版 schema 或還原歷史資料。若發現資料意外變動，停止後續寫入並另行核准備份還原。回復至舊版本會重新引入舊 QR 登入語意，應明確通知並視風險撤銷相關登入。
