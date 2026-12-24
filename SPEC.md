# 飯店排班系統 (Hotel Shift Scheduler) — 規格書（現況）

- 系統版本：`1.6.0-beta`（單一來源 `backend/app/version.py`，FastAPI `/health` 與打包 artifact 命名共用）
- 本檔只描述**現況**（對應實際程式碼）。
- 版本演進與歷史見 `RELEASE-NOTES.md`；未實作方向與備選方案見 `ROADMAP.md`。

## 1. 專案概述

排定 A/B/C/M 班次的自動排班系統。D 班（大夜）由另一館負責人排定後手動輸入；
系統依據硬性/軟性約束以 OR-Tools (CP-SAT) 求解最佳班表。

- 部署形式：Portable 桌面應用（瀏覽器介面 + 本機後端）＋ Docker image
  雙軌：Windows 桌面版雙擊啟動 → 自動開瀏覽器 → `http://localhost:8765`；
  Docker 版（`ghcr.io/shcjosh/hotel-scheduler:<版本>`）跑於 Unraid/Tower，
  經 SWAG＋Cloudflare Access 對外。v1.2.1 起 CI 不再產 Linux portable
 （店內幾無 Linux 排班需求，Linux 改走 Docker）
- 資料儲存：與執行檔同層的 `data/scheduler.db`（SQLite），整個資料夾可複製攜帶
- 單一後端同時服務 API 與前端靜態檔（`frontend/dist` mount 於 `/`）

技術棧（實際）：

| 層 | 技術 |
|---|---|
| Backend | Python（CI 用 3.12）/ FastAPI / SQLAlchemy 2.0 / Pydantic 2 / OR-Tools CP-SAT / uvicorn[standard] |
| Frontend | React 19 / TypeScript / Vite 8 / Tailwind CSS 3 / TanStack Query 5 / Zustand 5 / react-router-dom 7 / axios / lucide-react |
| DB | SQLite（檔案式） |
| 打包 | PyInstaller 6（onedir）+ GitHub Actions 雙平台 CI |

## 2. 班次定義

| 班次 | 時間 | 每日人數 | 說明 |
|---|---|---|---|
| A | 07:30–15:30 | 1~2 | 早班，每天必須有人 |
| B | 11:30–19:30 | 0~1 | 中班 |
| C | 15:30–23:30 | 1~2 | 晚班，每天必須有人 |
| D | 23:30–07:30 | 0~1 | 大夜，手動輸入（大夜專職格位），系統不排 |
| M | 09:00–17:00 | 無上限 | 管理職日常班；算上班（H4/S1/S6）但不計入 H1 覆蓋 |
| OFF | — | — | 一般休（含指定休假） |
| SPECIAL | — | — | 請假（特休/事假/病假/自訂假別，見 §7） |
| A1 / C1 / D1 | 同 A/C/D | — | 二館支援班次：帶 tag 員工手動排，計入當日 H1 覆蓋（A1→A、C1→C、D1→D） |

- `ALL_SHIFTS = [A,B,C,D,M,OFF,SPECIAL]`；`WORK_SHIFTS = [A,B,C,D,M]`；
  `COVERAGE_BACKUP_SHIFTS = [A,B,C,D]`（S8 用）；`REST_SHIFTS = [OFF,SPECIAL]`
- **房務 A**：09:00–18:00（含 1 小時用餐），僅 `housekeeping` 角色使用，代碼沿用 `A`，
  與櫃台班表互不干涉（見 §3）
- 前端色盤（`utils/shift.ts`）：A 藍 / B 橙 / C 紫 / D 深藍(白字) / M teal /
  A1 sky / C1 fuchsia / D1 slate(白字) / 休 紅 / 特休 紫紅；指定休假酒紅；
  自訂假別用 `leave_types` 表的自訂色

## 3. 員工角色與排班模式（v1.4.0 脫鉤模型）

v1.4.0 起「身分（`role`）」、「可上班班次（`available_shifts`）」與「排班方式（`scheduling_mode`）」彼此脫鉤：
- **所有本館櫃台人員**皆可自由勾選 `A / B / C / D / M`（納入自動排班），並自由切換「自動排班（`auto`）／手動輸入（`manual`）」。
- 切換身分僅帶入建議預設值，不再鎖死班次或模式（唯 `housekeeping` 房務與帶 `tag` 之二館支援固定為手動）。
- **手動模式（`scheduling_mode=manual`）**：不參與求解器重排（既有格位固定保留、未填日不寫入 `OFF`）、**豁免所有個人規則**（H2~H9/H12 與軟性規則）；其已排之 `A/B/C/D` 仍計入當日 H1 人數覆蓋（非見習之本館手動人員亦計入 H15 見習同行）。
- **畫筆與點格編輯**：本館櫃台每個人皆可手動排 `A / B / C / D / M / OFF / 假別 / 空白`，不阻擋存檔；若自動人員排入未勾選班別，格位檢查與整月驗證顯示 **H7 軟性警告（可略過）**。

| 角色 | role 值 | 預設排班方式 | 預設班次 | 角色專屬邏輯 |
|---|---|---|---|---|
| 一般櫃台 | `general` | `auto` | A/B/C | 無特殊限制；舊資料 `cd_backup` 相容視為一般櫃台（表單不再新增） |
| 大夜專職 | `night` | `manual`（`source=night_input`） | D（偏好 D） | 清空班表時唯獨保留 `night_input`（須由「清空大夜」清除）；大夜規則開關預設全關閉（`ignore_all=true`） |
| 管理職 | `manager` | `auto` | M/A/B/C/D（偏好 M） | S8 權重（-15）鼓勵上 M；受每月店長卡班上限約束；D 班備援次順位；PDF 的 M 班預設留白 |
| PT（兼職） | `pt` | `auto` | A/B/C（禁 D） | 支援自動／手動。自動排班豁免正職休假規則（H2/H3/H9/H12/S6/S9），保留 H4/H5/H8；依 **H16** 設定每週上班天數上下限（跨月週累計上月天數）與 **H7** 星期可上班班次表（`weekday_shifts`）；**S11（-11）少排優先**（優先補人力與避開店長卡班）；不納入 D 班備援、不具帶見習生資格；指定不來日無每月 2 天與連休上限；不寫入 `OFF`（班表留空、PDF 僅顯示上班日與請假，不畫 `/`、`X`） |
| 見習中（獨立勾選） | `is_trainee=1` | 依身分 | 依身分 | v1.5.0-beta 起獨立為勾選狀態（舊 `role='trainee'` 自動轉為 `general + is_trainee=1`），可搭配一般櫃台或 PT 等本館櫃台使用；v1.5.1-beta 起可選填 **見習結束日（`trainee_end_date`＝最後一天見習）**，採逐日判定：含結束日當天受 **H15 見習同行**約束、不具同行資格、不納入 D 班備援，隔天起自動失效並加入有效人力；班表與統計於當月仍有見習天數時顯示「見習／見習至 M/D」，PDF 類別欄依該月是否仍有見習日顯示「見習／PT見習／店長見習／大夜見習」，結束後的月份不再顯示見習標記 |
| 外部支援 | 任意 + `tag` | 完全手動 | A1/C1/D1 | 帶標籤（如「二館」）員工：獨立規則，僅可排 `A1/C1/D1/空`（不可排假別）、豁免個人規則、不進求解／PDF 統計／特休／跨月，支援班次計入當日 H1 下限覆蓋 |
| 房務 | `housekeeping` | 完全手動（畫筆） | A | 固定只上 A（09:00-18:00）／假別（SPECIAL）／休；與櫃台互不干涉：不進求解/驗證/統計/休假/跨月，分群查詢（見 §11）；支援假別，現階段僅特休（SPECIAL）計入週年制/統計（見 §7.1） |

