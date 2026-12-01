"""What the slides say: titles, lines, figures, narration (English and
Traditional Chinese), time budgets, and the claim statements each slide
relies on.

No number is written here. A number is a placeholder ``{claim:key|style}``
resolved from the registry of claims (``slides/numbers.py``). The only digits
in this file are constants of the brief and the design contract (word widths,
N = 14, UNROLL values, the 16 x 18 multiplier) and configuration names, which
the checks allow by name (``slides/rules.py``).

``basis`` maps a claim id to a phrase of that claim's statement: the slide's
wording was written against that statement. If a claim's statement is changed
(because the results changed and the old one no longer held), the build
stops at every slide that relied on it, so the slide is reworded too.

The narration is a draft for the students: they record it in their own
words. Each slide's English text fits its time budget at 140 words per
minute (``slides/rules.py``); the Chinese text says the same, with the same
numbers.
"""
from __future__ import annotations

from dataclasses import dataclass, field

TEAM = "[TEAM NAME]"
MEMBERS = "[MEMBER 1 NAME, STUDENT NUMBER] · [MEMBER 2 NAME, STUDENT NUMBER] · [MEMBER 3 NAME, STUDENT NUMBER]"
DECK_TITLE = "Table, folded or pipelined CORDIC: what a robot-joint Park transform costs in hardware"


@dataclass
class SlideText:
    id: str
    budget_s: int
    layout: str                       # title, wide, robot, ai, refs
    title: str
    lines: list[str] = field(default_factory=list)
    figure: str = ""
    fig_h: float = 3.6                # inches; the three lines below take the rest
    notes_en: str = ""
    notes_zh: str = ""
    basis: dict[str, str] = field(default_factory=dict)
    claims: list[str] = field(default_factory=list)   # cited without a placeholder (figures, basis)


