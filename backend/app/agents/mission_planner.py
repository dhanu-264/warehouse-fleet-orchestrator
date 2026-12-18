"""Agent 1 - Mission Planner Agent (LangGraph + optional LLM).

Graph:  parse --(llm ok?)--> validate --(valid?)--> finalize
                  \\__ fallback ______/        \\__ fallback __/

* ``parse``     asks the LLM for JSON (only when configured) else runs the
                deterministic rule-based planner.
* ``validate``  checks the JSON against the Pydantic schema and the physical
                warehouse (zones exist, cells are free ...).  Invalid LLM
                output is discarded and replaced by the fallback plan.
* ``finalize``  clamps/normalises the plan.

The LLM only produces a *plan* (tasks, priorities, constraints). It never sees
or controls robot motion.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, TypedDict

from pydantic import ValidationError

from ..config import Settings
from ..models.domain import MissionPlan, MissionTaskSpec
from ..simulation.warehouse import Warehouse

log = logging.getLogger(__name__)

LLMCallable = Callable[[str, str], str]   # (system_prompt, user_prompt) -> raw text

NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
URGENT_WORDS = ("urgent", "asap", "immediately", "critical", "emergency", "rush", "priority")
LOW_WORDS = ("low priority", "whenever", "no rush", "not urgent")
SEQUENTIAL_WORDS = ("then ", "after that", "sequentially", "one after another", "in order", "followed by")
MAX_TASKS = 50

SYSTEM_PROMPT = """You are the mission planner of a warehouse robot fleet.
Convert the operator's instruction into JSON ONLY (no prose) with this schema:
{"summary": str,
 "tasks": [{"zone": "A|B|C|D", "weight": number kg (0-10), "priority": 1-5 (5 = urgent),
            "depends_on_index": [indices of earlier tasks]}],
 "blocked_cells": [[x, y]],                      // grid is 20x20, origin top-left
 "low_battery_robots": {"R02": 15},              // robot id -> battery percent
 "avoid_robots": ["R02"]}