- 員工欄位另含：`nickname`（暱稱，顯示與 PDF 用）、`sort_order`（自訂排序，
  排班表/統計/PDF 依序顯示）、`available_shifts`（JSON；PT 由 `weekday_shifts` 7 天聯集自動同步）、`preferred_shift`、
  `scheduling_mode`（`auto`｜`manual`）、`is_trainee`（是否見習中，布林）、`trainee_end_date`（最後見習日 YYYY-MM-DD，可空；留空＝持續見習）、`weekly_work_days_min` / `weekly_work_days_max`（PT 每週上班天數上下限，可空）、`weekday_shifts`（PT 週一～週日 `"0"~"6"` 可上班班次 JSON，可空）、`resign_date`（最後上班日 YYYY-MM-DD，見 §3.1）、
  `hire_date`（到職日 YYYY-MM-DD，供特休週年制計算，見 §7.1）
- **D 班備援指派鏈**（求解前自動）：所有「`scheduling_mode=auto` 且 `available_shifts` 含 `D`（逐日排除當日仍在見習中者與 PT）」的人員，順位為 **非管理職櫃台 → 管理職 → 無法指派**（避開當日休假／請假／已離職者）；
  無法指派時求解直接失敗並列出該日與原因，UI 可「略過該備援日並重排」

### 3.1 在職期間：到職日（`hire_date`）與離職日（`resign_date`）

- `hire_date` = **到職日**（YYYY-MM-DD，可空）；`resign_date` = **最後上班日**（YYYY-MM-DD，可空；有值 = 已離職）。兩者皆含當天在職；設定時驗證 `resign_date ≥ hire_date`。
- 可見性（`employee_service.visible_in_month_clause`，用於班表/統計/休假/大夜/跨月/特休）：
  到職月 ≤ 查詢月份 ≤ 離職月才顯示（當月到職顯示「到職」徽章；已離職名字反灰 +「離職」徽章）；到職月之前與離職月之後不顯示。
- 單日排班與休假防呆（`is_schedulable_on`）：到職日之前與最後上班日之後禁止手動排班、指定休假、請假與臨時異動；班表頁與休假月曆將非在職格以黑色標示並停用互動。
- 求解（`data_loader`）：到職月之前／離職月之後不納入；月內「月中到職（`hire_start`）」或「月中離職（`resign_cutoff`）」會在模型內將非在職日固定為 OFF（不寫入 `schedule_entries`）、跳過 H2/H3/H4/H12（含依 H2 的 H9；月中到職另跳過 H8；驗證器與 S6 公平性同步排除），缺口照常轉支援請求。
- 統計排除：系統統計報表（`/stats`）、休假摘要／連休計算（`off_day_service`）與 PDF「每人上班／休假統計」（`buildPrintStats`）一律排除到職日之前與離職日之後的所有日期（含殘留紀錄），不計入上班、休假、請假、週末上班與連休。
- 刪除：`DELETE /employees/{id}` 為**真刪**，僅限無任何班表/休假/跨月/大夜規則/
  D 備援紀錄者；否則 400 並提示改用「設離職」。設定 `resign_date` 會把先前
  軟刪除（`is_active=0`）的員工復原為可見，讓歷史班表回來。
- `is_active` 保留為軟刪除欄位（向後相容），新流程不再使用。

## 4. 硬性約束（H1~H17，必須滿足）

實作於 `backend/app/scheduler/constraints/hard.py`。

- **H1 每日覆蓋**：A≥1、C≥1（當日該班已有外部支援 A1/C1 則免）；A≤2、C≤2、B≤1、
  D≤1。M 不計入覆蓋、無上限。設定「無視所有規則」的大夜不計入 D 上限。
- **H2 每週休 2 天**：週一至週日為一週，跨月不重置（首週由 H9 處理）。
  完整週（≥5 天）恰好 2 天 OFF；不完整週最多 2 天。OFF = 一般休 + 指定休；
  請假（SPECIAL）不計入（自動 PT 豁免，改由 H16 約束）。
- **H3 週末休假**：非大夜、非 PT 每人每月週六+週日 OFF 加總**恰好 2**；大夜專職 ≤2。
- **H4 連續上班上限**：任意連續 6 天內至少 1 天 OFF 或 SPECIAL
  （= 最多連續上班 5 天；請假/特休可中斷累計）。
- **H5 班次銜接禁止**（隔 1 天休/特休即可）：C→A、D→A、D→C、D→M。
- **H6 指定休假**：指定休當日固定為 OFF（PT 不來日亦同，且無每月 2 天與連休上限）。
- **H7 可用班次**：自動排班時，非固定格只能排 `(available_shifts - {'D'}) ∪ OFF`（PT 依當日星期查詢 `weekday_shifts` 且一律禁排 `D`；**非 D 班備援日一律禁止自動排 D**，即使有勾選 D 亦僅於 D 班備援日由 H11 指派）。於班表手動改格排入未勾選班別時，不阻擋存檔，格位檢查與整月驗證改以 **H7 軟性警告（可略過）** 呈現；手動排 PT 的 D 班則回報硬性違規並於寫入端擋下；手動模式員工完全豁免。
- **H8 跨月銜接**：載入上月最後 6 天。①上月末日班次 → 本月首日套用 H5；
  ②跨月連續上班視窗（上月尾段無休 → 本月開頭 6 天視窗內至少 1 天休/特休；PT 既有上月連結之空白格視為休）。
- **H9 跨月週**：本月首週 = 上月部分（previous_month_links 的 OFF 天數，最多 6 天）+
  本月部分合計恰好 2 天 OFF（自動 PT 豁免，改由 H16 跨月累計上班天數）。上月部分缺資料時退回 H2 式判斷（不誤加休假）。
  求解失敗診斷（v1.3.1）會檢查「本月可用天數不足」與「指定休假超過應休額度」，
  回報 `h9_cross_month_off` 並建議調整上月最後一週或本月跨月週的休假。
