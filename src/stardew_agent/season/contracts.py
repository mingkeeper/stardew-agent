"""供参考宿主、执行器和验收复用的季目标契约。"""

import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SEASONS = ("Spring", "Summer", "Fall", "Winter")
_DATE = re.compile(r"(Spring|Summer|Fall|Winter) ([1-9][0-9]?), Year ([1-9][0-9]*)")

Scalar = str | int | bool
Nonempty = Annotated[str, Field(min_length=1, pattern=r"\S")]
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]


def date_order(value: str) -> tuple[int, int, int]:
    """使用后端观测中的日期表示，按游戏日历排序。"""
    match = _DATE.fullmatch(value)
    if match is None or int(match[2]) > 28:
        raise ValueError(f"游戏日期格式或范围无效：{value!r}")
    return int(match[3]), _SEASONS.index(match[1]), int(match[2])


class GoalCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    metric: Identifier
    operator: Literal["eq", "gte", "lte"]
    value: Scalar

    @model_validator(mode="after")
    def validate_threshold(self) -> Self:
        if self.operator != "eq" and type(self.value) is not int:
            raise ValueError("gte 和 lte 的阈值必须是整数")
        return self

    def matches(self, actual: object) -> bool:
        if type(actual) is not type(self.value):
            return False
        if self.operator == "eq":
            return actual == self.value
        assert type(actual) is int and type(self.value) is int
        return actual >= self.value if self.operator == "gte" else actual <= self.value


class SeasonGoal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Identifier
    deadline: str | None
    success: Annotated[list[GoalCheck], Field(min_length=1)]
    priority: Annotated[int, Field(ge=1)]
    prerequisites: list[Nonempty]
    alternatives: list[Nonempty]

    @field_validator("deadline")
    @classmethod
    def validate_deadline(cls, value: str | None) -> str | None:
        if value is not None:
            date_order(value)
        return value


class InferredSeasonPlan(BaseModel):
    """客户推理返回的字段，原文由调用方附加。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    start_date: str | None
    end_date: str | None
    goals: list[SeasonGoal]
    constraints: list[Nonempty]
    unrecognized: list[Nonempty]

    @model_validator(mode="after")
    def validate_plan(self) -> Self:
        start = date_order(self.start_date) if self.start_date is not None else None
        end = date_order(self.end_date) if self.end_date is not None else None
        if start and end and start > end:
            raise ValueError("计划日期范围无效")
        if len({goal.id for goal in self.goals}) != len(self.goals):
            raise ValueError("目标 ID 必须唯一")
        for goal in self.goals:
            if goal.deadline is None:
                continue
            deadline = date_order(goal.deadline)
            if (start and deadline < start) or (end and deadline > end):
                raise ValueError(f"目标 {goal.id} 的截止日期超出计划范围")
        if not self.goals and not self.unrecognized:
            raise ValueError("没有目标时须保留无法解析的内容")
        return self


class SeasonPlan(InferredSeasonPlan):
    source_text: Nonempty
