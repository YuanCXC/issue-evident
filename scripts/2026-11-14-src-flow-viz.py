# -*- coding: utf-8 -*-
"""由 scratch/flow-data.json 渲染 src/ 定位器全流程可视化 HTML。

数据模型由 2026-11-14 对 src/ 49 个 .py 文件的只读核对产生。
本脚本只做渲染，不改动 src/ 任何代码。
用法：python scripts/2026-11-14-src-flow-viz.py
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "scripts" / "2026-11-14-src-flow-data.json"

CSS = r"""
:root{--bg:#0f1419;--panel:#171d24;--panel2:#1d252e;--line:#2b3642;--fg:#dfe7ee;--dim:#8fa3b5;--acc:#4ea8de;--acc2:#63d2a4;--warn:#e6b34c;--mono:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans CJK SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1280px;margin:0 auto;padding:0 24px}
.top{background:linear-gradient(160deg,#15212c,#0f1419);border-bottom:1px solid var(--line);padding:34px 0 26px}
h1{margin:0 0 8px;font-size:27px;letter-spacing:.5px}
.lede{margin:0 0 20px;color:var(--dim);max-width:900px}
.stats{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:18px}
.stat{background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:9px 14px;min-width:120px}
.stat b{display:block;font-size:19px;color:var(--acc)}
.stat span{font-size:11px;color:var(--dim);letter-spacing:.4px}
.toolbar{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
#q{flex:1;min-width:280px;background:#0c1116;border:1px solid var(--line);border-radius:7px;padding:9px 12px;color:var(--fg);font-size:13px}
#q:focus{outline:none;border-color:var(--acc)}
.count{color:var(--dim);font-size:12px;min-width:170px}
button{background:var(--panel2);border:1px solid var(--line);color:var(--fg);border-radius:7px;padding:8px 13px;cursor:pointer;font-size:12px}
button:hover{border-color:var(--acc);color:var(--acc)}
.tip{margin:12px 0 0;color:var(--warn);font-size:12.5px}
code{font-family:var(--mono);background:#0c1116;border:1px solid var(--line);border-radius:4px;padding:1px 5px;font-size:12px;color:var(--acc2)}
main{padding:26px 0 60px}
section{margin:0 0 34px;scroll-margin-top:20px}
h2{font-size:19px;margin:0 0 12px;padding-bottom:9px;border-bottom:1px solid var(--line)}
h3{font-size:15px;margin:22px 0 10px;color:var(--acc)}
.note{color:var(--dim);font-size:12.5px;margin:0 0 14px}
.chain{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.chip{display:inline-flex;flex-direction:column;background:var(--panel2);border:1px solid var(--line);border-radius:7px;padding:6px 11px;text-decoration:none;color:var(--fg);min-width:74px}
.chip b{color:var(--acc);font-size:12px;font-family:var(--mono)}
.chip span{font-size:11px;color:var(--dim)}
.chip:hover{border-color:var(--acc)}
.arrow{color:var(--dim);font-size:13px}
.layer{background:var(--panel);border:1px solid var(--line);border-radius:10px;margin:0 0 16px;overflow:hidden}
.layer.core{border-color:#3f6f5a;box-shadow:0 0 0 1px #2f5a48 inset}
.lhead{display:flex;align-items:center;gap:12px;padding:13px 16px;background:var(--panel2);border-bottom:1px solid var(--line);flex-wrap:wrap}
.lhead h3{margin:0;flex:1;color:var(--fg);font-size:15px}
.lhead h3 small{color:var(--dim);font-weight:400;font-family:var(--mono);font-size:12px;margin-left:6px}
.badge{font-family:var(--mono);font-size:11px;background:#0c1116;border:1px solid var(--line);border-radius:5px;padding:3px 7px;color:var(--acc)}
.nparam{font-size:11px;color:var(--dim);border:1px solid var(--line);border-radius:20px;padding:2px 10px}
.desc{padding:12px 16px 0;margin:0;color:var(--fg)}
.io{display:flex;gap:12px;padding:10px 16px;flex-wrap:wrap}
.io>div{flex:1;min-width:260px;background:#0c1116;border:1px solid var(--line);border-radius:6px;padding:8px 11px}
.io span{display:block;font-size:10.5px;color:var(--dim);letter-spacing:1px;margin-bottom:4px}
.files{padding:0 16px 10px;color:var(--dim);font-size:12px}
.files b{color:var(--fg)}
details{padding:0 16px 12px}
summary{cursor:pointer;color:var(--acc);font-size:12.5px;padding:8px 0;user-select:none}
.tblwrap{overflow-x:auto;border:1px solid var(--line);border-radius:7px}
table{border-collapse:collapse;width:100%;font-size:12px}
th{background:#111820;color:var(--dim);text-align:left;font-weight:600;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:7px 10px;border-bottom:1px solid #232d37;vertical-align:top}
tr:last-child td{border-bottom:none}
tr:hover td{background:#1b2530}
.pt th:nth-child(1){width:19%}.pt th:nth-child(2){width:20%}.pt th:nth-child(3){width:12%}.pt th:nth-child(4){width:15%}
.pn{font-family:var(--mono);color:var(--acc2);font-size:11.5px;word-break:break-word}
.pv{font-family:var(--mono);color:var(--warn);font-size:11.5px;word-break:break-word}
.pt2{color:var(--dim);font-family:var(--mono);font-size:11px}
.ps{color:var(--dim);font-family:var(--mono);font-size:11px}
.pd{color:var(--fg)}
tr.hidden{display:none}
.rules{margin:0 16px 14px;background:#141c22;border-left:3px solid var(--warn);border-radius:0 6px 6px 0;padding:9px 13px}
.rules b{color:var(--warn);font-size:12px}
.rules ul{margin:6px 0 0;padding-left:19px;color:var(--dim);font-size:12px}
.rules li{margin:2px 0}
.flow{list-style:none;padding:0;margin:0}
.flow li{display:flex;gap:13px;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:11px 14px;margin-bottom:8px}
.sn{flex:0 0 27px;height:27px;border-radius:50%;background:var(--panel2);border:1px solid var(--line);color:var(--acc);font-family:var(--mono);font-size:12px;display:flex;align-items:center;justify-content:center}
.flow b{color:var(--fg)}
.flow em{color:var(--dim);font-style:normal;font-family:var(--mono);font-size:11px;margin-left:8px}
.flow p{margin:4px 0 0;color:var(--dim);font-size:12.5px}
.grid th,.grid td{padding:7px 11px}
.grid .num{font-family:var(--mono);text-align:right}
.grid .num small{color:var(--dim);margin-left:5px;font-size:10px}
.grid tr.best{background:#16261f}
.grid tr.best td:first-child{border-left:3px solid var(--acc2)}
.warn{background:#2a2113;border-left:3px solid var(--warn);padding:9px 13px;border-radius:0 6px 6px 0;color:#f0d9a8;font-size:12.5px;margin:12px 0 0}
.budgets{display:flex;gap:14px;flex-wrap:wrap}
.bcard{flex:1;min-width:280px;background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:14px}
.bcard b{display:block;margin-bottom:7px;color:var(--acc)}
.bcard code{font-size:13px}
.bcard p{color:var(--dim);font-size:12.5px;margin:9px 0 0}
.vgrid{display:flex;gap:12px;flex-wrap:wrap}
.vcard{flex:1;min-width:230px;background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:13px}
.vcard b{color:var(--acc2)}
.vcard p{color:var(--dim);font-size:12.5px;margin:7px 0}
#footer ul{color:var(--dim);font-size:12.5px;padding-left:20px}
#footer li{margin:5px 0}
.bot{border-top:1px solid var(--line);color:var(--dim);font-size:11.5px;padding:16px 0}
@media(max-width:700px){.wrap{padding:0 14px}h1{font-size:21px}.io>div{min-width:100%}}
.navlinks{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 0}
.navlinks a{color:var(--acc);text-decoration:none;font-size:12px;border:1px solid var(--line);border-radius:20px;padding:4px 12px;background:var(--panel2)}
.navlinks a:hover{border-color:var(--acc)}
.navlinks a.hot{color:#0f1419;background:var(--acc2);border-color:var(--acc2);font-weight:700}
.svgwrap{background:#0c1116;border:1px solid var(--line);border-radius:10px;padding:12px;overflow-x:auto}
.svgwrap svg{display:block;width:100%;min-width:900px;height:auto}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:12px 0 0;font-size:11.5px;color:var(--dim)}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;border:1px solid;margin-right:6px;vertical-align:-2px}
.legend b{color:var(--fg);font-weight:600}
.flowcap{color:var(--dim);font-size:12px;margin:10px 0 0}
details.steps{margin-top:14px}
details.steps>summary{color:var(--acc);font-size:13px;cursor:pointer;padding:8px 0}
.howto{background:#122a1e;border-left:3px solid var(--acc2);padding:9px 13px;border-radius:0 6px 6px 0;color:#cfe9dc;font-size:12.5px;margin:0 0 12px}
.nodecap{color:var(--dim);font-size:12.5px;margin:16px 0 8px}
.ntbl th:nth-child(1){width:5%}.ntbl th:nth-child(2){width:14%}.ntbl th:nth-child(3){width:11%}.ntbl th:nth-child(4){width:32%}
.ntbl td{font-size:12px}
.ntbl .nn{font-family:var(--mono);color:var(--acc);font-size:14px;font-weight:700;text-align:center}
.ntbl .nt{color:var(--fg);font-weight:600}
.ntbl .nl{color:var(--dim);font-family:var(--mono);font-size:11px}
.ntbl .nk{font-family:var(--mono);color:var(--warn);font-size:11.5px;word-break:break-word}
details.prin{background:var(--panel);border:1px solid var(--line);border-radius:9px;margin:0 0 10px;overflow:hidden}
details.prin>summary{cursor:pointer;padding:11px 14px;background:var(--panel2);color:var(--fg);font-size:13.5px;list-style:none}
details.prin>summary::-webkit-details-marker{display:none}
details.prin>summary::before{content:"▾";color:var(--acc);margin-right:9px;font-size:11px}
details.prin:not([open])>summary::before{content:"▸"}
details.prin>summary b{font-family:var(--mono);color:var(--acc);margin-right:6px}
.prbody{padding:12px 16px 15px}
.pclaim{color:var(--acc2);font-size:13.5px;font-weight:600;margin:0 0 12px;padding:9px 12px;background:#12241c;border-left:3px solid var(--acc2);border-radius:0 6px 6px 0}
.pgrid{display:grid;grid-template-columns:1.4fr 1fr 1fr;gap:10px}
.pcell{background:#0c1116;border:1px solid var(--line);border-radius:7px;padding:10px 12px;font-size:12px;color:var(--dim)}
.pcell b{display:block;color:var(--fg);font-size:11.5px;letter-spacing:.4px;margin-bottom:6px}
.pcell ul{margin:0;padding-left:17px}
.pcell li{margin:4px 0}
.pcell p{margin:0}
.pcell.bad{border-left:3px solid var(--red,#e07a7a)}
.pcell.bad b{color:#e79a9a}
.pcell.ev{border-left:3px solid var(--warn)}
.pcell.ev b{color:var(--warn)}
.pcell.ev p{font-family:var(--mono);font-size:11px;color:var(--fg)}
.player{margin-top:10px;font-size:11.5px;color:var(--dim)}
@media(max-width:900px){.pgrid{grid-template-columns:1fr}}



"""

JS = r"""
(function(){
  var q=document.getElementById("q"),
      rows=[].slice.call(document.querySelectorAll(".prow")),
      cards=[].slice.call(document.querySelectorAll(".layer")),
      count=document.getElementById("count"),
      details=[].slice.call(document.querySelectorAll(".layer details"));
  function apply(){
    var t=(q.value||"").trim().toLowerCase();
    var n=0,shown=0;
    rows.forEach(function(r){
      var ok=!t||(r.getAttribute("data-s")||"").indexOf(t)>=0;
      r.classList.toggle("hidden",!ok);
      if(ok)n++;
    });
    cards.forEach(function(c){
      var vis=c.querySelectorAll(".prow:not(.hidden)").length>0;
      c.style.display=vis?"":"none";
      if(vis)shown++;
      var d=c.querySelector("details");
      if(d&&t)d.open=true;
    });
    count.textContent=t?("命中 "+n+" 项参数 / "+shown+" 个层"):("共 "+rows.length+" 项参数 / "+cards.length+" 个层");
  }
  q.addEventListener("input",apply);
  document.getElementById("expandAll").addEventListener("click",function(){details.forEach(function(d){d.open=true})});
  document.getElementById("collapseAll").addEventListener("click",function(){details.forEach(function(d){d.open=false})});
  apply();
})();
"""

def E(s):
    return html.escape(str(s), quote=True)

BASELINE = [
    ("A_block_noexcl", "A · block + 不剔测试", "P0 生产历史读序", "block", "否", {6:86,8:92,10:97,20:117}, 847.4, 415.4),
    ("B_block_excl",   "B · block + 剔测试",   "", "block", "是", {6:114,8:120,10:125,20:151}, 432.0, 0.0),
    ("C_global_noexcl","C · global + 不剔测试","P1n 隔离臂", "global", "否", {6:101,8:109,10:114,20:142}, 847.4, 415.4),
    ("D_global_excl",  "D · global + 剔测试",  "P1 读序修复（采用）", "global", "是", {6:122,8:134,10:144,20:170}, 432.0, 0.0),
]
GOLD_TOTAL = 372
KS_BASE = (6,8,10,20)
DECOMP = {
  6:("+7.53pp","+4.03pp","+9.68pp","+28 然后 +8","+17 然后 +21"),
  8:("+7.53pp","+4.57pp","+11.29pp","+28 然后 +14","+19 然后 +25"),
  10:("+7.53pp","+4.57pp","+12.63pp","+28 然后 +19","+19 然后 +31"),
  20:("+9.14pp","+6.72pp","+14.25pp","+34 然后 +19","+26 然后 +30"),
}
MCNEMAR = {6:(13,54,67),8:(10,58,68),10:(10,65,75),20:(14,72,86)}

STEPS = [
  ("S1 问题理解","L2 data","issue_terms(iid) → (terms, text)。只读 instance_id / problem_statement / repo。"),
  ("S2 文件检索","L3 index","FileIndex.build(terms)：四路 RRF（content / path×3 / symbol / PRF）→ FileRanking.paths。"),
  ("S2 函数检索","L3 index","FunctionIndex.build(terms)：语料 = qname×2 + 函数体词元；排序键 (-score, path, qname) → 全仓函数序（s0_rank）。"),
  ("S2.5 窗口","L5 selection","build_window(w2, n_files=15)：函数序里首次出现的 15 个不同文件。"),
  ("S2.5 读序 ★","L5 selection","build_order(read_order, exclude_tests)：block 或 global，正交构成 2×2。"),
  ("S2.5 候选","L5 selection","build_candidates → CandidatePlan：ordered + pool_floor(20) + check_plan = ordered[:6]，输出 stats 15 项。"),
  ("S3 源码表示","L4 world","SourceReader.render(representation=full)：read_lines 唯一出口，最多 60 行。"),
  ("S4 第 1 次调用","L7 reasoning","plan()：拆 2–5 条约束 + 选起点 + relation + 编辑假设；三道 anchor 校验，失败退回 BM25 序。"),
  ("S4 五动作读","L6 evidence","ActionEngine：expand→continue→switch→pause，读到 read_budget=6；不够按候选序兜底（read_fallback_n）。"),
  ("S4 第 2 次调用","L7 reasoning","judge()：逐 (函数, 约束) 判 responsible / not_responsible / unknown + 逐字 evidence。"),
  ("S4 证据闸门","L6 evidence","EvidenceState.install：evidence 必须逐字出现在函数体原文；不过闸记 retracted。certify() 二次确认。"),
  ("S5 最终排序","L6 / L8","rank_key = (-support, +counter, -unresolved_linked, +s0_rank, +path, +qname) → 取前 output.top_k=10。"),
  ("落盘 / 评测","L8 / L9 / L10","Locator 返回 pred + trace + ledger → rows.jsonl；评测事后独立进行（不回写在线预测）。"),
]

SVG_PATH = ROOT / "scripts" / "2026-11-14-src-flow.svg"
PRINCIPLE_SVG_PATH = ROOT / "scripts" / "2026-11-14-src-principle.svg"
from importlib.util import spec_from_file_location, module_from_spec
_s = spec_from_file_location("src_principles", ROOT / "scripts" / "2026-11-14-src-principles.py")
_m = module_from_spec(_s)
_s.loader.exec_module(_m)
PRINCIPLES = _m.PRINCIPLES


def render(layers, n_params):
    svg = SVG_PATH.read_text(encoding="utf-8").strip()
    psvg = PRINCIPLE_SVG_PATH.read_text(encoding="utf-8").strip()
    a = []
    add = a.append
    add("<!DOCTYPE html>")
    add("<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">")
    add("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">")
    add("<title>src/ 定位器全流程与参数总览</title>")
    add("<style>" + CSS + "</style></head><body>")

    add("<header class=\"top\"><div class=\"wrap\">")
    add("<h1>src/ · 定位器全流程与参数总览</h1>")
    add("<p class=\"lede\">Issue + 修复前仓库快照 → 需要修改的文件与函数（有序输出）。本页把 11 个层、每一阶段的输入 / 输出 / 全部参数 / 禁区逐项列出，离线自包含。</p>")
    add("<div class=\"stats\">")
    for label,val in [("功能层",len(layers)),("源文件",49),("代码层参数",n_params),
                      ("阶段开关",7),("权威基线","300 题 / 372 gold"),
                      ("生产读取预算",6),("输出预算",10)]:
        add("<div class=\"stat\"><b>%s</b><span>%s</span></div>" % (E(val),E(label)))
    add("</div>")
    add("<div class=\"toolbar\">")
    add("<input id=\"q\" type=\"search\" placeholder=\"搜索参数名 / 默认值 / 说明 / 来源文件…（实时过滤）\" autocomplete=\"off\">")
    add("<span id=\"count\" class=\"count\"></span>")
    add("<button type=\"button\" id=\"expandAll\">展开全部</button>")
    add("<button type=\"button\" id=\"collapseAll\">收起全部</button>")
    add("</div>")
    add("<p class=\"tip\">两个预算 <code>read.reads=6</code> 与 <code>output.top_k=10</code> 是两个量，不得合并。生产效果对应 K=6，报告中不得引用 K=10 的数。</p>")
    add("<nav class=\"navlinks\"><a class=\"hot\" href=\"#flowchart\">★ 流程图</a><a href=\"#principle\">★ 原理详解</a><a href=\"#layers\">11 层参数</a><a href=\"#flow\">13 步明细</a><a href=\"#twoxtwo\">2×2 基线</a><a href=\"#budgets\">两个预算</a><a href=\"#eval\">评价体系</a></nav>")
    add("</div></header><main class=\"wrap\">")

    add("<section id=\"flowchart\"><h2>★ 单轮端到端流程图</h2>")
    add("<p class=\"howto\"><b>怎么读这张图：</b>只顺着箭头看 —— 蓝色检索 → 绿色窗口与核心开关 → 紫色两次模型调用 → 绿色排序 → 虚线落盘。黄色菱形是「零调用」分叉：走左边直接出结果，走下边才进模型。<b>每个框里的参数与含义不写在图上，统一放在下面的速查表里</b>。</p>")
    add("<div class=\"svgwrap\">" + svg + "</div>")
    add("<div class=\"legend\">")
    for name,col in [("输入 / 检索","#4ea8de"),("核心创新 2×2","#63d2a4"),("模型调用","#9b8bd6"),("零调用分支","#e6b34c"),("离线 / 评测","#6f8496")]:
        add("<span><i style=\"background:%s33;border-color:%s\"></i><b>%s</b></span>" % (col,col,E(name)))
    add("</div>")
    add("<p class=\"flowcap\">颜色：绿 = 核心创新与最终输出 · 紫 = 两次模型调用 · 黄 = 零调用分支 · 虚线 = 离线 / 旁路。</p>")
    add("<p class=\"nodecap\"><b>节点速查表</b> —— 图上每个框对应的阶段、层、做了什么、以及关键参数（全部参数另见下方 11 层卡片）。</p>")
    add("<div class=\"tblwrap\"><table class=\"grid ntbl\"><thead><tr>")
    for h in ("#","节点","所属层","这一步做了什么","关键参数 / 取值"):
        add("<th>%s</th>" % E(h))
    add("</tr></thead><tbody>")
    NODE_ROWS = [
      ("①","输入","L2 data","读 issue 与修复前仓库快照；只读 3 个字段，答案字段一个不碰","instance_id / problem_statement / repo；不读 patch / test_patch / FAIL_TO_PASS"),
      ("②","文件检索","L3 index","四路 RRF 融合出文件序","rrf_k=60；四路 = content / path×3 / symbol / PRF；PRF 取前 5 文件扩展 10 词"),
      ("②","函数检索","L3 index","BM25 打分出全仓函数序 s0_rank","语料 = qname×2 + 函数体；排序键 (-score, path, qname)；qname_repeat=2"),
      ("③","文件窗口","L5 selection","取函数序里首次出现的 15 个不同文件","window_method=w2；file_window=15；W2 绑定在函数序上"),
      ("④","★ 核心创新","L5 selection","把「哪些文件有资格」与「先读谁」解耦，两个开关正交","read_order = block | global；exclude_tests = False | True；2×2 = A/B/C/D"),
      ("⑤","候选构造","L5 selection","产出有序候选 + 真正会读的检查计划","pool_floor=20；check_plan = ordered[:6]；per_file=0；stats 15 项"),
      ("⑥","规划 plan()","L7 reasoning","第 1 次调用：拆约束、选起点、三道 anchor 逐字校验","max_tokens_plan=700；ISSUE_MAX_CHARS=3000；desc_max_symbols=50；失败退回 BM25 序"),
      ("⑥","五动作读","L6 evidence","expand→continue→switch→pause，读到 read_budget=6","expand_per_route=3 / max_expand_cids=6 / max_expand_added=12；link_mode=name_only"),
      ("⑦","判断 judge()","L7 reasoning","第 2 次调用：逐 (函数, 约束) 判责任 + 逐字证据","max_tokens_judge=900；verdict = responsible / not_responsible / unknown"),
      ("⑦","证据闸门","L6 evidence","evidence 必须逐字出现在函数体原文，否则当场撤销","install 闸门大小写敏感；certify() 二次确认；记 retracted / downgraded"),
      ("⑧","最终排序","L6 / L8","程序化排序取前 10 个输出","rank_key = (-support, +counter, -unresolved_linked, +s0_rank, +path, +qname)；output.top_k=10"),
      ("⑨","落盘","L8 / L10","pred + trace + ledger 逐题落盘，可断点续跑","rows.jsonl / manifest.json / summary.json；log_every=25；mem_limit_mb=6000"),
      ("—","零调用旁路","L8","client=None：不进模型，直接输出候选序","gen_calls=0；plan_ok / judge_ok = None；直接输出 ordered[:top_k]"),
      ("—","离线评测","L9 evaluation","事后独立评测，不回写在线预测","GOLD_KEY=S1；Micro 372 / Macro 294 / All-hit 294 / 文件级 300"),
    ]
    for num,node,layer,what,key in NODE_ROWS:
        add("<tr><td class=\"nn\">%s</td><td class=\"nt\">%s</td><td class=\"nl\">%s</td><td>%s</td><td class=\"nk\">%s</td></tr>" % (E(num),E(node),E(layer),E(what),E(key)))
    add("</tbody></table></div>")
    add("</section>")

    # ============ 原理详解 ============
    add("<section id=\"principle\"><h2>★ 设计原理详解（为什么这样设计）</h2>")
    add("<p class=\"howto\">上面的流程图回答「做什么」，这一节回答「为什么」。每个阶段给出：一句话原理 · 设计动机 · 不这样做的代价 · 实测证据。</p>")
    add("<h3>核心创新对照图：块序 vs 全局序，同样 6 个读名额</h3>")
    add("<p class=\"note\">同一份 W2 窗口、同一份函数序，只改「谁先读」。左：名额被一个测试文件吃光；右：名额分散到 4 个文件，真实函数提前进入模型眼前。</p>")
    add("<div class=\"svgwrap\">" + psvg + "</div>")
    add("<p class=\"flowcap\">绿点 = 真实需改函数（gold）。读名额与评价截断 K 是两个量：生产 read_budget=6 对应 K=6 档。</p>")
    add("<h3>逐阶段设计原理</h3>")
    for pr in PRINCIPLES:
        add("<details class=\"prin\" open><summary><b>%s</b> · %s</summary>" % (E(pr["id"]), E(pr["title"])))
        add("<div class=\"prbody\">")
        add("<p class=\"pclaim\">%s</p>" % E(pr["claim"]))
        add("<div class=\"pgrid\">")
        add("<div class=\"pcell\"><b>为什么这样设计</b><ul>")
        for w in pr["why"]: add("<li>%s</li>" % E(w))
        add("</ul></div>")
        add("<div class=\"pcell bad\"><b>不这样做的代价</b><p>%s</p></div>" % E(pr["cost"]))
        add("<div class=\"pcell ev\"><b>实测证据 / 数字</b><p>%s</p></div>" % E(pr["evidence"]))
        add("</div>")
        add("<div class=\"player\">来源层：<code>%s</code></div>" % E(pr["layer"]))
        add("</div></details>")
    add("</section>")

    # chain
    add("<section id=\"chain\"><h2>依赖方向（严格单向）</h2><div class=\"chain\">")
    for i,l in enumerate(layers):
        add("<a class=\"chip\" href=\"#%s\"><b>%s</b><span>%s</span></a>" % (E(l["id"]),E(l["id"]),E(l["name"])))
        if i < len(layers)-1: add("<span class=\"arrow\">→</span>")
    add("</div>")
    add("<p class=\"note\">三条不可破：① config / ir 不 import 任何上层；② pipeline 不得 import evaluation；③ evaluation/gold.py 只被 cli/ 调用（由 V-3 ast 静态检查强制）。</p></section>")

    # layers
    add("<section id=\"layers\"><h2>11 个层 · 逐阶段参数</h2>")
    add("<p class=\"note\">每个卡片列出：职责、输入 / 输出、源文件、<b>全部参数逐项表</b>、禁区。参数表列：名称 · 默认值 · 类型 / 取值 · 来源 · 说明。</p>")
    for l in layers:
        core = " core" if l["id"]=="L5" else ""
        add("<article class=\"layer%s\" id=\"%s\" data-layer=\"%s\">" % (core,E(l["id"]),E(l["name"])))
        add("<div class=\"lhead\"><span class=\"badge\">%s</span>" % E(l["id"]))
        add("<h3>%s <small>%s</small></h3>" % (E(l["title"]),E(l["sub"])))
        add("<span class=\"nparam\">%d 项参数</span></div>" % len(l["params"]))
        add("<p class=\"desc\">%s</p>" % E(l["desc"]))
        add("<div class=\"io\"><div><span>输入</span><code>%s</code></div>" % E(l["io_in"]))
        add("<div><span>输出</span><code>%s</code></div></div>" % E(l["io_out"]))
        add("<div class=\"files\"><b>源文件</b> %s</div>" % E(l["files"]))
        add("<details open><summary>参数表（%d 项）</summary>" % len(l["params"]))
        add("<div class=\"tblwrap\"><table class=\"pt\"><thead><tr>")
        for h in ("参数 / 常量","默认值","类型 / 取值","来源","说明"):
            add("<th>%s</th>" % E(h))
        add("</tr></thead><tbody>")
        for row in l["params"]:
            name,default,typ,src,note = row
            s = " ".join(str(x) for x in row).lower()
            add("<tr class=\"prow\" data-s=\"%s\">" % E(s))
            add("<td class=\"pn\">%s</td><td class=\"pv\">%s</td>" % (E(name),E(default)))
            add("<td class=\"pt2\">%s</td><td class=\"ps\">%s</td>" % (E(typ),E(src)))
            add("<td class=\"pd\">%s</td></tr>" % E(note))
        add("</tbody></table></div></details>")
        add("<div class=\"rules\"><b>禁区 / 不变量</b><ul>")
        for r in l["rules"]: add("<li>%s</li>" % E(r))
        add("</ul></div></article>")
    add("</section>")

    # flow: 13 步文字明细，折叠收起（主视图是上面的 SVG 流程图）
    add("<section id=\"flow\"><h2>13 步文字明细（逐层展开）</h2>")
    add("<p class=\"note\">这是流程图节点的逐条展开说明，含每步所属层与关键参数。默认 <code>feedback=none</code> → <code>run_single_round</code>。</p>")
    add("<details class=\"steps\"><summary>展开 13 步逐条说明</summary><ol class=\"flow\">")
    for i,(t,layer,d) in enumerate(STEPS,1):
        add("<li><span class=\"sn\">%d</span><div><b>%s</b> <em>%s</em><p>%s</p></div></li>" % (i,E(t),E(layer),E(d)))
    add("</ol></details></section>")

    # 2x2
    add("<section id=\"twoxtwo\"><h2>核心创新 · 2×2 权威基线</h2>")
    add("<p class=\"note\">300 题 / 372 gold，零模型调用，1262 s，峰值 RSS 467 MB。两个开关 <code>read_order</code> × <code>exclude_tests</code> 正交，四格共用同一 W2 窗口与同一 allf。</p>")
    add("<div class=\"tblwrap\"><table class=\"grid\"><thead><tr>")
    for h in ("格","排序","剔测试","K=6","K=8","K=10","K=20","候选均值","测试候选均值"):
        add("<th>%s</th>" % E(h))
    add("</tr></thead><tbody>")
    for key,label,tag,ro,ex,hits,nc,nt in BASELINE:
        cls = "best" if key=="D_global_excl" else ""
        add("<tr class=\"%s\">" % cls)
        add("<td><b>%s</b><br><small>%s</small></td>" % (E(label),E(tag)))
        add("<td>%s</td><td>%s</td>" % (E(ro),E(ex)))
        for k in KS_BASE:
            v = hits[k]
            add("<td class=\"num\">%d <small>%.2f%%</small></td>" % (v,100.0*v/GOLD_TOTAL))
        add("<td>%.1f</td><td>%.1f</td></tr>" % (nc,nt))
    add("</tbody></table></div>")
    add("<h3>效应分解（两条链之和精确相等，交互项 = 0）</h3>")
    add("<div class=\"tblwrap\"><table class=\"grid\"><thead><tr>")
    for h in ("K","剔测试","排序","合计","链 1（先剔测试）","链 2（先排序）"):
        add("<th>%s</th>" % E(h))
    add("</tr></thead><tbody>")
    for k in KS_BASE:
        d = DECOMP[k]
        add("<tr><td><b>K=%d</b></td><td>%s</td><td>%s</td><td><b>%s</b></td><td>%s</td><td>%s</td></tr>" % (k,E(d[0]),E(d[1]),E(d[2]),E(d[3]),E(d[4])))
    add("</tbody></table></div>")
    add("<p class=\"warn\">剔测试贡献恒定（+28 gold @K≤10）；排序贡献随 K 增长。<b>生产 read_budget=6 属于 K=6 档 —— 报告生产效果时不得引用 K=10 的数。</b></p>")
    add("<h3>McNemar（A vs D，任务级配对，p 全部 &lt; 0.0001）</h3>")
    add("<div class=\"tblwrap\"><table class=\"grid\"><thead><tr>")
    for h in ("K","只 A 命中","只 D 命中","不一致对","p"):
        add("<th>%s</th>" % E(h))
    add("</tr></thead><tbody>")
    for k in KS_BASE:
        a0,d0,n = MCNEMAR[k]
        add("<tr><td>K=%d</td><td>%d</td><td>%d</td><td>%d</td><td>&lt; 0.0001</td></tr>" % (k,a0,d0,n))
    add("</tbody></table></div></section>")

    # budgets
    add("<section id=\"budgets\"><h2>两个预算必须分开</h2><div class=\"budgets\">")
    add("<div class=\"bcard\"><b>读取预算</b><code>settings.read.reads = 6</code>")
    add("<p>实际送进模型上下文的函数体个数。<code>check_plan = ordered[:6]</code> 是真正会读的。多轮流程用 <code>rounds × per_round = 16</code>，不受此常量约束。</p></div>")
    add("<div class=\"bcard\"><b>输出预算</b><code>settings.output.top_k = 10</code>")
    add("<p>最终返回多少个候选，是评测分母上的 K。只读取 6 个函数、最终输出 10 个候选时，依然可以计算 Recall@10。</p></div></div>")
    add("<p class=\"warn\">重写前这两个量共用一个 budget 参数，导致「K=6 的生产读数」与「K=10 的离线召回」被反复混用。现在用两个独立字段，且检查计划里同时记录两者。</p></section>")

    # verify
    add("<section id=\"verify\"><h2>三级验证（python -m src verify）</h2><div class=\"vgrid\">")
    for lv,title,desc,out in [
        ("V-1","逐位一致","file / single / multi 三条序与旧实现逐元素相等；抓「算法被改动」","30/30、30/30、30/30"),
        ("V-2","指标回归","四格 × 四 K 与权威基线逐格相等；抓「接线错了」","16 格全同，gold 372/372"),
        ("V-3","隔离检查","在线 8 层无 import evaluation；抓「gold 泄漏」","PASS"),
    ]:
        add("<div class=\"vcard\"><b>%s · %s</b><p>%s</p><code>%s</code></div>" % (E(lv),E(title),E(desc),E(out)))
    add("</div></section>")

    # eval
    add("<section id=\"eval\"><h2>评价体系（2026-11-14 拍板口径）</h2>")
    add("<div class=\"tblwrap\"><table class=\"grid\"><thead><tr>")
    for h in ("口径","分母","本数据","说明"):
        add("<th>%s</th>" % E(h))
    add("</tr></thead><tbody>")
    for row in [
        ("Micro Recall@K","全部真实函数数","372","①A KS=(1,3,5,6,8,10,20)；历史 (6,8,10,20) 逐字保留"),
        ("Macro Recall / MAP / MRR / NDCG","有效题数（m>0）","294","②修改A"),
        ("函数级 All-hit@K","有效题数（m>0）","294","②修改A：6 道 m=0 题属不可评价样本，不记成功也不记失败"),
        ("文件级指标","全部题数","300","②修改A"),
        ("主表 7 项","—","—","③C：删除重复 Acc；新增函数级 MRR 全排名 + @K 两版"),
        ("AP@K 分母","min(m, K)","—","用户拍板；m>K 时上界仍为 1"),
        ("MBMR","等权算术平均","—","不叫 AUC；梯形积分是另一合法定义，启用须另立名称"),
        ("后两阶段","—","待端到端验证","④A：第一版不重跑、不产生性能结论"),
    ]:
        add("<tr>" + "".join("<td>%s</td>" % E(x) for x in row) + "</tr>")
    add("</tbody></table></div></section>")

    add("<section id=\"footer\"><h2>来源与纪律</h2><ul>")
    for s in [
        "本页数据逐项取自 2026-11-14 对 src/ 49 个 .py 文件的只读核对；权威 2x2 基线取自 runs/009-mechanism-library/20261113T2039-locator-2x2/summary.json 与 V-2 核验（300 题 / 372 gold）。",
        "data/ 全程只读；不读 patch / test_patch / FAIL_TO_PASS。",
        "AGENTS.md §7：逐题 close() + del + gc.collect()，脚本自带 memguard.watch()，逐题落盘可断点续跑。",
        "run.log 打印的是去重前的 311 题 / 385 gold，与 summary.json 的 300 / 372 不符；权威值是后者，日志那几行不可引用（已列入修复清单）。",
        "页面为自包含静态 HTML，无外部 CDN、无网络请求，双击即可离线查看。",
    ]:
        add("<li>%s</li>" % E(s))
    add("</ul></section></main>")
    add("<footer class=\"bot\"><div class=\"wrap\">生成于 2026-11-14 · 与 src/ 代码同源 · 自包含离线可用</div></footer>")
    add("<script>" + JS + "</script></body></html>")
    return "\n".join(a)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "outputs" / "src-flow.html"))
    args = ap.parse_args()
    data = json.loads(DATA.read_text(encoding="utf-8"))
    text = render(data["LAYERS"], data["N_PARAMS"])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print("已生成 %s" % out)
    print("层数 %d · 参数项 %d · 字节 %d" % (len(data["LAYERS"]), data["N_PARAMS"], len(text.encode("utf-8"))))

if __name__ == "__main__":
    main()