- **H10 一人一天一班**：每人每天恰好 1 個班次（含 OFF）。
- **H11 D 班備援**：備援日被指派者（勾選 D 班之當日非見習、非 PT 非管理職自動人員 → 當日非見習管理職）固定排 D，且當日 C 班由他人（含手動人員）或外部支援遞補
  （館內無人可遞補 C 時，自動支援偵測會產生當日 C 班支援請求並繼續求解）。
- **H12 連休**：正職每人每月 1~2 次「連休」（定義見 §8；自動 PT 豁免）。
- **H13 手動排班固定**：所有 `scheduling_mode=manual` 員工（含大夜專職與手動 PT）在求解模型中固定為班表已輸入值（未輸入日於求解模型內視為 OFF，但不寫回 DB）；其已排之 A/B/C/D 仍計入當日 H1 覆蓋人數。
- **H14 一天最多一個支援請求**：同日（day>0）最多只能有一筆支援請求（A/C 合計）。
  自動偵測缺班（`diagnose_support_needs` / `_coverage_gaps`）以「最小化需要支援的天數」
  為目標，同日 A、C 都缺時只產生一筆、**外部優先 A**（他們比較喜歡上 A 班）；
  另一班（店長等內部人力優先補 C）必須由求解器在日內自行吸收，
  真的排不出就求解失敗並在診斷/驗證中呈現。手動/自動建立請求皆受此限制（同日已有請求 → 擋下）；
  全月請求（day=0）不受限。驗證報告以 H14 列出違規。
- **H15 見習同行**：見習生（自動模式）在見習期間不能單獨卡班（v1.5.1-beta 起依每日見習狀態判定：無 `trainee_end_date` 或該日 `≤ trainee_end_date` 視為見習中，隔天起自動解除）。
  - A 班（07:30–15:30）：同日 A 班至少一位當日非見習且非 PT 人員（上午時段無其他班可重疊）。
  - C 班（15:30–23:30）：同日 C 班至少一位當日非見習且非 PT 人員（晚間時段無其他班可重疊）。
  - B 班（11:30–19:30）：與 A（至 15:30）及 C（15:30 起）重疊，因此同日 A、C
    都要有當日非見習且非 PT 人員；B 班本身仍維持最多 1 人（可以是見習生）。
  - 導師不指定專人：所有當日非見習、非 PT 之本館員工（含一般手動人員，以及已過見習結束日之正職人員）皆可帶；
    見習中人員、PT（可獨立卡班但不能帶見習）、房務、二館支援（tag）都不算同行人員。
  - 因見習生佔名額，A/C 最多 2 人（含見習生）、B 最多 1 人；每個班別每天最多
    一位見習生。
- **H16 PT 每週上班天數限制**（v1.5.0-beta）：自動排班 PT 以週一～週日為一週，滿足 `weekly_work_days_min ≤ 本週上班天數 ≤ weekly_work_days_max`（皆可留空）。
  - 跨月首週（有 `previous_month_links` 時）累計上月同週已上班天數；
  - 若該週因指定不來日／請假／星期不可上班或月中到離職導致可排天數少於下限，下限自動放寬為該週實際可排天數；
  - 月末不完整週先扣除同週落在下月星期可上班日數再計當月必須排滿的下限（例如只上週一～三且月末為週三時，當月該週仍須排滿下限）。
- **H17 七休一**（v1.6.0-beta）：保留 H4（最多連上 5 天）不變，額外要求任意連續 7 天內（含跨月，透過 `previous_month_links` 6 天資料）至少有 **1 天一般休／指定休 `OFF`**；所有請假（特休／事假／病假／公假／自訂假別，`SPECIAL`）皆**不計入**。適用所有自動排班員工（含自動 PT），豁免手動模式與月中到職／離職員工。
- **店長卡班上限（MCAP；非 H 編號）**：每月設定 `manager_backup_cap:{y}:{m}` =
  每位自動排班管理職（店長）可被排 A/C 的格數上限，留空 = 不限制。求解時為硬性上限；
  超過上限的缺口由 solve 流程自動轉為支援請求（見 §13.3）。僅約束求解，
  不列入驗證報告（validator 的 H1~H15）。

**手動模式豁免與大夜規則開關**（`night_rule_overrides` 表，UI 在員工管理編輯表單）：
- **手動模式（`scheduling_mode=manual`）**：求解器、驗證報告、格位即時檢查一律豁免所有個人規則（H2~H9/H12 與軟性規則）。
- **大夜規則開關**（`role=night`）：逐人逐條 H2/H3/H4/H12 開關 + 「無視所有規則」（`rule_name='ALL'`），**v1.4.0 起預設全部關閉（`ignore_all=true`）**；僅在使用者明確取消勾選「無視所有規則」並開啟個別規則時，才於驗證報告／大夜驗證／格位即時檢查中呈現。

## 5. 軟性約束（S1~S3、S5~S13，最大化目標函數）

實作於 `constraints/soft.py`（S4 已於 v1.0.3 移除，編號不遞補）。

| # | 名稱 | 權重 | 內容 |
|---|---|---|---|
| S1 | 避免 5 連續上班 | -10 | 每出現一個連續 5 天上班視窗 |
| S2 | B→A 避免 | -5 | 含跨月（上月末日為 B → 本月首日 A） |
| S3 | C→B 避免 | -5 | 含跨月 |
| S5 | 偏好班次 | +5（PT +2） | 非固定格排到 preferred_shift（PT 僅作選班決勝，不誘發額外排班） |
| S6 | 公平分配 | -3 | 各全職自動排班員工總上班天數 (max-min)（排除手動模式、月中到離職與 PT） |
| S7 | D 備援最小化（已併入 H7） | 0 | v1.4.0 起非備援日已硬性禁止自動排 D，保留統計鍵值向後相容 |
| S8 | 管理職備援最小化 | -15 | 自動排班之 manager 排 A/B/C/D（>S5，確保優先上 M；覆蓋不足仍可備援）；另受 §4 店長卡班上限硬性約束 |
| S9 | 連休 2 次優先 | +8 | 正職每人連休次數（排除 PT）；**跨月公平（K.1 B 級）**：上月連休 <2 次者權重提高為 +14 |
| S10 | 白天班組合 | 見下 | 五六：恰 2A+2C（B=0）+18、恰 1A+1B+1C +15、M 每人 +6；平日：恰 1A+1B+1C +5、白天班 ≥4 人 -10 |
| S11 | PT 少排優先 | -11 | 自動 PT 每上一班扣 11 分：不缺人時不硬排 PT；缺人力（H1）、避免店長卡班（S8 -15 > 11）或五六湊 2A2C（+18 > 11）時優先排 PT |
| S12 | PT 避免上國定假日 | -25 | 自動 PT 排在國定假日每班額外扣 25 分（與 S11 合計 -36，優先於店長卡班 S8 -15 與五六 2A2C +18；仍維持軟性，缺人或卡班上限／PT 最低天數時仍可排入） |
| S13 | 主會日店長優先排 A/M | -25 | 主會日自動管理職（店長）排 `B/C/D/OFF` 每筆扣 25 分（`A`/`M`/`SPECIAL` 請假不扣；結合 S5/S8 優先 `M`、必要時補 `A`、盡量避免休假） |

