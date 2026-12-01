# 講稿（草稿，繁體中文）

**這是草稿，請同學改寫成自己的說法。** 本檔由 `make slides` 從 `slides/content.py` 產生；所有數字都由 `report/claims.py` 從量測結果計算而來，與英文講稿使用同一組數字（每個數字的來源見 `slides/numbers.csv`）。以每分鐘約 240 個音節估計，唸完約需 9:29；各頁時間預算合計 9:25，課程上限為 10:00。方括號內是需要團隊自行填寫的地方。

## 第 1 頁：Table, folded or pipelined CORDIC: what a robot-joint Park transform costs in hardware

*時間預算 15 秒；本段約 14 秒。數字來源：無。*

我們是 [TEAM NAME]。我們為機器人關節的馬達控制器做了一個定點數 Park 轉換核心，實作五種架構，並量測每一種的代價，以及它換來了什麼。

## 第 2 頁：Two questions: what each engine costs at equal accuracy, and who gains from higher throughput

*時間預算 30 秒；本段約 30 秒。數字來源：ans.conditions, rq1.target。*

題目有兩個問題。第一：四分之一波查表、摺疊式 CORDIC 和管線化 CORDIC，在達到相同的精度目標，也就是峰值誤差 0.01 標么值的時候，各要花多少硬體？第二：更高的持續吞吐量，幫助的是單一回授迴路，例如每 100 微秒執行一次的關節電流控制器，還是一串彼此獨立的向量，或是兩者都有？

## 第 3 頁：The Park transform rotates the current vector by the electrical angle

*時間預算 30 秒；本段約 29 秒。數字來源：無。*

Park 轉換把靜止座標的電流向量轉到轉子座標，也就是把向量旋轉一個電氣角；反轉換再把電壓命令轉回來。資料是 16 位元的定點數，角度是 16 位元的編碼。有了 cos 和 sin，一次轉換就是四個乘法、兩個加法，最後捨入一次再做飽和。各架構的差別，在於怎麼產生這個旋轉。

## 第 4 頁：The brief's three engines feed one shared datapath of four multipliers

*時間預算 40 秒；本段約 42 秒。數字來源：cyc.contract。*

三種引擎都把 cos 和 sin 送進同一條資料路徑，裡面有四個 16 x 18 的乘法器。查表核心同時讀兩份四分之一波正弦 ROM。CORDIC 用微旋轉轉動單位向量，每一步加減另一個座標的移位值。摺疊讓 N 個步驟共用同一級硬體，所以每 N 加一個週期才能進一筆新請求，這個間隔叫做啟動間隔 II。管線化在每一級都放暫存器，所以 II 是一。N = 14 時兩者的延遲都是 18 個週期，查表是 4 個。

## 第 5 頁：Every regression, experiment and robot run matched the bit-exact integer model

*時間預算 35 秒；本段約 33 秒。數字來源：lim.xinit, ver.experiments, ver.gate, ver.regression, ver.robot。*

兩個參考模型：精度和 float64 的旋轉比，位元正確性則和每個架構的整數模型逐位元比對。回歸測試在 VCS 上跑了 580 萬筆交易，在 Xcelium 上跑了 92 萬筆，精度掃描又跑了 3,225 萬筆，全部相符；閘級、佈局後和機器人迴路也一樣。唯一的缺口：fold14u4 的網表從未知初值開始時輸出未知，從確定初值開始則正確。

## 第 6 頁：Table depth and iteration count set the error

*時間預算 35 秒；本段約 34 秒。數字來源：conn.precision, rq1.target, tech.depth, tech.iterations。*

精度是拿 RTL 的輸出和 float64 旋轉比較，涵蓋全部 65,536 個角度編碼和固定種子的向量。查表的誤差來自角度格點：表格每加倍，誤差就減半。CORDIC 的誤差是 N 次微旋轉之後剩下的角度：多做兩步，一開始誤差除以 3.99，到最後只除以 2.34，已經接近輸出捨入。整數模型的研究預測，內部字長不會限制誤差。