SLIDES = [
    SlideText(
        "title", 12, "title", DECK_TITLE,
        lines=["DSP in VLSI Design · term project, Implementation track",
               TEAM + " · " + MEMBERS,
               "Draft for the team. Every number in this deck and its narration is computed from the measurements "
               "by report/claims.py; slides/numbers.csv traces each one to its file and column."],
        notes_en="We are [TEAM NAME]. We built a fixed-point Park transform core for a robot joint's motor controller "
                 "in five architectures, and measured what each one costs.",
        notes_zh="我們是 [TEAM NAME]。我們替機器人關節的馬達控制器做了定點數 Park 轉換核心，實作五種架構，量測每一種的代價。",
    ),
    SlideText(
        "question", 26, "wide",
        "Two questions: what each engine costs at equal accuracy, and who gains from higher throughput",
        lines=["Cost: quarter-wave table, folded CORDIC, pipelined CORDIC, each meeting {rq1.target:target|pu} "
               "peak error",
               "Throughput: does a lower initiation interval help one feedback loop, a stream, or both?"],
        figure="question",
        notes_en="Two questions. First: what do a quarter-wave table, a folded CORDIC and a pipelined CORDIC cost when"
                 " all three reach a peak error of {rq1.target:target|pu}? Second: does higher throughput help a "
                 "single feedback loop, like a joint's current controller ticking every {ans.conditions:tick_us|us}, a"
                 " stream of independent vectors, or both?",
        notes_zh="兩個問題。第一：四分之一波查表、摺疊式和管線化 CORDIC，在峰值誤差都達到 {rq1.target:target|pu}時，各要花多少硬體？第二：更高的吞吐量，幫助的是單一回授迴路，例如每 "
                 "{ans.conditions:tick_us|us}執行一次的關節電流控制器，還是一串獨立的向量，或兩者都有？",
    ),
    SlideText(
        "transform", 24, "wide", "The Park transform rotates the current vector by the electrical angle",
        lines=["One mode bit selects forward or inverse, request by request, on the same hardware",
               "Data: 16-bit words with 14 fractional bits; angle: a 16-bit full-turn code",
               "Given cos θ and sin θ: four multiplications, two additions, one rounding"],
        figure="transform",
        notes_en="The Park transform rotates the measured current vector by the electrical angle into the rotor frame;"
                 " the inverse rotates the voltage command back. Words are 16-bit fixed point. Given cosine and sine "
                 "it is four multiplications and two additions, rounded once. The architectures differ in how they get"
                 " the rotation.",
        notes_zh="Park 轉換把量到的電流向量依電氣角旋轉到轉子座標，反轉換再把電壓命令轉回來。資料是 16 位元定點數。有了 cos 和 "
                 "sin，就是四個乘法、兩個加法，最後捨入一次。各架構的差別在於怎麼得到這個旋轉。",
    ),
    SlideText(
        "architectures", 34, "wide", "The brief's three engines feed one shared datapath of four multipliers",
        lines=["Grey: registers; hatched: alignment registers carrying x, y and mode beside the angle path",
               "Folded CORDIC: one micro-rotation stage reused N times (folding [12]) plus a load, so II = N + 1",
               "Pipelined CORDIC: a register after each of the N stages (pipelining [12]), so II = 1"],
        figure="architectures",
        basis={"cyc.contract": "equal the designed values in every configuration"},
        notes_en="All three engines feed cosine and sine to one datapath of four multipliers with registered products."
                 " The table reads two ROM copies at once. A CORDIC rotates by micro-rotations, each adding a shifted "
                 "copy of the other coordinate. Folding reuses one stage N times, so a request enters every N plus one"
                 " cycles: the initiation interval, II. Pipelining registers every stage, so II is one. Both take "
                 "{cyc.contract:lat_fold14|int} cycles; the table {cyc.contract:lat_lut256|int}.",
        notes_zh="三種引擎都把 cos 和 sin 送進同一條有四個乘法器的資料路徑。查表同時讀兩份 ROM。CORDIC 用微旋轉轉動，每一步加上另一個座標的移位值。摺疊讓一級硬體用 N 次，所以每 N "
                 "加一個週期才收一筆請求，這叫啟動間隔 II。管線化在每一級後面放暫存器，所以 II 是一。兩者延遲都是 {cyc.contract:lat_fold14|int} 個週期，查表 "
                 "{cyc.contract:lat_lut256|int} 個。",
    ),
    SlideText(
        "verification", 30, "wide",
        "Every regression, experiment and robot run matched the bit-exact integer model",
        lines=["Two oracles: a float64 rotation for accuracy, an integer model per architecture for every bit",
               "Regression: {ver.regression:vcs_tx|big} transactions on VCS, {ver.regression:xrun_tx|big} on "
               "Xcelium, {ver.regression:mismatches|int} mismatches",
               "One gap: from unknown register values the fold14u4 netlist gives unknown outputs"],
        figure="verification",
        basis={"ver.regression": "no mismatch, loss, duplicate or stale result on either simulator",
               "ver.experiments": "matched the integer model",
               "ver.gate": "computes the integer model's results",
               "ver.robot": "computes what the integer model computes",
               "lim.xinit": "one unrolled folded netlist cannot be simulated from unknown register values"},
        claims=["lim.xinit"],
        notes_en="Two oracles: a float64 rotation for accuracy, and a bit-exact integer model of each architecture. "
                 "The regression ran {ver.regression:vcs_tx|big} transactions on VCS and {ver.regression:xrun_tx|big} "
                 "on Xcelium, the accuracy sweep another {ver.experiments:acc_tx|big}: no mismatch, loss or stale "
                 "result, nor at gate level, after layout or in the robot. One gap: from unknown register values the "
                 "fold14u4 netlist gives unknown outputs.",
        notes_zh="兩個參考模型：float64 旋轉量精度，每個架構的整數模型逐位元比對。回歸測試在 VCS 跑了 {ver.regression:vcs_tx|big}筆交易，Xcelium "
                 "{ver.regression:xrun_tx|big}筆，精度掃描再 {ver.experiments:acc_tx|big}筆，全部相符；閘級、佈局後和機器人也一樣。唯一缺口：fold14u4 "
                 "的網表從未知初值開始時輸出未知。",
    ),
    SlideText(
        "accuracy", 30, "wide", "Table depth and iteration count set the error",
        lines=["Each doubling of the table divides the peak error by {tech.depth:factor_min|f2} to "
               "{tech.depth:factor_max|f2}",
               "Two more micro-rotations divide it by {tech.iterations:fold_first|f2}, falling to "
               "{tech.iterations:fold_last|f2} near the output rounding",
               "{rq1.target:n_fail|int} of {rq1.target:n_all|int} configurations miss the target: "
               "{rq1.target:failing|name}"],
        figure="accuracy",
        basis={"tech.depth": "roughly halves the LUT's peak error",
               "tech.iterations": "by a factor that shrinks as the error approaches the output rounding",
               "conn.precision": "not the internal word lengths, set the error",
               "rq1.target": "only LUT and CORDIC configurations below the default precision miss the target"},
        notes_en="Accuracy is the RTL output against the float64 rotation over all 65,536 angle codes and seeded "
                 "vectors. The table's error is its angle grid: each doubling halves it. The CORDIC's is the angle "
                 "left after N micro-rotations: two more divide it by {tech.iterations:fold_first|f2} at first, by "
                 "{tech.iterations:fold_last|f2} near the output rounding. Internal word lengths, the integer model "
                 "predicts, do not limit it.",
        notes_zh="精度是 RTL 輸出對 float64 旋轉，涵蓋全部 65,536 個角度編碼與固定種子向量。查表的誤差來自角度格點，表格每加倍誤差減半。CORDIC 的誤差是 N "
                 "次微旋轉後剩下的角度：多兩步，起初除以 {tech.iterations:fold_first|f2}，接近輸出捨入時只除以 "
                 "{tech.iterations:fold_last|f2}。整數模型預測內部字長不是限制。",
    ),
    SlideText(
        "area", 36, "wide",
        "At the target and a {ans.conditions:period|ns3} clock the table is the smallest of the brief's three "
        "engines, the pipelined CORDIC the largest",
        lines=["{rq1.brief_order:lut_name|name} {rq1.brief_order:lut|area} < folded CORDIC "
               "{rq1.brief_order:fold_min|areak} to {rq1.brief_order:fold_max|area} < "
               "{rq1.brief_order:pipe_name|name} {rq1.brief_order:pipe|area} (after synthesis)",
               "Each step is larger than the {rq1.brief_order:area_thr|pct1} area tie threshold (see the limits)",
               "Not general: at {ans.cost_conditions:p_hi|ns3} lut256 and fold14 tie; at half the target, folded "
               "CORDIC is smallest"],
        figure="area_accuracy",
        basis={"rq1.brief_order": "order lut < fold < pipe in area, each step beyond the area variation",
               "ans.cost_conditions": "the area order of the brief's architectures depends on the conditions",
               "lim.ties": "spreads between configurations expected to cost the same, not run-to-run noise",
               "rq1.cheapest.fold": "every qualifying fold configuration costs the same within the area variation"},
        notes_en="Cost at equal accuracy, all synthesised at a {ans.conditions:period|ns3} clock: the cheapest table, "
                 "{rq1.brief_order:lut_name|name}, {rq1.brief_order:lut|area}; every folded CORDIC "
                 "{rq1.brief_order:fold_min|areak} to {rq1.brief_order:fold_max|area}; the cheapest pipelined, "
                 "{rq1.brief_order:pipe_name|name}, {rq1.brief_order:pipe|area}. Each step exceeds the "
                 "{rq1.brief_order:area_thr|pct1} tie threshold. But the order is not general: at "
                 "{ans.cost_conditions:p_hi|ns3} the table and folded CORDIC tie, and at half the target the folded "
                 "CORDIC is smallest.",
        notes_zh="同精度的代價，全在 {ans.conditions:period|ns3}的時脈下合成：最便宜的查表 {rq1.brief_order:lut_name|name} 要 "
                 "{rq1.brief_order:lut|area}；摺疊式 CORDIC 都在 {rq1.brief_order:fold_min|areak}到 "
                 "{rq1.brief_order:fold_max|area}；最便宜的管線化 {rq1.brief_order:pipe_name|name} 要 "
                 "{rq1.brief_order:pipe|area}。每一級差距都超過 {rq1.brief_order:area_thr|pct1} 的平手門檻。但這不是通則：時脈 "
                 "{ans.cost_conditions:p_hi|ns3}時查表和摺疊式打平，精度目標減半時摺疊式最小。",
    ),
    SlideText(
        "folding", 31, "wide",
        "Folding keeps {tech.folding:fold_area_ratio|x2} of the pipelined CORDIC's area and raises the II from "
        "{tech.folding:fold_ii_pipe|int} to {tech.folding:fold_ii|int}",
        lines=["Same latency, {tech.folding:fold_latency|int} cycles; {tech.folding:fold_ff|int} flip-flops instead "
               "of {tech.folding:fold_ff_pipe|int}",
               "Energy per transform {tech.folding:fold_energy_pre|x2} before layout (estimate): clock, registers "
               "and leakage for {tech.folding:fold_ii|int} cycles",
               "At the robot's duty {tech.folding:fold_duty_power|x2} the power, but that is idle clocking of an "
               "ungated core (estimate)"],
        figure="folding",
        basis={"tech.folding": "makes the core smaller beyond the variation at equal latency and raises the energy "
                               "per transform, post-synthesis and post-route; at the robot duty, where idle clocking "
                               "and leakage dominate an ungated core, the folded core draws less power"},
        notes_en="At N = 14 the folded core keeps {tech.folding:fold_area_ratio|x2} of the pipelined area and "
                 "{tech.folding:fold_ff|int} of {tech.folding:fold_ff_pipe|int} flip-flops at equal latency, but "
                 "accepts a request only every {tech.folding:fold_ii|int} cycles: {tech.folding:fold_energy_pre|x2} "
                 "the energy per transform, an estimate. At the robot's duty it draws "
                 "{tech.folding:fold_duty_power|x2} the power, almost all of it idle clocking and leakage of an "
                 "ungated core.",
        notes_zh="N = 14 時，摺疊式核心只用管線化 {tech.folding:fold_area_ratio|x2}的面積、{tech.folding:fold_ff_pipe|int} 個正反器中的 "
                 "{tech.folding:fold_ff|int} 個，延遲相同，但每 {tech.folding:fold_ii|int} 個週期才收一筆請求：每次轉換的能量是 "
                 "{tech.folding:fold_energy_pre|x2}，這是估計值。在機器人的工作週期下功耗只有 "
                 "{tech.folding:fold_duty_power|x2}，但幾乎都是沒有時脈閘控的閒置時脈與漏電。",
    ),
    SlideText(
        "rotator", 30, "wide",
        "Rotating the vector itself removes the four multipliers: {tech.rotator:rfold14_area_pct|apct1} less area "
        "than fold14, but no faster clock",
        lines=["A known technique ([2], [3], [16]); only a constant gain correction of the inputs remains",
               "rpipe14: {tech.rotator:rpipe14_area_pct|apct1} less than pipe14; both "
               "{tech.rotator:rfold14_latency_less|int} cycles shorter, no less accurate",
               "Clock {tech.rotator:rfold14_period|ns3} against {tech.rotator:fold14_period|ns3}, a tie, set by the "
               "input path; after layout rfold14 closes last"],
        figure="rotator",
        basis={"tech.rotator": "makes both schedules smaller beyond the variation, two cycles shorter, lower in "
                               "energy per transform and no less accurate at N = 14; the rotators' clock ties with "
                               "the multiplier cores' and is limited by the input path, and after layout the folded "
                               "rotator closes last",
               "acc.rotator": "more accurate than the multiplier CORDIC at N = 12, 14 and 16"},
        notes_en="Beyond the brief we built a known alternative: a CORDIC that rotates the input vector itself. The "
                 "multipliers go; a constant gain correction stays, {tech.rotator:rfold14_scaling_pct|pct1} of "
                 "rfold14's area. Area falls {tech.rotator:rfold14_area_pct|apct1} folded and "
                 "{tech.rotator:rpipe14_area_pct|apct1} pipelined, latency by {tech.rotator:rfold14_latency_less|int} "
                 "cycles, accuracy holds. The clock did not improve: the correction's input path limits it.",
        notes_zh="題目之外，我們做了已知的替代：直接旋轉輸入向量的 CORDIC。乘法器拿掉了，只留常數增益校正，占 rfold14 面積的 "
                 "{tech.rotator:rfold14_scaling_pct|pct1}。摺疊式面積少 {tech.rotator:rfold14_area_pct|apct1}，管線化少 "
                 "{tech.rotator:rpipe14_area_pct|apct1}，延遲短 {tech.rotator:rfold14_latency_less|int} "
                 "個週期，精度不變。但時脈沒有變快，由校正的輸入路徑限制。",
    ),
    SlideText(
        "unfolding", 26, "wide",
        "Unfolding cuts fold14's time per transform by {tech.unfold_folded:fold_change_pct|apct1}, then reaches "
        "a plateau",
        lines=["II = C + 1, C = ceil(N / UNROLL): fold14's II {tech.unfold_folded:fold_ii_u1|int} → "
               "{tech.unfold_folded:fold_ii_u2|int} at UNROLL 2, → {tech.unfold_folded:fold_ii_u14|int} at UNROLL 14",
               "Time {tech.unfold_folded:fold_t1|ns3} → {tech.unfold_folded:fold_best|ns3}, area "
               "+{tech.unfold_folded:fold_area_change_pct|pct1}; lowest area × time: UNROLL "
               "{tech.unfold_folded:fold_at_best_unroll|int} and {tech.unfold_folded:fold_at_tied_unroll|int}, a tie",
               "Latency is shortest at UNROLL 2 for every kind; fold14u14 {cost.unfold_latency:fold14u14_ns|ns1} "
               "against {cost.unfold_latency:fold14_ns|ns1}"],
        figure="unfolding",
        basis={"tech.unfold_folded": "with a plateau of tied UNROLL values, at a larger area; the II falls only to "
                                     "ceil(N / UNROLL) + 1",
               "cost.unfold_latency": "only up to UNROLL 2"},
        claims=["tech.unfold_folded"],
        notes_en="Unfolding chains micro-rotations per clock. A folded core keeps its load cycle: fold14's II falls "
                 "from {tech.unfold_folded:fold_ii_u1|int} to {tech.unfold_folded:fold_ii_u2|int} at UNROLL 2 but only"
                 " to {tech.unfold_folded:fold_ii_u14|int} at UNROLL 14, while each cycle gets longer. Time per "
                 "transform reaches {tech.unfold_folded:fold_best|ns3} and stays flat, for "
                 "{tech.unfold_folded:fold_area_change_pct|pct1} more area.",
        notes_zh="展開是在一個時脈裡串接微旋轉。摺疊式核心的載入週期還在：fold14 的 II 在 UNROLL 2 從 {tech.unfold_folded:fold_ii_u1|int} 降到 "
                 "{tech.unfold_folded:fold_ii_u2|int}，UNROLL 14 也只到 "
                 "{tech.unfold_folded:fold_ii_u14|int}，每個週期卻變長。每次轉換的時間到 {tech.unfold_folded:fold_best|ns3}就持平，面積多 "
                 "{tech.unfold_folded:fold_area_change_pct|pct1}。",
    ),
    SlideText(
        "power", 32, "wide",
        "The coefficient hold cuts fold14's energy per transform from {cost.hold:without|pj2} to "
        "{cost.hold:measured|pj2}, but does not pay at the robot's rate",
        lines=["Without the hold the multipliers' coefficient inputs toggle {arch.hold_motivation:every_edge|f1} "
               "times per transform; with it {arch.hold_motivation:with_hold|f1}",
               "Its multiplexers add {cost.hold:area|area} and {cost.hold:leakage|uw2} of leakage",
               "Pays only above about {cost.hold:break_even|rate} transforms/s (straight-line estimate); the "
               "robot makes {cost.hold:duty_rate|rate}"],
        figure="power",
        basis={"cost.hold": "saves energy per transform at full rate but raises power at the robot's rate",
               "arch.hold_motivation": "with the hold they switch as rarely as in the pipelined core",
               "lim.estimates": "power and energy are tool estimates"},
        notes_en="Tool estimates again. The folded CORDIC's register after the rotation used to load every clock, so "
                 "the multipliers saw every intermediate angle. Holding it cuts their coefficient toggles from "
                 "{arch.hold_motivation:every_edge|f1} to {arch.hold_motivation:with_hold|f1} per transform and the "
                 "energy per transform by {cost.hold:saved_pct|pct1}. But its multiplexers leak: by a straight-line "
                 "estimate it pays only above {cost.hold:break_even|rate} transforms per second; the robot makes "
                 "{cost.hold:duty_rate|rate}.",
        notes_zh="這也是工具估計值。摺疊式 CORDIC 旋轉後的暫存器原本每個時脈都載入，乘法器看到每個中間角度。改成保持後，係數切換從每次 {arch.hold_motivation:every_edge|f1} "
                 "次降到 {arch.hold_motivation:with_hold|f1} 次，每次轉換的能量少 {cost.hold:saved_pct|pct1}。但多工器會漏電：依直線估計，每秒超過 "
                 "{cost.hold:break_even|rate}次轉換才划算，機器人每秒只有 {cost.hold:duty_rate|rate}次。",
    ),
    SlideText(
        "layout", 28, "wide",
        "After layout the clocks move, but not the area ranking or the stage that limits them",
        fig_h=3.85,
        lines=["Closing clocks: {pnr.closure:pnr_min|ns3} to {pnr.closure:pnr_max|ns3}, against "
               "{pnr.closure:syn_min|ns3} to {pnr.closure:syn_max|ns3} after synthesis",
               "Tool noise of up to {pnr.closure:noise|ps1}: only {lim.ladder:n_ordered|int} of "
               "{lim.ladder:n_pairs|int} clock pairs are ordered",
               "Layout adds {pnr.effects:growth_min|pct1} to {pnr.effects:growth_max|pct1} of cell area"],
        figure="layout",
        basis={"pnr.effects": "layout changes neither the ranking by cell area nor the stage that limits the clock",
               "lim.ladder": "only some pairs of the five designs are ordered",
               "pnr.closure": "every default design closes after layout"},
        notes_en="We placed and routed the five designs and signed them off on two corners; they close at "
                 "{pnr.closure:pnr_min|ns1} to {pnr.closure:pnr_max|ns1}. Moving the tool's margin by "
                 "{pnr.closure:margin_step|ps0} moves the slack by up to {pnr.closure:noise|ps1}, so only "
                 "{lim.ladder:n_ordered|int} of {lim.ladder:n_pairs|int} clock pairs are ordered. Layout changes "
                 "neither the area ranking nor the limiting stage.",
        notes_zh="五個設計都做了佈局繞線，在兩個角落簽核，收斂在 {pnr.closure:pnr_min|ns1}到 {pnr.closure:pnr_max|ns1}。工具餘裕只動 "
                 "{pnr.closure:margin_step|ps0}，時序餘量就變動多達 {pnr.closure:noise|ps1}，所以 {lim.ladder:n_pairs|int} 組時脈配對只有 "
                 "{lim.ladder:n_ordered|int} 組分得出快慢。佈局不改變面積排名，也不改變限制時脈的那一級。",
    ),
    SlideText(
        "robot", 30, "robot", "In the robot loop the folded and the pipelined core leave identical traces",
        lines=["Every Park transform computed by the RTL in VCS: two per {ans.conditions:tick_us|us} control tick",
               "Tracking error {robot.tracking:rms|deg4} RMS with every core; largest deviation from float64 "
               "{robot.tracking:dev_udeg|udeg}",
               "fold14 (II {ans.throughput:ii_fold14|int}) and pipe14 (II {ans.throughput:ii_pipe14|int}): "
               "identical, value for value and cycle for cycle"],
        basis={"rq2.loop": "give identical traces, although their II differs",
               "robot.tracking": "the choice of core does not change the tracking",
               "ver.robot": "computes what the integer model computes"},
        claims=["rq2.loop", "ver.robot"],
        notes_en="The RTL is in the loop of a simulated motor and arm: every transform is computed by the core's "
                 "simulation. The arm lifts to 45 degrees and back, tracking like the float64 run, "
                 "{robot.tracking:rms|deg4} RMS, within {robot.tracking:dev_udeg|udeg}. The folded and pipelined cores"
                 " leave identical traces: each tick needs the forward result before the inverse starts, so the II "
                 "never shows.",
        notes_zh="RTL 接在模擬馬達與手臂的迴路裡，每次轉換都由核心的模擬算出。手臂抬到 45 度再放下，追蹤和浮點版本一樣，均方根誤差 {robot.tracking:rms|deg4}，偏差不超過 "
                 "{robot.tracking:dev_udeg|udeg}。摺疊式和管線化核心的軌跡完全相同：每個週期都要等正轉換的結果反轉換才能開始，所以 II 顯現不出來。",
    ),
    SlideText(
        "answer", 32, "wide",
        "Our answer: a lower II helps a stream of vectors; at the robot's rate neither II nor latency limits the loop",
        lines=["Cost at the target and {ans.conditions:period|ns3}: {rq1.brief_order:lut_name|name} < folded "
               "CORDIC < {rq1.brief_order:pipe_name|name}; it changes with clock and target",
               "Stream: pipe14 sustains {ans.throughput:ratio|t1} fold14's rate; in the loop their traces are "
               "identical",
               "Loop: the slowest core limits it only at {rq2.answer:factor|t0} the robot's rate "
               "({rq2.answer:mhz|mhz} clock assumed)"],
        figure="answer",
        basis={"rq2.answer": "faster sustained throughput benefits a stream of independent vectors, not a single "
                             "feedback loop; at the robot's control rate neither II nor latency limits the loop",
               "rq1.brief_order": "order lut < fold < pipe in area",
               "ans.cost_conditions": "the area order of the brief's architectures depends on the conditions",
               "ans.throughput": "the pipelined core sustains more than ten times the folded core's rate",
               "ans.conditions": "leaves the core idle almost all the time"},
        notes_en="Under our conditions the table is the cheapest of the three engines and the pipelined CORDIC the "
                 "largest. A lower II helps a stream of independent vectors: the pipelined core sustains "
                 "{ans.throughput:ratio|t1} the folded core's rate. One feedback loop cannot use it: it waits for two "
                 "dependent transforms per tick. Even latency does not matter here: the slowest core would limit the "
                 "loop only at {rq2.answer:factor|t0} the robot's rate.",
        notes_zh="我們的答案：在我們的條件下，查表最便宜，管線化 CORDIC 最大。較低的 II 幫助獨立向量的串流：管線化的速率是摺疊式的 "
                 "{ans.throughput:ratio|t1}。單一回授迴路用不到，因為每個週期要等兩次前後相依的轉換。連延遲在這裡都不重要：最慢的核心也要到機器人速率的 "
                 "{rq2.answer:factor|t0}才會限制迴路。",
    ),
    SlideText(
        "comparison", 30, "wide",
        "Each trade-off points the same way here as in the published architectures",
        fig_h=3.95,
        lines=["Mapping: table [1]; CORDIC word-serial and parallel [2], [3]; rotator [2], [16]",
               "Ours: our RTL in standard cells; theirs: FPGA resources. Directions compare, numbers do not"],
        figure="comparison",
        basis={"rw.folding": "folding saves area at the cost of throughput",
               "rw.registers": "pipelining raises flip-flops and area beyond the variation",
               "rw.rom": "and not under the most relaxed one",
               "tech.rotator": "makes both schedules smaller beyond the variation"},
        notes_en="Published figures count FPGA resources, so we compare directions only. Folding saves area at the "
                 "cost of throughput in Xilinx's word-serial CORDIC and Intel's folded controller, as in fold14. "
                 "Pipeline registers cost flip-flops, which FPGA cells hide. A table is cheap where block RAM is free;"
                 " in standard cells it is logic. Rotating the vector removes the multipliers, as in Milik and "
                 "Rudnicki.",
        notes_zh="已發表的數字是 FPGA 資源，所以只比方向。摺疊以吞吐量換面積，Xilinx 的逐字串列 CORDIC、Intel 的摺疊式控制器和 fold14 都一樣。管線暫存器要花正反器，FPGA "
                 "的邏輯單元把它藏起來了。查表在有免費區塊 RAM 時便宜，在標準元件裡是邏輯。直接旋轉向量能拿掉乘法器，Milik 和 Rudnicki 也是如此。",
    ),
    SlideText(
        "limits", 26, "wide", "What these measurements cannot decide",
        lines=["Ties: within {lim.ties:area_thr|pct2} in area or {lim.ties:period_thr|pct2} in period, the "
               "spreads of configurations expected equal",
               "One slow corner of an educational library; power and energy are estimates, never repeated",
               "One trajectory, inputs up to {lim.scope:fwd_pct|pct1} of the word: the tracking result holds for "
               "this load only"],
        figure="clocks",
        basis={"lim.ties": "spreads between configurations expected to cost the same, not run-to-run noise",
               "lim.ladder": "only some pairs of the five designs are ordered",
               "lim.estimates": "power and energy are tool estimates",
               "lim.scope": "a small part of the input word",
               "rq1.cheapest.fold": "every qualifying fold configuration costs the same"},
        notes_en="Our limits. Synthesis reruns are identical, but configurations that should cost the same differ by "
                 "up to {lim.ties:area_thr|pct2} in area, so smaller differences are ties. We used one slow corner of "
                 "an educational library, power is an unrepeated tool estimate, and the robot used at most "
                 "{lim.scope:fwd_pct|pct1} of the input word.",
        notes_zh="我們的限制。合成重跑結果相同，但理應同面積的組態之間差到 "
                 "{lim.ties:area_thr|pct2}，更小的差距都算平手。只用了教學元件庫的一個慢速角落，功耗是沒重複過的工具估計，機器人最多只用到輸入字長的 "
                 "{lim.scope:fwd_pct|pct1}。",
    ),
    SlideText(
        "ai", 22, "ai", "Use of AI tools",
        notes_en="Claude Code wrote the design contract, the RTL, the scripts, the literature search and comparison, "
                 "the analysis and these drafts; independent AI reviewers checked each part. The EDA tools made the "
                 "measurements. [TEAM: say which papers each of us read and which results we re-derived.]",
        notes_zh="Claude Code 撰寫了設計規格、RTL、腳本、文獻搜尋與比較、分析和這些草稿，並由獨立的 AI 審查者檢查。量測由 EDA "
                 "工具完成。[TEAM：說明每位成員讀了哪些論文、重新推導了哪些結果。]",
    ),
    SlideText(
        "references", 8, "refs", "References",
        notes_en="Our sources; the repository marks what the AI agents read, the previous page what we read.",
        notes_zh="這些是引用文獻；專案標出 AI 代理讀了什麼，上一頁寫我們讀了什麼。",
    ),
]