- 見習生視為全職一般人力，計入 S6 公平分配；**見習期間（當日仍在見習中）不計入 S10 白天班組合**（避免見習生為湊 `1A+1B+1C` 全被排去 B 班，或與 3 位正職同日上班時觸發平日 4 人懲罰），見習結束日隔天起自動重新計入 S10。

## 6. 班次銜接矩陣

| 前日↓ ＼ 今日→ | A | B | C | D | M | 休/特休 |
|---|---|---|---|---|---|---|
| A | ✅ | ✅ | ✅ | — | ✅ | ✅ |
| B | ⚠️(S2) | ✅ | ✅ | — | ✅ | ✅ |
| C | ❌(H5) | ⚠️(S3) | ✅ | — | ✅ | ✅ |
| D | ❌(H5) | ✅ | ❌(H5) | ✅ | ❌(H5) | ✅ |
| M | ✅ | ✅ | ✅ | — | ✅ | ✅ |

- ❌ 硬性禁止（隔 1 天休/特休可）；⚠️ 軟性避免；「—」= 不會出現
  （D 只由大夜專職/備援排，A/B/C/M 班員工不可能接 D；M 不接 D 同理）
- M→任何班、任何班→M 皆無硬性禁止

## 7. 假別規則

- **指定休假**（designated_off_days）：每人每月 ≤2 天（服務層擋 400、
  診斷也會警告）；計入 H2 每週休 2 天、計入 H3 週末限制、計入連休（= OFF）
- **請假類（special_leaves.leave_type）**：內建 `SPECIAL`（特休）、`PERSONAL`（事假）、
  `SICK`（病假）；自訂假別存 `leave_types` 表（名稱 + 背景色/文字色，可刪除——
  當月班表已使用時防呆提示）。排班約束全部同 SPECIAL：
  - 不計入 H2 每週休 2 天（額外休假）
  - 不佔用指定休假 2 天額度
  - 不受 H3 週末限制（可排週六日）
  - 可中斷連續上班（H4 視為休息日）
  - 與 OFF 同段時計入連休段，但**段內至少需 1 天 OFF**（見 §8）
  - 求解時該格固定為 SPECIAL
- 特休/請假在 UI 與一般休以顏色區分；統計報表分項列出各假別天數

### 7.1 特休紀錄（週年制，v1.1.6）

實作於 `backend/app/services/annual_leave_service.py`。

- **週年制**：以到職日為週期。首段為到職 +6 個月 ~ +1 年（3 天），其後為各到職週年日。
  額度依勞基法 §38：滿 1 年 7、滿 2 年 10、滿 3~4 年 14、滿 5~9 年 15、
  滿 10 年起每滿 1 年 +1 日、上限 30。
- **期間**：`period_start` = 到職 +6 個月或各到職週年日；`period_end` = 下一期首日。
  同一日曆月可能跨兩個期間（到職日落在月中時），特休編號各自累計。
- **額度覆寫**：`annual_leave_adjustments.entitlement_override`（NULL = 依勞基法）。
- **已用** = 該期間 `leave_type='SPECIAL'` 的整天特休筆數 + `opening_used_days`
  （系統外/期初已用，可含 0.5）+ 半天等手動紀錄天數。
- **特 N 編號**：該期間內整天特休依日期排序累加，起算值 = `floor(opening_used_days)`；
  半天紀錄不影響編號。班表格位顯示「特 N」，PDF 同步。
- **半天/臨時紀錄**（`annual_leave_manual_entries`）：綁日期、可 0.5 天，
  計入已用但不寫入班表、不影響排班。
- **不阻擋**：額度僅顯示（超用標示），求解器、驗證器、`validate-cell` 完全不涉入。
- 排班表回應另含 `leave_sequence`（整天特休編號）與 `leave_base`（各期間起始序號，
  供前端畫筆暫存時即時累加）。
- **房務**：房務班表亦支援假別（畫筆可標特休/事假/病假/自訂）；只有
  `leave_type='SPECIAL'` 計入特休週年制，其餘假別僅標記。房務的系統外特休
  （期初已用/覆寫額度/半天補登）於房務班表頁的「特休紀錄」面板維護。

## 8. 連休判定（H12 / count_off_blocks）

一段「連續非上班日」（OFF 或 SPECIAL）滿足以下條件才算 **1 次連休**：

- 段長 ≥ 2 天
- 段內**至少含 1 天 OFF**（一般休/指定休）；整段都只有請假（SPECIAL）不算

即：請假可以延伸連休段（休+特休=2 天連休 ✅；特休+特休 ❌），但
連休段必須以一般休為基礎。連續 ≥3 天仍算 1 次。

| 範例 | 結果 |
|---|---|
| 休 休 | 1 次 ✅ |
| 休 休 + 20/21 號休休 | 2 次 ✅（達上限） |
| 休 特休 | 1 次 ✅（請假延伸，段內有 OFF） |
| 特休 特休 | 不算 ❌（段內無 OFF） |
| 休 休 休（3 天） | 1 次 |
| 跨月 7/30休 7/31休 + 8/1休 8/2休 | 7 月 1 次、8 月 1 次（按月歸屬，本月 1 日重新起算） |

- 每月累計 1~2 次（H12），S9 額外獎勵達成 2 次
- 統計與求解使用同一份 `off_count.count_off_blocks` 邏輯，不會出現兩套判定

## 9. 跨月銜接

`previous_month_links` 表儲存每人上月最後 6 天班次（day_6~day_1；v1.2.0 起由 5 天擴為 6 天）：

1. **資料來源**：`GET /cross-month/{y}/{m}?reload=true` 自動讀上月排班結果；
   無上月資料時可手動輸入（POST）
2. **銜接預覽**：`GET /cross-month/preview/{y}/{m}` 檢查上月末→本月首 H5/H4/H17 合規（上月連續 6 天無 `OFF` 且本月 1 日未排 `OFF` 時提示 H17）
3. **跨月週**：H9（見 §4）
4. **跨月連續上班**：H8 的 6 天視窗檢查（見 §4）
5. **跨月連休公平**：data_loader 自動由上月 ScheduleEntry 計算每人上月連休次數，
   餵給 S9 加權（見 §5）

## 10. 資料庫 Schema（SQLite，15 張表）

實作於 `backend/app/database/models.py`（SQLAlchemy 2.0 typed style）。
`connection.init_db()` 於啟動時 create_all + 輕量 migration（ALTER TABLE 補欄位）
+ 寫入預設設定與預設假別。

