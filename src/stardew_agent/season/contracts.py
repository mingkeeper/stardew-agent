"""供参考宿主、执行器和验收复用的季目标契约。"""

import re
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, field_validator, model_serializer, model_validator,
)

from ..host_economy import _SPRING_SEEDS as SPRING_SHOPPING_SEEDS

MOUNTAIN_FISH_METRIC = "mountain_lake_fish_caught"
FISH_INCOME_METRIC = "mountain_lake_fish_income"
FISH_INCOME_POSITIVE_METRIC = "mountain_lake_fish_income_positive"
FISH_INCOME_METRICS = {FISH_INCOME_METRIC, FISH_INCOME_POSITIVE_METRIC}
SPRING_5 = "Spring 5, Year 1"
SPRING_12 = "Spring 12, Year 1"
SPRING_13 = "Spring 13, Year 1"
SPRING_28 = "Spring 28, Year 1"
SUMMER_1 = "Summer 1, Year 1"
SUMMER_1_RELOAD_METRIC = "summer1_reload_verified"
SPRING_FORAGING_METRIC = "spring_foraging_bundle_completed"
SPRING_13_STRAWBERRY_METRIC = "spring13_strawberries_planted_and_watered"
STRAWBERRY_ROUNDS_METRIC = "strawberry_harvest_rounds"
STRAWBERRY_QUANTITY_METRIC = "strawberry_harvest_quantity"
PURCHASED_CROPS_METRIC = "purchased_spring_crops_planted_and_watered"
PURCHASED_PLANTING_METRIC = "purchased_spring_crops_planted"
SPRING_5_HARVEST_METRIC = "spring_5_original_parsnips_harvested"
MINE_METRIC = "mine_first_floor_entered"
MINE_COPPER_METRIC = "mine_copper_ore_collected"
MINE_COAL_METRIC = "mine_coal_collected"
MINE_MATERIAL_METRICS = {MINE_COPPER_METRIC, MINE_COAL_METRIC}
OPTIONAL_MINE_METRICS = {"unsupported_conditional_copper_coal", "unsupported_mine_copper_and_coal"}
_MINE_CLAUSE = re.compile(r"(?:春(?P<day>[1-9][0-9]?)[：:]?\s*)?有条件时下矿[收采]铜和煤")
_CLAUSE_SEPARATOR = re.compile(r"[。；;！？\n]")

_SEASONS = ("Spring", "Summer", "Fall", "Winter")
_DATE = re.compile(r"(Spring|Summer|Fall|Winter) ([1-9][0-9]?), Year ([1-9][0-9]*)")

Scalar = str | int | bool
Nonempty = Annotated[str, Field(min_length=1, pattern=r"\S")]
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]

M1_METRICS: dict[str, tuple[type[Scalar], str]] = {
    "parsnip_seeds_claimed": (int, "原版农舍礼盒消失且实际入包的防风草种子数"),
    "parsnip_tiles_planted": (int, "春 1 新种且经地块后态确认的防风草格数"),
    "parsnip_tiles_watered": (int, "春 1 已播防风草中经地块后态确认湿润的格数"),
    "wood_chests_crafted": (int, "扣除制箱木材并确认新入背包的普通木箱数"),
    "wood_chests_placed": (int, "从背包扣除并确认出现在目标格的普通木箱数"),
    "chest_round_trips": (int, "在同一口新箱实际存入并取回同品质同数量物品的次数"),
    "spring_2_reached": (bool, "正常床铺过夜并观测到春 2 可操作后态"),
    "spring_2_parsnip_tiles_watered": (int, "春 1 所种防风草在春 2 从干变湿的格数"),
}


def date_order(value: str) -> tuple[int, int, int]:
    """使用后端观测中的日期表示，按游戏日历排序。"""
    match = _DATE.fullmatch(value)
    if match is None or int(match[2]) > 28:
        raise ValueError(f"游戏日期格式或范围无效：{value!r}")
    return int(match[3]), _SEASONS.index(match[1]), int(match[2])


def optional_mine_clause(source: str, clause: str) -> re.Match[str] | None:
    clauses = [part.strip() for part in _CLAUSE_SEPARATOR.split(source) if any(char in part for char in "矿铜煤")]
    return _MINE_CLAUSE.fullmatch(clause) if clauses == [clause] else None


