# -*- coding: utf-8 -*-
"""校验 outputs/src-flow.html 的结构、计数、可复现性。"""
from __future__ import annotations
import re, hashlib
from html.parser import HTMLParser
from pathlib import Path

p = Path("outputs/src-flow.html")
b = p.read_bytes()
s = b.decode("utf-8")

class P(HTMLParser):
    def __init__(self):
        super().__init__(); self.stack = []; self.err = []
        self.void = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    def handle_starttag(self, t, a):
        if t not in self.void: self.stack.append(t)
    def handle_endtag(self, t):
        if t in self.void: return
        if self.stack and self.stack[-1] == t: self.stack.pop()
        elif t in self.stack:
            self.err.append("mismatch close %s, top=%s" % (t, self.stack[-1]))
            while self.stack and self.stack[-1] != t: self.stack.pop()
            if self.stack: self.stack.pop()
        else: self.err.append("stray close %s" % t)

pp = P(); pp.feed(s)
print("HTMLParser errors:", len(pp.err), pp.err[:5])
print("unclosed stack:", pp.stack)
checks = {
  "dstage cards": len(re.findall(r'class="dstage k-', s)),
  "dnum numbers": len(re.findall(r'class="dnum"', s)),
  "darrow": len(re.findall(r'class="darrow"', s)),
  "dcell": len(re.findall(r'class="dcell', s)),
  "dopt entries": len(re.findall(r'class="dopt', s)),
  "default highlight": len(re.findall(r'class="dopt default"', s)),
  "on chips": len(re.findall(r'class="on m-', s)),
  "m-verified": len(re.findall(r'm-verified', s)),
  "m-experimental": len(re.findall(r'm-experimental', s)),
  "slotstrip": len(re.findall(r'class="slotstrip"', s)),
  "prin details": len(re.findall(r'class="prin"', s)),
  "pclaim": len(re.findall(r'class="pclaim"', s)),
  "layer cards": len(re.findall(r'class="layer(?: core)?"', s)),
  "prow params": len(re.findall(r'class="prow"', s)),
  "decision section": len(re.findall(r'<section id="decision"', s)),
  "ntbl": len(re.findall(r'class="grid ntbl"', s)),
  "old svg flow": len(re.findall(r'viewBox="0 0 1240 1020"', s)),
  "principle svg": len(re.findall(r'viewBox="0 0 1240 720"', s)),
  "external http": len(re.findall(r'(?:src|href)="https?://', s)),
  "double escape": len(re.findall(r'&amp;(?:gt|lt|amp|quot);', s)),
}
for k, v in checks.items(): print("%-22s %s" % (k, v))
print("byte sha256:", hashlib.sha256(b).hexdigest()[:24])
print("bytes:", len(b))
