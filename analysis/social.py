"""Drafts of posts for X and LinkedIn, written from the claims.

``make media`` (``python -m analysis.media``) writes them into ``social/``,
which is not committed: they are drafts for the student, rebuilt whenever
the measurements change so the numbers stay current. They are written in the
student's voice (first person singular) with placeholders in square brackets
for what only the student knows: the course name as they want it written,
the teammates to credit, the GitHub account that hosts the repository.

No number is typed here. Every number is a placeholder
``{claim:key|style}`` resolved from the registry of claims
(``analysis/media_numbers.py``); ``basis`` names the claim statements each
post's wording relies on, and the build stops when one of them changes.

Rules the build checks (``RULES``): an X thread of 5 to 7 posts, each within
280 characters as X counts them (a link 23, a CJK character 2); the first
post stands alone with the hero image and says that this is a course project
built with an AI coding agent; every later post but the closing one carries
one finding and its image; LinkedIn drafts of 150 to 300 words whose first
two lines carry the point; at most three hashtags, no emoji, no superlative
the data does not carry; every number from a claim; the placeholders marked.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from analysis.media_numbers import (EMOJI_RE, HASHTAG_RE, X_LIMIT, Number, plain, resolve, stray_numbers, words,
                                    x_length)

SOCIAL = "social"
REPO = "https://github.com/[YOUR-GITHUB-NAME]/park-transform-cordic"
PLACEHOLDERS = ("[COURSE NAME]", "[TEAMMATES TO CREDIT]", "[YOUR-GITHUB-NAME]")
# what only the student can say: their own part beside the AI agent's (the LinkedIn drafts must carry it)
OWN_PART = "[WHAT I DID MYSELF]"
THREAD_MIN, THREAD_MAX = 5, 7
LINKEDIN_MIN_WORDS, LINKEDIN_MAX_WORDS = 150, 300
MAX_HASHTAGS = 3
# words that claim more than the data carries (sales language, novelty, rankings no claim states)
BANNED = re.compile(r"\b(?:novel|first[- ]ever|world'?s|breakthrough|revolutionar\w*|state[- ]of[- ]the[- ]art|"
                    r"cutting[- ]edge|game[- ]chang\w*|groundbreaking|unprecedented|best|fastest|blazing|"
                    r"amazing|incredible|massive|huge|insane|excited to (?:share|announce))\b"
                    r"|首創|首次|突破性|革命性|最快|最佳|驚人|超強", re.I)


@dataclass
class Post:
    image: str                                 # docs/media file posted with it, "" for the closing post
    en: str
    zh: str
    basis: dict[str, str] = field(default_factory=dict)


# ------------------------------------------------------------------ X thread

THREAD = [
    Post("docs/media/hero.png",
         "1/5 Course project ([COURSE NAME]): a fixed-point Park transform for robot-joint motor control in five "
         "architectures, RTL to routed layout (32 nm). Claude Code, an AI coding agent, designed, wrote and analysed "
         "it under our direction; EDA tools measured it.",
         "1/5 [COURSE NAME] 期末專題：替機器人關節馬達控制器做一個定點數 Park 轉換，五種硬體架構，從 "
         "SystemVerilog RTL 做到 32 奈米元件庫的佈局繞線。設計、程式、分析和這些草稿都由 AI 程式開發代理 "
         "Claude Code 在我們的指導下完成；量測由 EDA 工具執行。",
         {"pnr.closure": "every default design closes after layout"}),
    Post("docs/media/design_space.png",
         "2/5 Area vs time per transform, {rq1.target:n_all|int} configurations. Of those accurate "
         "enough, only lut256 (sine table), rfold8 and rpipe8 (rotators) are not clearly beaten (tie: within "
         "{ans.conditions:area_thr|pct1} area, {ans.conditions:period_thr|pct1} time). Folding: "
         "{tech.folding:fold_area_ratio|x2} the pipelined area, one result every {ans.fold_price:fold14|ns1} "
         "instead of {ans.fold_price:pipe14|ns1}.",
         "2/5 面積對每次轉換時間，{rq1.target:n_all|int} 種組態。達到精度目標的組態中，只有 lut256（正弦查表）、"
         "rfold8 和 rpipe8（旋轉器）沒有被其他組態明顯勝過（平手：面積差 {ans.conditions:area_thr|pct1}、時間差 "
         "{ans.conditions:period_thr|pct1} 以內）。摺疊：CORDIC 面積剩 {tech.folding:fold_area_ratio|x2}，但每 "
         "{ans.fold_price:fold14|ns1} 才出一個結果，管線化每 {ans.fold_price:pipe14|ns1} 一個。",
         {"rq1.front_time": "the configurations no other one dominates beyond the variation are lut256, rfold8 "
                            "and rpipe8",
          "lim.ties": "spreads between configurations expected to cost the same, not run-to-run noise",
          "ans.fold_price": "the folded CORDIC's area saving costs throughput",
          "tech.folding": "folding (resource sharing) makes the core smaller beyond the variation"}),
    Post("docs/media/arm.mp4",
         "3/5 More throughput for the control loop? Not here. With the RTL in a simulated arm's "
         "loop, a folded CORDIC (new input every {ans.throughput:ii_fold14|int} cycles) and a pipelined one (every "
         "cycle) leave identical traces: each tick waits on two dependent transforms. A stream gains: "
         "{ans.throughput:ratio|x1} the rate.",
         "3/5 吞吐量高，對控制迴路有幫助嗎？這裡沒有。把 RTL 接進模擬手臂的電流迴路，摺疊式 CORDIC（每 "
         "{ans.throughput:ii_fold14|int} 個週期收一筆輸入）和管線化（每個週期一筆）留下完全相同的軌跡：每個"
         "控制週期都要等兩個前後相依的轉換。只有獨立向量串流受益：速率 {ans.throughput:ratio|x1}。",
         {"ans.throughput": "in the feedback loop the folded and the pipelined core leave identical traces; in a "
                            "stream the pipelined core sustains more than ten times the folded core's rate",
          "rq2.loop": "although their II differs"}),
    Post("docs/media/rotator.png",
         "4/5 Beyond the brief: a CORDIC that rotates the vector itself, a known technique, swaps the four "
         "multipliers for a constant gain correction. Here it cut cell area by {tech.rotator:rfold14_area_pct|apct1} "
         "(folded) and {tech.rotator:rpipe14_area_pct|apct1} (pipelined), same accuracy. The clock did not improve: "
         "the input scaling sets it.",
         "4/5 題目之外：讓 CORDIC 直接旋轉電流向量，就不需要一般的乘法器，只剩一個常數增益校正。這是已知的技術；"
         "在這裡它讓摺疊式核心的面積少了 {tech.rotator:rfold14_area_pct|apct1}、管線化少了 "
         "{tech.rotator:rpipe14_area_pct|apct1}，精度沒有變差。時脈沒有變快：輸入端的縮放決定了它。",
         {"tech.rotator": "replacing the four multipliers by a constant gain correction makes both schedules "
                          "smaller beyond the variation, two cycles shorter, lower in energy per transform and no "
                          "less accurate at N = 14; the rotators' clock ties with the multiplier cores' and is limited "
                          "by the input path, and after layout the folded rotator closes last"}),
    Post("",
         "5/5 Checks and limits: {ver.regression:vcs_tx|int} RTL transactions, {ver.regression:mismatches|int} "
         "mismatches against bit-exact models. Power and energy are tool estimates; one slow process corner, one robot "
         "trajectory. Every number links to the CSV it comes from: " + REPO + " With [TEAMMATES TO CREDIT].",
         "5/5 驗證與限制：{ver.regression:vcs_tx|int} 筆 RTL 交易，與位元精確模型比對 "
         "{ver.regression:mismatches|int} 筆不符。功耗與能量是工具估計值；只跑一個製程角、一條機器人軌跡。"
         "每個數字都連到來源 CSV：" + REPO + " 合作夥伴：[TEAMMATES TO CREDIT]",
         {"ver.regression": "the regression found no mismatch, loss, duplicate or stale result on either simulator",
          "lim.estimates": "power and energy are tool estimates"}),
]


# ------------------------------------------------------------------ LinkedIn

LINKEDIN_EN = """\
Does a robot joint's current loop need a pipelined transform? Here, no.
Our term project for [COURSE NAME] took one fixed-point Park transform through five hardware architectures, from SystemVerilog RTL to routed layout, and measured what each costs. Team: [TEAMMATES TO CREDIT].

