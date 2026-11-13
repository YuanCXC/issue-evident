"""L4 源码访问与过程记录。

本层是**唯一允许读源码内容**的地方，也是**唯一的记账出口**。
这两个职责放一起是刻意的：只要源码从别处泄露出去，账本就会漏记，
「成本」就变成自说自话。故 read_lines 是唯一出口，其余方法都经由它。

## 三个文件的边界

  access.py   文件/函数/符号查询（不读内容）
  reader.py   源码读取（唯一读内容的地方，含轨迹记录）
  ledger.py   成本账本（查询、行数、字符数、模型调用与 token）
  trace.py    执行轨迹（纯观察者，不改任何行为）

## 与 gold 的隔离

本层不接收、不存储、不查询 gold。函数签名里没有 gold 参数，
这是构造性保证，不依赖调用方自觉。
"""

from .ledger import Ledger
from .access import WorldAccess
from .reader import SourceReader, Representation
from .trace import Trace

__all__ = ["Ledger", "WorldAccess", "SourceReader", "Representation", "Trace"]