Each package is one task. Do not invent robots, zones or coordinates that the instruction does not imply.
The central aisle is x=8..10."""


# --------------------------------------------------------------------- fallback
def _to_int(tok: str) -> int | None:
    tok = tok.lower()
    if tok.isdigit():
        return int(tok)
    return NUMBER_WORDS.get(tok)


def fallback_plan(command: str, wh: Warehouse | None = None) -> MissionPlan:
    """Deterministic rule-based planner (no network, no randomness)."""
    wh = wh or Warehouse.default()
    text = command.strip()
    low = text.lower()
    warnings: list[str] = []

    # --- zones
    zones = [z.upper() for z in re.findall(r"\bzone\s+([a-d])\b", low)]
    zones = [z for z in zones if z in wh.delivery_zones]
    # --- count
    count = None
    m = re.search(r"\b(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+"
                  r"(?:\w+\s+){0,2}?(?:packages?|parcels?|boxes|pallets?|items?|orders?|crates?)\b", low)
    if m:
        count = _to_int(m.group(1))
    if count is None:
        count = 1
        warnings.append("task count not found; assumed 1")
    if count > MAX_TASKS:
        warnings.append(f"count {count} clamped to {MAX_TASKS}")
        count = MAX_TASKS
    if not zones:
        zones = ["A"]
        warnings.append("no destination zone found; defaulted to Zone A")

    # --- priority
    priority = 3
    if any(w in low for w in LOW_WORDS):
        priority = 1
    elif any(w in low for w in URGENT_WORDS):
        priority = 5

    # --- weight
    weight = 2.0
    wm = re.search(r"(\d+(?:\.\d+)?)\s*kg", low)
    if wm:
        weight = min(10.0, max(0.1, float(wm.group(1))))

    sequential = any(w in low for w in SEQUENTIAL_WORDS)
    tasks = []
    for i in range(count):
        tasks.append(MissionTaskSpec(
            zone=zones[i % len(zones)], weight=weight, priority=priority,
            depends_on_index=[i - 1] if (sequential and i > 0) else [],
        ))

    # --- constraints
    low_batt: dict[str, float] = {}
    for rm in re.finditer(r"\brobot\s*(?:r)?0*(\d)\b[^.]*?(\d{1,3})\s*%\s*battery", low):
        low_batt[f"R{int(rm.group(1)):02d}"] = float(rm.group(2))
    for rm in re.finditer(r"\br0*(\d)\b[^.]*?(\d{1,3})\s*%\s*battery", low):
        low_batt.setdefault(f"R{int(rm.group(1)):02d}", float(rm.group(2)))

    avoid = [f"R{int(r):02d}" for r in re.findall(
        r"(?:avoid|exclude|don'?t use|do not use|without)\s+robot\s*(?:r)?0*(\d)", low)]

    blocked: list[tuple[int, int]] = []
    if re.search(r"central aisle[^.]*\b(blocked|obstruct|closed|jammed)|\b(blocked|closed)\b[^.]*central aisle", low):
        blocked = [(8, 9), (9, 9), (10, 9)]
    cm = re.findall(r"(?:blocked|obstacle)[^.]*?\((\d{1,2})\s*,\s*(\d{1,2})\)", low)
    for x, y in cm:
        blocked.append((int(x), int(y)))

    return MissionPlan(
        summary=f"{count} package(s) to {', '.join(sorted(set(zones)))} at priority {priority}",
        tasks=tasks, blocked_cells=blocked, low_battery_robots=low_batt, avoid_robots=avoid,
        source="fallback", warnings=warnings,
    )


# ---------------------------------------------------------------- validation
class PlannerState(TypedDict, total=False):
    command: str
    raw_llm: str | None
    plan: MissionPlan | None
    used_llm: bool
    error: str | None
    notes: list[str]


def validate_plan(plan: MissionPlan, wh: Warehouse, *, num_robots: int = 6) -> list[str]:
    """Return a list of problems (empty = valid)."""
    problems: list[str] = []
    if not plan.tasks:
        problems.append("plan has no tasks")
    for i, t in enumerate(plan.tasks):
        if t.zone is None and t.pickup is None:
            problems.append(f"task {i}: needs zone or pickup")
        if t.zone and t.zone not in wh.delivery_zones:
            problems.append(f"task {i}: unknown zone {t.zone}")
        for d in t.depends_on_index:
            if not (0 <= d < i):
                problems.append(f"task {i}: invalid dependency {d}")
    for c in plan.blocked_cells:
        if not wh.in_bounds(c) or not wh.is_static_free(c):
            problems.append(f"blocked cell {c} is not a free floor cell")
    valid_ids = {f"R{i:02d}" for i in range(1, num_robots + 1)}
    for rid, pct in plan.low_battery_robots.items():
        if rid not in valid_ids or not (0 <= pct <= 100):
            problems.append(f"bad battery constraint {rid}={pct}")
    for rid in plan.avoid_robots:
        if rid not in valid_ids:
            problems.append(f"unknown robot {rid}")
    return problems


def _extract_json(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in LLM output")
    return json.loads(raw[start:end + 1])


# --------------------------------------------------------------------- agent
class MissionPlannerAgent:
    def __init__(self, cfg: Settings, wh: Warehouse | None = None, llm: LLMCallable | None = None) -> None:
        self.cfg = cfg
        self.wh = wh or Warehouse.default()
        self.llm: LLMCallable | None = llm or self._build_llm()
        self.graph = self._build_graph()

    # -- optional real LLM (Anthropic Messages API over httpx) ---------------
    def _build_llm(self) -> LLMCallable | None:
        if self.cfg.llm_provider != "anthropic" or not self.cfg.anthropic_api_key:
            return None
        import httpx

        key, model = self.cfg.anthropic_api_key, self.cfg.llm_model

        def call(system: str, user: str) -> str:
            r = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": model, "max_tokens": 1024, "system": system,
                      "messages": [{"role": "user", "content": user}]},
                timeout=20.0,
            )
            r.raise_for_status()
            return "".join(b.get("text", "") for b in r.json()["content"] if b.get("type") == "text")

        return call

    # -- graph nodes -------------------------------------------------------------
    def _node_parse(self, state: PlannerState) -> PlannerState:
        if self.llm is None:
            return {"raw_llm": None, "used_llm": False, "notes": ["LLM not configured: using fallback planner"]}
        try:
            return {"raw_llm": self.llm(SYSTEM_PROMPT, state["command"]), "used_llm": True}
        except Exception as exc:  # network, auth, rate limit ...
            log.warning("LLM call failed: %s", exc)
            return {"raw_llm": None, "used_llm": False, "notes": [f"LLM unavailable ({type(exc).__name__}): fallback used"]}

    def _node_validate(self, state: PlannerState) -> PlannerState:
        notes = list(state.get("notes", []))
        raw = state.get("raw_llm")
        if raw is not None:
            try:
                plan = MissionPlan(**{**_extract_json(raw), "source": "llm"})
                problems = validate_plan(plan, self.wh, num_robots=self.cfg.num_robots)
                if not problems:
                    return {"plan": plan, "error": None, "notes": notes}
                notes.append("LLM plan rejected: " + "; ".join(problems))
            except (ValueError, ValidationError, json.JSONDecodeError) as exc:
                notes.append(f"LLM output invalid ({type(exc).__name__}): fallback used")
        return {"plan": None, "error": "invalid", "notes": notes}

    def _node_fallback(self, state: PlannerState) -> PlannerState:
        plan = fallback_plan(state["command"], self.wh)
        notes = list(state.get("notes", []))
        problems = validate_plan(plan, self.wh, num_robots=self.cfg.num_robots)
        if problems:
            plan.warnings.extend(problems)
        return {"plan": plan, "notes": notes}

    def _node_finalize(self, state: PlannerState) -> PlannerState:
        plan = state["plan"]
        assert plan is not None
        plan.warnings.extend(state.get("notes", []))
        plan.tasks = plan.tasks[:MAX_TASKS]
        return {"plan": plan}

    @staticmethod
    def _route_after_parse(state: PlannerState) -> str:
        return "validate" if state.get("raw_llm") is not None else "fallback"

    @staticmethod
    def _route_after_validate(state: PlannerState) -> str:
        return "finalize" if state.get("plan") is not None else "fallback"

    def _build_graph(self):
        from langgraph.graph import END, StateGraph

        g = StateGraph(PlannerState)
        g.add_node("parse", self._node_parse)
        g.add_node("validate", self._node_validate)
        g.add_node("fallback", self._node_fallback)
        g.add_node("finalize", self._node_finalize)
        g.set_entry_point("parse")
        g.add_conditional_edges("parse", self._route_after_parse, {"validate": "validate", "fallback": "fallback"})
        g.add_conditional_edges("validate", self._route_after_validate, {"finalize": "finalize", "fallback": "fallback"})
        g.add_edge("fallback", "finalize")
        g.add_edge("finalize", END)
        return g.compile()

    # -- public API -------------------------------------------------------------
    def plan(self, command: str) -> MissionPlan:
        if not command or not command.strip():
            raise ValueError("command must not be empty")
        out = self.graph.invoke({"command": command, "notes": []})
        return out["plan"]
