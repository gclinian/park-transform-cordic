# 講稿（草稿，繁體中文）

**這是草稿，請同學改寫成自己的說法。** 本檔由 `make slides` 從 `slides/content.py` 產生；所有數字都由 `report/claims.py` 從量測結果計算而來，與英文講稿使用同一組數字（每個數字的來源見 `slides/numbers.csv`）。以每分鐘約 240 個音節估計，唸完約需 7:36，以較慢的每分鐘 200 個音節約需 9:07；各頁時間預算合計 8:07，課程上限為 10:00。方括號內是需要團隊自行填寫的地方。

## 第 1 頁：Table, folded or pipelined CORDIC: what a robot-joint Park transform costs in hardware

*時間預算 12 秒；本段約 12 秒。數字來源：無。*

我們是 [TEAM NAME]。我們替機器人關節的馬達控制器做了定點數 Park 轉換核心，實作五種架構，量測每一種的代價。

## 第 2 頁：Two questions: what each engine costs at equal accuracy, and who gains from higher throughput

*時間預算 26 秒；本段約 25 秒。數字來源：ans.conditions, rq1.target。*

兩個問題。第一：四分之一波查表、摺疊式和管線化 CORDIC，在峰值誤差都達到 0.01 標么值時，各要花多少硬體？第二：更高的吞吐量，幫助的是單一回授迴路，例如每 100 微秒執行一次的關節電流控制器，還是一串獨立的向量，或兩者都有？

## 第 3 頁：The Park transform rotates the current vector by the electrical angle

*時間預算 24 秒；本段約 21 秒。數字來源：無。*

Park 轉換把量到的電流向量依電氣角旋轉到轉子座標，反轉換再把電壓命令轉回來。資料是 16 位元定點數。有了 cos 和 sin，就是四個乘法、兩個加法，最後捨入一次。各架構的差別在於怎麼得到這個旋轉。

## 第 4 頁：The brief's three engines feed one shared datapath of four multipliers

*時間預算 34 秒；本段約 32 秒。數字來源：cyc.contract。*

三種引擎都把 cos 和 sin 送進同一條有四個乘法器的資料路徑。查表同時讀兩份 ROM。CORDIC 用微旋轉轉動，每一步加上另一個座標的移位值。摺疊讓一級硬體用 N 次，所以每 N 加一個週期才收一筆請求，這叫啟動間隔 II。管線化在每一級後面放暫存器，所以 II 是一。兩者延遲都是 18 個週期，查表 4 個。

## 第 5 頁：Every regression, experiment and robot run matched the bit-exact integer model

*時間預算 30 秒；本段約 27 秒。數字來源：lim.xinit, ver.experiments, ver.gate, ver.regression, ver.robot。*

兩個參考模型：float64 旋轉量精度，每個架構的整數模型逐位元比對。回歸測試在 VCS 跑了 581 萬筆交易，Xcelium 93.4 萬筆，精度掃描再 3,225 萬筆，全部相符；閘級、佈局後和機器人也一樣。唯一缺口：fold14u4 的網表從未知初值開始時輸出未知。

## 第 6 頁：Table depth and iteration count set the error

*時間預算 30 秒；本段約 30 秒。數字來源：conn.precision, rq1.target, tech.depth, tech.iterations。*

精度是 RTL 輸出對 float64 旋轉，涵蓋全部 65,536 個角度編碼與固定種子向量。查表的誤差來自角度格點，表格每加倍誤差減半。CORDIC 的誤差是 N 次微旋轉後剩下的角度：多兩步，起初除以 3.99，接近輸出捨入時只除以 2.34。整數模型預測內部字長不是限制。

## 第 7 頁：At the target and a 1.900 ns clock the table is the smallest of the brief's three engines, the pipelined CORDIC the largest

*時間預算 36 秒；本段約 35 秒。數字來源：ans.conditions, ans.cost_conditions, lim.ties, rq1.brief_order, rq1.cheapest.fold, rq1.target。*

同精度的代價，全在 1.9 奈秒的時脈下合成：最便宜的查表 lut256 要 1.76 萬平方微米；摺疊式 CORDIC 都在 1.89 萬到 1.91 萬平方微米；最便宜的管線化 pipe8 要 2.56 萬平方微米。每一級差距都超過 百分之 3.4 的平手門檻。但這不是通則：時脈 5 奈秒時查表和摺疊式打平，精度目標減半時摺疊式最小。

## 第 8 頁：Folding keeps ×0.52 of the pipelined CORDIC's area and raises the II from 1 to 15

*時間預算 31 秒；本段約 30 秒。數字來源：tech.folding。*

N = 14 時，摺疊式核心只用管線化 0.52 倍的面積、1,619 個正反器中的 354 個，延遲相同，但每 15 個週期才收一筆請求：每次轉換的能量是 3.21 倍，這是估計值。在機器人的工作週期下功耗只有 0.29 倍，但幾乎都是沒有時脈閘控的閒置時脈與漏電。

## 第 9 頁：Rotating the vector itself removes the four multipliers: 52.3 % less area than fold14, but no faster clock

*時間預算 30 秒；本段約 28 秒。數字來源：acc.rotator, table.area_blocks, tech.rotator。*