def _optional_mine_day(source: str, clause: str) -> int | None:
    permission = optional_mine_clause(source, clause)
    if permission is None:
        return None
    if permission["day"] is not None:
        return int(permission["day"])
    for line in source.splitlines():
        day = None
        for phrase in map(str.strip, _CLAUSE_SEPARATOR.split(line)):
            if phrase == clause:
                return day
            if phrase.startswith("春"):
                heading = re.match(r"春([1-9][0-9]?)[：:]", phrase)
                day = int(heading[1]) if heading else None
    return None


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


def purchased_crops_check(check: GoalCheck) -> bool:
    return check.metric in {PURCHASED_CROPS_METRIC, PURCHASED_PLANTING_METRIC} and check.operator == "eq" and check.value is True


def spring5_harvest_check(check: GoalCheck) -> bool:
    return check.metric == SPRING_5_HARVEST_METRIC and check.operator == "eq" and check.value is True


def fishing_income_check(check: GoalCheck) -> bool:
    return (
        check.metric == FISH_INCOME_POSITIVE_METRIC and check.operator == "eq" and check.value is True
        or check.metric == FISH_INCOME_METRIC and check.operator == "gte" and type(check.value) is int and check.value > 0
    )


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

    @property
    def unsupported_metrics(self) -> list[str]:
        return list(dict.fromkeys(
            check.metric for check in self.success
            if check.metric not in M1_METRICS or type(check.value) is not M1_METRICS[check.metric][0]
        ))


class MountainFishing(BaseModel):
    """One explicitly scheduled outing; shipping is independently authorized."""

    model_config = ConfigDict(extra="forbid", strict=True)

    goal_id: Identifier
    outing_date: str
    ship_surplus: bool


