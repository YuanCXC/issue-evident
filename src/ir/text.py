"""分词与文本标准化。

## 逐位一致性要求（不可改）

tokenize_text 是所有 BM25 排序的唯一入口。它的三条规则直接决定词表：
  1. 按标识符切词，再按下划线分段；
  2. 每段再按驼峰切（CAMEL）；
  3. 小写、长度 >= 2、去掉停用词。

改动其中任何一条，001-007 的全部读数都作废。故本文件被视为**冻结算法**，
只允许在不改变输出的前提下重构（tests/test_ir_text.py 逐位守护）。

## 两条容易被"顺手改好"、但绝对不能改的地方

**一、停用词表含代码关键字。**
STOPWORDS 里有 self / return / def / class / import / print / elif / else /
while / try / except / finally / lambda / yield / pass / raise / assert /
global / nonlocal / del / none / true / false / do / does / did 等。

看起来"self 和 return 明明是很强的信号"，但这是本项目 001-007 全部读数的
共同底座。改它等于换了一套词表，历史读数全部不可比。若要做"代码关键字
是否该进停用词"的实验，那是**另一个方法**，必须作为可切换模块实现，
不得直接改这里。

**二、正则不匹配纯数字。**
WORD 是 [A-Za-z_][A-Za-z_0-9]*，没有 |[0-9]+ 分支；CAMEL 也没有数字分支。
故 base64 / sha256 / 1_2_3 这类词元里的数字段会被丢弃（base64 -> base）。
早期版本我加了数字分支，被逐位测试当场抓出——那会改变所有含数字的
函数名与代码行的词频。
"""
from __future__ import annotations

import re
from typing import Iterable, List, Tuple

WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
"""标识符。**刻意不含纯数字分支**，见模块 docstring 第二条。"""

CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")
"""驼峰切分。同样不含数字分支。"""

STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "be",
    "with", "this", "that", "as", "at", "by", "from", "but", "not", "are", "was",
    "were", "when", "which", "would", "should", "could", "can", "will", "if", "then",
    "than", "there", "these", "those", "we", "you", "i", "my", "our", "its", "have",
    "has", "had", "do", "does", "did", "so", "such", "also", "only", "some", "any",
    "all", "no", "self", "none", "true", "false", "return", "def", "class", "import",
    "print", "elif", "else", "while", "try", "except", "finally", "lambda", "yield",
    "pass", "raise", "assert", "global", "nonlocal", "del",
})
"""停用词表。**含 Python 代码关键字**，与 coverage004.STOP 逐元素相同。

这张表是冰冻的。不要因为"某个词看着有用"就往里加或往外挪。
需要不同词表时，走 config/registry 注册一个新分词方法，不改这里。
"""


def tokenize_text(text: str) -> List[str]:
    """标识符感知的分词。返回保序的词元列表（有重复，供词频统计）。"""
    out: List[str] = []
    for m in WORD.finditer(text or ""):
        for part in m.group(0).split("_"):
            if not part:
                continue
            for sub in CAMEL.findall(part):
                sub = sub.lower()
                if len(sub) >= 2 and sub not in STOPWORDS:
                    out.append(sub)
    return out


def tokenize_lines(content: str) -> List[Tuple[int, List[str]]]:
    """逐行分词。返回 [(行号, 词元列表)]，空行跳过。

    行号从 1 开始，供 slice_tokens 按区间取片段。
    """
    rows: List[Tuple[int, List[str]]] = []
    for ln, line in enumerate((content or "").splitlines(), start=1):
        toks = tokenize_text(line)
        if toks:
            rows.append((ln, toks))
    return rows


def slice_tokens(rows: List[Tuple[int, List[str]]], s: int, e: int) -> List[str]:
    """按行区间 [s, e]（闭区间）取词元。区间外自动忽略。"""
    return [t for ln, toks in rows if s <= ln <= e for t in toks]


_WS = re.compile(r"\s+")


def norm_ws(text: str) -> str:
    """把连续空白压成单空格。用于预览与展示，**不用于证据闸门比对**。

    闸门必须比对原文：规范化会掩盖"模型看到的"与"实际源码"之间的差异，
    而闸门存在的意义正是检查那个差异。
    """
    return _WS.sub(" ", text or "").strip()


def unique_ordered(items: Iterable[str]) -> List[str]:
    """保序去重。RRF 融合与查询拆解都要求保序。"""
    seen = set()
    out = []
    for x in items:
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out