題目之外，我們做了已知的替代：直接旋轉輸入向量的 CORDIC。乘法器拿掉了，只留常數增益校正，占 rfold14 面積的 百分之 49.8。摺疊式面積少 百分之 52.3，管線化少 百分之 24.1，延遲短 2 個週期，精度不變。但時脈沒有變快，由校正的輸入路徑限制。

## 第 10 頁：Unfolding cuts fold14's time per transform by 34.0 %, then reaches a plateau

*時間預算 26 秒；本段約 24 秒。數字來源：cost.unfold_latency, tech.unfold_folded。*

展開是在一個時脈裡串接微旋轉。摺疊式核心的載入週期還在：fold14 的 II 在 UNROLL 2 從 15 降到 8，UNROLL 14 也只到 2，每個週期卻變長。每次轉換的時間到 17.82 奈秒就持平，面積多 百分之 49.9。

## 第 11 頁：The coefficient hold cuts fold14's energy per transform from 178.70 pJ to 118.90 pJ, but does not pay at the robot's rate

*時間預算 32 秒；本段約 31 秒。數字來源：arch.hold_motivation, cost.hold, lim.estimates, pnr.energy。*

這也是工具估計值。摺疊式 CORDIC 旋轉後的暫存器原本每個時脈都載入，乘法器看到每個中間角度。改成保持後，係數切換從每次 170.9 次降到 17.9 次，每次轉換的能量少 百分之 33.5。但多工器會漏電：依直線估計，每秒超過 37 萬次轉換才划算，機器人每秒只有 2 萬次。

## 第 12 頁：After layout the clocks move, but not the area ranking or the stage that limits them

*時間預算 28 秒；本段約 26 秒。數字來源：lim.ladder, pnr.closure, pnr.effects。*

五個設計都做了佈局繞線，在兩個角落簽核，收斂在 1.9 奈秒到 2.0 奈秒。工具餘裕只動 1 皮秒，時序餘量就變動多達 15.4 皮秒，所以 10 組時脈配對只有 4 組分得出快慢。佈局不改變面積排名，也不改變限制時脈的那一級。

## 第 13 頁：In the robot loop the folded and the pipelined core leave identical traces

*時間預算 30 秒；本段約 29 秒。數字來源：ans.conditions, ans.throughput, robot.tracking, rq2.loop, ver.robot。*

RTL 接在模擬馬達與手臂的迴路裡，每次轉換都由核心的模擬算出。手臂抬到 45 度再放下，追蹤和浮點版本一樣，均方根誤差 0.164 度，偏差不超過 39 微度。摺疊式和管線化核心的軌跡完全相同：每個週期都要等正轉換的結果反轉換才能開始，所以 II 顯現不出來。

## 第 14 頁：Our answer: a lower II helps a stream of vectors; at the robot's rate neither II nor latency limits the loop

*時間預算 32 秒；本段約 30 秒。數字來源：ans.conditions, ans.cost_conditions, ans.fold_price, ans.throughput, rq1.brief_order, rq2.answer。*

我們的答案：在我們的條件下，查表最便宜，管線化 CORDIC 最大。較低的 II 幫助獨立向量的串流：管線化的速率是摺疊式的 15.0 倍。單一回授迴路用不到，因為每個週期要等兩次前後相依的轉換。連延遲在這裡都不重要：最慢的核心也要到機器人速率的 278 倍才會限制迴路。

## 第 15 頁：Each trade-off points the same way here as in the published architectures

*時間預算 30 秒；本段約 29 秒。數字來源：rw.folding, rw.registers, rw.rom, tech.rotator。*

已發表的數字是 FPGA 資源，所以只比方向。摺疊以吞吐量換面積，Xilinx 的逐字串列 CORDIC、Intel 的摺疊式控制器和 fold14 都一樣。管線暫存器要花正反器，FPGA 的邏輯單元把它藏起來了。查表在有免費區塊 RAM 時便宜，在標準元件裡是邏輯。直接旋轉向量能拿掉乘法器，Milik 和 Rudnicki 也是如此。

## 第 16 頁：What these measurements cannot decide

*時間預算 26 秒；本段約 23 秒。數字來源：lim.estimates, lim.ladder, lim.scope, lim.ties, pnr.closure, rq1.cheapest.fold。*

我們的限制。合成重跑結果相同，但理應同面積的組態之間差到 百分之 3.38，更小的差距都算平手。只用了教學元件庫的一個慢速角落，功耗是沒重複過的工具估計，機器人最多只用到輸入字長的 百分之 9.5。

## 第 17 頁：Use of AI tools

*時間預算 22 秒；本段約 18 秒。數字來源：無。*

Claude Code 撰寫了設計規格、RTL、腳本、文獻搜尋與比較、分析和這些草稿，並由獨立的 AI 審查者檢查。量測由 EDA 工具完成。[TEAM：說明每位成員讀了哪些論文、重新推導了哪些結果。]

## 第 18 頁：References

*時間預算 8 秒；本段約 7 秒。數字來源：無。*

這些是引用文獻；專案標出 AI 代理讀了什麼，上一頁寫我們讀了什麼。