| 表 | 用途 / 重點欄位 |
|---|---|
| `employees` | name, nickname, tag, sort_order, role(`general`\|`night`\|`cd_backup`\|`manager`\|`housekeeping`\|`pt`), is_trainee(0\|1), trainee_end_date（最後見習日 YYYY-MM-DD，可空）, available_shifts(JSON), preferred_shift, scheduling_mode(`auto`\|`manual`), weekly_work_days_min, weekly_work_days_max, weekday_shifts(JSON), resign_date（最後上班日，見 §3.1）, hire_date（到職日，見 §7.1）, is_active（軟刪除，向後相容） |
| `schedule_entries` | employee_id, y/m/d, shift, source(`auto`\|`manual`\|`night_input`\|`backup`\|`designated`\|`special`)；UNIQUE(emp,y,m,d) |
| `designated_off_days` | 指定休假；每人每月 ≤2（應用層驗證）；UNIQUE(emp,y,m,d) |
| `special_leaves` | 請假；+ `leave_type`（預設 SPECIAL）；UNIQUE(emp,y,m,d) |
| `leave_types` | code(PK), name, color_bg, color_text, is_builtin, is_active |
| `schedule_statuses` | PK(y,m), status(`draft`\|`published`\|`locked`) |
| `schedule_snapshots` | version_number(v1,v2...), name, schedule_data(完整班表 JSON), created_at |
| `schedule_change_logs` | y/m, employee_id, day, old_shift, new_shift, reason, created_at |
| `d_backup_requests` | y/m/d（UNIQUE）, assigned_employee_id, status(`pending`\|`assigned`\|`failed`), note |
| `previous_month_links` | 每人上月末 6 天班次（day_6~day_1_shift；v1.2.0 起由 5 天擴為 6 天，供 1 日為週日時跨月週計數）, source(`auto`\|`manual`)；UNIQUE(emp,y,m) |
| `night_rule_overrides` | PK 邏輯 (employee_id, rule_name)；rule_name=`H2`/`H3`/`H4`/`H12`/`ALL`（ALL=無視所有規則）, enabled |
| `support_requests` | y/m/d, shift(`A`\|`C`), reason, status(`open`\|`resolved`\|`ignored`), resolution, source(`auto`\|`manual`)；day=0 表示「全月」（結構性缺人）；**H14：同日（day>0）最多一筆（UNIQUE(y,m,day) 由服務層保證）**；UNIQUE(y,m,d,shift) |
| `settings` | key(PK)-value；預設 `hotel_name=清翼居府中館`、`user_name`；另存 solve meta：`solve:{y}:{m}` = JSON{status, objective_value, solve_time, soft_constraint_stats}、店長卡班上限 `manager_backup_cap:{y}:{m}`（留空 = 不限制）、每月國定假日覆寫 `national_holidays:{y}:{m}`（JSON `{"19":"端午節"}`；無列時自動套用台灣預設國定假日，存 `"{}"` 表示該月清空）、每月主會日期覆寫 `main_meetings:{y}:{m}`（JSON `[6]`；無列時套用內建預設如 2027 全年 12 天，存 `"[]"` 表示該月清空） |
| `annual_leave_adjustments` | 特休週年期間的期初已用與額度覆寫；employee_id, period_start, opening_used_days, entitlement_override(NULL=法定), note；UNIQUE(emp, period_start)（見 §7.1） |
| `annual_leave_manual_entries` | 半天/臨時特休紀錄；employee_id, entry_date, days, note（不寫入班表，見 §7.1） |

## 11. API 端點（prefix `/api/v1`，共 ~57 個）

路由定義在 `backend/app/api/routes/`（FastAPI app 於 `app/api/__init__.py`，
靜態檔 mount 在路由註冊之後，`/api/*` 優先匹配）。

- **員工** `employees`：GET/POST `/employees`（`?include_inactive=true` 含軟刪除者）、
  POST `/employees/reorder`、GET/PUT/DELETE `/employees/{id}`
  （PUT 可設 `resign_date` 設離職；DELETE 為真刪，僅限無班表/休假歷史者，否則 400）
- **班表** `schedules`：GET `/schedules/{y}/{m}`（回 schedule+sources+leave_details+leave_sequence+leave_base+status；
  `?group=front`（預設，排除房務）|`housekeeping`（只看房務））、
  PUT `/schedules/{emp}/{y}/{m}/{d}`（格位微調；本館櫃台人員皆可排 A/B/C/D/M/OFF/假別/空，大夜手動模式維持 `source=night_input`，其餘 `source=manual`；
  房務只允許 A/OFF/假別/空、二館支援只允許 A1/C1/D1/空；鎖定月份 403；已發布月份可填調班原因並寫入 change log）、
  DELETE `/schedules/{y}/{m}`（清空當月：清自動人員、一般手動人員如 PT 與二館支援，**唯獨保留大夜專職 `night_input`**；`?group=housekeeping` 只清房務、
  不動櫃台、並清除房務假別紀錄；兩種清空**連同該月支援請求（手動/自動）全清**、
  月狀態回 draft；鎖定月份 403、須先解鎖）、
  POST `/schedules/validate-cell`（假設性格位檢查，含 H4 視窗/H5 前後銜接/H7/H12+S2/S3，
  尊重大夜規則開關）、GET `/schedules/{y}/{m}/validation`（整月規則驗證報告）、
  POST `/schedules/adjust/preview`、POST `/schedules/adjust/apply`（當月臨時異動，見 §13.4）、
  GET/POST `/schedule-entries`、GET/PUT/DELETE `/schedule-entries/{id}`
- **休假** `off_days`：GET `/off-days/{y}/{m}`、GET `/off-days/summary/{y}/{m}`（連休計數+run_days）、
  POST/DELETE `/off-days/designated/...`、POST/DELETE `/off-days/special/...`
  （大夜假別會同步該日格位為 SPECIAL/OFF；鎖定月份 403）
- **假別** `leave_types`：GET/POST `/leave-types`、PUT/DELETE `/leave-types/{code}`
- **特休** `annual_leave`：GET `/annual-leave/{y}/{m}`（每人各週年期間額度/已用/剩餘
  + 該月半天紀錄；含房務）、PUT `/annual-leave/adjustment`（期初已用/額度覆寫）、
  POST/DELETE `/annual-leave/manual-entries`（半天等臨時紀錄）（見 §7.1）
- **班表中繼** `schedule_meta`：GET/PUT `/schedule-status/{y}/{m}`（draft/published/locked，
  publish 會自動建快照）、GET/POST `/snapshots/{y}/{m}`、POST `/snapshots/{id}/restore`、
  GET `/snapshots/diff/{a}/{b}`、GET `/change-logs/{y}/{m}`
- **跨月** `cross_month`：GET `/cross-month/{y}/{m}`（`?reload=true` 自動載入）、
  POST `/cross-month/{y}/{m}`、GET `/cross-month/preview/{y}/{m}`
