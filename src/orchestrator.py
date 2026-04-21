from langgraph.graph import StateGraph, END

from src.core.state import RequestState
from src.agents.guardrails import guardrail_input, guardrail_output
from src.agents.query_analyzer import query_analyzer
from src.agents.tag_selector import tag_selector
from src.agents.searcher import searcher
from src.agents.enricher import enricher
from src.agents.relevance_filter import relevance_filter
from src.agents.explainer import explainer


def _route_input(state: RequestState):
    return "ok" if not state.get("rejected") else "reject"


def _route_searcher(state: RequestState):
    return "found" if state.get("app_ids") else "empty"


def _route_filter(state: RequestState):
    return "some" if state.get("passed") else "none"


def build_graph():
    g = StateGraph(RequestState)

    g.add_node("guardrail_input", guardrail_input)
    g.add_node("query_analyzer", query_analyzer)
    g.add_node("tag_selector", tag_selector)
    g.add_node("searcher", searcher)
    g.add_node("enricher", enricher)
    g.add_node("relevance_filter", relevance_filter)
    g.add_node("explainer", explainer)
    g.add_node("guardrail_output", guardrail_output)

    g.set_entry_point("guardrail_input")
    g.add_conditional_edges("guardrail_input", _route_input, {"ok": "query_analyzer", "reject": END})
    g.add_edge("query_analyzer", "tag_selector")
    g.add_edge("tag_selector", "searcher")
    g.add_conditional_edges("searcher", _route_searcher, {"found": "enricher", "empty": END})
    g.add_edge("enricher", "relevance_filter")
    g.add_conditional_edges("relevance_filter", _route_filter, {"some": "explainer", "none": END})
    g.add_edge("explainer", "guardrail_output")
    g.add_edge("guardrail_output", END)

    return g.compile()


graph = build_graph()
