"""
Schemas the language models must fill in.

Groq's strict decoding needs every field required and no extras, so optional
values are nullable instead of having defaults. Limits are enforced in code.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StopRequest(Strict):
    city: str = Field(description="A real city or town, in English. Never a region or country.")
    country_code: str = Field(description="ISO 3166-1 alpha-2 code, e.g. IT")
    days: int = Field(description="Days spent here")


class TripBrief(Strict):
    stops: list[StopRequest]
    origin_city: str | None
    origin_country_code: str | None
    start_date: str | None = Field(description="YYYY-MM-DD")
    travelers: int
    budget_total: float | None = Field(description="For the whole group, in `currency`")
    currency: str = Field(description="ISO 4217 code")
    comfort: Literal["budget", "mid", "comfort", "luxury"]
    pace: Literal["relaxed", "balanced", "packed"]
    interests: list[str]
    constraints: list[str] = Field(description="Diet, mobility, must-dos, things to avoid")
    assumptions: list[str] = Field(description="What you had to assume, one short sentence each")


class Intake(Strict):
    action: Literal["plan", "revise", "answer", "clarify"]
    reply: str | None = Field(description="Only for clarify: the one question to ask")
    brief: TripBrief | None = Field(description="Required for plan and revise, else null")
    change_days: list[int] = Field(
        description="Only for revise: the day numbers the request is about. The last day's number is "
        "the trip length. Empty if it concerns the whole trip, its hotels or its budget."
    )


class DraftItem(Strict):
    time: str = Field(description="24h start time, HH:MM")
    duration_min: int
    kind: Literal["see", "do", "eat", "travel", "rest"]
    title: str
    place_id: str | None = Field(description="An id from the research, or null")
    detail: str = Field(description="One or two practical sentences")
    cost_per_person: float


class DraftDay(Strict):
    day: int
    stop: int = Field(description="Stop number this day belongs to")
    theme: str = Field(description="A title for this day that names its area or highlight, never the pace")
    items: list[DraftItem]


class StayPick(Strict):
    stay_id: str
    reason: str


class StopCosts(Strict):
    stop: int
    room_per_night: float
    food_per_person_day: float
    transit_per_person_day: float


class PlanEdit(Strict):
    reply: str = Field(description="One or two sentences telling the traveller what changed")
    days: list[DraftDay] = Field(description="Only the days that change, each one complete")
    stays: list[StayPick] | None = Field(description="All picks if they change, else null")
    costs: list[StopCosts] | None = Field(description="All stops if costs change, else null")


class DraftPart(Strict):
    """A later stretch of a trip too long to write in one request."""

    days: list[DraftDay]
    stays: list[StayPick]
    costs: list[StopCosts]


class DraftPlan(Strict):
    title: str
    overview: str
    reply: str = Field(description="One or two sentences telling the traveller what you did")
    days: list[DraftDay]
    stays: list[StayPick]
    costs: list[StopCosts]
    packing: list[str]
    tips: list[str]
