"""加载已有需求，支持由调用方显式注入缺失时的生成器。"""

from collections.abc import Callable, Sequence
import logging
from contracts import Requirement, Task

logger = logging.getLogger(__name__)


class RequirementProvider:
    def __init__(self, generator: Callable[[str], Sequence[Requirement]] | None = None):
        self.generator = generator

    def resolve(self, task: Task) -> tuple[Requirement, ...]:
        requirements = task.requirements
        if not requirements:
            if self.generator is None:
                raise ValueError("任务没有已有需求，也没有提供生成器")
            requirements = tuple(self.generator(task.problem_statement))
        if not requirements or any(not isinstance(item, Requirement) for item in requirements):
            raise ValueError("需求集合必须包含有效 Requirement")
        if len({item.id for item in requirements}) != len(requirements):
            raise ValueError("同一任务内的需求 ID 不能重复")
        logger.info("已加载 %s 条需求：%s", len(requirements), task.instance_id)
        return tuple(requirements)