class MountainFishingIncome(MountainFishing):
    """Explicit terms for a bounded outing and sale of verified surplus."""

    ship_surplus: bool | None = None
    location: Literal["Mountain"] | None = None
    start_at: Annotated[int, Field(ge=600, le=2600)] | None = None
    return_by: Annotated[int, Field(ge=600, le=2600)] | None = None
    finish_by: Annotated[int, Field(ge=600, le=2600)] | None = None
    return_reserve_minutes: Annotated[int, Field(gt=0)] | None = None
    max_casts: Annotated[int, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        clocks = [clock for clock in (self.start_at, self.return_by, self.finish_by) if clock is not None]
        if (any(clock % 100 >= 60 for clock in clocks) or clocks != sorted(clocks)
                or self.start_at is not None and self.start_at in (self.return_by, self.finish_by)):
            raise ValueError("鱼款行程须有实际可用的开始、返场和结束时刻")
        return self

    @model_serializer(mode="wrap")
    def serialize_limits(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return {key: value for key, value in handler(self).items() if value is not None}


class MiningOuting(BaseModel):
    """One explicitly bounded collection outing on the first mine floor."""

    model_config = ConfigDict(extra="forbid", strict=True)

    entry_goal_id: Identifier
    materials_goal_id: Identifier
    max_hits: Annotated[int, Field(ge=0)]
    return_by: Annotated[int, Field(ge=640, le=2600)]
    stamina_reserve: Annotated[int, Field(ge=0)]

    @field_validator("return_by")
    @classmethod
    def validate_clock(cls, value: int) -> int:
        if value % 100 >= 60:
            raise ValueError("返厅时刻须使用有效的游戏 HHMM")
        return value


class OptionalMining(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    goal_id: Identifier
    game_date: str
    source_clause: Nonempty
    opens_at: Annotated[int, Field(ge=600, le=2600)] | None = None
    return_by: Annotated[int, Field(ge=640, le=2600)] | None = None
    max_hits: Annotated[int, Field(ge=0)] | None = None
    stamina_reserve: Annotated[int, Field(ge=0)] | None = None

    @field_validator("game_date")
    @classmethod
    def validate_date(cls, value: str) -> str:
        date_order(value)
        return value

    @field_validator("opens_at", "return_by")
    @classmethod
    def validate_clocks(cls, value: int | None) -> int | None:
        return MiningOuting.validate_clock(value) if value is not None else None

    @model_serializer(mode="wrap")
    def serialize_limits(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return {key: value for key, value in handler(self).items() if value is not None}


class SpringShopping(BaseModel):
    """一轮春种采购的背包目标与消费上限。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    targets: Annotated[dict[str, Annotated[int, Field(ge=1)]], Field(min_length=1)]
    budget: Annotated[int, Field(ge=0)] | None
    reserve_gold: Annotated[int, Field(ge=0)] | None
    goal_id: Identifier
    minimum_mode: Literal["buy", "stock"] | None = None

    @model_validator(mode="after")
    def validate_funding(self) -> Self:
        if self.minimum_mode is None and (self.budget is None or self.reserve_gold is None):
            raise ValueError("旧式背包目标采购需要明示预算和最低留款")
        return self

    @model_serializer(mode="wrap")
    def serialize_shopping(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        document = handler(self)
        if self.minimum_mode is None:
            document.pop("minimum_mode", None)
        return document

    @field_validator("targets")
    @classmethod
    def validate_seeds(cls, targets: dict[str, int]) -> dict[str, int]:
        if targets.keys() - SPRING_SHOPPING_SEEDS:
            raise ValueError("采购目标须使用受支持的春季种子 ID")
        return targets


class Spring13Festival(BaseModel):
    """Explicit authorization for one budgeted Egg Festival outing."""

    model_config = ConfigDict(extra="forbid", strict=True)

    goal_id: Identifier
    budget: Annotated[int, Field(gt=0)]
    reserve_gold: Annotated[int, Field(ge=0)]


class InferredSeasonPlan(BaseModel):
    """客户推理返回的字段，原文由调用方附加。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    start_date: str | None
    end_date: str | None
    goals: list[SeasonGoal]
    constraints: list[Nonempty]
    unrecognized: list[Nonempty]
    shopping: SpringShopping | None = None
    fishing: MountainFishing | None = None
    fishing_itinerary: Annotated[list[MountainFishing], Field(min_length=2, max_length=3)] | None = None
    fishing_income: Annotated[list[MountainFishingIncome], Field(min_length=1, max_length=3)] | None = None
    mining: MiningOuting | None = None
    optional_mining: OptionalMining | None = None
    spring_daily_until: str | None = None
    spring13_festival: Spring13Festival | None = None
    late_spring_until: str | None = None
    summer_seed_reserve_gold: Annotated[int, Field(ge=0)] | None = None
    summer1_reload_goal_id: Identifier | None = None

    @property
    def spring_foraging_goal(self) -> SeasonGoal | None:
        goals = [goal for goal in self.goals if any(check.metric == SPRING_FORAGING_METRIC for check in goal.success)]
        if (len(goals) == 1 and len(goals[0].success) == 1 and goals[0].success[0].operator == "eq"
                and goals[0].success[0].value is True):
            return goals[0]
        return None

    @property
    def authorized_optional_mining(self) -> OptionalMining | None:
        booking = self.optional_mining
        if (booking is None or self.mining is not None or booking.game_date != SPRING_5
                or _optional_mine_day(self.source_text, booking.source_clause) != 5
                or any(check.metric in MINE_MATERIAL_METRICS | {MINE_METRIC}
                       for goal in self.goals for check in goal.success)):
            return None
        goals = [goal for goal in self.goals if any(check.metric in OPTIONAL_MINE_METRICS for check in goal.success)]
        if (len(goals) != 1 or goals[0].id != booking.goal_id
                or not all(check.metric in OPTIONAL_MINE_METRICS and check.matches(True) for check in goals[0].success)
                or any(date_order(limit) < (1, 0, 5) for limit in (goals[0].deadline, self.end_date) if limit is not None)
                or self.start_date is not None and date_order(self.start_date) > (1, 0, 5)
                or booking.opens_at is not None and booking.return_by is not None and booking.opens_at >= booking.return_by):
            return None
        return booking

    @property
    def mining_targets(self) -> dict[str, int]:
        if self.mining is None:
            return {}
        return {check.metric: check.value for goal in self.goals if goal.id == self.mining.materials_goal_id
                for check in goal.success if type(check.value) is int}

    @property
    def shopping_deadline(self) -> str | None:
        if self.shopping is None:
            return None
        return next((goal.deadline for goal in self.goals if goal.id == self.shopping.goal_id), None)

    @property
    def fishing_goal(self) -> SeasonGoal | None:
        return next((goal for goal in self.goals if self.fishing and goal.id == self.fishing.goal_id), None)

    @property
    def fishing_bookings(self) -> tuple[MountainFishing, ...]:
        if self.fishing_itinerary is not None:
            return tuple(sorted(self.fishing_itinerary, key=lambda booking: date_order(booking.outing_date)))
        return (self.fishing,) if self.fishing is not None else ()

    @property
    def authorized_fishing_income(self) -> tuple[MountainFishingIncome, ...]:
        deadlines = {goal.id: goal.deadline for goal in self.goals}
        eligible = []
        for booking in self.fishing_income or ():
            year, season, day = date_order(booking.outing_date)
            morning = (year, season, day + 1)
            if booking.ship_surplus is True and all(date_order(limit) >= morning for limit in (
                self.end_date, deadlines.get(booking.goal_id),
            ) if limit is not None):
                eligible.append(booking)
        return tuple(eligible)

    @model_serializer(mode="wrap")
    def serialize_plan(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        document = handler(self)
        if self.shopping is None:
            document.pop("shopping", None)  # 旧 SQLite 日志按完整计划比对。
        if self.fishing is None:
            document.pop("fishing", None)
        if self.fishing_itinerary is None:
            document.pop("fishing_itinerary", None)
        if self.fishing_income is None:
            document.pop("fishing_income", None)
        if self.mining is None:
            document.pop("mining", None)
        if self.optional_mining is None:
            document.pop("optional_mining", None)
        if self.spring_daily_until is None:
            document.pop("spring_daily_until", None)
        if self.spring13_festival is None:
            document.pop("spring13_festival", None)
        if self.late_spring_until is None:
            document.pop("late_spring_until", None)
        if self.summer_seed_reserve_gold is None:
            document.pop("summer_seed_reserve_gold", None)
        if self.summer1_reload_goal_id is None:
            document.pop("summer1_reload_goal_id", None)
        return document

    @model_validator(mode="after")
    def validate_plan(self) -> Self:
        start = date_order(self.start_date) if self.start_date is not None else None
        end = date_order(self.end_date) if self.end_date is not None else None
        if start and end and start > end:
            raise ValueError("计划日期范围无效")
        if self.spring_daily_until is not None:
            through = date_order(self.spring_daily_until)
            if not (1, 0, 6) <= through <= (1, 0, 12) or (start and start > (1, 0, 5)) or (end and through > end):
                raise ValueError("春季日程须从春五交接，连续至第一年春六至春十二内的明确日期")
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
        if self.spring13_festival is not None:
            goal = next((goal for goal in self.goals if goal.id == self.spring13_festival.goal_id), None)
            if (self.spring_daily_until != SPRING_12 or end and end < (1, 0, 13)
                    or goal is None or goal.deadline != SPRING_13 or len(goal.success) != 1
                    or goal.success[0].metric != SPRING_13_STRAWBERRY_METRIC or goal.success[0].operator != "eq"
                    or goal.success[0].value is not True):
                raise ValueError("春十三节日须明确春十二日程、春十三独立播浇目标及资金界限")
        if self.late_spring_until is not None:
            through = date_order(self.late_spring_until)
            if (self.spring13_festival is None or not (1, 0, 14) <= through <= (1, 0, 28)
                    or end and through > end):
                raise ValueError("晚春日程需要同运行的明确彩蛋节计划及第一年春十四至春二十八内的明确终日")
        if self.summer_seed_reserve_gold is not None and self.late_spring_until != SPRING_28:
            raise ValueError("夏种留款盘点需要明确安排至春二十八")
        if self.summer1_reload_goal_id is not None:
            goal = next((goal for goal in self.goals if goal.id == self.summer1_reload_goal_id), None)
            if (self.late_spring_until != SPRING_28 or end is None or end < date_order(SUMMER_1)
                    or goal is None or goal.deadline != SUMMER_1 or len(goal.success) != 1
                    or goal.success[0].metric != SUMMER_1_RELOAD_METRIC or goal.success[0].operator != "eq"
                    or goal.success[0].value is not True):
                raise ValueError("夏一重载核验需要明确春二十八日程、覆盖夏一的计划范围及夏一独立目标")
        deadline = self.shopping_deadline
        if self.shopping is not None and (deadline is None or date_order(deadline)[1] != _SEASONS.index("Spring")):
            raise ValueError("采购目标须引用具有明确春季期限的目标 ID")
        if self.shopping is not None and self.shopping.minimum_mode is not None:
            goal = next(goal for goal in self.goals if goal.id == self.shopping.goal_id)
            if not any(check.metric == "shopping_targets_met" and check.operator == "eq" and check.value is True
                       for check in goal.success):
                raise ValueError("最低采购须引用明确的购物目标")
        if self.fishing is not None and self.fishing_itinerary is not None:
            raise ValueError("单日 fishing 与多日 fishing_itinerary 不能同时指定")
        bookings = self.fishing_bookings
        if (len({booking.outing_date for booking in bookings}) != len(bookings)
                or len({booking.goal_id for booking in bookings}) != len(bookings)):
            raise ValueError("逐日钓鱼日期和目标 ID 须各自唯一")
        last_fishing_day = (1, 0, 4 if self.fishing_itinerary is not None else 5)
        for booking in bookings:
            goal = next((goal for goal in self.goals if goal.id == booking.goal_id), None)
            day = date_order(booking.outing_date)
            if (goal is None or len(goal.success) != 1 or goal.success[0].metric != MOUNTAIN_FISH_METRIC
                    or goal.success[0].operator != "gte" or type(goal.success[0].value) is not int
                    or goal.success[0].value <= 0):
                raise ValueError("山湖行程须引用单独的正数鱼获下限目标")
            if (not (1, 0, 2) <= day <= last_fishing_day or start and day < start or end and day > end
                    or goal.deadline and day > date_order(goal.deadline)):
                raise ValueError("山湖单日须在第一年春二至春五，多日须在春二至春四，且符合计划范围及目标期限")
        if self.fishing_income is not None:
            combined = (*bookings, *self.authorized_fishing_income)
            if (len({booking.outing_date for booking in combined}) != len(combined)
                    or len({booking.goal_id for booking in combined}) != len(combined)):
                raise ValueError("鱼获与鱼款行程的日期和目标 ID 均须各自唯一")
            if any(date_order(booking.outing_date) > (1, 0, 4) for booking in combined):
                raise ValueError("含鱼款的逐日组合行程限第一年春二至春四")
            for booking in self.fishing_income:
                goal = next((goal for goal in self.goals if goal.id == booking.goal_id), None)
                date = date_order(booking.outing_date)
                if goal is None or len(goal.success) != 1 or not fishing_income_check(goal.success[0]):
                    raise ValueError("鱼款行程须引用独立的正收入或明示金额目标")
                if not (1, 0, 2) <= date <= (1, 0, 4) or start and date < start or end and date > end:
                    raise ValueError("鱼款出钓须在计划内的第一年春二至春四")
            if len({booking.goal_id for booking in self.fishing_income}) != len(self.fishing_income):
                raise ValueError("鱼款目标仅可绑定一个行程")
        if self.mining is not None:
            entry = [goal for goal in self.goals if any(check.metric == MINE_METRIC for check in goal.success)]
            goal = next((goal for goal in self.goals if goal.id == self.mining.materials_goal_id), None)
            targets = self.mining_targets
            if (len(entry) != 1 or entry[0].id != self.mining.entry_goal_id
                    or any(check.metric != MINE_METRIC or check.operator != "eq" or check.value is not True
                           for check in entry[0].success)
                    or goal is None or goal.id == entry[0].id or goal.deadline is None
                    or len(targets) != len(goal.success) or targets.keys() - MINE_MATERIAL_METRICS
                    or any(check.operator != "gte" or check.value <= 0 for check in goal.success)):
                raise ValueError("矿井行程须引用独立首层目标及具有期限的正数铜煤实收下限目标")
        return self


class SeasonPlan(InferredSeasonPlan):
    source_text: Nonempty
