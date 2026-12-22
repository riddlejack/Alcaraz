"""tennis-lab: one trunk, configurations per model."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tennislab.chain import access as _access

if TYPE_CHECKING:
    from tennislab.alltier.ensemble_v5 import MatchPrediction
    from tennislab.alltier.state_v5 import PlayerResolutionError

__version__ = "0.1.0"
__all__ = ["MatchPrediction", "PlayerResolutionError", "__version__", "predict_match"]

# When the chain driver launches a stage it names an access log; the audit hook on file
# opens is installed here, before any stage module runs (decision RB14).
_access.install()


def predict_match(
    player_a: str,
    player_b: str,
    *,
    surface: str | None = None,
    best_of: int | None = None,
    indoor: bool | None = None,
    tournament: str | None = None,
    date: str | None = None,
    model_dir: Any = None,
    demo: bool = False,
    bundle: Any = None,
    tier: str = "tour",
    round_name: str = "R32",
    precedence_matches: Any = (),
    tourney_id: str | None = None,
) -> MatchPrediction:
    """Predict a single tennis match with Alcaraz 5.0 (or the MIT synthetic demo bundle)."""
    from tennislab.alltier.ensemble_v5 import predict_match as _predict_match

    return _predict_match(
        player_a,
        player_b,
        surface=surface,
        best_of=best_of,
        indoor=indoor,
        tournament=tournament,
        date=date,
        model_dir=model_dir,
        demo=demo,
        bundle=bundle,
        tier=tier,
        round_name=round_name,
        precedence_matches=precedence_matches,
        tourney_id=tourney_id,
    )


def __getattr__(name: str) -> Any:
    if name == "MatchPrediction":
        from tennislab.alltier.ensemble_v5 import MatchPrediction

        return MatchPrediction
    if name == "PlayerResolutionError":
        from tennislab.alltier.state_v5 import PlayerResolutionError

        return PlayerResolutionError
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
