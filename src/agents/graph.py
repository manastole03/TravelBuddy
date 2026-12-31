"""
The agent graph.

intake ─┬─ concierge (question)
        ├─ end (needs clarifying)
        └─ locate ─┬─ flights ─┐
                   ├─ stays   ─┤
                   ├─ weather ─┼─ planner ⇄ review ─ end
                   └─ places  ─┘
"""

from langgraph.graph import END, START, StateGraph

from src.agents.concierge import concierge
from src.agents.intake import intake, locate
from src.agents.planner import planner, review
from src.agents.research import flights, places, stays, weather
from src.agents.state import Context, TripState

RESEARCHERS = {"flights": flights, "stays": stays, "weather": weather, "places": places}
# A node may not share its name with a state key, so researchers get a prefix.
RESEARCH_NODES = [f"research_{name}" for name in RESEARCHERS]


def after_intake(state: TripState) -> str:
    return {"answer": "concierge", "clarify": END}.get(state["action"], "locate")


def after_locate(state: TripState) -> str | list[str]:
    return END if state["action"] == "clarify" else RESEARCH_NODES


def after_review(state: TripState) -> str:
    return "planner" if state["issues"] else END


def build_graph(checkpointer):
    graph = StateGraph(TripState, context_schema=Context)
    graph.add_node("intake", intake)
    graph.add_node("locate", locate)
    graph.add_node("concierge", concierge)
    graph.add_node("planner", planner)
    graph.add_node("review", review)
    for name, node in RESEARCHERS.items():
        graph.add_node(f"research_{name}", node)

    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", after_intake, ["concierge", "locate", END])
    graph.add_conditional_edges("locate", after_locate, [*RESEARCH_NODES, END])
    graph.add_edge(RESEARCH_NODES, "planner")
    # A long trip is written a stretch at a time, so each one is checkpointed.
    graph.add_conditional_edges(
        "planner", lambda state: "planner" if state["writing"] else "review", ["planner", "review"]
    )
    graph.add_conditional_edges("review", after_review, ["planner", END])
    graph.add_edge("concierge", END)
    return graph.compile(checkpointer=checkpointer)