Results (SAED 32 nm library):

• Loop against stream. With the RTL in the current loop of a simulated robot arm, a folded CORDIC (a new input every {ans.throughput:ii_fold14|int} cycles) and a pipelined one (every cycle) left identical traces. Only a stream of independent vectors gains, at {ans.throughput:ratio|x1} the rate. At the robot's {ans.conditions:rate_khz|khz} tick not even latency limits the loop.
• Cost at equal accuracy ({rq1.target:target|pu} peak error), after synthesis at {ans.conditions:period|ns3}: cheapest passing sine table {rq1.brief_order:lut|area}, every passing folded CORDIC {rq1.brief_order:fold_min|areak} to {rq1.brief_order:fold_max|area}, cheapest pipelined CORDIC {rq1.brief_order:pipe|area}. Not general: at {ans.cost_conditions:p_hi|ns1} the table and folded CORDIC tie, and at half the target the folded CORDIC is smallest.
• Smaller is not lower energy: the folded CORDIC has {tech.folding:fold_area_ratio|x2} the pipelined one's area but spends {tech.folding:fold_energy_post|x2} its energy per transform after layout (tool estimates).
• Rotating the current vector with the CORDIC itself, a known technique, replaces the four multipliers by a constant gain correction: {tech.rotator:rfold14_area_pct|spct1} area folded, {tech.rotator:rpipe14_area_pct|spct1} pipelined, same accuracy. The clock did not improve.
• {ver.regression:vcs_tx|int} RTL transactions, {ver.regression:mismatches|int} mismatches against bit-exact models.