- **大夜/備援** `night`：GET/PUT/DELETE `/night/{y}/{m}` 系列逐日輸入
  （D/OFF/SPECIAL；SPECIAL 可帶 `leave_type`）、
  GET `/night/{y}/{m}/validation`（大夜人員合規驗證，尊重開關）、
  GET/PUT `/night/rule-overrides/...`、POST `/night/backup-request`、
  GET `/night/backup-requests/{y}/{m}`、DELETE `/night/backup-request/{id}` 或 `/{y}/{m}/{d}`
- **支援請求** `support`：GET `/support-requests/{y}/{m}`、POST `/support-requests`、
  PUT/DELETE `/support-requests/{id}`
- **排班** `solve`：POST `/solve`（body: year, month, max_solve_time, enable_d_backup；
  成功存班表+自動快照+solve meta；locked 403；`INFEASIBLE` 才自動產生支援請求，
  `UNKNOWN`（逾時）不產生；response 含 `status`，見 §13.3；
  店長卡班上限由每月設定 `manager_backup_cap:{y}:{m}` 讀入）
- **設定** `settings`：GET `/settings`、GET/PUT `/settings/{key}`
  （列印相關：`branch_name` 抬頭第二行、`print_notes` 頁尾注意事項、
  `month_notes:{y}:{m}` 每月節日 JSON，key 形如 `month_notes:2026:10`）
- **國定假日** `holidays`：GET/PUT/DELETE `/holidays/{y}/{m}`
  （內建台灣法定國定假日含 2025 修法新制 16 天，2025–2030 含農曆／節氣日期；PUT 可自訂或清空覆寫，DELETE 恢復台灣預設）
- **主會日期** `meetings`：GET/PUT/DELETE `/meetings/{y}/{m}`
  （內建 2027 全年 12 個主會日期；PUT 可自訂或清空覆寫，DELETE 恢復預設）
- **統計/匯出**：GET `/stats/{y}/{m}`（含上月連休次數與 S1~S10 細項）、
  GET `/export/{y}/{m}/csv`、GET `/export/{y}/{m}/json`、
  GET `/database/info`（整庫大小/筆數/更新時間）、
  GET `/database/export`（整庫 SQLite 下載，`VACUUM INTO` 一致性快照）、
  POST `/database/import`（octet-stream 整庫覆蓋匯入：驗檔＋自動備份最近 5 份＋原子換檔；離線版↔Docker 版同步用）
- **系統**：GET `/health`（含版本號）、GET `/updates/check`（比對 GitHub 最新 Release，
  6 小時快取；前端有新版時顯示 UpdateBanner）、
  GET `/lifecycle/heartbeat`、POST `/lifecycle/shutdown-signal`、POST `/lifecycle/shutdown`

## 12. 前端

6 個路由（大夜班表頁已於 v1.1.4 整併進排班表總覽、一鍵排班整合於休假管理頁；
v1.3.0 起房務班表併入班表頁分頁，`/housekeeping` 轉址保留舊書籤）：

| 路由 | 頁面 | 重點 |
|---|---|---|
| `/` | SchedulePage 班表 | `?group=front`（預設）／`?group=housekeeping` 切換櫃台／房務分頁。櫃台：月排班表（橫軸日期含國定假日與主會標記、縱軸員工依 sort_order）+ 每日覆蓋列（綠圈=A/C、綠同心圓=A/B/C、紅字=缺班；不含 D，A1/C1 計入）+ 畫筆（單擊／拖曳連塗、角色限制）+ 暫存修改（復原/重做、放棄、檢查並套用）+ 格位編輯 modal + 大夜格位輸入 + 本月狀態列 + 右側抽屜（驗證／支援／大夜／版本）+ `⋯` 選單（清空班表、清空大夜、鎖定/解鎖，皆需確認）+ PDF 列印預覽（見 §12.1）。房務：A／假別／休手動排班，不做規則檢測，抽屜只有版本分頁，下方特休紀錄面板 |
| `/housekeeping` | redirect | `<Navigate replace>` → `/?group=housekeeping` |
| `/employees` | EmployeesPage | CRUD（v1.3.1 起新增／編輯用右側 Drawer + 共用 Field）+ 角色/可用班次/偏好 + 暱稱/標籤/排序（上移下移）+ 大夜規則開關（含無視所有規則）+ 離職日設定（設離職/取消、復原軟刪除）+ 真刪（僅無歷史資料者）+ 已離職/停用者收合於下方區塊；手機唯讀 |
| `/off-days` | OffDaysPage 休假與排班 | 兩欄：左側員工清單（指定休假 n/2、請假、連休）＋右側月曆（顯示本月國定假日與主會標記並提供調整捷徑）；工具列指定休假／特休／事假／病假／自訂假別（管理假別連到排班規則）；「開始排班」為主要動作，結果以 Toast + 右側抽屜（SolveResult：班次統計/軟性約束/診斷）呈現；下方分頁「本月休假統計／特休紀錄（週年制）」；大夜假別新增/移除會同步班表格位；鎖定月份唯讀 |
| `/settings` | SettingsPage 排班規則（v1.3.0 新） | 分頁（`?tab=`）：假別管理（CRUD，內建不可刪）／跨月銜接（上月末 6 天自動載入/手動輸入 + 銜接預覽）／求解參數（求解秒數、D 班備援、每月店長卡班上限、每月國定假日與主會日期月曆自訂）／列印設定（`branch_name`、`print_notes`） |
| `/cross-month` | redirect | `<Navigate replace>` → `/settings?tab=cross-month` |
| `/stats` | StatsPage 統計報表 | 4 張 KPI（總班次、每人平均上班天數、週末平均上班人數、違規/警告）＋分頁：總覽／每人統計／每日覆蓋／公平性與軟性約束／休假與特休／變更紀錄／備份；CSV/JSON 匯出在頁首；整庫備份/匯入在「備份」分頁 |

- 手機唯讀（v1.3.1）：`hooks/useIsMobile.ts`（< 768px）＋全域提示；所有資料寫入入口
  以 UI 停用或隱藏，保留檢視、月份切換、統計匯出、列印／存 PDF
- 共用 UI：`components/ui/`（PageHeader、Card、Section、Toolbar、Tabs、StatusPill、Badge、
  EmptyState、LoadingState、Drawer、ConfirmDialog、Toast、Field、Button、Modal）；
  破壞性操作一律 `ConfirmDialog`，Modal/Drawer/列印預覽具 Esc、focus trap、`aria-modal`
- 鍵盤：班表方向鍵移動／Shift 範圍／Home-End／Enter 編輯／Esc 取消；
  Ctrl/Cmd+Z 復原、Ctrl/Cmd+Shift+Z 重做（暫存層）；分頁可用左右方向鍵切換
- 無障礙：狀態以圖示＋文字表示（不用 emoji）、圖示按鈕有 `aria-label`、
  月曆格有 `aria-pressed` 與日期說明、列印預覽有 `aria-label` 與焦點回收