## 第 7 頁：At the target and a 1.900 ns clock the table is the smallest of the brief's three engines, the pipelined CORDIC the largest

*時間預算 40 秒；本段約 43 秒。數字來源：ans.conditions, ans.cost_conditions, lim.ties, rq1.brief_order, rq1.cheapest.fold, rq1.target。*

接著看相同精度下的代價，所有組態都在同一個 1.9 奈秒的時脈下合成。最便宜的查表 lut256 要 1.76 萬平方微米；摺疊式 CORDIC 不論 N 多少，都在 1.89 萬到 1.91 萬平方微米；最便宜的管線化 CORDIC pipe8 要 2.56 萬平方微米。每一級差距都超過 百分之 5.4 的平手門檻。但這個順序不是通則：時脈放寬到 5 奈秒時查表和摺疊式 CORDIC 打平，精度目標減半時摺疊式 CORDIC 反而最小。

## 第 8 頁：Folding keeps ×0.52 of the pipelined CORDIC's area and raises the II from 1 to 15

*時間預算 35 秒；本段約 34 秒。數字來源：tech.folding。*

N = 14 時比較摺疊和管線化。摺疊式核心只用 0.52 倍的面積，正反器從 1,619 個降到 354 個，延遲相同，但每 15 個週期才收一筆請求，所以每次轉換的能量是 3.21 倍，這是閘級估計值。在機器人裡它的功耗只有 0.29 倍，但其中 百分之 99.9 是未做時脈閘控的閒置時脈與漏電。

## 第 9 頁：Rotating the vector itself removes the four multipliers: 52.3 % less area than fold14, but no faster clock

*時間預算 35 秒；本段約 36 秒。數字來源：acc.rotator, table.area_blocks, tech.rotator。*

題目之外，我們做了一個已知的替代做法：直接旋轉輸入向量的 CORDIC。四個乘法器拿掉了，只剩輸入端的常數增益校正，占 rfold14 面積的 百分之 49.8。摺疊式旋轉器比 fold14 少了 百分之 52.3 的面積，管線化的比 pipe14 少了 百分之 24.1，兩者都短了 2 個週期，精度也沒有變差。但時脈沒有變快，現在由這個校正的輸入路徑限制。

## 第 10 頁：Unfolding cuts fold14's time per transform by 34.0 %, then reaches a plateau

*時間預算 30 秒；本段約 29 秒。數字來源：cost.unfold_latency, tech.unfold_folded。*

展開是在一個時脈週期裡串接微旋轉。旋轉週期變少，但載入週期還在，所以 fold14 的 II 在 UNROLL 2 時從 15 降到 8，到 UNROLL 14 也只降到 2，而每個週期都變長。每次轉換的時間降到 17.82 奈秒後就持平，面積多了 百分之 49.9。延遲則是 UNROLL 2 最短。

## 第 11 頁：The coefficient hold cuts fold14's energy per transform from 178.70 pJ to 118.90 pJ, but does not pay at the robot's rate

*時間預算 36 秒；本段約 36 秒。數字來源：arch.hold_motivation, cost.hold, lim.estimates, pnr.energy。*

這些都是工具估計值。摺疊式 CORDIC 旋轉後的暫存器原本每個時脈都載入，乘法器因此看到每個中間角度。改成結果好了才載入，係數輸入的切換從每次轉換 170.9 次降到 17.9 次，每次轉換的能量減少 百分之 33.5。但它的多工器會漏電，依直線估計，每秒超過大約 37 萬次轉換才會降低平均功耗，而機器人每秒只有 2 萬次。

## 第 12 頁：After layout the clocks move, but not the area ranking or the stage that limits them

*時間預算 31 秒；本段約 30 秒。數字來源：lim.ladder, pnr.closure, pnr.effects。*