Limits: one slow library corner, power from tools, one robot trajectory using a small part of the input range.

How it was made: Claude Code, an AI coding agent, wrote the design contract, RTL, scripts, analysis and these drafts under our direction; the measurements come from running that code with Synopsys and Cadence tools. My own part: [WHAT I DID MYSELF]. Every number links to its CSV: """ + REPO + """

#VLSI #DigitalDesign #MotorControl
"""

LINKEDIN_ZH = """\
機器人關節的電流迴路，需要管線化的座標轉換嗎？在這裡，不需要。
我們在 [COURSE NAME] 的期末專題，把同一個定點數 Park 轉換做成五種硬體架構，從 SystemVerilog RTL 一路做到佈局繞線，量測每一種的代價。團隊：[TEAMMATES TO CREDIT]。

結果（SAED 32 奈米教學元件庫）：

• 迴路與串流。把 RTL 接進模擬機械手臂的電流迴路，摺疊式 CORDIC（每 {ans.throughput:ii_fold14|int} 個週期收一筆輸入）和管線化（每個週期一筆）留下完全相同的軌跡。只有獨立向量的串流受益，速率是 {ans.throughput:ratio|x1}。在機器人 {ans.conditions:rate_khz|khz} 的控制頻率下，連延遲都不會限制迴路。
• 精度相同（峰值誤差 {rq1.target:target|pu}）時的面積，合成時脈限制 {ans.conditions:period|ns3}：達標的正弦查表最小 {rq1.brief_order:lut|area}，達標的摺疊式 CORDIC 都在 {rq1.brief_order:fold_min|areak} 到 {rq1.brief_order:fold_max|area}，管線化 CORDIC 最小 {rq1.brief_order:pipe|area}。這不是通則：時脈放寬到 {ans.cost_conditions:p_hi|ns1} 時查表和摺疊式 CORDIC 打平，精度目標減半時摺疊式 CORDIC 最小。
• 面積小不代表能量低：摺疊式 CORDIC 面積是管線化的 {tech.folding:fold_area_ratio|x2}，佈局後每次轉換的能量卻是 {tech.folding:fold_energy_post|x2}（工具估計值）。
• 讓 CORDIC 直接旋轉電流向量（已知的技術），四個乘法器換成一個常數增益校正：摺疊式面積 {tech.rotator:rfold14_area_pct|spct1}、管線化 {tech.rotator:rpipe14_area_pct|spct1}，精度相同。時脈沒有變快。
• {ver.regression:vcs_tx|int} 筆 RTL 交易，與位元精確模型比對 {ver.regression:mismatches|int} 筆不符。