# The page on the use of AI tools (course rule), from the facts the team gave.
AI_BLOCKS = [
    ("Tool and models",
     "Claude Code, Anthropic's command-line coding agent. Claude Fable 5.2 directed and integrated the work; Claude "
     "Opus 5.5 instances wrote and reviewed the individual parts. The Co-Authored-By line of a commit records "
     "the model that wrote it (a merge commit may lack it)."),
    ("Made by AI",
     "The design contract (docs/DESIGN.md), the RTL, the integer and float models, the testbench, harness and "
     "tests, the experiment, synthesis, layout and power scripts, the robot simulation, the diagrams, the literature "
     "search and comparison (the reading marks of docs/references.md are the AI agents'), the analysis, the report, "
     "and the drafts of these slides and the narration. Each part was built by one AI agent and checked by "
     "independent AI reviewers instructed to refute it; findings and fixes are in the git history."),
    ("Not made by AI",
     "The measurements: the EDA tools (Synopsys VCS, Design Compiler, IC Compiler, PrimeTime and PrimePower; "
     "Cadence Xcelium) running the committed scripts. The brief (SPEC.md) and the proposal were supplied by the "
     "team, who chose the tools and directed the work. The narration is recorded by the students."),
    ("Checked by the team (to be filled in by the team)",
     "[MEMBER 1: which reference papers you read and analysed, and what you checked or re-derived yourself]\n"
     "[MEMBER 2: the same]\n"
     "[MEMBER 3: the same]\n"
     "[TEAM: which numbers or derivations of this deck you re-derived by hand, and how]"),
]

# References cited on the slides, by their number in docs/references.md.
CITED = ("1", "2", "3", "4", "12", "15", "16")
