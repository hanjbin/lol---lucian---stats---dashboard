"""검증 시나리오(JSON)를 관찰로 바꾼다 (tests/fixtures/agent_scenarios.json, scripts/validate_agent.py)."""
import json
from pathlib import Path
from typing import List, Optional, Tuple

from app.agent.observation import Observation, UserConstraints
from app.models.rune import RunePage, RuneTree
from app.services.build_evaluator import OpponentSpec

DEFAULT_SCENARIOS_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "agent_scenarios.json"


def rune_page_from_json(raw: Optional[dict]) -> Optional[RunePage]:
    if raw is None:
        return None
    trees = RuneTree.load_all()
    primary, secondary = trees[raw["primary"]], trees[raw["secondary"]]
    return RunePage(
        primary_tree=primary,
        keystone=primary.rune(raw["keystone"]),
        primary_runes=tuple(primary.rune(k) for k in raw["primary_runes"]),
        secondary_tree=secondary,
        secondary_runes=tuple(secondary.rune(k) for k in raw["secondary_runes"]),
    )


def observation_from_json(raw: dict) -> Observation:
    weights = raw.get("stage_weights", "보통")
    return Observation(
        opponents=tuple(
            OpponentSpec(o["type"], o.get("weight"), tuple(o.get("extra_items", ())), o.get("extra_from_stage", 1))
            for o in raw["opponents"]
        ),
        objective=raw.get("objective", "kill"),
        stage_weights=weights if isinstance(weights, str) else tuple(weights),
        owned_cores=tuple(raw.get("owned_cores", ())),
        owned_boots=raw.get("owned_boots"),
        rune_page=rune_page_from_json(raw.get("rune_page")),
        constraints=UserConstraints(**raw.get("constraints", {})),
    )


def load_scenarios(path: Path = DEFAULT_SCENARIOS_PATH) -> List[Tuple[str, Observation]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [(s["name"], observation_from_json(s)) for s in raw["scenarios"]]