限制：只有一個慢速製程角，功耗與能量是工具估計，機器人只跑一條軌跡，只用到輸入範圍的一小部分。

怎麼做出來的：設計規格、RTL、腳本、分析和這些草稿，都由 AI 程式開發代理 Claude Code 在我們的指導下撰寫；量測結果則是用 Synopsys 與 Cadence 工具執行這些程式得到的。我自己負責的部分：[WHAT I DID MYSELF]。每個數字都連到來源 CSV：""" + REPO + """

#VLSI #DigitalDesign #MotorControl
"""

LINKEDIN_BASIS = {
    "ans.throughput": "in the feedback loop the folded and the pipelined core leave identical traces; in a stream "
                      "the pipelined core sustains more than ten times the folded core's rate",
    "rq2.answer": "at the robot's control rate neither II nor latency limits the loop",
    "rq1.brief_order": "at comparable accuracy the brief's three architectures order lut < fold < pipe in area",
    "ans.cost_conditions": "the area order of the brief's architectures depends on the conditions",
    "tech.folding": "folding (resource sharing) makes the core smaller beyond the variation at equal latency and "
                    "raises the energy per transform, post-synthesis and post-route",
    "tech.rotator": "replacing the four multipliers by a constant gain correction makes both schedules "
                          "smaller beyond the variation, two cycles shorter, lower in energy per transform and no "
                          "less accurate at N = 14; the rotators' clock ties with the multiplier cores' and is limited "
                          "by the input path, and after layout the folded rotator closes last",
    "ver.regression": "the regression found no mismatch, loss, duplicate or stale result on either simulator",
    "lim.estimates": "power and energy are tool estimates",
    "lim.scope": "the robot loop exercises a small part of the input word",
}

AI_SENTENCE = {"en": "Claude Code", "zh": "Claude Code"}
COURSE_WORDS = {"en": re.compile(r"\b(?:course|term) project\b", re.I), "zh": re.compile(r"期末專題|課程專題")}


# ------------------------------------------------------------------- build

@dataclass
class Draft:
    name: str                 # file under social/
    lang: str
    kind: str                 # x or linkedin
    texts: list[str]          # marked texts (one per post, or one)
    images: list[str]
    basis: dict[str, str]


@dataclass
class Drafts:
    drafts: list[Draft]
    numbers: list[tuple[str, int, Number]]
    R: dict
    ctx: object

    def files(self) -> dict[str, str]:
        out = {}
        for d in self.drafts:
            out[f"{SOCIAL}/{d.name}"] = render_draft(d)
        out[f"{SOCIAL}/numbers.md"] = numbers_md(self)
        out[f"{SOCIAL}/README.md"] = readme_md(self)
        return out


def build(R: dict, ctx) -> Drafts:
    from analysis.media import BasisChanged, RuleBroken, check_basis
    numbers: list[tuple[str, int, Number]] = []

    def res(name, i, template, lang):
        nums: list[Number] = []
        out = resolve(template, R, lang, nums)
        numbers.extend((name, i, n) for n in nums)
        return out

    basis_all = {f"X thread post {i + 1}": p.basis for i, p in enumerate(THREAD)}
    basis_all["LinkedIn"] = LINKEDIN_BASIS
    bad = check_basis(R, basis_all)
    if bad:
        raise BasisChanged("\n".join(bad))
    drafts = []
    for lang in ("en", "zh"):
        name = f"x_thread_{lang}.md"
        texts = [res(name, i + 1, getattr(p, lang), lang) for i, p in enumerate(THREAD)]
        drafts.append(Draft(name, lang, "x", texts, [p.image for p in THREAD],
                            {k: v for p in THREAD for k, v in p.basis.items()}))
    for lang, tpl in (("en", LINKEDIN_EN), ("zh", LINKEDIN_ZH)):
        name = f"linkedin_{lang}.md"
        drafts.append(Draft(name, lang, "linkedin", [res(name, 1, tpl, lang)], ["docs/media/hero.png"],
                            LINKEDIN_BASIS))
    d = Drafts(drafts, numbers, R, ctx)
    problems = rule_problems(d)
    if problems:
        raise RuleBroken("\n".join(problems))
    return d


def rule_problems(d: Drafts) -> list[str]:
    out = []
    for dr in d.drafts:
        where = f"{SOCIAL}/{dr.name}"
        whole = "\n".join(plain(t) for t in dr.texts)
        for t in dr.texts:
            stray = stray_numbers(t)
            if stray:
                out.append(f"{where}: digits that come from no claim: {stray}")
        if EMOJI_RE.search(whole):
            out.append(f"{where}: emoji")
        tags = HASHTAG_RE.findall(whole)
        if len(tags) > MAX_HASHTAGS:
            out.append(f"{where}: {len(tags)} hashtags, more than {MAX_HASHTAGS}")
        m = BANNED.search(whole)
        if m:
            out.append(f"{where}: '{m.group(0)}' claims more than the data carries")
        for ph in PLACEHOLDERS:
            if ph not in whole:
                out.append(f"{where}: placeholder {ph} missing")
        if dr.kind == "linkedin" and OWN_PART not in whole:
            out.append(f"{where}: placeholder {OWN_PART} missing: the student's own part beside the AI agent's")
        if not re.search(r"\bAI\b", whole) or AI_SENTENCE[dr.lang] not in whole:
            out.append(f"{where}: does not say that an AI coding agent (Claude Code) wrote the code")
        if REPO not in whole:
            out.append(f"{where}: no link to the repository")
        if dr.kind == "x":
            if not THREAD_MIN <= len(dr.texts) <= THREAD_MAX:
                out.append(f"{where}: {len(dr.texts)} posts, not {THREAD_MIN} to {THREAD_MAX}")
            for i, (t, img) in enumerate(zip(dr.texts, dr.images), 1):
                n = x_length(t)
                if n > X_LIMIT:
                    out.append(f"{where}: post {i} is {n} characters as X counts them, over {X_LIMIT}")
                if not plain(t).startswith(f"{i}/{len(dr.texts)} "):
                    out.append(f"{where}: post {i} does not start with its number {i}/{len(dr.texts)}")
                if not img and i != len(dr.texts):
                    out.append(f"{where}: post {i} has no image (only the closing post may have none)")
            first = plain(dr.texts[0])
            if dr.images[0] != "docs/media/hero.png":
                out.append(f"{where}: the first post does not carry the hero image")
            if not COURSE_WORDS[dr.lang].search(first) or AI_SENTENCE[dr.lang] not in first:
                out.append(f"{where}: the first post does not say it is a course project built with an AI agent")
        else:
            n = words(dr.texts[0], dr.lang)
            if not LINKEDIN_MIN_WORDS <= n <= LINKEDIN_MAX_WORDS:
                out.append(f"{where}: {n:.0f} words, not {LINKEDIN_MIN_WORDS} to {LINKEDIN_MAX_WORDS}")
            lines = plain(dr.texts[0]).splitlines()
            if len(lines) < 2 or not lines[0].strip() or not lines[1].strip():
                out.append(f"{where}: the first two lines must carry the point")
    return out


# ---------------------------------------------------------------- writing

def render_draft(d: Draft) -> str:
    zh = d.lang == "zh"
    if d.kind == "x":
        head = ["# X 討論串（草稿，繁體中文）" if zh else "# X thread (draft, English)", "",
                ("由 `make media` 從量測結果產生；數字都來自 `report/claims.py`（來源見 `numbers.md`）。發文前請把方括號"
                 "內的文字換成你的資訊，並重新檢查字數。" if zh else
                 "Generated by `make media` from the measurements; every number comes from `report/claims.py` (sources "
                 "in `numbers.md`). Replace the bracketed placeholders before posting and recheck the length."), ""]
        out = head
        for i, (t, img) in enumerate(zip(d.texts, d.images), 1):
            n = x_length(t)
            media = f"`{img}`" if img else ("無圖" if zh else "no image")
            out += [f"## {i}/{len(d.texts)}", "",
                    f"*{'圖' if zh else 'Image'}: {media}; {'X 計算長度' if zh else 'length as X counts it'} "
                    f"{n} / {X_LIMIT}*", "", plain(t), ""]
        return "\n".join(out)
    n = words(d.texts[0], d.lang)
    head = ["# LinkedIn 貼文（草稿，繁體中文）" if zh else "# LinkedIn post (draft, English)", "",
            (f"由 `make media` 產生；約 {n:.0f} 個詞（每兩個中文字算一個詞）。建議附圖：`docs/media/hero.png`。"
             "發文前請把方括號內的文字換成你的資訊。" if zh else
             f"Generated by `make media`; {n:.0f} words. Suggested image: `docs/media/hero.png`. Replace the "
             "bracketed placeholders before posting."), "", "---", ""]
    return "\n".join(head + [plain(d.texts[0]).rstrip(), ""])


def numbers_md(d: Drafts) -> str:
    from report.claims import number_record
    rows, seen = [], set()
    for name, i, n in d.numbers:
        key = (name, i, n.printed, n.claim, n.key)
        if key in seen:
            continue
        seen.add(key)
        kind, stage = number_record(d.ctx, d.R[n.claim].claim, n.sources, n.derived)
        where = f"{name} post {i}" if name.startswith("x_") else name
        src = "; ".join(f"`{f}`: {col}" for f, col in n.sources)
        rows.append(f"| {where} | {n.printed} | `{n.claim}` ({n.key}) | {kind} | {stage} | {src} |")
    return "\n".join(["# Where every number of the drafts comes from", "",
                      "Generated by `make media`. One row per number of each draft: the claim of `report/claims.py` "
                      "it comes from, its kind and stage, and the file and column the claim read it from.", "",
                      "| Draft | Printed | Claim (value) | Kind | Stage | Source |", "|---|---|---|---|---|---|",
                      *rows, ""])


def readme_md(d: Drafts) -> str:
    return "\n".join([
        "# Drafts of posts (not committed)", "",
        "Written by `make media` (`analysis/social.py`) from the registry of claims, so the numbers follow the "
        "measurements; `make media-check` checks the rules below and says when these files are stale. They are "
        "drafts in your voice: change the wording, keep the numbers (or rerun `make media` after the results "
        "change).", "",
        "| File | What |", "|---|---|",
        "| `x_thread_en.md`, `x_thread_zh.md` | the X thread in English and Traditional Chinese (Taiwan), one image "
        "per post from `docs/media/` (the closing post has none) |",
        "| `linkedin_en.md`, `linkedin_zh.md` | the LinkedIn post in English and Traditional Chinese |",
        "| `numbers.md` | every number of the drafts with its claim, kind, stage and source |", "",
        "Placeholders to replace: `[COURSE NAME]` (the course name as you want it written), `[TEAMMATES TO "
        "CREDIT]`, `[YOUR-GITHUB-NAME]` (in the repository link), and in the LinkedIn drafts `[WHAT I DID MYSELF]` "
        "(your own part; the AI agent's part is stated beside it). X counts a link as 23 characters whatever its "
        "length; a placeholder is counted as written, so recheck a post's length if what replaces it is longer.", "",
        "Rules checked: a thread of 5 to 7 posts, each within 280 characters as X counts them (a CJK character "
        "counts 2); the first post stands alone with the hero image and says that this is a course project built "
        "with an AI coding agent; LinkedIn posts of 150 to 300 words (Chinese: two characters a word) whose first "
        "two lines carry the point; at most three hashtags, no emoji; no novelty or superlative the data does not "
        "carry (a CORDIC that rotates the vector itself is a known technique, `docs/related_work.md`); every "
        "number from a claim.", ""])


def write(root: Path, d: Drafts) -> list[str]:
    files = d.files()
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return sorted(files)


def stale(root: Path, d: Drafts) -> list[str]:
    """Drafts that exist under social/ but differ from what the build writes (social/ is not committed, so a
    missing draft is not a problem)."""
    out = []
    for rel, text in d.files().items():
        p = root / rel
        if p.exists() and p.read_text(encoding="utf-8") != text:
            out.append(f"stale draft: {rel} (run `make media`; it is not committed)")
    return out