- 狀態管理：Zustand `uiStore`（currentYear/currentMonth、側欄收合、求解參數）；
  資料：TanStack Query
- 靜態檔：後端以 SPA fallback 服務（無副檔名且非 `/api/*` 的路徑回 `index.html`），
  深層連結重新整理可用
- Lifecycle：`lifecycle.ts` 僅於 PROD build 啟動（見 §15）
- `UpdateBanner`：`/updates/check` 有新版時顯示提示橫幅

### 12.1 PDF 列印預覽（`PrintPreviewModal`）

從排班表頁「匯出 PDF」開啟全螢幕預覽，不再 `window.open` + 自動列印。

- **休假框線**（`utils/offDayMarks.ts`）：
  - 以週一～週日為一週；該週第 1 個 `OFF`＝單斜線 `/`，第 2 個（含以上）＝交叉 `X`
  - 只處理 `OFF`（含指定休）；`SPECIAL` 仍顯示「特N／事／病／自訂假別」
  - 一定載入前後月班表計算順序，月頭/月尾被切掉的週才不會誤判
  - 上月尚無班表時，讀 `cross-month` 的上月末 links 補足第一週順序
    （只在上月該員工沒有任何非 EMPTY 班表時使用，避免與實際班表衝突）
- **非在職格（未到職／已離職）**：員工到職日（`hire_date`）之前與最後上班日（`resign_date`）之後的日期（含整週模式補進的前後月日期），PDF 格位一律輸出為純黑色（`#000`）且不顯示文字或休假線條；當頁有黑格時於頁尾圖例顯示「未到職／已離職」。休假框線序號（`/`、`X`）計算同步忽略非在職日。
- **主管班**：`role=manager` 的 `M`／`EMPTY` 預設留白；頁尾圖例
  「空白＝M 主管班 09:00-17:00」；可勾選顯示 `M`
- **版面**：A4 橫式、8mm 邊界；兩列日期/星期、粗週框線（`#7030A0`）、
  左側單位（櫃台/房務）＋類別（`tag` 或 店長/大夜/C+D/見習）＋姓名（中文名＋暱稱）；
  櫃台與房務同一張表；表頭 `thead` 跨頁重複
- **頁尾**：上班時段、休假/假別圖例、`print_notes` 注意事項、
  製表人（`user_name`）／單位主管／會計簽名欄、列印日期
- **選項**：整週模式、顯示房務、主管班顯示 M、節日/備註列、週末淺灰底、
  「新訂加續住」空白列、每人上班／休假統計
- **每人上班／休假統計**（v1.3.1）：
  - 只算本月且限在職日（整週模式補進來的前後月日期、員工到職日之前與離職日之後皆不計入）
  - 上班＝`A/B/C/D/M`（含房務 A、大夜 D、主管 M）；休假＝`OFF`；
    請假依 `leave_details` 的假別代碼各自一欄
  - 包含房務，排除任何有 `tag` 的二館支援員工
  - 由 `utils/printSchedule.ts` 的 `buildPrintStats` 計算，印在主班表下方；
    預設關閉
- **節日/備註**：`month_notes:{y}:{m}`（JSON `{"1":"元旦","6":"主會"}`），
  `HolidayNotesModal` 逐日新增/修改/刪除；連續相同文字以 colspan 合併
- **實作**：`utils/printSchedule.ts` 只產生 HTML 字串；`PrintPreviewModal` 用
  `<iframe srcDoc>` 即時預覽，按鈕才呼叫 `iframe.contentWindow.print()`

## 13. 排班引擎

### 13.1 求解流程（`engine.solve`）

1. `data_loader.load`：員工（排除帶 tag 者；已離職者離職月後排除，月中離職設
   `resign_cutoff`）、指定休、請假、跨月 links、
   大夜班（schedule_entries source=night_input，含 D/OFF/假別）、D 備援請求與指派鏈、
   外部支援（tag 員工的 A1/C1/D1 → 當日該班覆蓋）、支援請求（open/resolved
   皆視為有人；ignored 不算）、規則開關、上月每人連休次數
2. `build_fixed`：固定格 = 大夜全部格位（D/OFF/SPECIAL）、指定休=OFF、請假=SPECIAL、備援日=D
3. 建變數：每格 ALL_SHIFTS 各一 BoolVar（固定格不省略變數，用約束鎖定）
4. H1~H15 → S1~S10 → `model.Maximize`
5. 求解：`max_time_in_seconds`（預設 30s，請求可調）、8 workers、
   `SCHEDULER_LOG_SEARCH_PROGRESS=1` 可開求解 log
6. 成功：提取班表 + 軟性約束統計；失敗：`diagnose_detailed` 結構化診斷。
   `SolveResult.status` 區分 `OPTIMAL/FEASIBLE/INFEASIBLE/UNKNOWN/MODEL_INVALID/NO_EMPLOYEES`；
   `UNKNOWN` 是逾時、不等於無解，不產生支援請求。

### 13.2 當月臨時異動（`engine.solve_adjust`，v1.0.7）

員工突發請假時局部重排：凍結今天以前的格位 → 新請假固定 SPECIAL →
目標 = Minimize(受影響人數 × 1000 + 變動格數)（不用 S1~S10 偏好，
避免為了優化多改）。店長卡班上限（§4）**不套用**於此路徑（臨時異動只求最小變動，
避免凍結的過去格位已滿上限時直接無解）。
API：`/schedules/adjust/preview`（dry-run diff）→
`/schedules/adjust/apply`（逐格 upsert + change log）。

### 13.3 排班失敗的自動支援偵測

`solve` 失敗且非「備援無法指派」時：

1. 結構性檢查（無人可上 A/C → 產生 day=0 的全月支援請求）
2. `engine.diagnose_support_needs`：加「外部支援」布林變數，模型內即注入
   `ea + ec ≤ 1`（一天外部人力只能上「一個」班），主目標 **Minimize 需要支援的天數**，
   次目標決勝為「同天數下多請求 C」。精準找出最少缺班的天（同日只取一個班、
   **外部優先 A**），由 `_coverage_gaps` 產生請求；也套用店長卡班上限 §4
3. 重新載入資料再解一次（支援請求視為有人 → 放寬當日 H1）。若某日 A、C 同時缺且
   無人可吸收（连 1 個支援都補不完），診斷回 None、求解直接失敗（H14 硬性，屬預期）
4. 仍失敗 → `auto_generate_from_diagnostics` 依診斷產生支援請求

### 13.4 失敗診斷（`diagnostics.py`）