我們把五個設計做了佈局繞線，在兩個製程角落做時序簽核。它們收斂在 1.9 奈秒到 2.0 奈秒。工具的餘裕只移動 1 皮秒，時序餘量就變動多達 15.4 皮秒，所以 10 組時脈配對中，只有 4 組能在雜訊之外分出快慢。佈局不改變面積排名，也不改變限制時脈的那一級。

## 第 13 頁：In the robot loop the folded and the pipelined core leave identical traces

*時間預算 36 秒；本段約 38 秒。數字來源：ans.conditions, ans.throughput, robot.tracking, rq2.loop, ver.robot。*

RTL 在迴路裡：馬達和手臂是模擬的，每一次正向和反向轉換都由核心的模擬算出來。手臂抬到 45 度再放回來。每個核心的追蹤都和浮點數版本一樣，均方根誤差 0.164 度；任何核心和它的偏差都不超過 39 微度。而且摺疊式和管線化核心的軌跡完全相同：每個控制週期都要等正轉換的結果，反轉換才能開始，所以請求從不重疊，II 根本顯現不出來。

## 第 14 頁：Our answer: a lower II helps a stream of vectors; at the robot's rate neither II nor latency limits the loop

*時間預算 37 秒；本段約 39 秒。數字來源：ans.conditions, ans.cost_conditions, ans.fold_price, ans.throughput, rq1.brief_order, rq2.answer。*

我們的答案：在我們的條件下，三種引擎裡查表最便宜，管線化 CORDIC 最大。較低的啟動間隔幫助一串獨立的向量：管線化核心的速率是摺疊式的 15.0 倍。它幫不了單一回授迴路，因為每個控制週期都要等兩次前後相依的轉換。這種迴路唯一用得到的是延遲，但在這裡連延遲都不重要：每個核心的追蹤都一樣，最慢的核心也要到機器人速率的 278 倍才會開始限制迴路。

## 第 15 頁：Each trade-off points the same way here as in the published architectures

*時間預算 33 秒；本段約 34 秒。數字來源：rw.folding, rw.registers, rw.rom, tech.rotator。*

和已發表的設計比較：他們的數字是 FPGA 資源，所以只比趨勢。摺疊用吞吐量換面積，Xilinx 的逐字串列 CORDIC、Intel 的摺疊式控制器和我們的 fold14 都一樣。管線暫存器要花正反器，只是 FPGA 的邏輯單元把它藏起來了。查表在有免費區塊 RAM 時很便宜，在標準元件裡卻是邏輯。直接旋轉向量能拿掉乘法器，Milik 和 Rudnicki 的旋轉單元也一樣。

## 第 16 頁：What these measurements cannot decide

*時間預算 31 秒；本段約 31 秒。數字來源：lim.estimates, lim.ladder, lim.scope, lim.ties, pnr.closure, rq1.cheapest.fold。*

我們的限制。同一個合成重跑，結果完全相同；但理應同面積的不同組態之間，面積差到 百分之 5.39，所以更小的差距都算平手，例如哪個摺疊式 CORDIC 最便宜就分不出來。我們只用了教學元件庫的一個慢速角落，功耗是沒有重複過的工具估計值，機器人也最多只用到輸入字長的 百分之 9.5。

## 第 17 頁：Use of AI tools

*時間預算 26 秒；本段約 26 秒。數字來源：無。*

這一頁說明我們怎麼使用 AI 工具。Claude Code 撰寫了設計規格、RTL、各種腳本、文獻搜尋與比較、分析，以及這份投影片和講稿的草稿，並由獨立的 AI 審查者逐一檢查。量測結果來自 EDA 工具。[TEAM：說明每位成員讀了哪些論文、自己重新推導了哪些結果。]

## 第 18 頁：References

*時間預算 10 秒；本段約 8 秒。數字來源：無。*

這些是我們引用的文獻；專案裡標出 AI 代理讀了什麼，我們讀了什麼寫在上一頁。