cause 類型：`coverage_gap`（無人可上 A/C）、`over_capacity`（每週最低工班需求 > 35 班：正職 5 天/週 + PT `weekly_work_days_min`）、
`designated_over_limit`（指定休 >2）、`leave_weekend_conflict`（平日請假過多
被迫週末休 >2）、`weekly_off_shortage`（請假涵蓋整週導致無天數排 OFF）、
`d_backup_gap`（備援日無人遞補 C）、`d_backup_unfillable`（備援無法指派）、
`cross_month_conflict`（上月末班次與本月 1 日固定格衝突）、`night_violation`、
`trainee_mentor_gap`（見習生缺少可帶人的非見習且非 PT A/C 人力）、
`seven_day_off_conflict`（連續 7 天無法排休假 `OFF`，請假不計入 H17 七休一）、`unknown`。
各 cause 含 severity/message/suggestion。

### 13.5 規則驗證器（`validator.py`）

`validate()`（H1~H17 結構化違規）+ `validate_soft()`（S1/S2/S3/S7/S8/S9/S10/S12/S13 警告；
S5/S6 由 `count_preferred_unsatisfied` / `compute_fairness_spread` 另算）+
`RULE_DESCRIPTIONS`（H1~H17 + S1~S3、S5~S13 共 29 條）。用於整月驗證報告、
大夜驗證、validate-cell、診斷。全部尊重「無視所有規則」的排除。
H14 由 `data.support_requests`（非 ignored 的每日班次集合）判定同日 ≥2 班。
PT 僅寫入上班日與請假（未上班日維持空白 `EMPTY`），PDF 類別欄顯示 `PT` 且不畫 `/`、`X` 休假斜線。

## 14. 啟動與生命週期

- 入口 `run.py`（開發與打包通用）：確保 `data/` 目錄與 `DB_PATH`（必須在
  import `app.api` 之前設定）→ 直接 `from app.api import app`（讓 PyInstaller
  追蹤依賴）→ port 偵測（已占用 = 既有實例在跑 → 只開瀏覽器連過去即退出）→
  延遲開瀏覽器 → uvicorn 啟動 + `lifecycle.enable(server)`
- **後台關閉（v1.1.2 現況：只靠 beacon）**：
  - 關分頁 → 前端 `pagehide`/`beforeunload` 送 `sendBeacon /lifecycle/shutdown-signal`
    → 後端延遲 3 秒關閉；期間收到新 heartbeat（refresh 情境）即取消
  - UI「關閉系統」按鈕 → `POST /lifecycle/shutdown` → 1 秒後關閉
  - **心跳超時不再觸發關閉**（避免瀏覽器省電/凍結背景分頁時誤關）；
    當機殘留後台由下次啟動的 port 偵測兜底（單一實例）
  - 開發模式（uvicorn app.api:app）未 enable → 一切 no-op
- 環境變數：`DB_PATH`、`DATA_DIR`、`STATIC_DIR`、`HOST`（預設 127.0.0.1）、
  `PORT`（預設 8765）、`SCHEDULER_DISABLE_LIFECYCLE=1`（測試用）、
  `SCHEDULER_LOG_SEARCH_PROGRESS=1`（求解 log）

## 15. 打包與 CI

- 本地打包：`cd frontend && npm run build` → `cd backend && .venv/bin/python build_spec.py`
  → PyInstaller onedir + windowed（`--add-data frontend/dist`、
  `--collect-all ortools/fastapi/pydantic/sqlalchemy`、uvicorn hidden-imports）
  → `dist/hotel-scheduler/` + `hotel-scheduler-{version}-{platform}-{arch}.zip|.tar.gz`
- **PyInstaller 不支援跨平台**：正式打包一律走 CI
- `.github/workflows/build.yml`：push 到 `main` 或 `*-beta`（或手動）→
  Windows（windows-latest，Python 3.12 + Node 22；v1.2.1 起拿掉 linux-x64，
  Linux 需求改走 Docker image）→ 只上傳 artifact，**不建 Release**；
  同一 workflow 另有 `docker` job（ubuntu-latest）→ 讀 `version.py` 版號，
  建 image 推 `ghcr.io/shcjosh/hotel-scheduler:<版本>`（Unraid 可直接 pull）
- `.github/workflows/release.yml`：僅 `v[0-9]+.[0-9]+.[0-9]+` tag 觸發
  （beta tag 不觸發）→ artifact + 正式 GitHub Release
- 版本號單一來源：`backend/app/version.py`；SemVer，測試版為 `X.Y.Z-beta`

## 16. 開發與測試

```bash
# 後端（開發，lifecycle no-op）
cd backend && .venv/bin/python -m uvicorn app.api:app --port 8765
# 前端 dev（proxy /api → 8765）
cd frontend && npm run dev
# 單一後端模式（服務前端 build）
cd frontend && npm run build && cd ../backend && .venv/bin/python run.py
# 測試（逐檔執行，各自帶 assert 與 temp DB_PATH，非 pytest）
cd backend && .venv/bin/python tests/test_phase2.py   # 硬性約束（另有 phase3~8、test_night_merge、test_night_leave、test_manager_cap、test_resign、test_annual_leave、test_trainee、test_trainee_end_date、test_pt、test_decoupled_roles、test_employment_window、test_database_export、test_database_import）
# 測試資料
cd backend && .venv/bin/python tests/seed_dev.py
```

前端 lint：`npm run lint`（oxlint）；build：`npm run build`（tsc -b + vite build）。

## 17. 已知限制

1. **自動排班員工人數上限約 7 人**：H1 每日上班上限 A2+B1+C2=5 工班
   （D 歸大夜／備援、M 不計），每人每週 5 工天 → 每週 35 工班 ÷ 5 = 7 人。
   超過會 INFEASIBLE，診斷報 `over_capacity`。
2. M 班無每日上限（管理職通常 0~1 人）；多管理職需自行評估。
3. `previous_month_links` 存 6 天（v1.2.0）：解決「本月 1 日為週日」時跨月週（週一制）
   含上月 6 天、舊版只存 5 天會漏算上月週一休假的問題（H9 計數）。舊資料缺 `day_6`
   時視為資料不足，H9 退回 H2 式判斷（不誤加休假）；可於跨月設定頁重新「自動載入」補齊。
4. 員工人數 >7 或規則組合極端時可能無解；診斷會給出可能原因與建議。
5. `updates/check` 依賴 GitHub Releases 的公開 API（離線環境僅回 error 欄位）。
6. **手機（< 768px）全面唯讀**（v1.3.1）：班表可橫向捲動、導覽為漢堡選單；
   可檢視與列印／匯出，但班表、休假、員工、設定、版本還原、資料庫匯入等寫入入口皆停用，
   未做小螢幕完整編輯。
7. `tests/test_phase8.py` 的調整求解仍可能遇到 CP-SAT `UNKNOWN`（逾時）；
   測試會自動加大秒數重試（30→60→120 秒），`INFEASIBLE` 才視為真失敗。
8. **見習生需有非見習人員同行（H15）**：A/C 同班、B 班需同日 A/C 都有非見習人員。
   若某天沒有可帶人的非見習人力，見習生只能排休；整體排不出時診斷會回報
   `trainee_mentor_gap`，需調整休假或新增可上 A/C 的非見習員工。
